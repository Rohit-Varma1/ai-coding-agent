"""Another chat's message: its "Waiting" card clears once the step it was passed on in ends, whatever that step was
(2026-11-11: in Double-tap lock OPPO flash a message passed on while ChatGPT asked its teammate stayed "Waiting"
for 40 steps after it was read and answered)."""
import inspect
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import codex_agent  # noqa: E402
import peers  # noqa: E402


class ReadAtEnd(unittest.TestCase):
    def state(self):
        return {"unread": [{"text": "release is out"}], "unread_step": "ask-1", "pending": []}

    def test_its_own_step_ending_reads_it(self):
        st = self.state()
        self.assertTrue(peers.read_at_end(st, "ask-1"))
        self.assertEqual((st["unread"], st["unread_step"]), ([], None))

    def test_another_step_running_beside_it_does_not(self):
        st = self.state()
        self.assertFalse(peers.read_at_end(st, "cmd-2"))
        self.assertEqual(st["unread_step"], "ask-1")

    def test_a_step_that_ended_before_it_was_marked_counts_at_the_next_end(self):
        st = self.state()
        self.assertTrue(peers.read_at_end(st, "cmd-2", already_ended=True))
        self.assertIsNone(st["unread_step"])

    def test_nothing_passed_on(self):
        self.assertFalse(peers.read_at_end({"unread": [], "unread_step": None}, "x", True))

    def test_the_card_goes(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            peers.write_waiting("proj", [{"from": "Keys", "text": "release is out", "at": 1}], runs)
            self.assertEqual(len(peers.waiting("proj", runs)), 1)
            st = self.state()
            if peers.read_at_end(st, "ask-1"):
                peers.write_waiting("proj", st["pending"], runs)
            self.assertEqual(peers.waiting("proj", runs), [])


class ChatGPTEveryStep(unittest.TestCase):
    def test_every_step_end_checks_it_not_only_commands(self):
        src = inspect.getsource(codex_agent)
        end = re.search(r"\n    def end_step\(.*?\n    (?:async )?def ", src, re.S).group(0)
        self.assertIn("peers.read_at_end(peer_state, item_id", end)
        self.assertIn("peers.write_waiting(me_key", end)
        # the old command-only clearing is gone (it left the card up after an ask_teammate or an edit)
        self.assertNotIn('peer_state["unread_step"] == iid', src)


if __name__ == "__main__":
    unittest.main()
