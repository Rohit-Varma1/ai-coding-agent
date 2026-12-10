"""A question card answered while its job is still busy (its teammate's review): marked answered at once, so it
leaves Needs you and stops taking taps, instead of staying until the review ends (2026-11-09).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import webapp  # noqa: E402


class AnsweredWhileBusy(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        self.folder = self.runs / "proj"
        self.folder.mkdir()
        chats.save(self.runs, {"id": "c1", "folder": str(self.folder), "kind": "ai"})
        self.job = {"chat": "c1", "status": "running", "reviewing": "chatgpt", "started": 1000.0,
                    "asked": {"question": "Start a new round of drafts?", "options": ["Start new drafts", "Just finish"]}}
        self.patches = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "read_job", return_value=self.job),
                        mock.patch.object(ai, "running", return_value=True), mock.patch.object(ai, "job_folder", return_value=self.folder),
                        mock.patch.object(ai, "say")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def test_a_tap_during_the_review_answers_it_now(self):
        view = {"chat": "c1", "kind": "ai", "live": True, "folder": str(self.folder), **self.job}
        self.assertFalse(ai.question_answered(view))
        code, reply = webapp.send(ai, view, {"mode": "auto", "text": "Start new drafts"})
        self.assertEqual(code, 200)
        ai.say.assert_called_once()
        view["answered_q"] = chats.load(self.runs, "c1")["answered_q"]
        self.assertTrue(ai.question_answered(view))
        # a newer question from a later run is open again
        self.assertFalse(ai.question_answered({**view, "started": 2000.0}))
        self.assertFalse(ai.question_answered({**view, "asked": {"question": "Something else?"}}))


if __name__ == "__main__":
    unittest.main()
