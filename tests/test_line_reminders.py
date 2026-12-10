"""Reminders about a line Rohit selects in a chat (2026-11-09): kept on the chat, go off once with that line even
if the chat carried on, and a fired one stays two days so its link still finds the line.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import webapp  # noqa: E402


class LineReminders(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        self.p = mock.patch.object(ai, "RUNS", self.runs)
        self.p.start()
        chats.save(self.runs, {"id": "c1", "folder": str(self.runs), "kind": "ai"})

    def tearDown(self):
        self.p.stop()
        self.d.cleanup()

    def rems(self):
        return chats.load(self.runs, "c1").get("line_reminders") or []

    def test_add_drop_and_pending(self):
        a = ai.add_line_reminder("c1", "  I'll do the Fold\n this evening ", time.time() + 3600)
        b = ai.add_line_reminder("c1", "Second", time.time() + 60)
        self.assertEqual(a["text"], "I'll do the Fold this evening")
        self.assertEqual([r["id"] for r in ai.pending_line_reminders({"line_reminders": self.rems()})], [b["id"], a["id"]])
        self.assertTrue(ai.drop_line_reminder("c1", b["id"]))
        self.assertFalse(ai.drop_line_reminder("c1", b["id"]))
        self.assertEqual([r["id"] for r in self.rems()], [a["id"]])

    def test_fires_once_with_its_line_even_if_the_chat_carried_on(self):
        r = ai.add_line_reminder("c1", "I won't call it done until the Fold has been checked.", time.time() + 3600)
        rems = self.rems()
        rems[0]["at"] = time.time() - 1
        chats.update(self.runs, "c1", line_reminders=rems)
        view = {"chat": "c1", "folder": str(self.runs), "kind": "ai"}
        macs, pushes = [], []
        with mock.patch.object(ai, "find_view", return_value=view), \
                mock.patch.object(ai, "job_name", return_value="Keys"), \
                mock.patch.object(ai, "mac_notify", side_effect=lambda *a: macs.append(a)), \
                mock.patch.object(ai.remote, "notify_line_reminder", side_effect=lambda *a: pushes.append(a[3])), \
                mock.patch.object(ai.remote, "base_url", return_value="http://mac"), \
                mock.patch.object(ai.remote, "token", return_value="T"):
            self.assertEqual(ai.fire_line_reminders(), ["Keys"])
            self.assertEqual(ai.fire_line_reminders(), [])  # once
        self.assertEqual(macs[0][1], "I won't call it done until the Fold has been checked.")
        self.assertTrue(macs[0][2].endswith(f"&r={r['id']}"))
        self.assertEqual(pushes[0]["id"], r["id"])
        self.assertTrue(self.rems()[0]["fired"])  # kept for its link
        rems = self.rems()
        rems[0]["fired"] = time.time() - 3 * 86400
        chats.update(self.runs, "c1", line_reminders=rems)
        with mock.patch.object(ai, "find_view", return_value=view):
            ai.fire_line_reminders()
        self.assertEqual(self.rems(), [])  # two days on: gone

    def test_the_list_shows_the_next_one(self):
        at = time.time() + 7200
        view = {"line_reminders": [{"id": "x", "text": "t", "at": at}], "remind_at": None}
        self.assertEqual(webapp._row_remind(ai, view)["at"], at)
        own = time.time() + 600
        self.assertEqual(webapp._row_remind(ai, {**view, "remind_at": own})["at"], own)

    def test_one_hour(self):
        now = time.time()
        self.assertAlmostEqual(ai.reminder_time("1h", now), now + 3600, delta=0.01)  # (a datetime round trip)


if __name__ == "__main__":
    unittest.main()
