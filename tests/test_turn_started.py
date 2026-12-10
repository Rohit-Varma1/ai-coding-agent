"""chats.turn_started: the window asks for the chats list from several threads at once, and only one of them may
search back for your last message (two did after a restart on 2026-11-09, and the list request crashed).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402


class SlowFacts(dict):
    """The first read waits until all 8 threads have made it, so they all read before any takes the marker."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.gate = threading.Barrier(8, timeout=5)
        self.passed = set()

    def get(self, key, default=None):
        me = threading.get_ident()
        if me not in self.passed and len(self.passed) < 8:
            self.passed.add(me)
            self.gate.wait()
        return super().get(key, default)


class TurnStarted(unittest.TestCase):
    def test_many_at_once_search_once_and_never_crash(self):
        facts = SlowFacts(search_from=1234)
        searched, errors = [], []

        def search(fh, end):
            searched.append(end)
            time.sleep(0.05)
            return 99.0

        def ask():
            try:
                chats.turn_started("s1")
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))

        with mock.patch.object(chats, "session_facts", return_value=facts), \
                mock.patch.object(chats, "session_file", return_value=Path(__file__)), \
                mock.patch.object(chats, "_last_prompt_before", side_effect=search):
            threads = [threading.Thread(target=ask) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertEqual(searched, [1234])
            self.assertEqual(chats.turn_started("s1"), 99.0)

    def test_a_missing_file_gives_up_quietly(self):
        facts = {"search_from": 50}
        with mock.patch.object(chats, "session_facts", return_value=facts), \
                mock.patch.object(chats, "session_file", return_value=Path("/nonexistent/x.jsonl")):
            self.assertIsNone(chats.turn_started("s1"))
            self.assertNotIn("search_from", facts)


if __name__ == "__main__":
    unittest.main()
