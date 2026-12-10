"""The chat list builds fast (2026-12-03, Rohit: "this loading chats is too slow"): one listing of the runs folder
instead of a glob per chat, and the Claude app chats' heads read without decoding lines that can't matter.
Run: .venv/bin/python -m unittest tests.test_list_speed -v"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402


class ReviewFiles(unittest.TestCase):
    def test_one_listing_finds_each_chats_files_and_sees_new_ones(self):
        d = Path(tempfile.mkdtemp())
        with mock.patch.object(ai, "RUNS", d):
            ai._REVIEW_NAMES.update(key=None, names=[])
            (d / "review-abc-1.json").write_text("{}")
            (d / "review-abcd-1.json").write_text("{}")
            (d / "other.json").write_text("{}")
            self.assertEqual([f.name for f in ai._review_files("abc")], ["review-abc-1.json"])
            time.sleep(0.01)
            (d / "review-abc-2.json").write_text("{}")
            os.utime(d, None)  # (a new file changes the folder's mtime; on a coarse clock, make sure)
            self.assertEqual([f.name for f in ai._review_files("abc")], ["review-abc-1.json", "review-abc-2.json"])

    def test_side_reviews_still_reads_live_ones(self):
        d = Path(tempfile.mkdtemp())
        with mock.patch.object(ai, "RUNS", d), mock.patch.object(ai, "_side_live", lambda x: True):
            ai._REVIEW_NAMES.update(key=None, names=[])
            (d / "review-c1-1.json").write_text(json.dumps({"began": 2}))
            (d / "review-c1-2.json").write_text(json.dumps({"began": 1}))
            got = ai.side_reviews("c1")
            self.assertEqual([g["began"] for g in got], [1, 2])


class Heads(unittest.TestCase):
    def write(self, lines):
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        return f

    def test_same_head_as_before(self):
        base = {"entrypoint": "cli", "cwd": "/x", "timestamp": "2026-12-03T10:00:00Z"}
        lines = [{**base, "type": "system"}] + [{**base, "type": "assistant", "message": {"content": "hi"}}] * 50 + [
            {**base, "type": "user", "message": {"content": "Fix the chat list"}},
            {**base, "type": "summary", "summary": "List speed"}] + [{**base, "type": "assistant"}] * 20 + [
            {"type": "custom-title", "customTitle": "Speed"}]
        h = chats.head(self.write(lines))
        self.assertEqual((h["entry"], h["cwd"], h["first"], h["title"]), ("cli", "/x", "Fix the chat list", "Speed"))
        self.assertTrue(h["started"])

    def test_a_long_file_with_no_first_message_stops_reading(self):
        base = {"entrypoint": "cli", "cwd": "/x", "timestamp": "2026-12-03T10:00:00Z", "type": "assistant"}
        f = self.write([base] * (chats.HEAD_LINES + 500))
        self.assertEqual(chats.head(f)["first"], "")

    def test_tests_never_touch_the_disk_cache(self):
        chats._HEADS_DISK.update(fresh=5, saved=0.0)
        with mock.patch.object(chats, "HEADS_FILE", Path(tempfile.mkdtemp()) / "heads.json") as hf:
            chats._heads_save()
            self.assertFalse(hf.exists())
