"""revive.py: a job whose process died carries on by itself, within limits (2026-11-18)."""

import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import revive  # noqa: E402

AI = types.SimpleNamespace(is_ask=lambda folder: str(folder).endswith("/ask"))
NOW = 2_000_000_000.0


def job(**k):
    return {"status": "stopped unexpectedly", "chat": "c1", "started": NOW - 600, "ended": NOW - 60,
            "folder": "/p/proj", "session": "s1", "why": "its process ended without a word", **k}


class Eligible(unittest.TestCase):
    def test_a_recent_death_is_carried_on(self):
        self.assertEqual(revive.eligible(AI, job(), {"session": "s1"}, {}, NOW), "")

    def test_limits(self):
        rec = {"session": "s1"}
        self.assertIn("too long ago", revive.eligible(AI, job(ended=NOW - 4 * 3600), rec, {}, NOW))
        self.assertIn("already", revive.eligible(AI, job(), rec, {"done": {f"c1:{NOW - 600}": NOW}}, NOW))
        self.assertIn("restarted 2 times", revive.eligible(AI, job(), rec, {"chats": {"c1": [NOW - 100, NOW - 50]}}, NOW))
        self.assertEqual(revive.eligible(AI, job(), rec, {"chats": {"c1": [NOW - 7 * 3600, NOW - 50]}}, NOW), "")
        self.assertIn("Ask both", revive.eligible(AI, job(folder="/x/ask"), rec, {}, NOW))
        self.assertIn("Ask both", revive.eligible(AI, job(both="review"), rec, {}, NOW))
        self.assertIn("test chat", revive.eligible(AI, job(), {"test": True, "session": "s"}, {}, NOW))
        self.assertIn("archived", revive.eligible(AI, job(), {"archived": True, "session": "s"}, {}, NOW))
        self.assertIn("not a dead job", revive.eligible(AI, job(status="done"), rec, {}, NOW))
        self.assertIn("no conversation", revive.eligible(AI, job(session=None), {"name": "x"}, {}, NOW))

    def test_the_chat_shows_a_note(self):
        import chats
        src = Path(chats.__file__).read_text()
        self.assertIn(revive.PREFIX, src)
        self.assertTrue(revive.NOTE.startswith(revive.PREFIX))

    def test_wired(self):
        here = Path(revive.__file__).parent
        self.assertIn("revive.sweep(ai)", (here / "remote.py").read_text())
        self.assertIn("revive.keep_awake(os.getpid())", (here / "ai.py").read_text())
        self.assertIn("revive.py", (here / "install.sh").read_text())


if __name__ == "__main__":
    unittest.main()
