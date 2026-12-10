"""A lane's job file left from an earlier job of a chat isn't the chat's state once a later job of it ran in another
lane (2026-11-12, Quick Controls liquid glass: lane 2 kept a 3:28 PM question card in Needs you, the chat's last job
had ended at 8:55 PM). Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402

CARD = {"question": "Which version of the new glass is closest?", "options": ["Version 2", "Another one…"]}
FOLDER = "/p/GestureControl"


def view(job, last):
    record = {"id": "c1", "folder": FOLDER, "kind": "ai", "last": last}
    with mock.patch.object(chats, "migrate"), mock.patch.object(ai, "all_jobs", return_value=[job]), \
            mock.patch.object(chats, "all_records", return_value=[record]), mock.patch.object(chats, "load", return_value=record), \
            mock.patch.object(chats, "app_chats", return_value=[]), mock.patch.object(ai, "dead_job", return_value=False), \
            mock.patch.object(chats, "app_meta", return_value={}):
        return next(v for v in ai._build_views() if v["chat"] == "c1")


class StaleLane(unittest.TestCase):
    def old_job(self, **kw):
        return {"chat": "c1", "folder": FOLDER, "lane": 2, "status": "done", "started": 1000.0, "ended": 1100.0,
                "asked": CARD, "result": "Pick one", **kw}

    def test_an_older_lane_file_is_not_the_chat(self):
        v = view(self.old_job(), {"status": "done", "started": 5000.0, "ended": 6000.0, "result": "Released", "asked": None})
        self.assertFalse(v["live"])
        self.assertIsNone(v.get("asked"))
        self.assertEqual(v["result"], "Released")

    def test_its_own_newest_job_still_shows_its_card(self):
        v = view(self.old_job(), {"status": "done", "started": 1000.0, "ended": 1100.0, "asked": CARD})
        self.assertTrue(v["live"])
        self.assertEqual(v["asked"], CARD)

    def test_a_running_job_is_always_the_chat(self):
        with mock.patch.object(ai, "running", return_value=True):
            v = view(self.old_job(status="running", ended=None, asked=None),
                     {"status": "done", "started": 5000.0, "ended": 6000.0})
        self.assertTrue(v["live"])
        self.assertEqual(v["status"], "running")

    def test_just_ended_before_the_record_caught_up(self):
        # write_job comes a moment before the chat record's last: the newer job file still counts
        v = view(self.old_job(started=7000.0, ended=7100.0), {"status": "done", "started": 5000.0, "ended": 6000.0})
        self.assertTrue(v["live"])
        self.assertEqual(v["asked"], CARD)


if __name__ == "__main__":
    unittest.main()
