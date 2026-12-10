"""The early review (2026-12-02, Rohit, his Alarmy chat: each release waited for a 1.5 h iPhone test set, then
ChatGPT's review found a bug and the fix waited for the test set again: "So 1.5 hr can chatgpt review happen before
test run"). When the lead's work is done and it only waits for a long step, its teammate reviews at once; the points
reach the lead mid-run, the run stays open for them, and the end-of-run review is skipped (approved, nothing changed
after) or checks only what changed after it. CASES.md, "Team: the early review".
Run: .venv/bin/python -m unittest tests.test_early_review -v   (from the claude-agent folder)"""

import asyncio
import inspect
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import ai  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402
import team  # noqa: E402
from tests.test_run_endings import run  # noqa: E402

CHANGES = ("CHANGES NEEDED\nIN SHORT: Result: a skip can ring · Work: builds · Report: fine\n"
           "- [must fix · every time · reproduced · result · fix now] Model.swift:80: a skipped ring still fires\n"
           "CHECKED\nRead in full: Model.swift\nOnly searched or skimmed: nothing\nRan: nothing\nNot looked at: nothing")
APPROVED = ("APPROVED\nIN SHORT: Result: fine · Work: builds · Report: fine\n"
            "CHECKED\nRead in full: Model.swift\nOnly searched or skimmed: nothing\nRan: nothing\nNot looked at: nothing")
BUILD = [{"tool": "Edit", "exact": "/p/ios/App/Model.swift"},
         {"tool": "Bash", "exact": "$ xcodebuild test -scheme App"}]
WHAT = "Run the full iPhone suite"


class TheNote(unittest.TestCase):
    def test_changes_reach_the_lead_as_the_teammate_with_what_to_do(self):
        note = team.checkpoint_note("chatgpt", CHANGES, 0, early=WHAT)
        self.assertEqual(agent.split_team([note]), ([note], []))  # the teammate's, never his message
        self.assertIn(team.EARLY_MARK, note.split("\n")[0])
        self.assertIn("Don't install on his devices or release until you've dealt with these points", note)
        self.assertIn("decide whether to stop it now and start it again", note)
        self.assertIn(WHAT, note)
        self.assertNotIn("until he answers", note)  # (a card's wording: he isn't testing anything)

    def test_an_approval_says_keep_waiting(self):
        note = team.checkpoint_note("chatgpt", APPROVED, 0, early=WHAT)
        self.assertIn("approved it", note)
        self.assertIn("keep waiting for that step", note)
        self.assertNotIn("Don't install", note)

    def test_the_card_says_early_not_checkpoint(self):
        card = json.loads(chats._team_items(team.checkpoint_note("chatgpt", CHANGES, 0, early=WHAT), Path("/x"))[0][1])
        self.assertEqual((card["kind"], card.get("early"), card.get("checkpoint")), ("review", True, None))
        self.assertEqual(card["verdict"], "changes")
        old = json.loads(chats._team_items(team.checkpoint_note("chatgpt", CHANGES, 2), Path("/x"))[0][1])
        self.assertEqual((old.get("early"), old["checkpoint"]), (None, 2))  # a card's checkpoint as before

    def test_the_page_draws_it(self):
        page = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn('t.early ? " · early, while its check ran"', page)

    def test_the_reviewer_is_told_not_to_start_heavy_work(self):
        ask = team.EARLY_ASK.format(lead="Claude", owner="Rohit", what=WHAT, briefing="B")
        self.assertIn("don't start builds, test sets or simulators of your own", ask)
        self.assertIn(WHAT, ask)
        self.assertIn("A shortcut is not verification", ask)  # the same review rules as at the end


class Starter(unittest.TestCase):
    """agent.checkpoint_starter(...).early: the clock, one at a time, live() and early_result()."""

    def setUp(self):
        self.calls = []
        self.release = None

        async def fake_review(*a, **k):
            self.calls.append(k)
            if self.release is not None:
                await self.release.wait()
            if k.get("keep") is not None:
                k["keep"].update(verdict=self.verdict, text="t", snapshot="refs/ai-steps/x")
            return "note"
        self.verdict = "approved"
        self.patch = mock.patch.object(agent, "checkpoint_review", fake_review)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def starter(self, work):
        return agent.checkpoint_starter(SimpleNamespace(team="chatgpt"), Path("/p"), "Rohit", mock.Mock(),
                                        lambda: work, Path("/nowhere.inbox"))

    def test_after_the_delay_it_reviews_with_what_it_waits_for(self):
        async def go():
            work = list(BUILD)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0.05):
                self.assertEqual(on_ask.early(WHAT, lambda: True), "")
                await asyncio.sleep(0.3)
            return on_ask
        on_ask = asyncio.run(go())
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["early"], WHAT)
        got = on_ask.early_result()
        self.assertEqual((got["verdict"], got["what"], got["changed_after"], got["snapshot"]),
                         ("approved", WHAT, False, "refs/ai-steps/x"))

    def test_a_step_that_ends_within_the_delay_never_starts_one(self):
        async def go():
            state = {"waiting": True}
            on_ask = self.starter(list(BUILD))
            with mock.patch.object(agent, "EARLY_DELAY", 0.4):
                on_ask.early(WHAT, lambda: state["waiting"])
                await asyncio.sleep(0.1)
                state["waiting"] = False  # the step ended (or he wrote, or a card, or a pause)
                await asyncio.sleep(0.6)
            return on_ask
        on_ask = asyncio.run(go())
        self.assertEqual(self.calls, [])
        self.assertIsNone(on_ask.early_result())

    def test_nothing_changed_since_the_last_review_none(self):
        async def go():
            on_ask = self.starter([{"tool": "Read", "exact": "/p/a.swift"}, {"tool": "Bash", "exact": "$ tail run.log"}])
            return on_ask.early(WHAT, lambda: True)
        why = asyncio.run(go())
        self.assertIn("nothing changed since", why)
        self.assertEqual(self.calls, [])

    def test_not_twice_over_the_same_work_and_again_after_a_fix(self):
        async def go():
            work = list(BUILD)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                again = on_ask.early(WHAT, lambda: True)  # the same work: nothing new
                work.append({"tool": "Edit", "exact": "/p/ios/App/Model.swift"})  # its fix of the points
                self.assertTrue(on_ask.early_result()["changed_after"])
                fixed = on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
            return again, fixed, on_ask
        again, fixed, on_ask = asyncio.run(go())
        self.assertIn("nothing changed since", again)
        self.assertEqual(fixed, "")
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(on_ask.early_result()["changed_after"])  # the latest one covers the fix

    def test_the_step_it_waits_for_is_no_new_work(self):  # (real run 4: Gemini's sleep-and-test step wrote its result
        async def go():  # file, so a second early review of the same code started)
            work = list(BUILD)
            on_ask = self.starter(work)
            step = {"tool": "Bash", "exact": "$ sleep 150; python3 t.py > result.txt"}
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.wait_for(step)  # review_now: the next command is the step it waits for
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                work.append(step)
                again = on_ask.early(WHAT, lambda: True)
                changed = on_ask.early_result()["changed_after"]
                release = {"tool": "Bash", "exact": "$ ./scripts/release.sh"}  # a later long step isn't excused
                work.append(release)
                after_release = on_ask.early_result()["changed_after"]
            return again, changed, after_release
        again, changed, after_release = asyncio.run(go())
        self.assertIn("nothing changed since", again)
        self.assertFalse(changed)  # and the end-of-run review can still be skipped
        self.assertTrue(after_release)  # the release is reviewed at the end
        self.assertEqual(len(self.calls), 1)

    def test_a_failed_or_capped_one_keeps_the_last_ones_result(self):  # (both reviews: it erased the first's verdict)
        async def go():
            work = list(BUILD)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                self.verdict = "changes"
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                work.append({"tool": "Edit", "exact": "/p/ios/App/Model.swift"})  # the fix
                with mock.patch.object(agent, "checkpoint_review", mock.AsyncMock(return_value="")):
                    on_ask.early(WHAT, lambda: True)  # the second one comes back empty
                    await asyncio.sleep(0.05)
                got = on_ask.early_result()
                why = on_ask.early(WHAT, lambda: True)  # its work is still unreviewed: one may start again
                await asyncio.sleep(0.05)
            return got, why
        got, why = asyncio.run(go())
        self.assertEqual((got["verdict"], got["changed_after"]), ("changes", True))  # the end review checks the fix
        self.assertEqual(why, "")

    def test_none_over_the_cap(self):
        async def go():
            on_ask = agent.checkpoint_starter(SimpleNamespace(team="chatgpt", team_chat="c1"), Path("/p"), "Rohit",
                                              mock.Mock(), lambda: list(BUILD), Path("/nowhere.inbox"))
            with mock.patch.object(chats, "load", lambda *a: {"review_chain": team.CHAIN_MAX}):
                return on_ask.early(WHAT, lambda: True)
        why = asyncio.run(go())
        self.assertIn("reviews ran since Rohit's last typed message", why)
        self.assertEqual(self.calls, [])

    def test_changed_after_goes_by_the_files_not_a_result_read(self):  # (medium review: xcresulttool counted)
        async def go(changed_files):
            work = list(BUILD)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                work.append({"tool": "Bash", "exact": "$ xcrun xcresulttool get --path r.xcresult 2>&1"})
                with mock.patch.object(agent.undo, "changed_since", lambda f, ref: changed_files), \
                        mock.patch.object(agent.undo, "ref_exists", lambda f, ref: True):
                    first = on_ask.early_result()["changed_after"]
                    work.append({"tool": "Bash", "exact": "$ git commit -am release"})
                    second = on_ask.early_result()["changed_after"]
            return first, second
        self.assertEqual(asyncio.run(go(False)), (False, True))  # a read isn't a change; a commit is
        self.assertEqual(asyncio.run(go(True)), (True, True))  # a file it changed is

    def test_a_failing_teammate_isnt_asked_again_every_minute(self):  # (fix check: two lead turns a minute for 1.5 h)
        async def go():
            work = list(BUILD)
            on_ask = self.starter(work)

            async def fails(*a, **k):
                k["keep"]["started"] = True  # (it said it began, then came back empty)
                k["keep"]["lost_said"] = True
                return ""
            with mock.patch.object(agent, "checkpoint_review", fails), mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                again = on_ask.early(WHAT, lambda: True)  # the same work, the step still running
                work.append({"tool": "Edit", "exact": "/p/ios/App/Model.swift"})
                after_a_fix = on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
            return again, after_a_fix
        again, after_a_fix = asyncio.run(go())
        self.assertIn("nothing changed since", again)
        self.assertEqual(after_a_fix, "")

    def test_one_that_raises_after_it_began_still_says_its_over(self):  # (fix check: the lead held for nothing)
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "run.inbox"

            async def go():
                on_ask = agent.checkpoint_starter(SimpleNamespace(team="chatgpt"), Path("/p"), "Rohit", mock.Mock(),
                                                  lambda: list(BUILD), inbox)

                async def raises(*a, **k):
                    k["keep"]["started"] = True
                    raise RuntimeError("briefing broke")
                with mock.patch.object(agent, "checkpoint_review", raises), mock.patch.object(agent, "EARLY_DELAY", 0):
                    on_ask.early(WHAT, lambda: True)
                    await asyncio.sleep(0.05)
            asyncio.run(go())
            got = agent.take_messages(inbox)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith("(From ai: ChatGPT's early review didn't come back: RuntimeError: briefing broke. Carry on"))

    def test_a_release_run_in_the_background_later_is_not_excused(self):  # (fix check: marked at every turn end)
        async def go():
            work = list(BUILD)
            suite = {"tool": "Bash", "exact": "$ xcodebuild test"}
            work.append(suite)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True, waits=[suite])
                await asyncio.sleep(0.05)
                release = {"tool": "Bash", "exact": "$ ./scripts/deploy-pages.sh"}
                work.append(release)
                why = on_ask.early("release", lambda: True, waits=[release])  # the next background wait: refused...
                changed = on_ask.early_result()["changed_after"]  # ...and the release still counts
            return why, changed
        why, changed = asyncio.run(go())
        self.assertIn("nothing changed since", why)
        self.assertTrue(changed)

    def test_a_test_run_in_release_configuration_isnt_shipping(self):  # (final check: "Release" read as a release)
        for c in ("xcodebuild test -scheme A -configuration Release", "flutter test --release", "fastlane scan",
                  "./gradlew connectedReleaseAndroidTest", "pytest tests/release_test.py"):
            self.assertFalse(agent.ships(c), c)
        for c in ("git commit -am x", "adb -s x install -r a.apk", "./scripts/deploy-pages.sh", "wrangler r2 object put x",
                  "gh release create v1"):
            self.assertTrue(agent.ships(c), c)

    def test_a_pruned_snapshot_falls_back_to_the_steps(self):  # (fix check: read as "nothing changed")
        async def go():
            work = list(BUILD)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                work.append({"tool": "Bash", "exact": "$ python3 codegen.py"})
                with mock.patch.object(agent.undo, "ref_exists", lambda f, ref: False), \
                        mock.patch.object(agent.undo, "changed_since", lambda f, ref: False):
                    return on_ask.early_result()["changed_after"]
        self.assertTrue(asyncio.run(go()))

    def test_live_only_while_it_reviews_then_briefly_for_the_mail(self):
        async def go():
            self.release = asyncio.Event()
            on_ask = self.starter(list(BUILD))
            seen = {}
            with mock.patch.object(agent, "EARLY_DELAY", 0.2):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                seen["in_delay"] = on_ask.live()
                await asyncio.sleep(0.3)
                seen["reviewing"] = on_ask.live()
                why = on_ask.early(WHAT, lambda: True)
                self.release.set()
                await asyncio.sleep(0.05)
                seen["just_after"] = on_ask.live()  # its note may not be handed over yet
            return seen, why
        seen, why = asyncio.run(go())
        self.assertEqual((seen["in_delay"], seen["reviewing"], seen["just_after"]), (False, True, True))
        self.assertIn("already under way", why)

    def test_a_review_that_didnt_come_back_isnt_kept(self):
        async def go():
            on_ask = self.starter(list(BUILD))
            with mock.patch.object(agent, "checkpoint_review", mock.AsyncMock(return_value="")), \
                    mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
            return on_ask
        on_ask = asyncio.run(go())
        self.assertIsNone(on_ask.early_result())
        self.assertTrue(on_ask.live())  # a moment longer: the "didn't come back" note gets handed over first
        with mock.patch.object(agent.time, "time", lambda: 9e12):
            self.assertFalse(on_ask.live())

    def test_the_end_of_the_run_cancels_one_still_working(self):
        async def go():
            self.release = asyncio.Event()
            on_ask = self.starter(list(BUILD))
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                on_ask.stop()
                await asyncio.sleep(0.05)
            return on_ask
        on_ask = asyncio.run(go())
        self.assertIsNone(on_ask.early_result())
        with mock.patch.object(agent.time, "time", lambda: 9e12):
            self.assertFalse(on_ask.live())

    def test_a_card_checkpoint_still_works_and_shares_the_count_of_what_was_seen(self):
        started = []

        async def go():
            work = list(BUILD)
            on_ask = self.starter(work)
            with mock.patch.object(agent, "EARLY_DELAY", 0):
                on_ask.early(WHAT, lambda: True)
                await asyncio.sleep(0.05)
                on_ask({"question": "Try it?"})  # nothing new since the early review: no checkpoint
                await asyncio.sleep(0.05)
                started.append(len(self.calls))
                work.append({"tool": "Bash", "exact": "$ adb install -r app.apk"})
                on_ask({"question": "Try it?"})
                await asyncio.sleep(0.05)
                started.append(len(self.calls))
        asyncio.run(go())
        self.assertEqual(started, [1, 2])


class TheReview(unittest.TestCase):
    """agent.checkpoint_review with early=: its prompt, its note in the inbox, what it keeps, the diff it sees."""

    def run_review(self, text=CHANGES, job_snapshot="refs/ai/start"):
        prompts, briefs = [], []

        async def fake_consult(engine, folder, prompt, *a, **k):
            prompts.append(prompt)
            return {"text": text, "session": "s1"}

        real_briefing = team.briefing

        def briefing(*a, **k):
            briefs.append(a)
            return real_briefing(*a, **k)
        with tempfile.TemporaryDirectory() as d, ExitStack() as st:
            d = Path(d)
            log = d / "proj.log"
            (d / "proj.json").write_text(json.dumps({"snapshot": job_snapshot}))  # the job file beside its log
            inbox = d / "proj.inbox"
            for target, name, value in (
                    (team, "consult", fake_consult), (team, "partner_choice", lambda *a: {"model": "m", "effort": "low"}),
                    (team, "partner_session", lambda *a: None), (team, "remember_partner", lambda *a: None),
                    (team, "notes_part", lambda *a, **k: ""), (team, "briefing", briefing),
                    (team, "changes", lambda folder, since: f"(diff since {since})"),
                    (chats, "load", lambda *a: None), (chats, "update", lambda *a, **k: None),
                    (agent.undo, "snapshot", lambda *a: "refs/ai-steps/early"),
                    (agent, "KEY_FILE", d / "key")):
                st.enter_context(mock.patch.object(target, name, value))
            st.enter_context(mock.patch.dict(os.environ, {"AI_QUIET": "1"}))
            keep = {}
            args = SimpleNamespace(team="chatgpt", task="Fix the skipped alarms", team_chat="c1", log_file=str(log))
            note = asyncio.run(agent.checkpoint_review(args, d, "Rohit", mock.Mock(), list(BUILD), None, 0, inbox,
                                                       None, "claude", early=WHAT, keep=keep))
            got = agent.take_messages(inbox)
        return note, got, keep, prompts, briefs

    def test_the_note_goes_into_the_inbox_as_the_teammates(self):
        note, got, keep, prompts, briefs = self.run_review()
        self.assertEqual(len(got), 2)  # ai's word that it began, then its points
        self.assertEqual(agent.split_team(got)[0], got)
        self.assertTrue(got[0].startswith("(From ai: ChatGPT is reviewing your work early now, while «Run the full"))
        self.assertIn("Don't install on his devices or release until its points reach you", got[0])
        self.assertIn(team.EARLY_MARK, got[1])
        self.assertEqual(chats._team_items(got[0], Path("/x"))[0][0], "note")  # a note line in the chat, not his
        self.assertEqual((keep["verdict"], keep["snapshot"]), ("changes", "refs/ai-steps/early"))

    def test_one_that_doesnt_come_back_says_carry_on(self):  # (the xhigh review: told to hold, nothing came)
        note, got, keep, prompts, briefs = self.run_review(text="")
        self.assertEqual(len(got), 2)
        self.assertTrue(got[1].startswith("(From ai: ChatGPT's early review didn't come back:"))
        self.assertIn("Carry on as you planned", got[1])
        self.assertEqual(agent.split_team(got)[0], got)
        self.assertNotIn("verdict", keep)

    def test_its_prompt_and_briefing(self):
        note, got, keep, prompts, briefs = self.run_review(APPROVED)
        self.assertIn("is waiting for a long step to finish («Run the full iPhone suite»)", prompts[0])
        self.assertIn("its changes are done for now and it waits for «Run the full iPhone suite» to finish", briefs[0][1])
        self.assertEqual(briefs[0][4], "refs/ai/start")  # the diff since the job began, not only what isn't committed
        self.assertEqual(keep["verdict"], "approved")

    def test_no_job_file_falls_back_to_the_uncommitted_diff(self):
        note, got, keep, prompts, briefs = self.run_review(job_snapshot=None)
        self.assertIsNone(briefs[0][4])


class TheEnd(unittest.TestCase):
    """ai.run_job reads result["early_review"]: the end-of-run review is skipped or checks only the change."""

    def reviews(self, r):
        return [x for x in r["reviews"] if "take" in x]

    def test_approved_and_nothing_changed_after_no_end_review(self):
        r = run(work=True, take=None, result_extra={"early_review": {"verdict": "approved", "what": WHAT,
                                                                      "changed_after": False}})
        self.assertEqual(self.reviews(r), [])
        self.assertEqual(r["carried"], [])
        self.assertIn("No end-of-run review: ChatGPT's early review approved this work while «Run the full iPhone "
                      "suite» ran, and nothing changed after it", r["log"])
        self.assertEqual(r["told"], ["mac", "phone"])  # "done" is told as usual
        self.assertEqual(len(r["queued"]), 1)  # and the overnight queue moves

    def test_same_with_the_review_beside_setting(self):
        r = run(work=True, take=None, beside=True, result_extra={"early_review": {
            "verdict": "approved", "what": WHAT, "changed_after": False}})
        self.assertEqual(self.reviews(r), [])
        self.assertEqual(r["told"], ["mac", "phone"])

    def test_changed_after_it_the_end_review_runs(self):
        r = run(work=True, take=None, result_extra={"early_review": {"verdict": "approved", "what": WHAT,
                                                                      "changed_after": True}})
        self.assertEqual(len(self.reviews(r)), 1)
        self.assertNotIn("No end-of-run review", r["log"])

    def test_it_asked_for_changes_the_end_review_runs(self):
        r = run(work=True, take=None, result_extra={"early_review": {"verdict": "changes", "what": WHAT,
                                                                      "changed_after": True}})
        self.assertEqual(len(self.reviews(r)), 1)

    def test_a_second_opinion_waits_on_a_review_so_the_end_review_runs(self):
        r = run(work=True, take=None, second="approved", result_extra={"early_review": {
            "verdict": "approved", "what": WHAT, "changed_after": False}})
        self.assertEqual(len(self.reviews(r)), 1)

    def test_with_its_early_review_the_end_review_counts_once_at_the_cap(self):
        early = {"early_review": {"verdict": "changes", "what": WHAT, "changed_after": True}}
        r = run(work=True, take=None, record_extra={"review_chain": 4}, result_extra=early)
        self.assertEqual(len(self.reviews(r)), 1)  # the early one made it 4: its end review still checks the fix
        self.assertNotIn("No review this time", r["log"])
        r = run(work=True, take=None, record_extra={"review_chain": 5}, result_extra=early)
        self.assertEqual(self.reviews(r), [])
        self.assertIn("No review this time", r["log"])

    def test_no_early_review_as_before(self):
        r = run(work=True, take=None)
        self.assertEqual(len(self.reviews(r)), 1)
        r = run(work=True, take=None, record_extra={"review_chain": 4})
        self.assertEqual(self.reviews(r), [])

    def test_early_review_of(self):
        with mock.patch.object(ai, "second_wanted", lambda j: False):
            self.assertEqual(ai.early_review_of({}, {}), ({}, False))
            self.assertEqual(ai.early_review_of({}, {"early_review": None}), ({}, False))
            ok = {"verdict": "approved", "changed_after": False}
            self.assertEqual(ai.early_review_of({}, {"early_review": ok}), (ok, True))
            self.assertTrue(ai.early_review_of({"second_done": True}, {"early_review": ok})[1])
            self.assertFalse(ai.early_review_of({}, {"early_review": {**ok, "verdict": "unclear"}})[1])
        with mock.patch.object(ai, "second_wanted", lambda j: True):
            self.assertFalse(ai.early_review_of({}, {"early_review": ok})[1])
            self.assertTrue(ai.early_review_of({"second_done": True}, {"early_review": ok})[1])  # (given already)


class TheEndReviewsBrief(unittest.TestCase):
    """ai.teammate_turn after an early review: told to check only what changed after it, the diff since its
    snapshot, and it doesn't count again toward the cap."""

    def turn(self, early, ref_ok=True):
        got = {}

        def run_consult(partner, folder, prompt, *a, **k):
            got["prompt"] = prompt
            return {"text": APPROVED, "session": "s2"}

        def briefing(*a, **k):
            got["since"] = a[4]
            return "BRIEF"
        updates = []
        with tempfile.TemporaryDirectory() as d, ExitStack() as st:
            d = Path(d)
            for target, name, value in (
                    (ai, "RUNS", d), (team, "run_consult", run_consult), (team, "briefing", briefing),
                    (team, "partner_choice", lambda *a: {"model": "m", "effort": "low"}),
                    (team, "partner_session", lambda *a: None), (team, "remember_partner", lambda *a: None),
                    (ai.chats, "load", lambda *a: {"review_chain": 2}),
                    (ai.chats, "update", lambda r, c, **k: updates.append(k)),
                    (ai.undo, "ref_exists", lambda f, ref: ref_ok), (ai.undo, "snapshot", lambda *a, **k: None),
                    (ai, "second_wanted", lambda j: False)):
                st.enter_context(mock.patch.object(target, name, value))
            job = {"chat": "c1", "task": "Fix the skipped alarms", "snapshot": None if early and early.get("snapshot") is None else "refs/ai/start", "team_round": 0}
            result = {"result": "Done.", "work": BUILD, "asked": None, "session": None,
                      **({"early_review": early} if early else {})}
            review = ai.teammate_turn(d, job, "chatgpt", "claude", "review", "", result)
        return got, updates, review

    def test_told_to_check_only_what_changed_after_it(self):
        got, updates, review = self.turn({"verdict": "changes", "what": WHAT, "changed_after": True,
                                          "snapshot": "refs/ai-steps/early"})
        self.assertIn("you already reviewed this run early, while Claude waited for «Run the full iPhone suite»", got["prompt"])
        self.assertIn("asked for changes", got["prompt"])
        self.assertIn("CODE CHANGES above is that diff", got["prompt"])
        self.assertEqual(got["since"], "refs/ai-steps/early")
        self.assertEqual([u for u in updates if "review_chain" in u], [])  # counted once, with its early review
        self.assertEqual(review["verdict"], "approved")

    def test_a_snapshot_git_no_longer_has_the_diff_since_the_job_began(self):
        got, updates, review = self.turn({"verdict": "approved", "what": WHAT, "changed_after": True,
                                          "snapshot": "refs/ai-steps/gone"}, ref_ok=False)
        self.assertEqual(got["since"], "refs/ai/start")
        self.assertNotIn("CODE CHANGES above is that diff", got["prompt"])
        self.assertIn("you already reviewed this run early", got["prompt"])

    def test_outside_git_it_never_claims_a_diff(self):  # (real run 2: a folder without git, both snapshots None)
        got, updates, review = self.turn({"verdict": "changes", "what": WHAT, "changed_after": True, "snapshot": None})
        self.assertNotIn("CODE CHANGES above is that diff", got["prompt"])
        self.assertIn("Check only what changed after it", got["prompt"])

    def test_without_one_as_before(self):
        got, updates, review = self.turn(None)
        self.assertEqual(got["since"], "refs/ai/start")
        self.assertNotIn("reviewed this run early", got["prompt"])
        self.assertEqual([u for u in updates if "review_chain" in u], [{"review_chain": 3}])


class ReviewFixes(unittest.TestCase):
    """The two reviews' other points (2026-12-02)."""

    def test_the_second_opinion_is_never_briefed_as_the_early_reviewer(self):  # (xhigh: it got only the later diff)
        src = inspect.getsource(ai.teammate_turn)
        self.assertIn('early = early_review_of(job, result or {})[0] if kind == "review" and not second else {}', src)

    def test_a_pixel_free_note_at_a_turn_end_keeps_its_own_path(self):  # (xhigh: split_team took it)
        src = inspect.getsource(agent.run)
        self.assertIn("late_team, late_raw = split_team([m for m in late_raw if not FREE_LINE.match(m)])", src)
        self.assertIn("late_raw += free_now", src)

    def test_chatgpts_hold_turn_answers_for_the_job(self):  # (xhigh: a kept answer replaced the reply to the points)
        src = inspect.getsource(codex_agent.run)
        self.assertIn('st["keep_answer"] = None  # (the lead\'s reply to those points is the job\'s answer)', src)


class ASecondAnswer(unittest.TestCase):
    """2026-12-02, his Alarmy chat: Claude's real reply to his "@chatgpt pls review changes" came as a second answer to
    #11, was turned down, and never reached him."""

    def test_the_lead_is_told_it_wasnt_shown_and_to_say_it(self):
        why = agent.already_answered(11, "answer", {"answers": {11: {"kind": "answer"}}, "done": set()})
        self.assertIn("this reply was NOT shown to him", why)
        self.assertIn("Write what you wanted to tell him in your next words instead", why)
        self.assertNotIn("would replace it", why)


class TheWiring(unittest.TestCase):
    """Where each runner starts it, holds the run for it, and reports it (the run loops have no fake-SDK harness:
    the real runs in CASES.md cover them)."""

    def test_claude_starts_it_when_it_only_waits_for_background_steps(self):
        src = inspect.getsource(agent.run)
        self.assertIn("checkpoint_on_ask.early(", src)
        self.assertIn("lambda: final is not None and bool(background) and not paused and not asked,", src)
        self.assertIn("waits=[work_by_id.get(task_step.get(tid)) for tid in list(background)])", src)
        self.assertIn('if checkpoint_on_ask is not None and not asked and not paused:', src)

    def test_both_runners_hold_the_run_for_it(self):
        src = inspect.getsource(agent.run)
        self.assertIn("checkpoint_on_ask.live()", src)
        self.assertIn("if time.time() - early_hold[\"since\"] < EARLY_HOLD:", src)
        self.assertIn('early_hold["since"] = None', src)  # each new turn starts its clock again
        csrc = inspect.getsource(codex_agent.run)
        self.assertIn("checkpoint_on_ask.live()", csrc)
        self.assertIn("time.time() - held_since < agent.EARLY_HOLD", csrc)

    def test_both_report_it_to_ai(self):
        for fn in (agent.run, codex_agent.run):
            self.assertIn("early_review=checkpoint_on_ask.early_result() if checkpoint_on_ask is not None else None",
                          inspect.getsource(fn))

    def test_a_note_as_the_turn_ends_is_the_teammates_not_his(self):
        src = inspect.getsource(agent.run)
        self.assertIn("late_team, late_raw = split_team([m for m in late_raw if not FREE_LINE.match(m)])", src)
        self.assertIn("put_back(inbox, late_team)", src)

    def test_chatgpt_and_gemini_have_review_now(self):
        specs = {t["name"]: t for t in codex_agent.tool_specs(False, True)}
        self.assertIn("review_now", specs)
        self.assertEqual(specs["review_now"]["inputSchema"]["required"], ["waiting_for"])
        self.assertNotIn("review_now", {t["name"] for t in codex_agent.tool_specs(False, False)})
        self.assertEqual(codex_agent.MIRROR_NAME["review_now"], "mcp__ai__review_now")
        csrc = inspect.getsource(codex_agent.run)
        self.assertIn('why = checkpoint_on_ask.early(what, lambda: not asked and not st["paused"], 0,', csrc)
        self.assertIn('st["early_auto"] = True  # (the run\'s early review: early_watch starts no second one)', csrc)
        self.assertIn("if gemini:  # agy hands it ai's word only when this turn ends, so the hold is said here", csrc)

    def test_the_rules(self):
        rule = codex_agent.team_note("Rohit", "claude")
        self.assertIn("call\nreview_now as you start it", rule)
        self.assertIn("don't install on Rohit's devices or release until its points reach you", rule)
        old = codex_agent.team_note("Rohit", "claude", no_review_now=True)  # a thread begun before the tool
        self.assertNotIn("review_now", old)
        bg = agent.EARLY_RULE_BACKGROUND.format(partner="ChatGPT", name="Rohit")
        self.assertIn("start it in the background and wait", bg)
        self.assertIn("ai keeps the run open", bg)
        for r in (bg, rule):  # it holds only once told a review began (the xhigh review)
            self.assertIn("Once ai tells you that review has", r)
            self.assertIn("Without that message, carry on as you planned", r)

    def test_chatgpt_and_gemini_start_it_when_a_command_runs_a_minute(self):
        csrc = inspect.getsource(codex_agent.run)
        self.assertIn("early_watch()", csrc)  # in the mail loop, every half second
        self.assertIn('st["commands"][it["id"]] = (str(it.get("command") or ""), time.time())', csrc)
        self.assertIn('st["commands"].pop((p.get("item") or {}).get("id"), None)', csrc)
        self.assertIn('st["commands"].clear()', csrc)  # a turn's end: none of its commands runs
        self.assertIn("if now - began < agent.EARLY_CMD_DELAY or cid in st[\"early_tried\"]:", csrc)
        self.assertIn('st["early_auto"] = True', csrc)  # once a run
        self.assertIn("lambda cid=cid: cid in st[\"commands\"] and not asked and not st[\"paused\"], 0,", csrc)
        self.assertIn('if checkpoint_on_ask is None or asked or st["paused"] or not st["active"] or st["early_auto"]:', csrc)

    def test_chatgpts_honesty_check_knows_what_its_teammate_said(self):
        csrc = inspect.getsource(codex_agent.run)
        self.assertIn('st["team_received"].append(note)', csrc)
        self.assertIn('peers.given_note(peer_state["got"]), *st["team_received"]]', csrc)
        self.assertIn("plain_command(command)", csrc)  # the step's name without the shell's wrapper

    def test_both_mark_the_step_they_wait_for(self):
        src = inspect.getsource(agent.run)
        self.assertIn("waits=[work_by_id.get(task_step.get(tid)) for tid in list(background)])", src)
        csrc = inspect.getsource(codex_agent.run)
        self.assertIn('waits=[(work_by_id.get(cid) or {}).get("entry")]):  # (the step it waits for)', csrc)
        self.assertIn("and not agent.ships(plain_command(str(it.get(\"command\") or \"\")))", csrc)
        self.assertIn('if (st["early_awaits"] and it.get("id") and it.get("type") == "commandExecution" and checkpoint_on_ask', csrc)
        self.assertIn('st["early_awaits"] = not running', csrc)

    def test_old_chatgpt_threads_are_told_without_it(self):
        src = inspect.getsource(codex_agent.run)
        self.assertIn("no_review_now=bool(args.team and tools_then is not None and EARLY_TOOL not in tools_then)", src)


if __name__ == "__main__":
    unittest.main()
