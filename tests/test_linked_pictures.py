"""Pictures an answer links to from outside ai's folders (images.keep_linked, 2026-11-18): ChatGPT's
![…](/tmp/callreview-panel-sm.png) showed as a broken picture with a stray "!" on the phone."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import images  # noqa: E402


class Kept(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.shots = self.tmp / "shots"
        self.p = [mock.patch.object(images, "SHOTS", self.shots),
                  mock.patch.object(images, "LINKED", self.shots / "linked"),
                  mock.patch.object(images, "LINKED_MAP", self.shots / "linked.json")]
        for x in self.p:
            x.start()
        self.outside = self.tmp / "elsewhere"
        self.outside.mkdir()
        self.projects = self.tmp / "Projects"
        (self.projects / "App").mkdir(parents=True)

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_a_tmp_picture_is_kept_and_found(self):
        pic = self.outside / "panel.png"
        pic.write_bytes(b"\x89PNG fake")
        text = f"The pictures: ![Revised panel]({pic}) ![Other]({self.outside / 'gone.png'})"
        self.assertEqual(images.keep_linked(text, [self.projects]), 1)
        copy = images.linked_copy(str(pic))
        self.assertTrue(copy and copy.read_bytes() == b"\x89PNG fake")
        pic.unlink()  # the temp file is gone: the copy still shows
        self.assertEqual(images.linked_copy(str(pic)).read_bytes(), b"\x89PNG fake")
        self.assertEqual(images.keep_linked(text, [self.projects]), 0)  # once

    def test_pictures_ai_can_serve_already_are_left(self):
        pic = self.projects / "App" / "shot.png"
        pic.write_bytes(b"x")
        self.assertEqual(images.keep_linked(f"[shot]({pic})", [self.projects]), 0)
        self.assertIsNone(images.linked_copy(str(pic)))

    def test_not_a_picture_or_not_a_link(self):
        f = self.outside / "notes.txt"
        f.write_text("x")
        self.assertEqual(images.keep_linked(f"[notes]({f}) and {self.outside}/a.png", [self.projects]), 0)


class Wiring(unittest.TestCase):
    def test_served_and_kept_from_chats_and_job_ends(self):
        self.assertIn("ai.images.linked_copy(asked)", (ROOT / "remote.py").read_text())
        self.assertIn("ai.images.keep_linked(", (ROOT / "webapp.py").read_text())
        self.assertIn("images.keep_linked(str(result.get(\"result\")", (ROOT / "ai.py").read_text())

    def test_no_stray_exclamation_mark(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn(r".replace(/!?\[([^\]]+)\]\(<?(?:file:\/\/)?", page)
        self.assertIn(r".replace(/!?\[([^\]]+)\]\((https?:", page)


if __name__ == "__main__":
    unittest.main()
