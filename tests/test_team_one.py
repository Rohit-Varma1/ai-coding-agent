"""Team, one flow (2026-11-10, Rohit: "one fixed thing which does what it's supposed to do"): on each request of his,
the teammate works out its own take beside the lead, without seeing its work; the take reaches the lead mid-task, or
the review when the lead finished first; the last round says plainly when the result still falls short.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import team  # noqa: E402

TAKE = "Approach: store each size's height in prefs.\nTrap: the first open before any measure."
SHORT = ("CHANGES NEEDED\nIN SHORT: Result: falls short: still not above Lantern · Work: builds\n"
         "- [must fix · every time · read in code · result] a.png: no light from the keys")


class WhenItTakes(unittest.TestCase):
    def job(self, **kw):
        return {"team": True, "chat": "c1", "task": "Make the keyboard flash go away on first open, properly.", **kw}

    def test_his_requests_get_a_take(self):
        self.assertTrue(ai.wants_take(self.job()))

    def test_not_ai_follow_ups_short_replies_or_commands(self):
        for task in ("Build it", "ok thanks", "@chatgpt what do you think of the plan here?", "/compact now please and thanks",
                     team.review_note("chatgpt", SHORT, 1, 3)):
            self.assertFalse(ai.wants_take(self.job(task=task)), task[:30])
        self.assertFalse(ai.wants_take(self.job(team=False)))
        self.assertFalse(ai.wants_take(self.job(team_round=1)))
        self.assertFalse(ai.wants_take(self.job(plan=True)))
        with mock.patch.dict(ai.CONFIG, {"team_take": False}):
            self.assertFalse(ai.wants_take(self.job()))


class TheTakesWords(unittest.TestCase):
    def test_the_prompt_is_its_own_and_knows_his_feedback(self):
        p = team.TAKE_ASK.format(owner="Rohit", lead="Claude", task="Make it better", history="", notes="NOTES HERE")
        self.assertIn("you can't see its work", p)
        self.assertIn("never a variant of a rejected idea", p)
        self.assertIn("NOTES HERE", p)

    def test_its_card_alone(self):
        got = chats._team_items(team.take_note("chatgpt", TAKE), Path("/x"))
        self.assertEqual(len(got), 1)
        card = json.loads(got[0][1])
        self.assertEqual((got[0][0], card["kind"], card["engine"], card["text"]), ("partner", "take", "chatgpt", TAKE))

    def test_after_a_review_and_his_words(self):
        # the lead finished first and never read it: review note + his words + the take, in one carry-on message
        msg = "\n\n".join([team.review_note("chatgpt", SHORT, 1, 3), "also try it on the Oppo",
                           team.take_note("chatgpt", TAKE)])
        got = chats._team_items(msg, Path("/x"))
        kinds = [(w, json.loads(t)["kind"]) if w == "partner" else (w, t) for w, t in got]
        self.assertEqual(kinds, [("partner", "review"), ("you", "also try it on the Oppo"), ("partner", "take")])

    def test_the_review_judges_against_its_take(self):
        b = team.briefing("x", "done", [], Path("/tmp"), None, take=TAKE)
        self.assertIn("YOUR OWN TAKE ON THIS REQUEST", b)
        self.assertIn(TAKE, b)
        self.assertNotIn("YOUR OWN TAKE", team.briefing("x", "done", [], Path("/tmp"), None))

    def test_last_round_falls_short_says_so_plainly(self):
        note = team.review_note("chatgpt", SHORT, 3, 3)
        self.assertIn("show Rohit the result with both your verdicts", note)
        self.assertIn("He decides", note)
        self.assertIn("still disagree on goes to Rohit", team.review_note("chatgpt", "CHANGES NEEDED\n- [must fix · "
                                                                           "every time · reproduced · code] a:1: x", 3, 3))

    def test_the_lead_knows_it_may_arrive(self):
        import agent
        self.assertIn("works out its own take at the same time", agent.TEAM_RULE.format(partner="ChatGPT", name="Rohit"))


class Delivery(unittest.TestCase):
    def holder(self, text=TAKE, alive=True):
        child = mock.Mock()
        child.poll.return_value = None if alive else 0
        t = threading.Thread(target=lambda: None)
        t.start(); t.join()
        return {"partner": "chatgpt", "lead": "claude", "found": {"text": text}, "delivered": False,
                "lock": threading.Lock(), "child": child, "thread": t, "live": {}}

    def run_with(self, fn, *a):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ai, "RUNS", Path(d)), \
                mock.patch.object(ai, "say") as say, mock.patch.object(ai, "_both_live_write"), \
                mock.patch.object(ai, "log_file", return_value=Path(d) / "log"):
            return fn(Path(d), *a), say

    def test_mid_task_into_the_inbox_once(self):
        h = self.holder()
        (ok, say) = self.run_with(ai.take_deliver, h)
        self.assertTrue(ok and h["delivered"])
        self.assertIn(team.TAKE_HEAD.format(partner="ChatGPT"), say.call_args[0][1])
        (again, say2) = self.run_with(ai.take_deliver, h)
        self.assertFalse(again)
        say2.assert_not_called()

    def test_lead_done_first_it_goes_to_the_review(self):
        h = self.holder(alive=False)
        (ok, say) = self.run_with(ai.take_deliver, h)
        self.assertFalse(ok)
        say.assert_not_called()
        (take, _) = self.run_with(ai.take_for_review, h)
        self.assertEqual(take, TAKE)
        self.assertEqual(self.run_with(ai.take_for_review, h)[0], "")  # once

    def test_delivered_takes_dont_go_twice(self):
        h = self.holder()
        self.run_with(ai.take_deliver, h)
        self.assertEqual(self.run_with(ai.take_for_review, h)[0], "")
        self.assertEqual(self.run_with(ai.take_for_review, None)[0], "")


class AfterAQuickAnswer(unittest.TestCase):
    """2026-11-10 (Audio Steps): Claude answered in 27 s, nothing to review, and ChatGPT's take died with the run."""

    def test_its_card_and_his_words_after_it(self):
        note = team.take_note("chatgpt", TAKE, late=True, asked=True)
        got = chats._team_items(note, Path("/x"))
        self.assertEqual([(w, json.loads(t)["kind"], json.loads(t)["text"]) for w, t in got], [("partner", "take", TAKE)])
        got = chats._team_items(note + "\n\nBuild it", Path("/x"))  # he answered the card while it waited
        self.assertEqual([w for w, _ in got], ["partner", "you"])
        self.assertEqual(got[1][1], "Build it")
        self.assertEqual(json.loads(got[0][1])["text"], TAKE)

    def test_the_lead_tells_him_and_changes_nothing(self):
        note = team.take_note("chatgpt", TAKE, late=True, asked=True)
        self.assertIn("arrived after you had answered Rohit", note)
        self.assertIn("Change nothing he hasn't asked you to change", note)
        self.assertIn("card is still open", note)
        self.assertNotIn("card is still open", team.take_note("chatgpt", TAKE, late=True))
        self.assertFalse(ai.wants_take({"team": True, "chat": "c", "task": note}))  # no take of a take

    def test_run_job_waits_for_it_when_no_review_ran(self):
        import inspect
        src = inspect.getsource(ai.run_job)
        wait, review = src.index("late_take = take_for_review("), src.index("take = take_for_review(folder, take_mate)")
        self.assertLess(review, wait)  # after the review's own wait (which takes it when a review runs)
        self.assertIn("late=True", src)


class NotHisMessage(unittest.TestCase):
    def test_the_take_in_the_inbox_is_not_numbered_as_his(self):
        import agent
        note = team.take_note("chatgpt", TAKE)
        team_notes, rest = agent.split_team([note.replace("\n", "\n"), "please also check the Oppo"])
        self.assertEqual((team_notes, rest), ([note], ["please also check the Oppo"]))
        self.assertEqual(agent.split_team(["(From another chat: hi)"]), ([], ["(From another chat: hi)"]))


if __name__ == "__main__":
    unittest.main()
