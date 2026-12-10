"""Team's second opinion at the end (CASES.md, "Team: a second opinion at the end", S1-S12): once the teammate approves,
the third AI family reviews the same work once. The lead, the teammate and the second opinion are stand-ins; everything
ai decides after the lead stops is real (ai.run_job's end), as in tests/test_run_endings.py.
Run: .venv/bin/python -m unittest tests.test_second_opinion -v   (from the claude-agent folder)"""

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

CARD = {"question": "Ship it?", "options": ["Yes", "Not yet"]}
APPROVED = "APPROVED\nIN SHORT: Result: meets your ask · Work: fine · Report: fine"
CHANGES = ("CHANGES NEEDED\nIN SHORT: Result: meets your ask · Work: an edge case untested · Report: fine\n"
           "- [must fix · sometimes · read in code · code] test_slug.py: no test for an empty string; add one")
LISTED = ["claude-opus-5-5", "claude-haiku-5-5", "gpt-6-luna", "gpt-6.2-astra", "gemini-3.8-flash", "gemini-4-argon"]


class FakeChild:
    def __init__(self, code=0):
        self.code, self.pid = code, 4242

    def wait(self, timeout=None):
        return self.code

    def poll(self):
        return self.code


def run(*, review="approved", second="approved", on=True, asked=None, late=(), job_extra=None, engine="claude",
        unavailable="", listed=LISTED, handover=None, rounds=5):
    """One Team run, end to end through ai.run_job. review: the teammate's verdict ("approved", "changes", "error",
    "stopped"); second: what the second opinion's turn gives ("approved", "changes", "unclear", "error", "stopped")."""
    with tempfile.TemporaryDirectory() as d, ExitStack() as st:
        d = Path(d)
        folder, runs = d / "proj", d / "runs"
        folder.mkdir()
        runs.mkdir()
        st.enter_context(mock.patch.object(ai, "RUNS", runs))
        st.enter_context(mock.patch.object(ai, "HISTORY", runs / "history.jsonl"))
        st.enter_context(mock.patch.dict(ai.CONFIG, {"second_opinion": on, "team_rounds": rounds, "review_beside": False}))
        record = {"id": "c1", "team": True, "folder": str(folder), "last": {}}
        updates = []

        def chats_update(_runs, chat, **kw):
            updates.append(kw)
            record.update(kw)
        st.enter_context(mock.patch.object(ai.chats, "load", lambda _r, chat: dict(record) if chat == "c1" else None))
        st.enter_context(mock.patch.object(ai.chats, "update", chats_update))
        job = {"folder": str(folder), "chat": "c1", "task": "Write slugify() and its test", "prompt": "p",
               "model": "claude-haiku-5-5" if engine == "claude" else "gpt-6-luna", "engine": engine, "budget": 5,
               "mode": "edit", "status": "running", "team": True, "team_round": 0, "follow_up": True,
               "billing": "credits", "started": 1.0, **(job_extra or {})}
        ai.write_job(folder, job)
        result = {"result": "Done: slugify() and test_slug.py, 3 tests pass.", "asked": asked, "cost": 0.1,
                  "session": "s1", "work": [{"tool": "Edit", "exact": str(folder / "slug.py")}]}

        def popen(cmd, **kw):
            (runs / f"{ai.run_key(folder)}.result").write_text(json.dumps(result))
            if handover:
                (runs / f"{ai.run_key(folder)}.handover").write_text(json.dumps({"note": handover}))
            return FakeChild()
        st.enter_context(mock.patch.object(ai.subprocess, "Popen", popen))
        st.enter_context(mock.patch.object(ai, "take_begin", lambda *a, **k: None))
        st.enter_context(mock.patch.object(ai, "both_begin", lambda *a, **k: {"partner": "chatgpt"}))  # (never a real engine)
        turns = []

        def teammate_turn(folder_, job_, partner, lead, kind, q="", result_=None, take="", after="", pick=None, beside=False):
            turns.append({"partner": partner, "lead": lead, "kind": kind, "after": after, "pick": pick})
            rnd = (job_.get("team_round") or 0) + 1
            if kind == "second":
                if second == "stopped":
                    return None
                if second == "error":
                    return {"partner": partner, "verdict": "unclear", "text": "", "round": rnd, "error": "agy: 503"}
                text = {"approved": APPROVED, "changes": CHANGES, "unclear": "Not sure: the test file is missing?"}[second]
                return {"partner": partner, "verdict": team.review_verdict(text), "text": text, "round": rnd, "mode": ""}
            if review == "stopped":
                return None
            if review == "error":
                return {"partner": partner, "verdict": "error", "text": "", "round": rnd, "error": "it crashed"}
            text = APPROVED if review == "approved" else CHANGES
            return {"partner": partner, "verdict": team.review_verdict(text), "text": text, "round": rnd, "mode": ""}
        st.enter_context(mock.patch.object(ai, "teammate_turn", teammate_turn))
        st.enter_context(mock.patch.object(ai, "worth_review", lambda f, j, r: True))
        st.enter_context(mock.patch.object(ai, "engine_unavailable", lambda e: unavailable))
        st.enter_context(mock.patch.object(ai, "models", lambda: list(listed)))
        carried = []
        st.enter_context(mock.patch.object(ai, "carry_on_with",
                                           lambda there, j, msgs, team_round=0, both="", second_done=False: carried.append(
                                               {"msgs": list(msgs), "team_round": team_round, "second_done": second_done})
                                           or True))
        st.enter_context(mock.patch.object(ai, "leftover_messages", lambda f: list(late)))
        told = []
        st.enter_context(mock.patch.object(ai, "notify", lambda f, j: told.append("mac")))
        st.enter_context(mock.patch.object(ai.remote, "notify_phone", lambda *a: told.append("phone")))
        st.enter_context(mock.patch.object(ai.sessions, "summarise", lambda *a, **k: ("summary", None)))
        st.enter_context(mock.patch.object(ai.chats, "mark_idle_compact", lambda *a, **k: None))
        st.enter_context(mock.patch.object(ai.search, "remember", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "move_chat", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "start_next_in_queue", lambda f: None))
        st.enter_context(mock.patch.object(ai.signal, "signal", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "find_view", lambda c: {"chat": c}))
        import peers
        st.enter_context(mock.patch.object(peers, "release_all", lambda *a, **k: None))
        st.enter_context(mock.patch.object(ai, "_both_live_write", lambda *a: None))
        took = []
        st.enter_context(mock.patch.object(webapp, "takeover", lambda a, view, body: took.append(body) or (200, {"msg": "ok"})))
        log = ""
        out = ai.run_job(folder)
        try:
            log = plain(ai.log_file(folder).read_text())
        except OSError:
            pass
        return {"job": out, "turns": turns, "carried": carried, "told": told, "updates": updates, "record": record,
                "pending": record.get("team_pending"), "log": log, "took": took}


def plain(text):
    """The log without its colours."""
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def seconds(r):
    return [t for t in r["turns"] if t["kind"] == "second"]


class Off(unittest.TestCase):
    """S1: off (the default for now): nothing changes."""

    def test_off_nothing_changes(self):
        r = run(on=False)
        self.assertEqual([t["kind"] for t in r["turns"]], ["review"])
        self.assertNotIn("second", r["job"]["team_check"])
        self.assertEqual(r["carried"], [])
        self.assertEqual(r["told"], ["mac", "phone"])

    def test_the_setting_defaults_off(self):
        import settings
        self.assertIs(settings.DEFAULTS["second_opinion"], False)
        item = next(i for i in webapp.settings_schema(ai) if i["key"] == "second_opinion")
        self.assertEqual((item["kind"], item["default"]), ("bool", False))
        self.assertIn("about 2 minutes", item["help"])
        self.assertIn("one more round only", item["help"])


class Approves(unittest.TestCase):
    """S2: on, the teammate approves: the third family reviews once; APPROVED ends the reply; both cards show."""

    def test_the_third_family_looks_once_and_the_reply_ends(self):
        r = run()
        self.assertEqual([t["kind"] for t in r["turns"]], ["review", "second"])
        s = seconds(r)[0]
        self.assertEqual((s["partner"], s["lead"], s["after"]), ("gemini", "claude", "chatgpt"))
        self.assertEqual(r["carried"], [])
        self.assertEqual(r["told"], ["mac", "phone"])  # the reply ended: he's told it's done
        sec = r["job"]["team_check"]["second"]
        self.assertEqual((sec["partner"], sec["verdict"], sec["after"]), ("gemini", "approved", "chatgpt"))
        self.assertEqual(sec["model"], "gemini-3.8-flash")

    def test_the_chat_shows_both_cards_and_keeps_them(self):
        r = run()
        card = webapp._check_card(r["job"]["team_check"])
        self.assertEqual((card["engine"], card["verdict"]), ("chatgpt", "approved"))
        self.assertEqual((card["second"]["engine"], card["second"]["verdict"], card["second"]["after"]),
                         ("gemini", "approved", "chatgpt"))
        kept = chats.kept_checks({}, {**r["job"], "ended": 5.0})
        self.assertEqual(kept[-1]["check"]["second"]["verdict"], "approved")  # still under that answer after he replies

    def test_the_page_draws_a_distinct_card(self):
        page = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("function secondHtml(s)", page)
        self.assertIn("second opinion", page)
        self.assertIn("+ secondHtml(t.second)", page)
        self.assertIn('<em class="sec2">2nd opinion</em>', page)

    def test_the_prompt_says_it_is_the_second_opinion(self):
        ask = team.SECOND_ASK.format(mate="ChatGPT", lead="Claude", owner="Rohit")
        self.assertIn("approved it", ask)
        self.assertIn("read only", ask)
        self.assertIn("only second opinion for this reply", ask)


class Changes(unittest.TestCase):
    """S3: the second opinion asks for changes: to the lead, labelled; the teammate checks the fix; never again."""

    def test_its_points_go_to_the_lead_labelled(self):
        r = run(second="changes")
        self.assertEqual(len(r["carried"]), 1)
        c = r["carried"][0]
        head = team.SECOND_HEAD.format(partner="Gemini", mate="ChatGPT")
        self.assertTrue(c["msgs"][0].startswith(head))
        self.assertIn("test_slug.py: no test for an empty string", c["msgs"][0])
        self.assertIn("ChatGPT checks your fix after this, as a normal review round", c["msgs"][0])
        self.assertTrue(c["second_done"])
        self.assertEqual(c["team_round"], 1)  # the teammate's round: its next review is round 2, a normal one
        self.assertEqual(r["told"], [])  # still working: no "finished" yet
        items = chats._team_items(c["msgs"][0], Path("."))
        card = json.loads(items[0][1])
        self.assertEqual((card["engine"], card["kind"], card["second"], card["after"]), ("gemini", "review", True, "chatgpt"))
        self.assertIsNone(card["round"])  # not drawn as one of the teammate's rounds

    def test_unclear_with_text_goes_back_too(self):
        r = run(second="unclear")
        self.assertEqual(len(r["carried"]), 1)
        self.assertTrue(r["carried"][0]["msgs"][0].startswith(team.SECOND_HEAD.format(partner="Gemini", mate="ChatGPT")))

    def test_approved_in_the_last_round_the_fix_is_still_reviewed(self):
        r = run(second="changes", job_extra={"team_round": 4}, rounds=5)  # the teammate approved in round 5 of 5
        self.assertEqual(r["carried"][0]["team_round"], 4)  # < 5: the fix gets its review
        self.assertNotIn("This was the last review round", r["carried"][0]["msgs"][0])

    def test_no_second_opinion_again_in_that_chain(self):
        r = run(job_extra={"second_done": True, "team_round": 1})
        self.assertEqual([t["kind"] for t in r["turns"]], ["review"])
        self.assertNotIn("second", r["job"]["team_check"])

    def test_the_chain_keeps_its_mark_through_more_rounds(self):
        r = run(review="changes", job_extra={"second_done": True, "team_round": 1})
        self.assertTrue(r["carried"][0]["second_done"])

    def test_a_fresh_chain_carries_no_mark(self):
        r = run(review="changes")
        self.assertFalse(r["carried"][0]["second_done"])

    def test_the_fix_review_briefing_names_the_second_opinion(self):
        note = team.review_note("gemini", CHANGES, 1, 5, lead="claude", second_after="chatgpt")
        brief = team.briefing(note, "fixed", [], Path(tempfile.gettempdir()), None, round_no=2)
        self.assertIn("the second opinion Gemini gave after the approval", brief)


class Chain(unittest.TestCase):
    """S3: the mark goes from a carry-on to its job; his own message never carries it (ai.start)."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name) / "runs"
        self.runs.mkdir()
        self.proj = Path(self.d.name) / "proj"
        self.proj.mkdir()
        chats.save(self.runs, {"id": "c1", "folder": str(self.proj), "kind": "ai", "session": None,
                               "billing": "credits", "team": True, "test": True})
        real = subprocess.Popen

        def popen(args, *a, **kw):
            if isinstance(args, list) and "_job" in args:
                return SimpleNamespace(pid=os.getpid())
            return real(args, *a, **kw)
        view = {"kind": "ai", "chat": "c1", "folder": str(self.proj), "model": None, "effort": None}
        self.ps = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "PHONE", ""),
                   mock.patch.object(ai, "con", ai.Console(file=io.StringIO())),
                   mock.patch.object(ai.subprocess, "Popen", popen),
                   mock.patch.object(ai.remote, "ensure_running", lambda *a, **k: None),
                   mock.patch.object(ai, "find_view", lambda c: view if c == "c1" else None),
                   mock.patch.dict(ai.DEFAULTS, {"model": "claude-haiku-5-5"}),
                   mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs), "AI_QUIET": "1"}),
                   mock.patch.object(ai, "pull_first", lambda folder, timeout=15: "")]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in reversed(self.ps):
            p.stop()
        self.d.cleanup()

    def start(self, task, **kw):
        opts = {"model": "claude-haiku-5-5", "effort": None, "budget": 1.0, "mode": "edit"}
        return ai.start(self.proj, task, True, opts, foreground=False, chat="c1", billing="credits", **kw)

    def test_ais_own_follow_up_carries_it(self):
        self.start("(From Gemini ... the points)", internal=True, second_done=True, team_round=1)
        self.assertTrue(ai.read_job(self.proj).get("second_done"))

    def test_his_message_never_does(self):
        self.start("make it handle emoji too", second_done=True)
        self.assertNotIn("second_done", ai.read_job(self.proj))

    def test_carry_on_with_passes_it(self):
        got = []
        with mock.patch.object(ai, "start", lambda *a, **k: got.append(k)):
            ai.carry_on_with(self.proj, {"chat": "c1"}, ["x"], team_round=1, second_done=True)
            ai.carry_on_with(self.proj, {"chat": "c1"}, ["y"], team_round=1)
        self.assertTrue(got[0].get("second_done"))
        self.assertNotIn("second_done", got[1])


class NotAfter(unittest.TestCase):
    """S4: no approval, no second opinion."""

    def test_changes_needed(self):
        r = run(review="changes")
        self.assertEqual(seconds(r), [])
        self.assertNotIn("second", r["job"]["team_check"])

    def test_review_errored(self):
        r = run(review="error")
        self.assertEqual(seconds(r), [])

    def test_review_stopped(self):
        r = run(review="stopped")
        self.assertEqual(seconds(r), [])
        self.assertEqual(r["told"], [])


class Held(unittest.TestCase):
    """S5: the lead ended with a question card: the second opinion still runs; its points wait for his reply. (With
    Settings review_beside off: on, the review runs beside his answer: test_run_endings Beside.)"""

    def test_its_points_wait_for_his_reply(self):
        r = run(second="changes", asked=CARD)
        self.assertEqual([t["kind"] for t in r["turns"]], ["review", "second"])
        self.assertEqual(r["carried"], [])
        self.assertTrue(r["pending"]["note"].startswith(team.SECOND_HEAD.format(partner="Gemini", mate="ChatGPT")))
        self.assertIn("waited for Rohit's reply", r["pending"]["note"])
        self.assertTrue(r["job"]["team_check"]["second"]["held"])
        card = webapp._check_card(r["job"]["team_check"])
        self.assertTrue(card["second"]["held"])  # under the answer: "These points go to … with your reply"
        kept = chats.kept_checks({}, {**r["job"], "ended": 5.0})
        self.assertNotIn("second", kept[-1]["check"])  # once he replies it's in the conversation, not drawn twice

    def test_he_already_wrote_it_goes_with_his_words(self):
        r = run(second="changes", asked=CARD, late=["Yes"])
        self.assertEqual(len(r["carried"]), 1)
        self.assertEqual(r["carried"][0]["msgs"][1], "Yes")

    def test_approved_with_a_card(self):
        r = run(asked=CARD)
        self.assertEqual(r["job"]["team_check"]["second"]["verdict"], "approved")
        self.assertIsNone(r["pending"])


class Skipped(unittest.TestCase):
    """S6: not available, or its call fails: a plain line, the reply ends as approved, never blocks."""

    def test_engine_not_available(self):
        r = run(unavailable="Gemini is signed out (agy)")
        self.assertEqual(seconds(r), [])
        sec = r["job"]["team_check"]["second"]
        self.assertEqual((sec["verdict"], sec["error"]), ("skipped", "Gemini is signed out (agy)"))
        self.assertIn("Second opinion skipped: Gemini is signed out", r["log"])
        self.assertEqual(r["carried"], [])
        self.assertEqual(r["told"], ["mac", "phone"])
        card = webapp._check_card(r["job"]["team_check"])
        self.assertEqual((card["verdict"], card["second"]["verdict"]), ("approved", "skipped"))

    def test_no_model_listed(self):
        r = run(listed=[m for m in LISTED if not m.startswith("gemini")])
        self.assertEqual(seconds(r), [])
        self.assertIn("no Gemini model is listed", r["job"]["team_check"]["second"]["error"])

    def test_its_call_fails(self):
        r = run(second="error")
        sec = r["job"]["team_check"]["second"]
        self.assertEqual(sec["verdict"], "skipped")
        self.assertIn("Gemini's call failed: agy: 503", sec["error"])
        self.assertIn("Second opinion skipped", r["log"])
        self.assertEqual(r["carried"], [])
        self.assertEqual(r["told"], ["mac", "phone"])


class Stopped(unittest.TestCase):
    """S7: he stops it during the second opinion: as a stopped review."""

    def test_stopped(self):
        r = run(second="stopped")
        self.assertEqual(r["carried"], [])
        self.assertEqual(r["told"], [])  # no "finished" notification, as for a stopped review
        self.assertEqual(r["job"]["status"], "done")  # the lead's work still counts
        self.assertEqual(r["job"]["team_check"]["verdict"], "approved")
        self.assertIn("stopped the second opinion", r["job"]["team_check"]["second"]["error"])
        self.assertAlmostEqual(r["record"].get("total_cost") or 0, 0.1)  # and its cost


class Choice(unittest.TestCase):
    """S8: the family that is neither; a listed model only; the picker's effort, else recommended."""

    def test_the_third_family(self):
        self.assertEqual(team.third_engine("claude", "chatgpt"), "gemini")
        self.assertEqual(team.third_engine("chatgpt", "claude"), "gemini")
        self.assertEqual(team.third_engine("claude", "gemini"), "chatgpt")
        self.assertEqual(team.third_engine("gemini", "claude"), "chatgpt")
        self.assertEqual(team.third_engine("chatgpt", "gemini"), "claude")
        self.assertIsNone(team.third_engine("claude", "claude"))

    def test_chatgpt_leads_claude_checks_gemini_looks(self):
        r = run(engine="chatgpt")
        self.assertEqual((seconds(r)[0]["partner"], seconds(r)[0]["after"]), ("gemini", "claude"))

    def test_never_an_unlisted_model(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            # the built-in Gemini teammate default ("gemini-4-neon") isn't on his plan's list: the first listed one
            got = team.second_choice(runs, "c1", "gemini", {}, LISTED)
            self.assertEqual(got, {"model": "gemini-3.8-flash", "effort": None, "picked": ""})
            team.pick_second(runs, "c1", True, "gemini-4-argon", "low")
            self.assertEqual(team.second_choice(runs, "c1", "gemini", {}, LISTED)["model"], "gemini-4-argon")
            self.assertEqual(team.second_choice(runs, "c1", "gemini", {}, LISTED)["effort"], "low")
            team.pick_second(runs, "c1", True, "gemini-4-neon", "high")  # picked once, gone from his plan since
            self.assertEqual(team.second_choice(runs, "c1", "gemini", {}, LISTED)["model"], "gemini-3.8-flash")
            self.assertIsNone(team.second_choice(runs, "c1", "gemini", {}, ["claude-opus-5-5"]))

    def test_the_teammate_model_of_that_engine_when_listed(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            team.pick_partner(runs, "c9", "gemini", "gemini-4-argon", "high")  # an earlier pick of Gemini as teammate
            got = team.second_choice(runs, "c1", "gemini", {}, LISTED)
            self.assertEqual((got["model"], got["effort"]), ("gemini-4-argon", None))  # effort: recommended

    def test_on_follows_the_chat_then_the_setting(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            self.assertFalse(team.second_on(runs, "c1", {}))
            self.assertTrue(team.second_on(runs, "c1", {"second_opinion": True}))
            team.pick_second(runs, "c1", False)
            self.assertFalse(team.second_on(runs, "c1", {"second_opinion": True}))
            team.pick_second(runs, "c2", True)
            self.assertTrue(team.second_on(runs, "c2", {}))
            # the teammate engine of a chat isn't changed by its second-opinion pick
            self.assertEqual(team.mate_engine(runs, "c2", "claude"), "chatgpt")


class Meter(unittest.TestCase):
    """S9 and S12: through team.run_consult with the chat's meter, like a review; the log and working line say so."""

    def test_the_turn_itself(self):
        with tempfile.TemporaryDirectory() as d, ExitStack() as st:
            d = Path(d)
            folder, runs = d / "proj", d / "runs"
            folder.mkdir()
            runs.mkdir()
            st.enter_context(mock.patch.object(ai, "RUNS", runs))
            calls = []

            def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, **kw):
                calls.append({"engine": engine, "prompt": prompt, "model": model, "effort": effort, "lead": lead, **kw})
                return {"text": APPROVED, "session": "g1", "steps": []}
            st.enter_context(mock.patch.object(team, "run_consult", consult))
            job = {"folder": str(folder), "chat": "c1", "task": "Write slugify()", "team_round": 0}
            got = ai.teammate_turn(folder, job, "gemini", "claude", "second", "", {"result": "done", "work": []},
                                   after="chatgpt", pick={"model": "gemini-3.8-flash", "effort": "low"})
            self.assertEqual(got["verdict"], "approved")
            c = calls[0]
            self.assertEqual((c["engine"], c["model"], c["effort"], c["lead"]), ("gemini", "gemini-3.8-flash", "low", "claude"))
            self.assertEqual(c["meter"], (runs, "c1"))  # the chat's spend meter, as a review's
            self.assertIn("YOU ARE THE SECOND OPINION. ChatGPT, Claude's teammate", c["prompt"])
            self.assertIn("Review Claude's work", c["prompt"])  # the same review rules
            self.assertIn("SHOW HIM FIRST", c["prompt"])
            log = plain(ai.log_file(folder).read_text())
            self.assertIn("🤝 Gemini gives a second opinion on Claude's work", log)  # S12
            self.assertIn("Gemini (second opinion): approved", log)
            self.assertEqual(team.partner_session(runs, "c1", "gemini"), "g1")


class TestHook(unittest.TestCase):
    """AI_TEST_SECOND_CHANGES (real runs of the changes path): only a quiet test chat's second opinion is asked for a
    real point; never one of his chats, never without AI_QUIET, never the teammate's own review."""

    def prompt_for(self, *, test=True, env=None, kind="second"):
        with tempfile.TemporaryDirectory() as d, ExitStack() as st:
            d = Path(d)
            folder, runs = d / "proj", d / "runs"
            folder.mkdir()
            runs.mkdir()
            chats.save(runs, {"id": "c1", "folder": str(folder), "kind": "ai", "team": True, **({"test": True} if test else {})})
            st.enter_context(mock.patch.object(ai, "RUNS", runs))
            st.enter_context(mock.patch.dict(os.environ, env or {}, clear=False))
            for k in ("AI_TEST_SECOND_CHANGES", "AI_QUIET"):
                if k not in (env or {}):
                    st.enter_context(mock.patch.dict(os.environ, {k: ""}))
            got = []
            st.enter_context(mock.patch.object(team, "run_consult", lambda engine, f, prompt, *a, **k: got.append(prompt)
                                               or {"text": APPROVED, "session": None, "steps": []}))
            job = {"folder": str(folder), "chat": "c1", "task": "Write slugify()", "team_round": 0}
            ai.teammate_turn(folder, job, "gemini", "claude", kind, "", {"result": "done", "work": []},
                             **({"after": "chatgpt", "pick": {"model": "gemini-3.8-flash", "effort": "low"}} if kind == "second" else {}))
            return got[0]

    def test_a_quiet_test_chat_gets_the_line(self):
        p = self.prompt_for(env={"AI_TEST_SECOND_CHANGES": "1", "AI_QUIET": "1"})
        self.assertIn("AI_TEST_SECOND_CHANGES", p)
        self.assertIn("answer CHANGES NEEDED", p)

    def test_never_one_of_his_chats(self):
        self.assertNotIn("AI_TEST_SECOND_CHANGES", self.prompt_for(test=False, env={"AI_TEST_SECOND_CHANGES": "1", "AI_QUIET": "1"}))

    def test_never_without_ai_quiet(self):
        self.assertNotIn("AI_TEST_SECOND_CHANGES", self.prompt_for(env={"AI_TEST_SECOND_CHANGES": "1"}))

    def test_never_without_the_hook(self):
        self.assertNotIn("AI_TEST_SECOND_CHANGES", self.prompt_for(env={"AI_QUIET": "1"}))

    def test_never_the_teammates_own_review(self):
        self.assertNotIn("AI_TEST_SECOND_CHANGES", self.prompt_for(env={"AI_TEST_SECOND_CHANGES": "1", "AI_QUIET": "1"}, kind="review"))


class TestChatPicks(unittest.TestCase):
    """A quiet test chat's teammate pick stays on that chat: his default for other chats (_last) is never changed."""

    def test_a_test_chats_pick_keeps_his_default(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            team.pick_partner(runs, "mine", "chatgpt", "gpt-6.2-astra", "high", lead="claude")  # one of his chats
            chats.save(runs, {"id": "t1", "folder": d, "kind": "ai", "test": True})
            team.pick_partner(runs, "t1", "claude", "claude-haiku-5-5", "low", lead="chatgpt")
            data = json.loads(team.picks_file(runs).read_text())
            self.assertEqual(data["t1"], {"claude": {"model": "claude-haiku-5-5", "effort": "low"}, "_engine": "claude"})
            self.assertEqual(data["_last"], {"chatgpt": {"model": "gpt-6.2-astra", "effort": "high"}, "_engine_claude": "chatgpt"})
            self.assertEqual(team.partner_choice(runs, "t1", "claude", {})["model"], "claude-haiku-5-5")
            self.assertEqual(team.mate_engine(runs, "t1", "chatgpt"), "claude")


class NotFor(unittest.TestCase):
    """S10: none of these reach a review, so none gets a second opinion."""

    def test_ask_both_chat(self):  # (its jobs carry both="ask", below; the Ask both folder is refused too)
        src = __import__("inspect").getsource(ai.run_job)
        self.assertIn("and not is_ask(folder) and second_wanted(job)", src)

    def test_plan_first(self):
        with mock.patch.object(ai, "plan_turn", lambda *a, **k: {"partner": "chatgpt", "text": "AGREED", "round": 1}):
            r = run(job_extra={"plan": True, "plan_round": 0})
        self.assertEqual(seconds(r), [])

    def test_both_review_and_ask_both(self):
        for both in ("review", "ask", "together"):
            with mock.patch.object(ai, "both_end", lambda *a, **k: {"note": "x"}):
                r = run(job_extra={"both": both})
            self.assertEqual(seconds(r), [], both)

    def test_a_hand_over(self):
        r = run(handover="ChatGPT takes it")
        self.assertEqual(r["turns"], [])

    def test_a_foreground_run_has_no_review(self):
        src = __import__("inspect").getsource(ai.run_job)
        self.assertIn('if (job.get("team") and not foreground and job["status"] == "done"', src)
        self.assertIn('if (review and review.get("verdict") == "approved"', src)  # only after a review


class Picker(unittest.TestCase):
    """S11: the teammate picker's toggle (webapp.set_second) and what the page gets (webapp._mate)."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        view = {"kind": "ai", "chat": "c1", "engine": "claude", "folder": "/x"}
        self.ps = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "find_view", lambda c: view if c == "c1" else None),
                   mock.patch.object(ai, "models", lambda: list(LISTED)), mock.patch.dict(ai.CONFIG, {"second_opinion": False})]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in reversed(self.ps):
            p.stop()
        self.d.cleanup()

    def test_on_with_a_model_then_off(self):
        code, said = webapp.set_second(ai, "c1", {"on": True, "model": "gemini-3.8-flash", "effort": "low"})
        self.assertEqual(code, 200)
        self.assertEqual(said["mate"]["second"], {"on": True, "engine": "gemini", "own": True,
                                                  "model": "gemini-3.8-flash", "effort": "low"})
        self.assertIn("Gemini 3.8 Flash", said["msg"])
        self.assertTrue(team.second_on(self.runs, "c1", ai.CONFIG))
        code, said = webapp.set_second(ai, "c1", {"on": False})
        self.assertEqual((code, said["mate"]["second"]["on"]), (200, False))
        self.assertEqual(said["mate"]["second"]["model"], "gemini-3.8-flash")  # remembered for next time

    def test_refused(self):
        self.assertEqual(webapp.set_second(ai, "c1", {"on": True, "model": "gpt-6-luna"})[0], 400)  # the teammate's engine
        self.assertEqual(webapp.set_second(ai, "c1", {"on": True, "model": "gemini-4-neon"})[0], 400)  # not listed
        self.assertEqual(webapp.set_second(ai, "c1", {"on": True, "model": "gemini-3.8-flash", "effort": "max"})[0], 400)
        self.assertEqual(webapp.set_second(ai, "nope", {"on": True})[0], 404)

    def test_the_page_gets_the_state_and_offers_it(self):
        m = webapp._mate(ai, "c1", "chatgpt", "claude")
        self.assertEqual((m["second"]["on"], m["second"]["engine"], m["second"]["model"]), (False, "gemini", "gemini-3.8-flash"))
        self.assertNotIn("second", webapp._mate(ai, None, "chatgpt"))  # (no lead given: no third AI to name)
        page = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("Second opinion at the end", page)
        # one row per listed model of the third AI, not every model x effort (Rohit's "Finish it": 19 rows were too many)
        group = page[page.index("const soOpts = so ?"):page.index("const soName =")]
        self.assertIn('approves.` : ""}">${soOpts}${label}</select>`;', page)  # first in the picker, not ~70 rows down
        self.assertIn("soList.map(x => {", group)
        self.assertNotIn("x.efforts", group)
        self.assertIn("recName(x.id)", group)  # at the model's recommended effort
        self.assertIn('${mine ? "✓ " : ""}', group)  # the current pick ticked
        self.assertIn("+ 2nd ${esc(TEAM_NAME(so.engine))}", page)  # the chip still says so
        self.assertIn('if (value.startsWith("2nd|")) return setSecond(value);', page)
        self.assertIn("/second`", page)


class NewChat(unittest.TestCase):
    """S13: the new-chat screen offers the second opinion; it is that one chat's (sent with its first message,
    webapp.new_chat) and nothing is kept for the next new chat (Rohit, 2026-11-24: "why would new chat remember
    anything")."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        self.ps = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "models", lambda: list(LISTED)),
                   mock.patch.dict(ai.CONFIG, {"second_opinion": False})]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in reversed(self.ps):
            p.stop()
        self.d.cleanup()

    def test_the_new_chat_screen_offers_it_off(self):
        m = webapp._mate(ai, None, "chatgpt", "claude")  # Claude leads, ChatGPT checks: Gemini is the third
        self.assertEqual((m["second"]["on"], m["second"]["engine"], m["second"]["own"]), (False, "gemini", False))
        self.assertEqual(m["second"]["model"], "gemini-3.8-flash")

    def test_its_pick_goes_with_that_chat_only(self):
        made = []
        def start(folder, text, follow, opts, **kw):
            made.append(kw)
            return {"chat": f"new{len(made)}"}
        proj = Path(self.d.name) / "proj"
        proj.mkdir()
        with mock.patch.object(ai, "start", start), mock.patch.object(webapp, "_with_pictures", lambda t, p: t), \
                mock.patch.object(webapp, "_attached", lambda a, b: []):
            body = {"text": "hi", "team": True, "second": {"on": True, "model": "gemini-3.8-flash", "effort": "low"}}
            code, _ = webapp.new_chat(ai, proj, body)
            self.assertEqual(code, 200)
            self.assertTrue(team.second_on(self.runs, "new1", ai.CONFIG))
            self.assertEqual(team.second_pick(self.runs, "new1")["model"], "gemini-3.8-flash")
            webapp.new_chat(ai, proj, {"text": "hi", "team": True})  # the next new chat: nothing carried over
        self.assertFalse(team.second_on(self.runs, "new2", ai.CONFIG))
        self.assertNotIn("_second", team._picks(self.runs).get("_last", {}))
        team.keep_mate(self.runs, "new3", "claude")
        self.assertEqual(team.second_pick(self.runs, "new3"), {})

    def test_not_without_team(self):
        with mock.patch.object(ai, "start", lambda *a, **k: {"chat": "n1"}), \
                mock.patch.object(webapp, "_with_pictures", lambda t, p: t), mock.patch.object(webapp, "_attached", lambda a, b: []):
            proj = Path(self.d.name) / "p2"
            proj.mkdir()
            webapp.new_chat(ai, proj, {"text": "hi", "team": False, "second": {"on": True, "model": "gemini-3.8-flash"}})
        self.assertEqual(team.second_pick(self.runs, "n1"), {})

    def test_the_page_keeps_it_on_the_screen_only(self):
        page = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn('S.freshSpeed = "normal"; S.freshSecond = null;', page)  # reset with Team for each new chat
        self.assertIn("...(S.freshTeam && S.freshSecond ? {second: S.freshSecond} : {}),", page)
        self.assertIn('toast(model === "off" ? "Second opinion off for this chat." : "Second opinion at the end for this chat.");', page)
        self.assertNotIn("/api/second", page)
        src = Path(webapp.__file__).read_text()
        self.assertNotIn('path == "/api/second"', src)
        self.assertNotIn("second_new", Path(team.__file__).read_text())

if __name__ == "__main__":
    unittest.main()
