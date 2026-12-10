"""A plan limit hands the work to the teammate (Rohit, 2026-11-25: "Gemini quota done .. when this happens
thinking we should automatically give it to teammate"). In «Dock backgrounds» agy's "⚠ Individual quota reached ...
Resets in 2h31m40s." came back as Gemini's answer three times: ai reminded it to answer him and called the job done, so
nothing waited for the reset and nothing handed the work on. Now that message is Gemini's plan limit, and the chat's
teammate engine, set up and with room, carries the work on in a new chat: at once with Team on (limit_handover), from
the limit note's "Hand to …" with Team off. Every test works in a temp runs folder (never ~/.config/claude-agent).
Run: .venv/bin/python -m unittest tests.test_limit_handover -v   (from the claude-agent folder)"""

import asyncio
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
import agy_server  # noqa: E402
import ai  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402
import limitwait as lw  # noqa: E402
import settings  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
QUOTA = "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 2h31m40s."


class GeminiQuota(unittest.TestCase):
    def test_agys_quota_message_is_a_failed_turn(self):
        self.assertTrue(agy_server.quota_error(QUOTA))
        for t in ["Your quota is reached when many requests come in, which explains the 429s in the log.",  # its answer
                  "⚠ Note: your Firestore quota exceeded yesterday; I added backoff to the writer.",  # (the review)
                  "⚠ The build failed: Gradle couldn't find the SDK.",  # a warning of its own, no quota
                  "⚠ quota reached " + "x" * 700]:  # too long for agy's one-line message
            self.assertFalse(agy_server.quota_error(t), t)

    def test_the_bridge_turns_it_into_an_error_not_an_answer(self):
        srv = agy_server.AgyServer.__new__(agy_server.AgyServer)
        sent = []

        async def emit(method, params):
            sent.append((method, params))
        srv._emit, srv.msg = emit, {"id": "m1", "text": QUOTA}
        asyncio.run(srv._flush_message())
        self.assertEqual(sent, [])  # never shown as Gemini's answer
        self.assertEqual(srv.api_error, QUOTA)

    def test_it_is_saved_as_the_plan_limit_with_its_words(self):
        words = agy_server.api_error_words(QUOTA)
        self.assertTrue(words.startswith("Gemini's plan limit: Individual quota reached"))
        self.assertEqual(codex_agent.limit_kind(None, words, True), (True, "usageLimitExceeded"))
        self.assertIn('"plan_limit" if failed and st["error_kind"] in', (ROOT / "codex_agent.py").read_text())

    def test_its_reset_from_resets_in(self):
        now = time.time()
        got = lw.codex_reset({}, agy_server.api_error_words(QUOTA), now, gemini=True)
        self.assertAlmostEqual(got["resets"] - now, 2 * 3600 + 31 * 60 + 40 + 60, delta=61)  # never before it
        snap = {"secondary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": now + 600}}
        self.assertEqual(lw.codex_reset(snap, QUOTA, now, gemini=True), {"name": "5-hour", "resets": now + 600})  # numbers first
        self.assertIsNone(lw.codex_reset({}, "Gemini said: try again at 9:32 PM", now, gemini=True))  # other words: not Gemini's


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
        self.full = set()  # the engines at a limit
        self.off = set()  # the engines not set up
        self.st.enter_context(mock.patch.object(lw, "room", lambda e, now=None: e not in self.full))
        self.st.enter_context(mock.patch.object(ai, "engine_unavailable", lambda e: "signed out" if e in self.off else ""))

    def tearDown(self):
        self.st.close()

    def chat(self, cid="c1", **kw):
        rec = {"id": cid, "folder": str(self.folder), "kind": "ai", "session": "s1", "billing": "plan", "last": {},
               "engine": "gemini", **kw}
        chats.save(self.runs, rec)
        return rec

    def rec(self, cid="c1"):
        return chats.load(self.runs, cid) or {}


class WhoTakesOver(Temp):
    def test_the_teammates_engine_when_it_has_room(self):
        self.chat()
        team.set_chat_mate(self.runs, "c1", "claude", "claude-opus-5-5", "high", "gemini")
        self.assertEqual(lw.hand_to(self.runs, "c1", "gemini"), "claude")

    def test_none_when_it_is_full_or_not_set_up(self):
        self.chat()
        team.set_chat_mate(self.runs, "c1", "claude", "claude-opus-5-5", "high", "gemini")
        self.full.add("claude")
        self.assertIsNone(lw.hand_to(self.runs, "c1", "gemini"))
        self.full.clear()
        self.off.add("claude")
        self.assertIsNone(lw.hand_to(self.runs, "c1", "gemini"))

    def test_the_page_offers_it(self):
        w = {"state": "waiting", "engine": "gemini", "name": "5-hour", "resets": time.time() + 3600, "hand_to": "claude"}
        self.assertEqual(lw.for_page(w)["hand_to"], "claude")
        self.assertNotIn("hand_to", lw.for_page({**w, "hand_to": None}))

    def test_room_reads_kept_numbers_only_never_asks_agy(self):
        src = (ROOT / "limitwait.py").read_text()
        block = src[src.index("def room("):src.index("def hand_to(")]
        self.assertIn("agy_server.USAGE_FILE.read_text()", block)
        self.assertNotIn("agy_server.usage(", block)


class FakeChild:
    def __init__(self, code):
        self.code, self.pid = code, 4242

    def wait(self, timeout=None):
        return self.code


class AtTheEnd(Temp):
    """Through ai.run_job's real end-of-run code, with a stand-in agent and a stand-in for starting the new chat."""

    def run_one(self, team_on=True, engine="gemini", setting=True, late=(), start_fails=False, result=None, handed=None,
                task="Dock backgrounds: build the picks", ran_since=False):
        self.chat(engine=engine, team=team_on, topic="Dock backgrounds design", **({"handed": handed} if handed else {}))
        mate = "claude" if engine != "claude" else "chatgpt"
        team.set_chat_mate(self.runs, "c1", mate, {"claude": "claude-opus-5-5", "chatgpt": "gpt-6.2-astra"}[mate], "high", engine)
        job = {"folder": str(self.folder), "chat": "c1", "task": task, "prompt": "p",
               "model": {"gemini": "gemini-4-carbon", "claude": "claude-opus-5-5"}[engine], "engine": engine, "budget": 5,
               "mode": "edits", "status": "running", "follow_up": True, "billing": "plan", "started": time.time() - 60,
               **({"team": True} if team_on else {})}
        ai.write_job(self.folder, job)
        st = self.st
        result = result or {"error": True, "error_kind": "plan_limit", "result": "Gemini stopped: Gemini's plan limit",
                            "limit_text": agy_server.api_error_words(QUOTA)}

        def popen(cmd, **kw):
            (self.runs / f"{ai.run_key(self.folder)}.result").write_text(json.dumps(result))
            return FakeChild(1)
        st.enter_context(mock.patch.object(ai.subprocess, "Popen", popen))
        st.enter_context(mock.patch.object(ai, "take_begin", lambda *a, **k: None))
        real_left, given = ai.leftover_messages, []

        def left(f):  # his unread messages the first time; after that, whatever is in the inbox (the real reader)
            if not given:
                given.append(1)
                return list(late)
            return real_left(f)
        st.enter_context(mock.patch.object(ai, "leftover_messages", left))
        self.followed = []
        st.enter_context(mock.patch.object(ai, "carry_on_with", lambda f, j, l, **k: self.followed.append(l) or True))
        self.told = []
        st.enter_context(mock.patch.object(ai, "notify", lambda f, j: self.told.append(j.get("summary"))))
        st.enter_context(mock.patch.object(ai.remote, "notify_phone", lambda *a: None))
        st.enter_context(mock.patch.object(ai.sessions, "summarise", lambda *a, **k: ("It stopped at a limit", None)))
        st.enter_context(mock.patch.object(ai.search, "remember", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "move_chat", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "start_next_in_queue", lambda f: None))
        st.enter_context(mock.patch.object(ai.signal, "signal", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "loose_ends_at_end", lambda *a: None))
        st.enter_context(mock.patch.object(lw, "find_reset", lambda e, r, now=None: lw.codex_reset({}, r.get("limit_text"), now, gemini=True)))
        st.enter_context(mock.patch.dict(ai.CONFIG, {"limit_handover": setting}))
        view = {"chat": "c1", "kind": "ai", "folder": str(self.folder), "engine": engine, "team": team_on,
                "task": job["task"], "status": "failed", "session": None,
                **({"started": time.time() - 30} if ran_since else {})}  # (his message ran here after the hand-over)
        st.enter_context(mock.patch.object(ai, "find_view", lambda cid: view if cid == "c1" else {"chat": cid, "kind": "ai",
                                                                                  "folder": str(self.folder), "task": "ChatGPT takes over"}))
        st.enter_context(mock.patch.object(ai, "state_of", lambda v: "failed"))
        self.started = []

        def start(folder, brief, fg, opts, foreground=False, team=False, **kw):
            if start_fails:
                raise RuntimeError("every lane is busy")
            self.started.append({"brief": brief, "opts": opts, "team": team, "mate_pick": kw.get("mate_pick")})
            chats.save(self.runs, {"id": "c2", "folder": str(folder), "kind": "ai", "engine": chats.engine_of(opts["model"])})
            # the new chat takes this lane, as ai.start does when it's free: its job file is the new chat's now
            ai.write_job(Path(folder), {"folder": str(folder), "chat": "c2", "task": brief[:40], "status": "running",
                                        "engine": chats.engine_of(opts["model"]), "model": opts["model"]})
            return {"chat": "c2"}
        st.enter_context(mock.patch.object(ai, "start", start))
        import peers
        st.enter_context(mock.patch.object(peers, "release_all", lambda *a, **k: None))
        self.passed = []  # what went to a chat that already took this work over (webapp._send)
        st.enter_context(mock.patch.object(webapp, "_send", lambda a, v, b: self.passed.append((v["chat"], b["text"]))
                                           or (200, {"msg": "Started.", "go": v["chat"]})))
        return ai.run_job(self.folder)

    def test_hit_again_after_a_hand_over_goes_to_that_chat(self):
        # 2026-11-27 «Visual recents app menu»: Gemini handed over to ChatGPT (c0) at its limit; his «Looks great,
        # release 0.39.16-dev» then ran in the Gemini chat, hit the limit again, and a second ChatGPT chat started
        chats.save(self.runs, {"id": "c0", "folder": str(self.folder), "kind": "ai", "engine": "claude"})
        first = {"chat": "c0", "engine": "claude", "at": time.time() - 300, "kind": "takeover", "why": "limit", "auto": True,
                 "resets": time.time() + 3600}
        self.run_one(handed=first, task="Looks great, release 0.39.16-dev", late=["and bump the notes"], ran_since=True)
        self.assertEqual(self.started, [])  # no second chat
        self.assertEqual(self.passed, [("c0", "Looks great, release 0.39.16-dev\n\nand bump the notes")])
        self.assertEqual(self.rec()["handed"]["chat"], "c0")  # still points at the first
        self.assertEqual(self.rec()["handed"]["at"], first["at"])
        self.assertIn("already took over", self.told[0])
        self.assertIn("your message went there", self.told[0])
        # the medium review: this hit's own wait must go, or the old chat carries on by itself at the reset, beside
        # the teammate; the newest reset is kept, so his messages go to the teammate's chat until then
        self.assertIsNone(self.rec().get("limit_wait"))
        self.assertGreater(self.rec()["handed"].get("resets", 0), time.time())

    def test_hit_again_after_that_limit_reset_starts_a_fresh_takeover(self):
        chats.save(self.runs, {"id": "c0", "folder": str(self.folder), "kind": "ai", "engine": "claude"})
        old = {"chat": "c0", "engine": "claude", "at": time.time() - 86400 * 9, "kind": "takeover", "why": "limit",
               "auto": True, "resets": time.time() - 86400 * 8}
        self.run_one(handed=old, task="Release it", ran_since=True)
        self.assertEqual(len(self.started), 1)  # a new chat with the full brief (the xhigh review)
        self.assertEqual(self.passed, [])

    def test_his_words_not_passed_on_the_hand_over_waits(self):
        chats.save(self.runs, {"id": "c0", "folder": str(self.folder), "kind": "ai", "engine": "claude"})
        first = {"chat": "c0", "engine": "claude", "at": time.time() - 300, "kind": "takeover", "why": "limit", "auto": True,
                 "resets": time.time() + 3600}
        with mock.patch.object(webapp, "_forward", lambda a, done, text: done):  # (that chat refused it: moved, a busy lane)
            self.run_one(handed=first, task="Release it", late=["and the Fold"], ran_since=True)
        self.assertEqual(self.started, [])
        self.assertIsNotNone(self.rec().get("limit_wait"))  # it waits for the reset, as before
        box = ai.inbox_file(self.folder)
        kept = (box.read_text() if box.exists() else "") + json.dumps(self.followed)
        self.assertIn("and the Fold", kept)  # nothing lost: back in the inbox, or carried on with here

    def test_hit_again_his_words_under_a_held_note_still_go(self):
        chats.save(self.runs, {"id": "c0", "folder": str(self.folder), "kind": "ai", "engine": "claude"})
        first = {"chat": "c0", "engine": "claude", "at": time.time() - 300, "kind": "takeover", "why": "limit", "auto": True,
                 "resets": time.time() + 3600}
        self.assertEqual(ai.his_words({"task": "(From ChatGPT, your teammate ...)\n\nGo with A", "his": "Go with A"}), "Go with A")
        self.assertEqual(ai.his_words({"task": "(From ai: carry on)"}), "")
        self.run_one(handed=first, task="Looks great", late=["(From ai: the review beside your reply ...)", "and the Fold"], ran_since=True)
        self.assertEqual(self.passed, [("c0", "Looks great\n\nand the Fold")])  # ai's own note never passed on as his

    def test_hit_again_after_a_hand_over_an_ai_note_isnt_passed_on(self):
        chats.save(self.runs, {"id": "c0", "folder": str(self.folder), "kind": "ai", "engine": "claude"})
        first = {"chat": "c0", "engine": "claude", "at": time.time() - 300, "kind": "takeover", "why": "limit", "auto": True,
                 "resets": time.time() + 3600}
        self.run_one(handed=first, task="(From ai: carry on after the reset)", ran_since=True)
        self.assertEqual(self.started, [])
        self.assertEqual(self.passed, [])

    def test_team_on_the_teammate_takes_over_at_once(self):
        out = self.run_one()
        self.assertEqual(out["status"], "failed")
        self.assertEqual(len(self.started), 1)
        s = self.started[0]
        self.assertEqual(chats.engine_of(s["opts"]["model"]), "claude")
        self.assertIn("Gemini hit Gemini's plan limit (it resets", s["brief"])
        self.assertIn("so ai handed this work to you by itself", s["brief"])
        self.assertNotIn("declined or stopped short", s["brief"])
        h = self.rec()["handed"]
        self.assertEqual((h["kind"], h["chat"], h["engine"], h["why"], h["checker"]), ("takeover", "c2", "claude", "limit", "chatgpt"))
        self.assertIsNone(self.rec().get("limit_wait"))  # the new chat carries it on: no wait for the reset here
        self.assertIn("took over in a new chat", self.told[0])  # he's told at once
        self.assertIn("🤝 Gemini's plan limit was reached: handing the work to Claude in a new chat", ai.log_file(self.folder).read_text())
        self.assertIn("Claude took over", self.rec()["last"]["summary"])

    def test_the_new_chats_lane_is_never_written_over(self):
        # the real run 2026-11-25: the old job was written to the lane after the new chat took it, so the new chat's
        # process ran the old Gemini job again, which hit its limit and handed over a second time
        self.run_one()
        lane = ai.read_job(self.folder)
        self.assertEqual((lane["chat"], lane["status"], lane["engine"]), ("c2", "running", "claude"))

    def test_the_third_ai_checks_the_new_chat_and_his_defaults_stay(self):
        before = (json.loads(team.picks_file(self.runs).read_text()).get("_last") if team.picks_file(self.runs).exists() else None)
        self.run_one()
        s = self.started[0]
        self.assertEqual(s["mate_pick"]["engine"], "chatgpt")  # Claude leads, ChatGPT checks, Gemini (full) stays out
        self.assertTrue(s["team"])
        self.assertIn("ChatGPT checks your work (Team mode)", s["brief"])  # (the review: it said Gemini, at its limit)
        self.assertNotIn("Gemini checks your work", s["brief"])
        picks = json.loads(team.picks_file(self.runs).read_text())
        self.assertEqual(picks.get("_last"), before)
        card = json.loads(chats._team_items(s["brief"], self.folder)[0][1])
        self.assertEqual((card["kind"], card["from"], card.get("checker"), card.get("alone")), ("takeover", "gemini", "chatgpt", None))

    def test_a_new_chat_keeps_its_reviewer_before_its_job_starts(self):
        chats.save(self.runs, {"id": "c1", "folder": str(self.folder), "kind": "ai"})
        src = (ROOT / "ai.py").read_text()
        self.assertIn('team_mod.set_chat_mate(RUNS, chat, mate_pick["engine"]', src)
        i = src.index("team_mod.set_chat_mate(RUNS, chat, mate_pick"); j = src.index("subprocess.Popen", i)
        self.assertLess(i, j)  # kept before the job process is launched

    def test_third_full_too_it_works_alone(self):
        self.full.add("chatgpt")
        self.run_one()
        s = self.started[0]
        self.assertFalse(s["team"])
        self.assertIsNone(s["mate_pick"])
        self.assertNotIn("checker", self.rec()["handed"])
        self.assertIn("no review this time (Gemini and ChatGPT are at their plan limits", s["brief"])
        self.assertNotIn("he chose no review", s["brief"])  # (the review: untrue here)
        self.assertTrue(json.loads(chats._team_items(s["brief"], self.folder)[0][1]).get("alone"))

    def test_his_unread_messages_go_with_it(self):
        self.run_one(late=["also make the dock glow"])
        self.assertIn("- also make the dock glow", self.started[0]["brief"])

    def test_teammate_full_it_waits_as_before(self):
        self.full.add("claude")
        self.run_one()
        self.assertEqual(self.started, [])
        w = self.rec()["limit_wait"]
        self.assertEqual(w["state"], "waiting")
        self.assertNotIn("hand_to", w)

    def test_setting_off_it_waits_and_offers_it(self):
        self.run_one(setting=False)
        self.assertEqual(self.started, [])
        self.assertEqual(self.rec()["limit_wait"]["hand_to"], "claude")

    def test_team_off_it_waits_and_offers_it(self):
        self.run_one(team_on=False)
        self.assertEqual(self.started, [])
        self.assertEqual(self.rec()["limit_wait"]["hand_to"], "claude")

    def test_a_start_that_fails_waits_and_keeps_his_messages(self):
        self.run_one(late=["also make the dock glow"], start_fails=True)
        self.assertEqual(self.rec()["limit_wait"]["state"], "waiting")
        self.assertEqual(self.followed, [["also make the dock glow"]])  # back in the inbox: the follow-up reads them

    def test_claude_leading_hands_to_chatgpt(self):
        self.run_one(engine="claude", result={"error": True, "error_kind": "success", "result": "",
                                              "limit_text": "You've hit your session limit · resets 9:50pm", "billing": "plan"})
        self.assertEqual(chats.engine_of(self.started[0]["opts"]["model"]), "chatgpt")

    def test_a_job_that_ended_well_hands_nothing(self):
        self.run_one(team_on=False, result={"result": "Done.", "cost": 0.1})
        self.assertEqual(self.started, [])
        self.assertIsNone(self.rec().get("limit_wait"))


class OldChatNote(Temp):
    def test_the_note_goes_once_the_old_chat_runs_again(self):
        at = time.time() - 100
        self.chat(handed={"chat": "c2", "engine": "claude", "at": at, "kind": "takeover", "why": "limit",
                          "what": "Gemini's 5-hour limit", "checker": "chatgpt"})
        with mock.patch.object(ai, "find_view", lambda cid: {"chat": cid, "kind": "ai"}), mock.patch.object(ai, "job_name", lambda v: "x"):
            self.assertEqual(webapp._handed(ai, {"chat": "c1", "kind": "ai", "started": at - 50})["why"], "limit")
            later = webapp._handed(ai, {"chat": "c1", "kind": "ai", "started": at + 600})
        self.assertNotIn("why", later)
        self.assertEqual(later["checker"], "chatgpt")  # the card's footer still names who checks


class TapHand(Temp):
    def test_hand_to_from_the_note(self):
        self.chat(team=False, limit_wait={"state": "waiting", "engine": "gemini", "name": "5-hour",
                                          "resets": time.time() + 3600, "hand_to": "claude"})
        team.set_chat_mate(self.runs, "c1", "claude", "claude-opus-5-5", "high", "gemini")
        got = {}

        def takeover(a, view, body, tap=False):
            got.update(body)
            chats.update(self.runs, "c1", handed={"chat": "c2", "engine": "claude", "kind": "takeover", "alone": True})
            return 200, {"msg": "ok", "go": "c2"}
        view = {"chat": "c1", "kind": "ai", "folder": str(self.folder), "engine": "gemini", "team": False, "status": "failed"}
        with mock.patch.object(webapp, "takeover", takeover), mock.patch.object(ai, "state_of", lambda v: "failed"):
            code, reply = webapp.limit_wait_action(ai, view, "hand")
        self.assertEqual((code, reply["go"]), (200, "c2"))
        self.assertTrue(got["alone"])
        self.assertIn(f"{ai.NAME} chose you to carry it on", got["why"])
        self.assertEqual(self.rec()["handed"]["why"], "limit")

    def test_nothing_to_hand(self):
        self.chat(limit_wait={"state": "waiting", "engine": "gemini", "name": "5-hour", "resets": time.time() + 3600})
        view = {"chat": "c1", "kind": "ai", "folder": str(self.folder), "engine": "gemini"}
        self.assertEqual(webapp.limit_wait_action(ai, view, "hand")[0], 409)


class PageAndSetting(unittest.TestCase):
    def test_setting_on_out_of_the_box(self):
        self.assertIs(settings.DEFAULTS["limit_handover"], True)
        item = next(i for i in webapp.settings_schema(ai) if i["key"] == "limit_handover")
        self.assertEqual((item["group"], item["default"]), ("Team mode", True))

    def test_the_page_draws_the_button_and_the_note(self):
        src = (ROOT / "web" / "app.html").read_text()
        self.assertIn('data-lw="hand"', src)
        self.assertIn("${lwHand(w)}", src)
        self.assertIn('if (c.handed?.why === "limit" && !c.running) notes += limitHandHtml(c.handed);', src)
        self.assertIn("if (d.go) openChat(d.go);", src)

    def test_handed_carries_why_to_the_page(self):
        src = (ROOT / "webapp.py").read_text()
        self.assertIn('("why", "what", "resets", "auto")', src)


if __name__ == "__main__":
    unittest.main()
