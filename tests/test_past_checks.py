"""A teammate's approved review stays in the chat after he replies (Rohit, 2026-11-14: "chatgpt replied approved and
something and then i messaged and then dont see their response"). It was drawn only under the latest answer, from the
chat's last job; now each is kept on the chat (chats.kept_checks) and placed under the answer it checked
(webapp._with_past_checks). CASES.md, "Team: how a run ends".
Run: .venv/bin/python -m unittest tests.test_past_checks -v   (from the claude-agent folder)"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chats  # noqa: E402
import webapp  # noqa: E402

A1 = "The Ringer pill now shows the new mode as soon as you lift, and the old symbol never comes back; tests and lint pass."
A2 = "The chime and buzz are back on every change to Sound or Vibrate; I checked it on the Pixel with the logs."
PICK = "Pick an option on the card."
ITEMS = [("you", "fix the pill"), ("claude", A1), ("claude", PICK), ("ask", '{"question": "Clean?"}'),
         ("you", "yes, and fix the chime"), ("claude", A2), ("claude", PICK)]


def check(text, verdict="approved", **kw):
    return {"partner": "chatgpt", "verdict": verdict, "text": text, "round": 1, "error": None, **kw}


class Keep(unittest.TestCase):
    def test_an_approved_review_is_kept(self):
        got = chats.kept_checks({}, {"ended": 5, "result": A1, "team_check": check("APPROVED\nfine")})
        self.assertEqual((len(got), got[0]["at"], got[0]["result"]), (1, 5, A1))

    def test_the_one_before_is_kept_too(self):  # (a chat from before the change)
        record = {"last": {"ended": 1, "result": A1, "team_check": check("APPROVED\nfirst")}}
        got = chats.kept_checks(record, {"ended": 2, "result": A2, "team_check": check("APPROVED\nsecond")})
        self.assertEqual([c["at"] for c in got], [1, 2])
        again = chats.kept_checks({**record, "team_checks": got}, {"ended": 3, "result": "x"})
        self.assertEqual(len(again), 2)  # never twice

    def test_changes_and_held_reviews_arent(self):  # they are in the conversation already
        self.assertEqual(chats.kept_checks({}, {"ended": 1, "result": A1, "team_check": check("CHANGES NEEDED\n1. x", "changes")}), [])
        self.assertEqual(chats.kept_checks({}, {"ended": 1, "result": A1, "team_check": check("x", "approved", held=True)}), [])

    def test_couldnt_review_is_kept(self):
        got = chats.kept_checks({}, {"ended": 1, "result": A1, "team_check": check("", "error", error="no answer in 20 min")})
        self.assertEqual(len(got), 1)

    def test_the_job_end_saves_them(self):
        self.assertIn("team_checks=chats.kept_checks(record, job)", (ROOT / "ai.py").read_text())


class Place(unittest.TestCase):
    RECORD = {"team_checks": [{"at": 1, "check": check("APPROVED\nfirst ok"), "result": A1 + "\n\n" + PICK},
                              {"at": 2, "check": check("APPROVED\nsecond ok"), "result": A2 + "\n\n" + PICK}]}

    def placed(self, shown=None):
        out, _ = webapp._with_past_checks(self.RECORD, ITEMS, [], shown)
        return [(w, json.loads(t)["text"] if w == "check" else t) for w, t in out]

    def test_each_under_its_own_answer(self):
        got = self.placed()
        self.assertEqual(got[3], ("check", "first ok"))  # after A1 and its "Pick an option" line, before the card
        self.assertEqual(got[-1], ("check", "second ok"))
        self.assertEqual(len(got), len(ITEMS) + 2)

    def test_the_latest_isnt_drawn_twice(self):
        got = self.placed(shown=webapp._check_card(check("APPROVED\nsecond ok")))
        self.assertEqual([t for w, t in got if w == "check"], ["first ok"])

    def test_an_answer_not_loaded_shows_no_review(self):
        out, _ = webapp._with_past_checks(self.RECORD, ITEMS[4:], [], None)
        self.assertEqual([json.loads(t)["text"] for w, t in out if w == "check"], ["second ok"])

    def test_a_shared_short_line_doesnt_carry_an_old_review(self):  # review, 2026-11-14
        newer = [("you", "now the widget"), ("claude", "Done; unreviewed this time, a different change entirely and long enough."),
                 ("claude", PICK)]
        out, _ = webapp._with_past_checks(self.RECORD, newer, [], None)
        self.assertEqual([w for w, _ in out if w == "check"], [])

    def test_a_short_whole_answer_still_gets_its_review(self):
        record = {"team_checks": [{"at": 1, "check": check("APPROVED\nok"), "result": "All tests pass."}]}
        out, _ = webapp._with_past_checks(record, [("you", "run them"), ("claude", "All tests pass.")], [], None)
        self.assertEqual(out[-1][0], "check")

    def test_times_stay_one_per_item(self):
        out, times = webapp._with_past_checks(self.RECORD, ITEMS, list(range(len(ITEMS))), None)
        self.assertEqual(len(out), len(times))

    def test_the_page_draws_them(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn('if (who === "check") { try { return teamcheckHtml(JSON.parse(text)); }', page)


if __name__ == "__main__":
    unittest.main()
