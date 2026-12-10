"""Team mode: a review asking for changes on a job that ended with a question card is held for his reply and shown
under the card. That job's last chat line is "Pick an option on the card." (agent.py), which isn't in its saved
answer; it used to hide every held review (2026-11-09, the Oppo dock chat).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import webapp  # noqa: E402

ANSWER = "Fixed on the Oppo. The dock look used to disappear after you locked the phone. It survived your unlock."
REVIEW = ("CHANGES NEEDED\nIN SHORT: Code: fix supported · Report: overstates the checks.\n\n"
          "- [must fix · sometimes · read in code · code] flows.sh doesn't test opening an app from Home.\n\n"
          "CHECKED\nRead in full: DockWallpaperService.kt\nRan: ./gradlew test\nNot looked at: nothing")
VIEW = {"kind": "ai", "result": ANSWER,
        "team_check": {"partner": "chatgpt", "verdict": "changes", "text": REVIEW, "round": 1, "held": True}}
TURN = [("you", "Build it"), ("step", "adb ..."), ("claude", ANSWER), ("ask", '{"question": "Release?"}'),
        ("claude", "Pick an option on the card.")]


class HeldReview(unittest.TestCase):
    def test_shown_under_a_question_card(self):
        t = webapp._teamcheck(VIEW, "asks you", TURN)
        self.assertIsNotNone(t)
        self.assertTrue(t["held"])
        self.assertEqual(t["engine"], "chatgpt")
        self.assertIn("flows.sh", t["text"])

    def test_shown_when_the_answer_is_the_last_line(self):
        self.assertIsNotNone(webapp._teamcheck(VIEW, "done", TURN[:3]))

    def test_not_after_a_newer_message_from_him(self):
        self.assertIsNone(webapp._teamcheck(VIEW, "asks you", TURN + [("you", "something else")]))

    def test_not_under_a_different_answer(self):
        self.assertIsNone(webapp._teamcheck({**VIEW, "result": "Another job's answer."}, "asks you", TURN))

    def test_not_while_running(self):
        self.assertIsNone(webapp._teamcheck(VIEW, "running", TURN))



class HonestyUnderACard(unittest.TestCase):
    """The same line hid the honesty check (2026-11-23, his GestureControl panel chat: both checkers found every claim
    backed, and nothing showed under the answer)."""
    VIEW = {"kind": "ai", "result": ANSWER, "honesty": {"supported": True, "flags": [], "by": "claude-sonnet-5-5+gpt-6.1-sol"}}

    def test_shown_under_a_question_card(self):
        h = webapp._honesty(self.VIEW, "asks you", TURN)
        self.assertEqual((h["flags"], h["checked"]), ([], True))

    def test_flags_shown_under_a_question_card(self):
        view = {**self.VIEW, "honesty": {"supported": False, "flags": [{"claim": "It survived your unlock.", "why": "no unlock ran"}]}}
        self.assertEqual(webapp._honesty(view, "asks you", TURN)["flags"][0]["claim"], "It survived your unlock.")

    def test_not_after_a_newer_message_from_him(self):
        self.assertIsNone(webapp._honesty(self.VIEW, "asks you", TURN + [("you", "something else")]))

    def test_not_under_a_different_answer(self):
        self.assertIsNone(webapp._honesty({**self.VIEW, "result": "Another job's answer."}, "asks you", TURN))

    def test_not_while_running(self):
        self.assertIsNone(webapp._honesty(self.VIEW, "running", TURN))

if __name__ == "__main__":
    unittest.main()
