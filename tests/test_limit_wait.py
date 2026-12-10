"""Carry on after a plan limit resets (limitwait.py, CASES.md "Carry on after a plan limit resets", 2026-11-24).
A job a plan limit stopped makes its chat wait for the reset; the server's ticker starts it again then, once per reset;
still hit after that, it waits once more, then stops and says so. His message, a stop, an archive or Don't drops it.
Every test works in a temp runs folder (never ~/.config/claude-agent).
Run: .venv/bin/python -m unittest tests.test_limit_wait -v   (from the claude-agent folder)"""

import datetime
import inspect
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import limitwait as lw  # noqa: E402
import webapp  # noqa: E402

NOW = datetime.datetime(2026, 11, 24, 18, 0).timestamp()  # a Tuesday, 18:00 on this Mac's clock
AT_2150 = datetime.datetime(2026, 11, 24, 21, 50).timestamp()
_MOD = ExitStack()


def setUpModule():
    """Never his own saved zone or ai cloud's flag: each test says which it wants (temp paths that don't exist)."""
    d = Path(tempfile.mkdtemp())
    _MOD.enter_context(mock.patch.object(lw, "ZONE_FILE", d / "zone"))
    _MOD.enter_context(mock.patch.object(lw, "BOX_FLAG", d / "no-ai-idle-stop"))
    _MOD.enter_context(mock.patch.object(lw, "IDLE_MINUTES_FILE", d / "ai-idle-minutes"))


def tearDownModule():
    _MOD.close()


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.runs = self.d / "runs"
        (self.runs / "chats").mkdir(parents=True)
        self.folder = self.d / "proj"
        self.folder.mkdir()
        self.st = ExitStack()
        self.st.enter_context(mock.patch.object(ai, "RUNS", self.runs))
        self.st.enter_context(mock.patch.object(ai, "HISTORY", self.runs / "history.jsonl"))
        self.st.enter_context(mock.patch.dict(os.environ, {}, clear=False))
        os.environ.pop("AI_QUIET", None)
        os.environ.pop("AI_TEST_PLAN_LIMIT", None)
        # (no other engine's plan is read here: who could take over is tested in test_limit_handover)
        self.st.enter_context(mock.patch.object(lw, "room", lambda engine, now=None: False))

    def tearDown(self):
        self.st.close()

    def chat(self, cid="c1", **kw):
        rec = {"id": cid, "folder": str(self.folder), "kind": "ai", "session": "s1", "billing": "plan", "last": {},
               "engine": "claude", **kw}
        chats.save(self.runs, rec)
        return rec

    def rec(self, cid="c1"):
        return chats.load(self.runs, cid) or {}


class Reading(unittest.TestCase):
    """When the limit resets, from the message or the plan's numbers."""

    def test_claude_message_time(self):
        got = lw.claude_reset([], "You've hit your session limit · resets 9:50pm", NOW)
        self.assertEqual(got, {"name": "5-hour", "resets": AT_2150})

    def test_claude_message_time_already_past_today_is_tomorrow(self):
        got = lw.claude_reset([], "5-hour limit reached ∙ resets 3pm", NOW)
        self.assertEqual(got["resets"], datetime.datetime(2026, 11, 25, 15, 0).timestamp())

    def test_claude_message_with_its_zone(self):
        # (was 11pm London, which is 18:00 here, exactly NOW: a reset time just reached is "just passed" now, below)
        got = lw.reset_from_text("You've hit your limit · resets 2am (Europe/London)", NOW)
        from zoneinfo import ZoneInfo
        want = datetime.datetime(2026, 11, 24, 2, 0, tzinfo=ZoneInfo("Europe/London")).timestamp()
        while want <= NOW:
            want += 86400
        self.assertEqual(got, want)

    def test_a_reset_time_just_passed_is_not_tomorrow(self):
        # the xhigh review: "resets 3pm" read at 15:01 (the wake, the limit not lifted yet) became tomorrow 15:00
        at3 = datetime.datetime(2026, 11, 24, 15, 0).timestamp()
        text = "5-hour limit reached ∙ resets 3pm"
        self.assertIsNone(lw.reset_from_text(text, at3 + 60))
        self.assertEqual(lw.passed_reset(text, at3 + 60), at3)
        got = lw.claude_reset([], text, at3 + 60)
        self.assertEqual((got["resets"], got["soon"], got["name"]), (at3 + 60 + lw.SOON, at3, "5-hour"))
        rows = [{"name": "Week", "pct": 100.0, "resets": at3 + 2 * 86400}]  # the numbers know the real blocker: that
        self.assertEqual(lw.claude_reset(rows, text, at3 + 60), {"name": "Week", "resets": at3 + 2 * 86400})
        # a time long past (3 hours) is still tomorrow's
        self.assertEqual(lw.claude_reset([], text, at3 + 3 * 3600)["resets"], at3 + 86400)

    def test_claude_weekly_with_a_date(self):
        got = lw.claude_reset([], "Weekly limit reached ∙ resets Nov 27, 9am", NOW)
        self.assertEqual(got, {"name": "Week", "resets": datetime.datetime(2026, 11, 27, 9, 0).timestamp()})

    def test_claude_old_epoch_form(self):
        t = int(NOW + 3600)
        self.assertEqual(lw.reset_from_text(f"Claude AI usage limit reached|{t}", NOW), float(t))

    def test_claude_numbers_when_the_message_says_no_time(self):
        rows = [{"name": "5-hour", "pct": 100.0, "resets": AT_2150}, {"name": "Week", "pct": 64.0, "resets": NOW + 3 * 86400}]
        self.assertEqual(lw.claude_reset(rows, "Claude usage limit reached", NOW), {"name": "5-hour", "resets": AT_2150})

    def test_both_full_frees_last(self):
        rows = [{"name": "5-hour", "pct": 100.0, "resets": AT_2150}, {"name": "Week", "pct": 100.0, "resets": NOW + 3 * 86400}]
        self.assertEqual(lw.claude_reset(rows, "limit reached", NOW)["name"], "Week")

    def test_a_model_limit_only_when_nothing_else_is_full(self):
        rows = [{"name": "5-hour", "pct": 100.0, "resets": AT_2150}, {"name": "Week · Opus", "pct": 100.0, "resets": NOW + 4 * 86400}]
        self.assertEqual(lw.claude_reset(rows, "", NOW)["name"], "5-hour")
        self.assertEqual(lw.claude_reset(rows[1:], "", NOW)["name"], "Week · Opus")

    def test_message_time_names_the_row(self):
        rows = [{"name": "Week", "pct": 99.0, "resets": AT_2150}]
        self.assertEqual(lw.claude_reset(rows, "limit reached · resets 9:50pm", NOW)["name"], "Week")

    def test_nothing_says(self):
        self.assertIsNone(lw.claude_reset([{"name": "5-hour", "pct": 80.0, "resets": AT_2150}], "usage limit reached", NOW))
        self.assertIsNone(lw.reset_from_text("resets 3", NOW))
        self.assertIsNone(lw.reset_from_text("", NOW))

    def test_codex_window_at_100(self):
        snap = {"primary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": NOW + 86400},
                "secondary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": NOW + 3600}}
        self.assertEqual(lw.codex_reset(snap, "", NOW), {"name": "Week", "resets": NOW + 86400})

    def test_codex_try_again_in(self):
        got = lw.codex_reset({}, "You've hit your usage limit. Try again in 2 hours 13 minutes.", NOW)
        self.assertEqual(got["resets"], round((NOW + 2 * 3600 + 13 * 60) / 60) * 60.0)

    def test_codex_nothing(self):
        self.assertIsNone(lw.codex_reset({"primary": {"usedPercent": 50, "resetsAt": NOW + 10}}, "usage limit", NOW))

    def test_gemini_buckets(self):
        import agy_server
        d = {"groups": [{"name": "Gemini Models", "buckets": [{"window": "weekly", "used": 30, "resets": NOW + 86400},
                                                               {"window": "5h", "used": 100, "resets": AT_2150}]}]}
        self.assertEqual(lw.codex_reset(lw.gemini_snap(d), "", NOW, gemini=True), {"name": "5-hour", "resets": AT_2150})
        self.assertTrue(agy_server.gemini_buckets(d))

    def test_a_reset_in_the_past_or_too_far_is_not_believed(self):
        self.assertIsNone(lw.codex_reset({"primary": {"usedPercent": 100, "resetsAt": NOW - 5}}, "", NOW))
        self.assertIsNone(lw.codex_reset({"primary": {"usedPercent": 100, "resetsAt": NOW + 30 * 86400}}, "", NOW))

    def test_words(self):
        self.assertEqual(lw.limit_words({"engine": "claude", "name": "5-hour"}), "Claude's 5-hour limit")
        self.assertEqual(lw.limit_words({"engine": "chatgpt", "name": "Week"}), "ChatGPT's weekly limit")
        self.assertEqual(lw.limit_words({"engine": "claude", "name": "Week · Opus"}), "Claude's weekly Opus limit")
        self.assertEqual(lw.summary({"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150}, NOW),
                         "carries on at 21:50, when Claude's 5-hour limit resets")


def hit(engine="claude"):
    job = {"chat": "c1", "status": "failed", "billing": "plan"}
    result = {"error": True, "result": "", **({"limit_text": "You've hit your session limit · resets 9:50pm"} if engine == "claude"
                                              else {"error_kind": "plan_limit"})}
    return job, result


class States(Temp):
    """The wait's own steps (after_job), with the reset given."""

    R = {"name": "5-hour", "resets": AT_2150}

    def test_first_hit_waits(self):
        self.chat()
        job, result = hit()
        w = lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        self.assertEqual((w["state"], w["resets"], w["tries"]), ("waiting", AT_2150, 1))
        self.assertEqual(self.rec()["limit_wait"], w)

    def test_second_wait_then_stop(self):
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        self.assertIsNotNone(lw.take(self.runs, "c1", "reset", AT_2150 + 61))
        later = {"name": "5-hour", "resets": AT_2150 + 5 * 3600}
        w = lw.after_job(self.runs, job, result, "claude", AT_2150 + 90, reset=later)
        self.assertEqual((w["state"], w["tries"]), ("waiting", 2))
        lw.take(self.runs, "c1", "reset", later["resets"] + 61)
        w = lw.after_job(self.runs, job, result, "claude", later["resets"] + 90, reset={"name": "5-hour", "resets": later["resets"] + 5 * 3600})
        self.assertEqual(w["state"], "gave_up")
        self.assertIn("still reached after waiting for 2 resets", w["why"])
        self.assertEqual(lw.due(self.runs, set(), later["resets"] + 10 * 3600), [])

    def test_same_reset_twice_is_not_waited_for(self):
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        lw.take(self.runs, "c1", "reset", AT_2150 + 61)
        w = lw.after_job(self.runs, job, result, "claude", AT_2150 + 30, reset={"name": "5-hour", "resets": AT_2150 + 60})
        self.assertEqual(w["state"], "unknown")

    def test_now_wake_keeps_the_count(self):
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        lw.take(self.runs, "c1", "now", NOW + 60)
        w = lw.after_job(self.runs, job, result, "claude", NOW + 90, reset=self.R)
        self.assertEqual((w["state"], w["tries"], w["resets"]), ("waiting", 1, AT_2150))

    def test_other_ending_clears(self):
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        lw.take(self.runs, "c1", "reset", AT_2150 + 61)
        self.assertIsNone(lw.after_job(self.runs, {"chat": "c1", "status": "done"}, {"result": "ok"}, "claude", AT_2150 + 200))
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_follow_up_while_waiting_keeps_the_count(self):
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 2, "set": NOW})
        job, result = hit()
        w = lw.after_job(self.runs, job, result, "claude", NOW + 5, reset=self.R)
        self.assertEqual(w["tries"], 2)

    def test_still_in_force_just_after_the_reset_looks_again_soon_then_stops(self):
        at3 = datetime.datetime(2026, 11, 24, 15, 0).timestamp()
        text = "You've hit your session limit · resets 3pm"
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", at3 - 3600, reset={"name": "5-hour", "resets": at3})
        t = at3 + 61
        for n in (1, 2, 3):
            self.assertIsNotNone(lw.take(self.runs, "c1", "reset", t))
            w = lw.after_job(self.runs, job, result, "claude", t + 20, reset=lw.claude_reset([], text, t + 20))
            self.assertEqual((w["state"], w["tries"], w["soon_n"], w["resets"]), ("waiting", 1, n, t + 20 + lw.SOON))
            self.assertTrue(lw.for_page(w)["soon"])
            t = lw.wake_at(w)
            self.assertEqual([r["id"] for r in lw.due(self.runs, set(), t)], ["c1"])
        lw.take(self.runs, "c1", "reset", t)
        w = lw.after_job(self.runs, job, result, "claude", t + 20, reset=lw.claude_reset([], text, t + 20))
        self.assertEqual(w["state"], "gave_up")
        self.assertIn("was still in force", w["why"])

    def test_a_job_with_no_result_clears_an_old_wait(self):
        # the medium review: a result of None raised inside the try, so an earlier wait was never cleared
        self.chat(limit_wait={"state": "woke", "engine": "claude", "name": "5-hour", "resets": AT_2150, "how": "reset"})
        self.assertIsNone(lw.after_job(self.runs, {"chat": "c1", "status": "failed"}, None, "claude", AT_2150 + 200))
        self.assertIsNone(self.rec().get("limit_wait"))
        with mock.patch.dict(os.environ, {"AI_TEST_PLAN_LIMIT": "60", "AI_QUIET": "1"}):
            self.assertIsNone(lw.test_limit({"status": "failed"}, None, {"test": True}))

    def test_no_reset_known(self):
        self.chat()
        job, result = hit("chatgpt")
        with mock.patch.object(lw, "find_reset", lambda *a, **k: None):
            w = lw.after_job(self.runs, job, result, "chatgpt", NOW)
        self.assertEqual(w["state"], "unknown")
        self.assertIn("can't tell when it resets", lw.summary(w))
        self.assertEqual(lw.for_page(w)["state"], "unknown")


class FakeChild:
    def __init__(self, code):
        self.code, self.pid = code, 4242

    def wait(self, timeout=None):
        return self.code


class RunJob(Temp):
    """Through ai.run_job's real end-of-run code, with a stand-in agent."""

    def run_one(self, engine="claude", result=None, billing="plan", code=1, reset=None):
        self.chat(engine=engine, billing=billing)
        job = {"folder": str(self.folder), "chat": "c1", "task": "Build the watch face", "prompt": "p",
               "model": {"claude": "claude-opus-5-5", "chatgpt": "gpt-6.1-sol", "gemini": "gemini-3.8-flash"}[engine],
               "engine": engine, "budget": 5, "mode": "device", "status": "running", "follow_up": True,
               "billing": billing, "started": NOW - 60}
        ai.write_job(self.folder, job)
        st = self.st

        def popen(cmd, **kw):
            (self.runs / f"{ai.run_key(self.folder)}.result").write_text(json.dumps(result))
            return FakeChild(code)
        st.enter_context(mock.patch.object(ai.subprocess, "Popen", popen))
        st.enter_context(mock.patch.object(ai, "take_begin", lambda *a, **k: None))
        st.enter_context(mock.patch.object(ai, "leftover_messages", lambda f: []))
        told = []
        st.enter_context(mock.patch.object(ai, "notify", lambda f, j: told.append(j.get("summary"))))
        st.enter_context(mock.patch.object(ai.remote, "notify_phone", lambda *a: None))
        st.enter_context(mock.patch.object(ai.sessions, "summarise", lambda *a, **k: ("It stopped at a limit", None)))
        st.enter_context(mock.patch.object(ai.search, "remember", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "move_chat", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "start_next_in_queue", lambda f: None))
        st.enter_context(mock.patch.object(ai.signal, "signal", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "loose_ends_at_end", lambda *a: None))
        st.enter_context(mock.patch.object(lw, "find_reset", lambda e, r, now=None: reset))
        import peers
        st.enter_context(mock.patch.object(peers, "release_all", lambda *a, **k: None))
        out = ai.run_job(self.folder)
        return out, told, self.rec().get("limit_wait")

    def test_claude_plan_limit_waits(self):
        out, told, w = self.run_one(result={"error": True, "error_kind": "success", "result": "",
                                            "limit_text": "You've hit your session limit · resets 9:50pm", "billing": "plan"},
                                    reset={"name": "5-hour", "resets": time.time() + 3600})
        self.assertEqual(out["status"], "failed")
        self.assertEqual((w["state"], w["engine"], w["name"]), ("waiting", "claude", "5-hour"))
        self.assertIn("carries on at", told[0])
        self.assertIn("when Claude's 5-hour limit resets", told[0])
        self.assertIn("⏳ Carries on at", ai.log_file(self.folder).read_text())

    def test_chatgpt_limit_waits(self):
        _, _, w = self.run_one("chatgpt", {"error": True, "error_kind": "plan_limit", "result": "ChatGPT stopped: usage limit"},
                               reset={"name": "Week", "resets": time.time() + 86400})
        self.assertEqual((w["state"], w["engine"]), ("waiting", "chatgpt"))

    def test_gemini_limit_waits(self):
        _, _, w = self.run_one("gemini", {"error": True, "error_kind": "plan_limit", "result": "Gemini stopped: quota"},
                               reset={"name": "5-hour", "resets": time.time() + 3600})
        self.assertEqual((w["state"], w["engine"]), ("waiting", "gemini"))

    def test_no_reset_time_no_wait(self):
        _, told, w = self.run_one("chatgpt", {"error": True, "error_kind": "plan_limit", "result": "usage limit"}, reset=None)
        self.assertEqual(w["state"], "unknown")
        self.assertIn("won't carry on by itself", told[0])

    def test_credits_job_never_waits(self):
        _, _, w = self.run_one(result={"error": True, "error_kind": "success", "result": "API Error: 500"}, billing="credits",
                               reset={"name": "5-hour", "resets": time.time() + 3600})
        self.assertIsNone(w)

    def test_a_done_job_clears_an_old_wait(self):
        chats.save(self.runs, {"id": "c1", "folder": str(self.folder), "limit_wait": {"state": "woke", "resets": NOW}})
        _, _, w = self.run_one(result={"result": "Done.", "cost": 0.1}, code=0)
        self.assertIsNone(w)

    def test_the_test_hook_needs_a_quiet_test_chat(self):
        os.environ["AI_TEST_PLAN_LIMIT"] = "90"
        _, _, w = self.run_one(result={"result": "Done.", "cost": 0.1}, code=0)
        self.assertIsNone(w)  # not AI_QUIET, not a test chat: his chats are never faked


class Ticker(Temp):
    def waiting(self, cid="c1", resets=AT_2150, **kw):
        self.chat(cid, limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": resets,
                                   "tries": 1, "set": NOW}, **kw)

    def test_due_after_the_reset_only(self):
        self.waiting()
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 30), [])
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), AT_2150 + lw.WAKE_AFTER)], ["c1"])
        self.assertEqual(lw.due(self.runs, {"c1"}, AT_2150 + 600), [])  # running: not now

    def test_one_wake_per_reset(self):
        self.waiting()
        self.assertIsNotNone(lw.take(self.runs, "c1", "reset", AT_2150 + 61))
        self.assertIsNone(lw.take(self.runs, "c1", "reset", AT_2150 + 62))
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 600), [])

    def test_archived_is_dropped(self):
        self.waiting(archived=True)
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 600), [])
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_moved_to_ai_cloud_is_dropped(self):
        self.waiting(moved={"at": NOW + 10})
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 600), [])
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_handed_on_after_the_wait_is_dropped(self):
        # the xhigh review: a takeover or Plan together's build left the old chat to carry on at the reset
        self.waiting(handed={"chat": "c2", "engine": "chatgpt", "at": NOW + 30})
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 600), [])
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_handed_on_before_the_wait_still_wakes(self):
        self.waiting(handed={"chat": "c2", "engine": "chatgpt", "at": NOW - 3600})  # an old hand-off, then a new wait
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), AT_2150 + 600)], ["c1"])

    def test_a_wake_much_too_late_stops_and_says_so(self):
        # the medium review: no cap on how late a wake could be (the Mac or ai cloud off for days)
        self.waiting()
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), AT_2150 + 11 * 3600)], ["c1"])
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + lw.LATE_MAX + 60), [])
        w = self.rec()["limit_wait"]
        self.assertEqual(w["state"], "gave_up")
        self.assertIn("Claude's 5-hour limit reset yesterday at 21:50, but ai wasn't running then", w["why"])
        self.assertEqual(lw.for_page(w)["state"], "gave_up")
        lw.cancel(self.runs, "c1")  # a retry due when ai stopped, ai back days later: not started either
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1,
                              "set": NOW, "retry_at": AT_2150 + 300, "refused": "busy"})
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 2 * 86400), [])
        self.assertEqual(self.rec()["limit_wait"]["state"], "gave_up")

    def woke_at(self, woke, how="reset", **kw):
        self.chat(limit_wait={"state": "woke", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1,
                              "set": NOW, "how": how, "woke": woke}, **kw)

    def test_a_start_that_never_came_is_tried_again(self):
        # both reviews: "woke" was never looked at again if _carryon died before the job began
        self.woke_at(AT_2150 + 61)
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 61 + 60), [])  # (it may still be starting)
        self.assertEqual(self.rec()["limit_wait"]["state"], "woke")
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 61 + lw.STALE_WOKE + 1), [])
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w["refused_how"]), ("waiting", "reset"))
        self.assertIn("never came", w["refused"])
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), w["retry_at"])], ["c1"])

    def test_a_carry_on_now_that_never_came_keeps_waiting_for_the_reset(self):
        self.woke_at(NOW + 60, how="now")
        lw.due(self.runs, set(), NOW + 60 + lw.STALE_WOKE + 1)
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w.get("retry_at"), w["refused_how"]), ("waiting", None, "now"))
        self.assertEqual(lw.due(self.runs, set(), AT_2150 - 60), [])
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), AT_2150 + lw.WAKE_AFTER)], ["c1"])

    def test_a_woke_whose_job_ran_is_dropped_not_started_twice(self):
        self.woke_at(AT_2150 + 61)
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 61 + lw.STALE_WOKE + 1, {"c1": AT_2150 + 62}), [])
        self.assertIsNone(self.rec().get("limit_wait"))
        self.woke_at(AT_2150 + 61, last={"started": AT_2150 + 63})
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 61 + lw.STALE_WOKE + 1), [])
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_a_woke_still_running_is_left_alone(self):
        self.woke_at(AT_2150 + 61)
        self.assertEqual(lw.due(self.runs, {"c1"}, AT_2150 + 3000), [])
        self.assertEqual(self.rec()["limit_wait"]["state"], "woke")

    def test_next_wake_is_noted_for_the_cloud_idle_stop(self):
        self.waiting()
        with mock.patch.object(lw.subprocess, "Popen", lambda cmd, **kw: None), \
                mock.patch.object(ai, "read_job_file", lambda f: None):
            lw.wake_due(ai, Path(ai.__file__).parent, now=NOW)
            f = self.runs.parent / "limit-wake"
            self.assertEqual(f.read_text().strip(), str(int(AT_2150 + lw.WAKE_AFTER)))
            lw.cancel(self.runs, "c1")
            lw.wake_due(ai, Path(ai.__file__).parent, now=NOW)
            self.assertFalse(f.exists())

    def test_on_ai_cloud_the_page_says_the_box_may_be_off(self):
        flag = self.d / "ai-idle-stop"
        flag.write_text("#!/bin/bash\n")
        w = {"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1}
        with mock.patch.object(lw, "BOX_FLAG", flag):
            self.assertEqual(lw.for_page(w, NOW)["box_off"], 30)
            self.assertNotIn("box_off", lw.for_page(w, AT_2150 - 600))  # due within its idle minutes: it stays on
        self.assertNotIn("box_off", lw.for_page(w, NOW))  # the Mac: no such note

    def spawned(self, test=False):
        self.waiting(**({"test": True} if test else {}))
        calls = []
        with mock.patch.object(lw.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw["env"]))), \
                mock.patch.object(ai, "read_job_file", lambda f: None):
            woke = lw.wake_due(ai, Path(ai.__file__).parent, now=AT_2150 + 61)
        return woke, calls

    def test_wake_spawns_carryon(self):
        woke, calls = self.spawned()
        self.assertEqual(woke, ["c1"])
        self.assertEqual(calls[0][0][-3:], ["_carryon", "c1", "reset"])
        self.assertNotIn("AI_QUIET", calls[0][1])
        self.assertEqual(self.rec()["limit_wait"]["state"], "woke")

    def test_test_chat_wakes_quietly(self):
        _, calls = self.spawned(test=True)
        self.assertEqual(calls[0][1].get("AI_QUIET"), "1")

    def test_server_ticker_calls_it(self):
        import inspect
        import remote
        self.assertIn('limitwait.wake_due(ai, code_dir, only_test=limit_tick != "all")', inspect.getsource(remote.serve))


class CarryOn(Temp):
    def woke(self, **kw):
        self.chat(limit_wait={"state": "woke", "engine": kw.pop("engine", "claude"), "name": "5-hour", "resets": AT_2150,
                              "tries": 1, "how": "reset", "woke": AT_2150 + 61}, **kw)

    def go(self, start=None, view=None):
        started = []

        def fake_start(folder, task, follow_up, opts, foreground, **kw):
            started.append({"task": task, "kw": kw, "opts": opts})
            if start:
                start()
        v = view if view is not None else {"chat": "c1", "kind": "ai", "folder": str(self.folder), "model": "claude-opus-5-5",
                                           "effort": "high", "status": "failed"}
        with mock.patch.object(ai, "start", fake_start), mock.patch.object(ai, "find_view", lambda c: v), \
                mock.patch.object(ai, "models", lambda: ["claude-opus-5-5"]):
            said = ai.carry_on_after_reset("c1", "reset")
        return said, started

    def test_starts_on_the_plan_with_the_note(self):
        self.woke()
        said, started = self.go()
        self.assertEqual(said, "woken")
        s = started[0]
        self.assertTrue(s["task"].startswith("(From ai, not from Rohit: Claude's 5-hour limit stopped your last turn"))
        self.assertEqual((s["kw"]["billing"], s["kw"]["internal"], s["kw"]["chat"]), ("plan", True, "c1"))
        self.assertEqual((s["opts"]["model"], s["opts"]["effort"]), ("claude-opus-5-5", "high"))

    def test_switched_to_credits_isnt_started(self):
        self.woke(billing="credits")
        said, started = self.go()
        self.assertEqual((said, started), ("credits", []))
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_gone_or_archived(self):
        self.woke()
        said, started = self.go(view={"chat": "c1", "kind": "ai", "folder": str(self.folder), "archived": True})
        self.assertEqual((said, started), ("gone", []))

    def test_cancelled_meanwhile_starts_nothing(self):
        self.chat()  # no wait any more (his message, Don't)
        said, started = self.go()
        self.assertEqual((said, started), ("gone", []))

    def test_refused_start_retries_then_stops(self):
        self.woke()

        def refuse():
            raise SystemExit("proj already has 3 chats working. Wait for one to finish.")
        with mock.patch.object(lw.time, "time", lambda: AT_2150 + 70):
            said, _ = self.go(start=refuse)
        self.assertEqual(said, "refused")
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w["retry_at"]), ("waiting", AT_2150 + 70 + lw.RETRY_EVERY))
        self.assertIn("3 chats working", lw.for_page(w)["refused"])
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), AT_2150 + 70 + lw.RETRY_EVERY)], ["c1"])
        lw.take(self.runs, "c1", "reset", AT_2150 + 3700)
        new = lw.start_failed(self.runs, "c1", "still busy", now=AT_2150 + lw.RETRY_FOR + 5)
        self.assertEqual(new["state"], "gave_up")
        self.assertIn("couldn't start this chat again for an hour", new["why"])

    def test_refused_carry_on_now_waits_for_the_reset_not_retried_early(self):
        # the xhigh review: a refused Carry on now was retried every 2 minutes before the reset, saying "it has reset now"
        self.chat(limit_wait={"state": "woke", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1,
                              "how": "now", "woke": NOW, "set": NOW - 60})

        def refuse():
            raise SystemExit("proj already has 3 chats working. Wait for one to finish.")
        with mock.patch.object(lw.time, "time", lambda: NOW + 5):
            said, _ = self.go(start=refuse)
        self.assertEqual(said, "refused")
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w.get("retry_at"), w["refused_how"], w["resets"]), ("waiting", None, "now", AT_2150))
        page = lw.for_page(w, NOW + 5)
        self.assertTrue(page["refused_now"])
        self.assertIn("3 chats working", page["refused"])
        self.assertEqual(lw.due(self.runs, set(), NOW + 5 + lw.RETRY_EVERY), [])  # not before the reset
        self.assertEqual([r["id"] for r in lw.due(self.runs, set(), AT_2150 + lw.WAKE_AFTER)], ["c1"])

    def test_a_start_failing_on_anything_else_goes_back_to_waiting(self):
        self.woke()

        def boom():
            raise RuntimeError("disk full")
        with mock.patch.object(lw.time, "time", lambda: AT_2150 + 70):
            said, _ = self.go(start=boom)
        self.assertEqual(said, "refused")
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w["retry_at"]), ("waiting", AT_2150 + 70 + lw.RETRY_EVERY))
        self.assertIn("RuntimeError: disk full", w["refused"])

    def test_already_working_goes_back_to_waiting(self):
        self.woke()
        with mock.patch.object(ai, "state_of", lambda v: "running"), mock.patch.object(lw.time, "time", lambda: AT_2150 + 70):
            said, started = self.go()
        self.assertEqual((said, started), ("running", []))
        self.assertEqual(self.rec()["limit_wait"]["state"], "waiting")

    def test_handed_on_isnt_started(self):
        self.woke(handed={"chat": "c2", "engine": "chatgpt", "at": AT_2150})
        said, started = self.go()
        self.assertEqual((said, started), ("gone", []))
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_woke_shows_on_the_page(self):
        w = {"state": "woke", "engine": "claude", "name": "5-hour", "resets": AT_2150, "how": "now"}
        self.assertEqual(lw.for_page(w)["state"], "woke")
        self.assertEqual(webapp._limit_wait({"limit_wait": w}, "failed")["how"], "now")
        self.assertIsNone(webapp._limit_wait({"limit_wait": w}, "running"))

    def test_carryon_entry(self):
        import inspect
        self.assertIn('argv[0] == "_carryon"', inspect.getsource(ai.main) if hasattr(ai, "main") else Path(ai.__file__).read_text())


class Cancelled(Temp):
    def waiting(self):
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1})

    def test_his_message_or_stop_or_archive_drops_it(self):
        self.waiting()
        with mock.patch("phonequeue.unpark", lambda *a: False):
            webapp.unpark(ai, {"chat": "c1"})  # (send(): his message, a card's answer, his Stop; archive)
        self.assertIsNone(self.rec().get("limit_wait"))
        self.assertEqual(lw.due(self.runs, set(), AT_2150 + 600), [])

    def view(self):
        return {"chat": "c1", "kind": "ai", "folder": str(self.folder), "status": "failed", "billing": "plan",
                "model": "claude-opus-5-5", "effort": "high"}

    def calm(self):
        st = ExitStack()
        st.enter_context(mock.patch("phonequeue.unpark", lambda *a: False))
        import remote
        st.enter_context(mock.patch.object(remote, "clear_push", lambda *a, **k: None))
        return st

    def test_his_message_through_send_drops_it(self):
        self.waiting()
        with self.calm(), mock.patch.object(ai, "start", lambda *a, **k: {"chat": "c1"}), \
                mock.patch.object(ai, "models", lambda: ["claude-opus-5-5"]), mock.patch.object(webapp, "pricey", lambda *a, **k: None):
            code, _ = webapp.send(ai, self.view(), {"text": "Carry on with the glow"})
        self.assertEqual(code, 200)
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_stop_through_send_drops_it(self):
        self.waiting()
        with self.calm():
            code, reply = webapp.send(ai, self.view(), {"mode": "stop"})
        self.assertEqual((code, reply["msg"]), (200, "Nothing is running in this chat."))
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_archive_endpoint_drops_it(self):
        self.waiting()
        with self.calm(), mock.patch.object(ai, "find_view", lambda c: self.view()), \
                mock.patch.object(ai, "state_of", lambda v: "failed"):
            code, body, _ = webapp.post(ai, "/api/chat/c1/archive", {"on": True}, lambda s: None)
        self.assertEqual(code, 200, body)
        self.assertIsNone(self.rec().get("limit_wait"))
        self.assertTrue(self.rec().get("archived"))

    def handing(self):
        st = self.calm()
        import team
        st.enter_context(mock.patch.object(team, "mate_engine", lambda *a: "chatgpt"))
        st.enter_context(mock.patch.object(team, "partner_choice", lambda *a: {"model": "gpt-6.1-sol", "effort": "high"}))
        st.enter_context(mock.patch.object(ai, "start", lambda *a, **k: {"chat": "c2"}))
        st.enter_context(mock.patch.object(ai, "models", lambda: ["claude-opus-5-5", "gpt-6.1-sol"]))
        st.enter_context(mock.patch.object(ai, "efforts_for", lambda m: ["high"]))
        st.enter_context(mock.patch.object(ai, "state_of", lambda v: "failed"))
        chats.save(self.runs, {"id": "c2", "folder": str(self.folder), "kind": "ai"})
        return st

    def test_takeover_drops_the_old_chats_wait(self):
        self.waiting()
        with self.handing():
            code, reply = webapp.takeover(ai, self.view(), {"alone": True})
        self.assertEqual(code, 200, reply)
        self.assertEqual(self.rec()["handed"]["chat"], "c2")
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_plan_together_build_drops_the_old_chats_wait(self):
        self.waiting()
        with self.handing():
            code, reply = webapp.handoff(ai, self.view(), {"text": "1. Build it", "title": "the glow"})
        self.assertEqual(code, 200, reply)
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_start_drops_it_for_his_own_follow_up_only(self):
        src = Path(ai.__file__).read_text()
        block = src[src.index("    def his_run_began() -> None:"):]
        self.assertIn("if not his_follow_up:", block[:900])
        self.assertIn("limitwait.cancel(RUNS, chat", block[:1200])
        # run for real, in the terminal and not: TerminalRun


class Page(Temp):
    def waiting(self):
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1})

    def view(self):
        return {"chat": "c1", "kind": "ai", "folder": str(self.folder), "status": "failed"}

    def test_dont_drops_the_wait(self):
        self.waiting()
        code, reply = webapp.limit_wait_action(ai, self.view(), "cancel")
        self.assertEqual((code, reply["msg"]), (200, "It won't carry on by itself."))
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_carry_on_now(self):
        # (the reset must still be ahead: a fixed 21:50 failed after 21:50 on the day it was written)
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour",
                              "resets": time.time() + 3600, "tries": 1})
        calls = []
        with mock.patch.object(lw.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd)), \
                mock.patch.object(ai, "state_of", lambda v: "failed"):
            code, reply = webapp.limit_wait_action(ai, self.view(), "now")
            again = webapp.limit_wait_action(ai, self.view(), "now")
        self.assertEqual(code, 200)
        self.assertEqual(calls[0][-3:], ["_carryon", "c1", "now"])
        self.assertEqual((self.rec()["limit_wait"]["state"], self.rec()["limit_wait"]["how"]), ("woke", "now"))
        self.assertEqual(again[0], 409)  # a second tap starts nothing more
        self.assertEqual(len(calls), 1)
        self.assertIn("may still be in force", lw.note(self.rec()["limit_wait"], "now"))

    def test_payload(self):
        w = {"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 2}
        self.assertEqual(webapp._limit_wait({"limit_wait": w}, "failed"),
                         {"state": "waiting", "what": "Claude's 5-hour limit", "engine": "claude", "resets": AT_2150,
                          "tries": 2, "refused": "", "retry_at": None, "refused_now": False, "soon": False})
        self.assertIsNone(webapp._limit_wait({"limit_wait": w}, "running"))
        # "woke" (its start under way) is shown now too, not hidden (the reviews 2026-11-24): CarryOn.test_woke_shows_on_the_page

    def test_view_carries_it(self):
        self.waiting()
        v = next(x for x in ai._build_views(include_archived=True) if x.get("chat") == "c1")
        self.assertEqual(v["limit_wait"]["state"], "waiting")


class HisZone(Temp):
    """The times the notification and the log say are in his zone (the one his page last sent), not the server's:
    ai cloud runs on UTC (both reviews 2026-11-24)."""

    def test_summary_uses_his_saved_zone(self):
        from zoneinfo import ZoneInfo
        zf = self.d / "zone"
        zf.write_text("Asia/Kolkata\n")
        with mock.patch.object(lw, "ZONE_FILE", zf):
            got = lw.summary({"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150}, NOW)
        k = ZoneInfo("Asia/Kolkata")
        at, today = datetime.datetime.fromtimestamp(AT_2150, k), datetime.datetime.fromtimestamp(NOW, k).date()
        want = at.strftime("%H:%M") if at.date() == today else f"tomorrow {at.strftime('%H:%M')}"
        self.assertEqual(got, f"carries on at {want}, when Claude's 5-hour limit resets")
        self.assertNotIn("21:50", got)

    def test_no_saved_zone_is_this_machines_clock(self):
        self.assertEqual(lw.clock(AT_2150, NOW), "21:50")
        self.assertEqual(lw.clock(AT_2150 - 86400, NOW), "yesterday 21:50")  # (the late wake's note)
        self.assertEqual(lw.clock(AT_2150 - 3 * 86400, NOW), "Sat 21:50")

    def test_the_server_keeps_the_zone_the_page_sends(self):
        import remote
        zf = self.d / "cfg" / "zone"
        with mock.patch.object(lw, "ZONE_FILE", zf), mock.patch.object(remote, "_zone_noted", [""]):
            remote.note_zone({"X-Ai-Zone": "Europe/London"})
            self.assertEqual(zf.read_text().strip(), "Europe/London")
            for bad in ("../../etc/passwd", "Not/A_Real_Zone_Here", "x" * 80, ""):
                remote.note_zone({"X-Ai-Zone": bad})
            self.assertEqual(zf.read_text().strip(), "Europe/London")
        src = inspect.getsource(remote.serve)
        self.assertIn("note_zone(self.headers)", src)

    def test_the_page_sends_its_zone(self):
        page = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn('"X-Ai-Zone": ZONE', page)


class LimitWords(unittest.TestCase):
    """Which failures count as a plan limit, and which words of the job set the wake."""

    def test_chatgpt_words_alone_are_not_a_plan_limit(self):
        # both reviews: a ChatGPT failure matching only "rate limit|usage limit|limit reached" became plan_limit
        import codex_agent
        self.assertEqual(codex_agent.limit_kind(None, "Rate limit reached for requests", False), (True, None))
        self.assertEqual(codex_agent.limit_kind("serverError", "limit reached", False), (True, "serverError"))
        self.assertEqual(codex_agent.limit_kind("usageLimitExceeded", "You've hit your usage limit", False),
                         (True, "usageLimitExceeded"))
        self.assertEqual(codex_agent.limit_kind(None, "boom", False), (False, None))
        # Gemini: agy has no error kinds, its words or its /usage reading say it
        self.assertEqual(codex_agent.limit_kind(None, "RESOURCE_EXHAUSTED: quota", True), (True, "usageLimitExceeded"))
        self.assertEqual(codex_agent.limit_kind(None, "boom", True, "resets at 21:50"), (True, "usageLimitExceeded"))
        self.assertEqual(codex_agent.limit_kind(None, "boom", True), (False, None))
        src = inspect.getsource(codex_agent.run)
        self.assertIn('limit_kind(st["error_kind"], reason, gemini, st.get("gem_reset"))', src)
        self.assertNotIn('else "usageLimitExceeded"', src)

    def test_the_agents_answer_doesnt_set_the_wake(self):
        # the xhigh review: find_reset read the answer too, and its "try again in 2 hours" beat "resets 9:50pm"
        import plan
        result = {"limit_text": "You've hit your session limit · resets 9:50pm",
                  "result": "The emulator said try again in 2 hours, so I paused."}
        with mock.patch.object(plan, "real", lambda wait=3: {"good": []}):
            self.assertEqual(lw.find_reset("claude", result, NOW), {"name": "5-hour", "resets": AT_2150})

    def test_claudes_limit_words_leave_out_its_answer(self):
        import agent
        got = agent.plan_limit_text("Done. The API said try again in 2 hours.",
                                    ["You've hit your session limit · resets 9:50pm"])
        self.assertEqual(got, "You've hit your session limit · resets 9:50pm")
        self.assertEqual(agent.plan_limit_text("Claude AI usage limit reached|1754089200", []),
                         "Claude AI usage limit reached|1754089200")
        self.assertIsNone(agent.plan_limit_text("all good", None))
        self.assertIn("limit_text = plan_limit_text(final.result, final.errors)", inspect.getsource(agent.run))


class InTheChat(unittest.TestCase):
    """ai's note that starts the chat again is drawn as a note, never as a message of his."""

    def items(self, note):
        lines = [{"type": "user", "timestamp": "2026-11-24T14:00:00Z", "message": {"role": "user", "content": "Soften the glow."}},
                 {"type": "assistant", "timestamp": "2026-11-24T14:00:05Z",
                  "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "You've hit your session limit"}]}},
                 {"type": "user", "timestamp": "2026-11-24T19:01:00Z", "message": {"role": "user", "content": note}},
                 {"type": "assistant", "timestamp": "2026-11-24T19:01:09Z",
                  "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "Carrying on."}]}}]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            with mock.patch.object(chats, "session_file", return_value=f):
                return chats.transcript("s", 50, live={}, rich=True)[0]

    def test_reset_note_is_a_note(self):
        got = self.items(lw.note({"engine": "claude", "name": "5-hour", "resets": AT_2150}))
        self.assertIn(("note", "⏳ Claude's 5-hour limit reset: ai carried on by itself"), got)
        self.assertEqual([t for k, t in got if k == "you"], ["Soften the glow."])

    def test_carry_on_now_note(self):
        got = self.items(lw.note({"engine": "chatgpt", "name": "Week", "resets": AT_2150}, "now"))
        self.assertIn(("note", "⏳ You tapped Carry on now: ChatGPT's weekly limit may still be in force"), got)


# ---------- the second review of the branch (review2-carry-on: [0]-[12]); each test fails on 542a682 ----------

class LongJobs(Temp):
    """[0] A woken job that works for hours and then hits a new limit is a new wait, not "still hit at the reset"."""

    R = {"name": "5-hour", "resets": AT_2150}

    def test_a_long_woken_job_that_hits_a_new_limit_waits_afresh(self):
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        t = AT_2150 + 61
        for n in range(3):  # three long autonomous stretches, each ended by the next 5-hour limit 4 hours in
            self.assertIsNotNone(lw.take(self.runs, "c1", "reset", t))
            nxt = {"name": "5-hour", "resets": t + 5 * 3600}
            w = lw.after_job(self.runs, job, result, "claude", t + 4 * 3600, reset=nxt)
            self.assertEqual((w["state"], w["tries"]), ("waiting", 1), n)
            self.assertNotIn("soon_n", w)
            self.assertEqual(lw.for_page(w, t + 4 * 3600)["tries"], 1)  # (no "this is the last wait")
            t = nxt["resets"] + 61

    def test_hit_again_right_after_the_wake_still_counts(self):
        self.chat()
        job, result = hit()
        lw.after_job(self.runs, job, result, "claude", NOW, reset=self.R)
        lw.take(self.runs, "c1", "reset", AT_2150 + 61)
        later = {"name": "5-hour", "resets": AT_2150 + 5 * 3600}
        w = lw.after_job(self.runs, job, result, "claude", AT_2150 + 61 + lw.REHIT_WITHIN - 5, reset=later)
        self.assertEqual((w["state"], w["tries"]), ("waiting", 2))

    def test_a_long_carry_on_now_job_starts_a_fresh_count_too(self):
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 2,
                              "set": NOW})
        lw.take(self.runs, "c1", "now", NOW + 60)
        job, result = hit()
        w = lw.after_job(self.runs, job, result, "claude", NOW + 60 + 3 * 3600,
                         reset={"name": "Week", "resets": NOW + 3 * 86400})
        self.assertEqual((w["state"], w["tries"], w["name"]), ("waiting", 1, "Week"))


class ModelLimits(unittest.TestCase):
    """[1] Claude Code 2.1.330's own limit messages (its "You've hit your ${name}" with the names in its binary) are a
    plan limit through agent.plan_limit_text, and one model's weekly limit is named so; its spend limits aren't."""

    def test_every_plan_limit_message_is_taken(self):
        import agent
        cases = {
            "You've hit your Opus limit · resets Nov 27, 9am (America/New_York)": "Week · Opus",
            "You've hit your Sonnet limit · resets Nov 27, 9am": "Week · Sonnet",
            "You've hit your Fable limit · resets Nov 28, 10am · progress saved": "Week · Fable",
            "Fable limit reached · continuing on Opus 5.5 uses usage credits · Claude stopped here": "Week · Fable",
            "You've hit your 5-hour limit · resets 9:50pm (Europe/London) · progress saved": "5-hour",
            "5-hour limit reached ∙ resets 3pm": "5-hour",
            "You've hit your weekly limit · resets Nov 27, 9am": "Week",
            "You've hit your session limit · resets 9:50pm": "5-hour",
            "You've hit your limit · resets 9:50pm": "",
        }
        for text, name in cases.items():
            got = agent.plan_limit_text("", [text])
            self.assertEqual(got, text, text)
            self.assertEqual(lw.name_from_text(got), name, text)
        got = lw.claude_reset([], "You've hit your Opus limit · resets Nov 27, 9am", NOW)
        self.assertEqual(got, {"name": "Week · Opus", "resets": datetime.datetime(2026, 11, 27, 9, 0).timestamp()})
        self.assertEqual(lw.limit_words({"engine": "claude", "name": got["name"]}), "Claude's weekly Opus limit")

    def test_spend_and_credit_limits_are_not_the_plans(self):
        import agent
        for text in ("You've hit your monthly spend limit · /usage-credits to raise it",
                     "You've hit your channel's monthly spend limit.", "You've hit your usage credit limit",
                     "You've hit your fast limit · resets in 3m"):
            self.assertIsNone(agent.plan_limit_text("", [text]), text)


class CodexWords(unittest.TestCase):
    """[2] Codex 0.167's own wording ("or try again at 9:32 PM.", "Try again at Nov 25th, 2026 3:14 PM."), local time."""

    def test_try_again_at_today(self):
        text = ("You've hit your usage limit. Upgrade to Plus to continue using Codex (https://chatgpt.com/explore/plus), "
                "or try again at 9:32 PM.")
        self.assertEqual(lw.codex_reset({}, text, NOW), {"name": "plan", "resets": datetime.datetime(2026, 11, 24, 21, 32).timestamp()})

    def test_try_again_at_a_date(self):
        text = ("You've hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits or try "
                "again at Nov 25th, 2026 3:14 PM.")
        self.assertEqual(lw.codex_reset({}, text, NOW)["resets"], datetime.datetime(2026, 11, 25, 15, 14).timestamp())
        model = "You've hit your usage limit for gpt-6.1-sol. Switch to another model now, or try again at Dec 1st, 2026 1:02 AM."
        self.assertEqual(lw.codex_reset({}, model, NOW)["resets"], datetime.datetime(2026, 12, 1, 1, 2).timestamp())

    def test_a_time_just_passed_looks_again_soon_never_tomorrow(self):
        text = "You've hit your usage limit. Try again at 5:30 PM."
        got = lw.codex_reset({}, text, NOW)  # 18:00: half an hour after it
        self.assertEqual((got["resets"], got["soon"]), (NOW + lw.SOON, datetime.datetime(2026, 11, 24, 17, 30).timestamp()))
        self.assertIsNone(lw.codex_reset({}, "You've hit your usage limit. Try again at 9:00 AM.", NOW))  # 9 h ago: stale

    def test_the_snapshot_still_comes_first(self):
        snap = {"primary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": NOW + 86400}}
        self.assertEqual(lw.codex_reset(snap, "You've hit your usage limit. Try again at 9:32 PM.", NOW),
                         {"name": "Week", "resets": NOW + 86400})


class OnlyHisServer(Temp):
    """[3] [8] Only his real server's ticker starts chats at a reset (as the phone queue and idle compaction): a quiet or
    other-port copy sharing his state would run its own ai.py on his chat. [7] A pending wait keeps the server up."""

    def waiting(self, cid, **kw):
        self.chat(cid, limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150,
                                   "tries": 1, "set": NOW}, **kw)

    def test_which_servers_tick(self):
        self.assertEqual(lw.tick_scope(True), "all")
        self.assertIsNone(lw.tick_scope(False))  # a loopback copy, or a quiet server
        with mock.patch.dict(os.environ, {"AI_QUIET": "1"}):
            self.assertIsNone(lw.tick_scope(False))
        with mock.patch.dict(os.environ, {"AI_QUIET": "1", "AI_TEST_PLAN_LIMIT": "60"}):
            self.assertEqual(lw.tick_scope(False), "test")  # the real-run tests: test chats alone
        with mock.patch.dict(os.environ, {"AI_TEST_PLAN_LIMIT": "60"}):
            self.assertIsNone(lw.tick_scope(False))  # never without AI_QUIET

    def test_a_test_server_wakes_only_test_chats_and_writes_no_limit_wake(self):
        self.waiting("his")
        self.waiting("t1", test=True)
        calls = []
        with mock.patch.object(lw.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd)), \
                mock.patch.object(ai, "read_job_file", lambda f: None):
            woke = lw.wake_due(ai, Path(ai.__file__).parent, now=AT_2150 + 61, only_test=True)
        self.assertEqual(woke, ["t1"])
        self.assertEqual(self.rec("his")["limit_wait"]["state"], "waiting")
        self.assertFalse((self.runs.parent / "limit-wake").exists())

    def test_the_server_gates_its_ticker_like_the_phone_queue(self):
        import remote
        src = inspect.getsource(remote.serve)
        self.assertIn("real_server = phonequeue.should_tick(PORT, REAL_PORT)", src)
        self.assertIn("limit_tick = limitwait.tick_scope(real_server)", src)
        tick = src[src.index("if limit_tick:  # a chat a plan limit stopped"):]
        self.assertLess(tick.index("if limit_tick:"), tick.index("limitwait.wake_due("))

    def test_carry_on_now_from_a_test_copy_leaves_his_chat_alone(self):
        import remote
        self.waiting("c1")
        calls = []
        with mock.patch.object(remote, "PORT", remote.REAL_PORT + 1), \
                mock.patch.object(lw.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd)), \
                mock.patch.object(ai, "state_of", lambda v: "failed"):
            code, reply = webapp.limit_wait_action(ai, {"chat": "c1", "kind": "ai", "folder": str(self.folder)}, "now")
        self.assertEqual((code, calls), (409, []))
        self.assertIn("test copy", reply["msg"])
        self.assertEqual(self.rec()["limit_wait"]["state"], "waiting")

    def test_a_pending_wait_keeps_the_server_from_quitting(self):
        self.waiting("c1")
        with mock.patch.object(lw.subprocess, "Popen", lambda cmd, **kw: None), \
                mock.patch.object(ai, "read_job_file", lambda f: None):
            lw.wake_due(ai, Path(ai.__file__).parent, now=NOW)
            self.assertTrue(lw.pending())
            lw.cancel(self.runs, "c1")
            lw.wake_due(ai, Path(ai.__file__).parent, now=NOW)
            self.assertFalse(lw.pending())
        import remote
        src = inspect.getsource(remote.serve)
        quit_check = src[src.index("busy = any(ai.running(ai.read_job_file(f))"):src.index('print("idle for two hours: quitting"')]
        self.assertIn('if not busy and limit_tick == "all":', quit_check)
        self.assertIn("busy = limitwait.pending()", quit_check)


class TerminalRun(Temp):
    """[4] His own follow-up in the terminal (ai.start foreground) drops the wait as one from the page does."""

    def test_a_terminal_follow_up_drops_the_wait(self):
        self.chat(billing="credits", limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour",
                                                 "resets": AT_2150, "tries": 1, "set": NOW})
        ran, cleared = [], []
        import peers
        with mock.patch.object(ai, "run_job", lambda folder, foreground=False, in_chat=False: ran.append(foreground) or {}), \
                mock.patch.object(ai, "pull_first", lambda f: ""), mock.patch.object(ai, "models", lambda: ["claude-opus-5-5"]), \
                mock.patch.object(peers, "wake_clear", lambda chat, runs: cleared.append(chat)), \
                mock.patch.object(ai, "PHONE", ""):
            ai.start(self.folder, "Carry on with the glow", True, {"model": "claude-opus-5-5", "effort": "high", "budget": 5,
                     "mode": "device"}, foreground=True, chat="c1")
        self.assertEqual(ran, [True])
        self.assertIsNone(self.rec().get("limit_wait"))
        self.assertEqual(cleared, ["c1"])

    def test_ais_own_terminal_follow_up_keeps_it(self):
        self.chat(billing="credits", limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour",
                                                 "resets": AT_2150, "tries": 1, "set": NOW})
        with mock.patch.object(ai, "run_job", lambda folder, foreground=False, in_chat=False: {}), \
                mock.patch.object(ai, "pull_first", lambda f: ""), mock.patch.object(ai, "PHONE", ""):
            ai.start(self.folder, "(From ai: a note)", True, {"model": "claude-opus-5-5", "effort": "high", "budget": 5,
                     "mode": "device"}, foreground=True, chat="c1", internal=True)
        self.assertEqual(self.rec()["limit_wait"]["state"], "waiting")


class CarryOnNowSays(Temp):
    """[5] [11] Every way Carry on now can't start the chat says so; after the reset it says it has reset and counts."""

    def waiting(self, **kw):
        w = {"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1, "set": NOW, **kw}
        self.chat(limit_wait=w)

    def tap(self, popen=None, now=None, billing=None):
        calls = []
        if billing:
            chats.update(self.runs, "c1", billing=billing)

        def fake(cmd, **kw):
            calls.append(cmd)
            if popen:
                popen()
        with ExitStack() as st:
            st.enter_context(mock.patch.object(lw.subprocess, "Popen", fake))
            st.enter_context(mock.patch.object(ai, "state_of", lambda v: "failed"))
            if now:
                st.enter_context(mock.patch.object(lw.time, "time", lambda: now))
            code, reply = webapp.limit_wait_action(ai, {"chat": "c1", "kind": "ai", "folder": str(self.folder)}, "now")
        return code, reply, calls

    def test_on_credits_it_says_so_and_starts_nothing(self):
        self.waiting()
        code, reply, calls = self.tap(billing="credits")
        self.assertEqual((code, calls), (409, []))
        self.assertIn("API credits now", reply["msg"])
        self.assertIsNone(self.rec().get("limit_wait"))  # (as the carry-on itself would: never on credits by itself)

    def test_a_process_that_doesnt_start_says_why(self):
        self.waiting()

        def boom():
            raise OSError("Resource temporarily unavailable")
        code, reply, _ = self.tap(popen=boom, now=NOW + 5)
        self.assertEqual(code, 500)
        self.assertIn("couldn't start it: its process didn't start (Resource temporarily unavailable)", reply["msg"])
        self.assertIn("It still carries on at the reset", reply["msg"])
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w["refused_how"]), ("waiting", "now"))

    def test_a_lost_race_says_already_carrying_on(self):
        self.waiting()
        with mock.patch.object(lw, "take", lambda *a, **k: None):
            code, reply, calls = self.tap()
        self.assertEqual((code, reply["msg"], calls), (409, "It's already carrying on.", []))

    def test_after_the_reset_it_has_reset_and_counts(self):
        self.waiting(retry_at=AT_2150 + 300, refused="busy", refused_how="reset")
        code, reply, calls = self.tap(now=AT_2150 + 200)
        self.assertEqual(code, 200)
        self.assertEqual(calls[0][-1], "reset")
        w = self.rec()["limit_wait"]
        self.assertEqual((w["state"], w["how"]), ("woke", "reset"))
        self.assertIn("it has reset now", lw.note(w, w["how"]))
        job, result = hit()  # hit again at once: that reset counts
        got = lw.after_job(self.runs, job, result, "claude", AT_2150 + 260, reset={"name": "5-hour", "resets": AT_2150 + 5 * 3600})
        self.assertEqual(got["tries"], 2)

    def test_before_the_reset_it_may_still_be_in_force(self):
        self.waiting()
        code, reply, calls = self.tap(now=NOW + 5)
        self.assertEqual((code, calls[0][-1]), (200, "now"))
        self.assertIn("If the limit is still in force it waits for the reset again", reply["msg"])
        self.assertIn("may still be in force", lw.note(self.rec()["limit_wait"], "now"))
        self.assertEqual(lw.tap_how({"resets": AT_2150, "soon_n": 1}, NOW), "reset")  # a "still in force" look: passed


class Races(Temp):
    """[10] His Don't (or message, archive) between a read and a write is never undone by a new wait."""

    def test_a_refused_start_never_brings_back_a_cancelled_wait(self):
        import threading
        self.chat(limit_wait={"state": "woke", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1,
                              "how": "reset", "woke": AT_2150 + 61, "set": NOW})
        real_load, loaded = chats.load, threading.Event()

        def slow_load(runs, cid):
            got = real_load(runs, cid)
            if threading.current_thread().name == "refused" and not loaded.is_set():
                loaded.set()
                time.sleep(0.4)  # his Don't lands now, between start_failed's read and its write
            return got
        with mock.patch.object(chats, "load", slow_load):
            t = threading.Thread(target=lw.start_failed, args=(self.runs, "c1", "lanes busy", AT_2150 + 70), name="refused")
            t.start()
            loaded.wait(5)
            lw.cancel(self.runs, "c1")
            t.join(5)
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_the_tickers_writes_leave_a_wait_changed_since_it_read_it(self):
        self.chat(limit_wait={"state": "waiting", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1,
                              "set": NOW})
        stale = chats.all_records(self.runs)
        lw.cancel(self.runs, "c1")  # his Don't after the ticker read the records
        with mock.patch.object(chats, "all_records", lambda runs: stale):
            lw.due(self.runs, set(), AT_2150 + lw.LATE_MAX + 60)  # (would say it stopped: ai wasn't running then)
        self.assertIsNone(self.rec().get("limit_wait"))


class Steering(Temp):
    """[12] A message that only steers a running woken job keeps the wait's count; the job's own ending updates it."""

    def woke(self):
        self.chat(limit_wait={"state": "woke", "engine": "claude", "name": "5-hour", "resets": AT_2150, "tries": 1,
                              "how": "reset", "woke": AT_2150 + 61, "set": NOW})

    def test_a_steer_to_the_running_job_keeps_the_wait(self):
        self.woke()
        with mock.patch("phonequeue.unpark", lambda *a: False), \
                mock.patch.object(ai, "running_lane_of_chat", lambda folder, chat: folder):
            webapp.unpark(ai, {"chat": "c1", "folder": str(self.folder)})
        self.assertEqual(self.rec()["limit_wait"]["state"], "woke")
        job, result = hit()  # the woken job then hits it again at once: the second reset waited for
        w = lw.after_job(self.runs, job, result, "claude", AT_2150 + 120, reset={"name": "5-hour", "resets": AT_2150 + 5 * 3600})
        self.assertEqual(w["tries"], 2)

    def test_with_nothing_running_his_message_still_drops_it(self):
        self.woke()
        with mock.patch("phonequeue.unpark", lambda *a: False), \
                mock.patch.object(ai, "running_lane_of_chat", lambda folder, chat: None):
            webapp.unpark(ai, {"chat": "c1", "folder": str(self.folder)})
        self.assertIsNone(self.rec().get("limit_wait"))

    def test_a_hand_on_drops_it_even_while_running(self):
        self.woke()
        with mock.patch.object(ai, "running_lane_of_chat", lambda folder, chat: folder):
            webapp.drop_limit_wait(ai, {"chat": "c1", "folder": str(self.folder)})
        self.assertIsNone(self.rec().get("limit_wait"))


class OneLine(unittest.TestCase):
    """[6] The engines' own lines make no promise: ai's ⏳ line after the job is the one place that says whether it
    carries on by itself (a terminal run, a compaction or a reset it can't tell gets none)."""

    def test_no_promise_in_the_engines_lines(self):
        import agent
        import codex_agent
        for mod in (agent, codex_agent):
            src = inspect.getsource(mod.run)
            self.assertNotIn("carries this chat on by itself", src, mod.__name__)
        self.assertIn("or wait for the plan to reset", inspect.getsource(agent.run))
        src = inspect.getsource(ai.run_job)
        self.assertIn('lf.write(f"  ⏳ {limitwait.summary(limit_wait)', src)


if __name__ == "__main__":
    unittest.main()
