"""A chat sets its own wake-up: wake_me (wakeups.py, 2026-11-24). CASES.md, "A chat sets its own wake-up" (W1-W25).
Run: .venv/bin/python -m unittest tests.test_wakeups -v   (from the claude-agent folder)"""

import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chats  # noqa: E402
import wakeups  # noqa: E402

NOTE = "check the watch's battery drain again"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        chats.save(self.runs, {"id": "c1", "folder": str(self.runs), "kind": "ai"})
        self.spawned = []

    def tearDown(self):
        self.d.cleanup()

    def rec(self, chat="c1"):
        return chats.load(self.runs, chat)

    def wakes(self, chat="c1"):
        return wakeups.pending(self.rec(chat))

    def add(self, minutes=30, note=NOTE, now=None, chat="c1"):
        return wakeups.add(self.runs, chat, minutes, note, now)

    def due_now(self, chat="c1"):
        """Every waiting wake-up of the chat is due."""
        ws = wakeups._list(self.rec(chat))
        for w in ws:
            w["at"] = time.time() - 5
        chats.update(self.runs, chat, wakeups=ws)

    def tick(self, running=(), state=None, now=None, records=None):
        return wakeups.tick(self.runs, running if isinstance(running, dict) else set(running), lambda chat: state,
                            lambda chat, wid, test: self.spawned.append((chat, wid, test)), now, records)

    def claim_by(self, wid, pid, chat="c1", mono=None):
        """Its process claimed it: pid as the claimant (a dead one, one reused by another process...)."""
        wakeups.claim(self.runs, chat, wid)
        ws = wakeups._list(self.rec(chat))
        for w in ws:
            if w["id"] == wid:
                w["pid"] = pid
                if mono is not None:
                    w["claimed_mono"] = mono
        chats.update(self.runs, chat, wakeups=ws)


def dead_pid() -> int:
    """A pid whose process has ended (and been reaped)."""
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


class Adding(Fixture):
    def test_W1_set_kept_and_said(self):
        now = time.time()
        ok, text, w = self.add(30, "  check the watch's\n battery drain again ", now)
        self.assertTrue(ok, text)
        self.assertEqual(w["note"], NOTE)
        self.assertAlmostEqual(w["at"], now + 1800, delta=0.2)
        self.assertIn("Set: ai wakes this chat in 30 min", text)
        self.assertIn("1 of 3 waiting", text)
        self.assertIn("end your turn", text)
        self.assertEqual([x["id"] for x in self.wakes()], [w["id"]])
        self.assertEqual(wakeups.for_page(self.rec()), [{"id": w["id"], "at": w["at"], "note": NOTE}])

    def test_W5_refused(self):
        for minutes, note, chat, why in ((0, NOTE, "c1", "minutes must be"), (0.5, NOTE, "c1", "minutes must be"),
                                         (1441, NOTE, "c1", "at most 24 hours"), ("soon", NOTE, "c1", "minutes must be"),
                                         (None, NOTE, "c1", "minutes must be"), (30, "  ", "c1", "give the note"),
                                         (30, NOTE, "", "which chat"), (30, NOTE, "nope", "record isn't there")):
            ok, text, w = self.add(minutes, note, chat=chat)
            self.assertFalse(ok, (minutes, note, chat))
            self.assertIn(why, text)
            self.assertIsNone(w)
        self.assertEqual(self.wakes(), [])
        ok, text, w = self.add(1440)  # 24 h exactly is fine
        self.assertTrue(ok, text)

    def test_W5_at_most_three(self):
        for m in (10, 20, 30):
            self.assertTrue(self.add(m)[0])
        ok, text, _ = self.add(40, "a fourth")
        self.assertFalse(ok)
        self.assertIn("already has 3 wake-ups waiting", text)
        self.assertEqual(len(self.wakes()), 3)

    def test_archived_or_moved_refused(self):
        chats.update(self.runs, "c1", archived=True)
        self.assertFalse(self.add()[0])
        chats.update(self.runs, "c1", archived=False, moved={"at": 1})
        self.assertFalse(self.add()[0])

    def test_W4_cancel(self):
        _, _, a = self.add(10)
        _, _, b = self.add(20)
        self.assertEqual(wakeups.cancel(self.runs, "c1", a["id"]), "cancelled")
        self.assertEqual(wakeups.cancel(self.runs, "c1", a["id"]), "gone")  # gone already
        self.assertEqual([w["id"] for w in self.wakes()], [b["id"]])
        self.due_now()
        self.assertEqual(wakeups.cancel(self.runs, "c1", b["id"]), "cancelled")
        self.tick()
        self.assertEqual(self.spawned, [])  # a cancelled one never starts

    def test_W6_refused_after_six_in_a_row_and_W7_his_message_resets(self):
        chats.update(self.runs, "c1", self_wakes=6)
        ok, text, _ = self.add()
        self.assertFalse(ok)
        self.assertIn("6 times in a row without a message from Rohit", text)
        self.assertIn("Stopped waking itself", self.rec()["wake_note"]["text"])
        wakeups.his_message(self.runs, "c1")
        self.assertEqual(self.rec()["self_wakes"], 0)
        self.assertIsNone(self.rec()["wake_note"])
        self.assertTrue(self.add()[0])


class Ticking(Fixture):
    def test_W2_due_and_idle_starts_once(self):
        _, _, w = self.add(30)
        self.assertEqual(self.tick(), [])  # not yet
        self.due_now()
        self.assertEqual(self.tick(), ["c1"])
        self.assertEqual(self.spawned, [("c1", w["id"], False)])
        self.assertTrue(self.wakes()[0]["firing"])
        self.assertEqual(self.tick(), [])  # W13: a second tick leaves it to its process
        self.assertEqual(len(self.spawned), 1)
        wakeups.started_ok(self.runs, "c1", w["id"])
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["self_wakes"], 1)

    def test_W13_a_firing_mark_older_than_the_hold_is_tried_again_as_a_try(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.tick(now=time.time() + wakeups.FIRING_HOLD + 5)  # its process never began
        self.assertEqual([s[1] for s in self.spawned], [w["id"], w["id"]])
        self.assertEqual(self.wakes()[0]["tries"], 1)

    def test_W3_waits_while_running_then_comes(self):
        self.add()
        self.due_now()
        self.assertEqual(self.tick(running={"c1"}), [])
        self.assertEqual(self.tick(state="running"), [])
        self.assertEqual(len(self.wakes()), 1)
        self.assertEqual(self.tick(), ["c1"])

    def test_W10_W11_waits_on_an_open_card_or_away_parking(self):
        self.add()
        self.due_now()
        for state in ("asks", "parked"):
            self.assertEqual(self.tick(state=state), [])
        self.assertEqual(len(self.wakes()), 1)
        self.assertIsNone(self.rec().get("wake_note"))

    def test_W15_dropped_with_a_note_when_it_waited_too_long(self):
        self.add()
        self.due_now()
        self.tick(state="asks", now=time.time() + wakeups.LATE_DROP + 60)
        self.assertEqual(self.wakes(), [])
        self.assertIn("waited over 12 h", self.rec()["wake_note"]["text"])
        self.assertEqual(self.spawned, [])

    def test_W15_late_but_free_still_starts(self):
        self.add()
        self.due_now()
        self.assertEqual(self.tick(now=time.time() + 5 * 3600), ["c1"])  # (the Mac slept through it)

    def test_W8_he_stopped_it(self):
        self.add(10)
        self.add(60)
        self.due_now()
        self.assertEqual(self.tick(state="stopped"), [])
        self.assertEqual(self.wakes(), [])
        self.assertIn("cancelled: you stopped this chat", self.rec()["wake_note"]["text"])
        self.assertEqual(self.spawned, [])

    def test_W9_archived_or_gone(self):
        for state in ("archived", "gone"):
            self.add()
            self.due_now()
            self.assertEqual(self.tick(state=state), [])
            self.assertEqual(self.wakes(), [])
        self.assertEqual(self.spawned, [])

    def test_W6_the_seventh_in_a_row_is_stopped(self):
        chats.update(self.runs, "c1", self_wakes=6, wakeups=[{"id": "a", "at": time.time() - 5, "note": NOTE, "set": 0},
                                                              {"id": "b", "at": time.time() + 600, "note": "x", "set": 0}])
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["wake_note"]["text"], wakeups.STOPPED_ROW.format(n=6))

    def test_six_in_a_row_run_the_seventh_doesnt(self):
        for n in range(7):
            self.assertTrue(self.add(5)[0] if n < 6 else True)
            if n == 6:  # (the tool refuses a 7th; one set before is stopped at its time)
                chats.update(self.runs, "c1", wakeups=[{"id": "z", "at": time.time() - 1, "note": NOTE, "set": 0}])
            self.due_now()
            got = self.tick()
            if got:
                wakeups.started_ok(self.runs, "c1", self.spawned[-1][1])
        self.assertEqual(len(self.spawned), 6)
        self.assertEqual(self.rec()["self_wakes"], 6)

    def test_W12_a_test_chat_is_spawned_quiet(self):
        chats.update(self.runs, "c1", test=True)
        self.add()
        self.due_now()
        self.tick()
        self.assertTrue(self.spawned[0][2])

    def test_two_due_one_at_a_time(self):
        self.add(10, "first")
        self.add(20, "second")
        self.due_now()
        self.tick()
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(next(w for w in self.wakes() if w["id"] == self.spawned[0][1])["note"], "first")

    def test_a_spawn_that_fails_is_counted(self):
        self.add()
        self.due_now()

        def boom(*a):
            raise OSError("no python")
        wakeups.tick(self.runs, set(), lambda c: None, boom)
        self.assertEqual(self.wakes()[0]["tries"], 1)
        self.assertNotIn("firing", self.wakes()[0])


class Starting(Fixture):
    """ai.wake_me_start: the process the tick spawns (ai.py _wakeme)."""

    def setUp(self):
        super().setUp()
        import ai
        self.ai = ai
        self.p = mock.patch.object(ai, "RUNS", self.runs)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_W2_started_takes_it_off_with_the_agents_note(self):
        _, _, w = self.add()
        notes = []

        def fake(chat, on, note=None):
            notes.append(note)
            return "woken"
        with mock.patch.object(self.ai, "wake_chat", fake):
            self.assertEqual(self.ai.wake_me_start("c1", w["id"]), "woken")
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["self_wakes"], 1)
        self.assertTrue(notes[0].startswith("(From ai, not from Rohit: you asked ai to wake you now (wake_me, set "))
        self.assertIn(f"«{NOTE}»", notes[0])
        self.assertTrue(wakeups.NOTE_RE.match(notes[0]))
        # any owner name (a real run on a fresh setup said "the user" and the note showed as his words)
        self.assertTrue(wakeups.NOTE_RE.match(wakeups.note_for({"note": NOTE, "set": 0}, "the user")))

    def test_W14_refused_three_times_then_dropped_with_why(self):
        _, _, w = self.add()
        why = "Gemini isn't signed in for ai yet."

        def refused(chat, on, note=None):
            self.ai.WAKE_SKIP["why"] = why
            return "skipped"
        with mock.patch.object(self.ai, "wake_chat", refused):
            for n in range(3):
                self.assertEqual(self.ai.wake_me_start("c1", w["id"]), "skipped")
                if n < 2:
                    self.assertEqual(self.wakes()[0]["tries"], n + 1)
                    self.assertNotIn("claimed", self.wakes()[0])
        self.assertEqual(self.wakes(), [])
        self.assertIn(f"couldn't start: {why}", self.rec()["wake_note"]["text"])
        self.assertFalse(self.rec().get("self_wakes"))

    def test_gone_drops_all_and_cancelled_meanwhile_does_nothing(self):
        _, _, a = self.add(10)
        self.add(20)
        with mock.patch.object(self.ai, "wake_chat", lambda *a, **k: "gone"):
            self.ai.wake_me_start("c1", a["id"])
        self.assertEqual(self.wakes(), [])
        with mock.patch.object(self.ai, "wake_chat", side_effect=AssertionError("started")):
            self.assertEqual(self.ai.wake_me_start("c1", "nope"), "gone")

    def test_W7_his_message_in_start_resets_the_count(self):
        src = inspect.getsource(self.ai.start)
        self.assertIn("wakeups.his_message(RUNS, chat", src)
        # (merged with "carry on after a plan limit": inside start's his_run_began, which returns at once unless it's
        # his follow-up, and is called in the terminal too)
        began = src.split("def his_run_began", 1)[1].split("\n    if foreground:", 1)[0]
        self.assertIn("wakeups.his_message(RUNS, chat", began)
        self.assertIn("if not his_follow_up:\n            return", began)
        self.assertEqual(src.count("his_run_began()"), 3)  # its def, the terminal run and the background one

    def test_the_argv_route(self):
        src = inspect.getsource(self.ai.main) if hasattr(self.ai, "main") else (ROOT / "ai.py").read_text()
        self.assertIn('argv[0] == "_wakeme"', (ROOT / "ai.py").read_text())
        del src


class ServerLook(Fixture):
    """remote.wake_own: what the server's tick sees of each chat."""

    def setUp(self):
        super().setUp()
        import remote
        self.remote = remote
        (self.runs / "chats").mkdir(exist_ok=True)

    def fake_ai(self, view, state="done", answered=False):
        return SimpleNamespace(RUNS=self.runs, read_job_file=lambda f: None, running=lambda j: False,
                               find_view=lambda chat: view, state_of=lambda v: state,
                               question_answered=lambda v: answered)

    def look_of(self, view, state="done", answered=False, parked=()):
        got = {}
        self.remote._PARKED_SEEN.clear()  # (the just-unparked grace remembers across calls in one server)

        def tick(runs, running, look, spawn, now=None):
            got["look"] = look("c1")
            got["spawn"] = spawn
            return []
        with mock.patch.object(wakeups, "tick", tick), \
                mock.patch("phonequeue.read", lambda runs: {"parked": {c: {} for c in parked}}):
            self.remote.wake_own(self.fake_ai(view, state, answered), ROOT)
        return got

    def test_looks(self):
        v = {"kind": "ai", "chat": "c1"}
        self.assertIsNone(self.look_of(v)["look"])
        self.assertEqual(self.look_of(None)["look"], "gone")
        self.assertEqual(self.look_of({**v, "moved": True})["look"], "gone")
        self.assertEqual(self.look_of({**v, "kind": "app"})["look"], "gone")
        self.assertEqual(self.look_of({**v, "archived": True})["look"], "archived")
        self.assertEqual(self.look_of({**v, "stopped_by": "him"}, "stopped")["look"], "stopped")  # his Stop
        self.assertEqual(self.look_of(v, "stopped")["look"], "held:stopped")  # a signal, an Esc pause: not his (review 2)
        self.assertEqual(self.look_of(v, "running")["look"], "running")
        self.assertEqual(self.look_of({**v, "asked": {"question": "Ship it?"}})["look"], "asks")
        self.assertIsNone(self.look_of({**v, "asked": {"question": "Ship it?"}}, answered=True)["look"])
        self.assertEqual(self.look_of(v, parked=("c1",))["look"], "parked")
        self.assertEqual(self.look_of(v, "failed")["look"], "held:failed")  # (held for him: the review)

    def test_W12_spawn_env_is_quiet_for_a_test_chat(self):
        spawn = self.look_of({"kind": "ai", "chat": "c1"})["spawn"]
        calls = []
        with mock.patch.object(self.remote.subprocess, "Popen", lambda args, **kw: calls.append((args, kw))):
            spawn("c1", "w1", True)
            spawn("c1", "w2", False)
        self.assertEqual(calls[0][0][-3:], ["_wakeme", "c1", "w1"])
        self.assertEqual(calls[0][1]["env"].get("AI_QUIET"), "1")
        self.assertNotEqual(calls[1][1]["env"].get("AI_QUIET"), "1") if not os.environ.get("AI_QUIET") else None

    def test_the_server_loop_calls_it(self):
        self.assertIn("wake_own(ai, code_dir)", inspect.getsource(self.remote))

    def test_only_his_real_server_wakes_chats(self):
        # merging the four features (2026-11-24): limit wakes and idle compaction run only in his real server; a quiet
        # or loopback copy sharing his state would otherwise wake his chats with its own unmerged code
        src = " ".join(inspect.getsource(self.remote.serve).split())
        self.assertRegex(src, r"if real_server: # a chat's own wake-up .*? wake_own\(ai, code_dir\)")
        self.assertEqual(src.count("wake_own(ai, code_dir)"), 1)


class Tools(unittest.TestCase):
    def test_every_engine_has_the_tool(self):
        import agent
        import codex_agent
        names = [t["name"] for t in codex_agent.tool_specs(False)]  # ChatGPT, and Gemini through agy_server's MCP
        self.assertIn("wake_me", names)
        self.assertEqual(codex_agent.MIRROR_NAME["wake_me"], "mcp__ai__wake_me")
        src = inspect.getsource(codex_agent)
        self.assertIn('if name == "wake_me":', src)
        a = inspect.getsource(agent)
        self.assertIn("moving.append(wake_tool(me_key, out, wakes_set))", a)
        self.assertIn("[PEER_TOOL, WAKE_TOOL]", a)
        self.assertEqual(agent.WAKE_TOOL, "mcp__ai__wake_me")

    def test_the_claude_tool_sets_one(self):
        import agent
        d = tempfile.TemporaryDirectory()
        runs = Path(d.name)
        chats.save(runs, {"id": "c9", "folder": d.name, "kind": "ai"})
        (runs / "k.json").write_text(json.dumps({"chat": "c9"}))
        said = []
        out = SimpleNamespace(idle=lambda: None, print=lambda t: said.append(str(t)))
        with mock.patch.dict(os.environ, {"AI_RUNS": str(runs)}):
            t = agent.wake_tool("k", out)
            import asyncio
            res = asyncio.run(t.handler({"minutes": 15, "note": NOTE}))
            bad = asyncio.run(t.handler({"minutes": 9999, "note": NOTE}))
        self.assertNotIn("is_error", res)
        self.assertIn("Set: ai wakes this chat", res["content"][0]["text"])
        self.assertTrue(bad.get("is_error"))
        self.assertEqual(len(wakeups.pending(chats.load(runs, "c9"))), 1)
        self.assertIn("⏰ wakes in 15 min", said[0])
        d.cleanup()


class Transcript(unittest.TestCase):
    def items(self, rows):
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", lambda sid: f):
            return chats.transcript("s", 50, rich=True, live={}, running=False)[0]

    def test_W1_the_call_is_a_note_and_W2_the_wake_is_ais_note_not_his(self):
        ok_text = "Set: ai wakes this chat at 14:20 (in 30 min) with your note «x». Rohit sees it…"
        note = wakeups.note_for({"note": NOTE, "set": time.time() - 1800})
        rows = [{"type": "user", "message": {"role": "user", "content": "check the battery"}},
                {"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": "w1", "name": "mcp__ai__wake_me", "input": {"minutes": 30, "note": NOTE}},
                    {"type": "tool_use", "id": "w2", "name": "mcp__ai__wake_me", "input": {"minutes": 9999, "note": "y"}}]}},
                {"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "w1", "content": [{"type": "text", "text": ok_text}]},
                    {"type": "tool_result", "tool_use_id": "w2", "is_error": True,
                     "content": [{"type": "text", "text": "Not set: at most 24 hours ahead (1440 minutes)."}]}]}},
                {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "I'll look again at 14:20."}]}},
                {"type": "user", "message": {"role": "user", "content": note}},
                {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Drain is 2%/h."}]}}]
        items = self.items(rows)
        notes = [t for who, t in items if who == "note"]
        self.assertIn(f"⏰ Set its own wake-up in 30 min: {NOTE}", notes)
        self.assertIn("⏰ Wake-up not set: at most 24 hours ahead (1440 minutes).", notes)
        self.assertIn(f"⏰ ai woke this chat at the time it asked: {NOTE}", notes)
        self.assertEqual([t for who, t in items if who == "you"], ["check the battery"])  # never as his words


class WebApp(Fixture):
    def setUp(self):
        super().setUp()
        import ai
        import webapp
        self.ai, self.webapp = ai, webapp
        self.p = mock.patch.object(ai, "RUNS", self.runs)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_W8_stop_drops_them_with_the_note(self):
        _, _, w = self.add(30)
        view = {"kind": "ai", "chat": "c1", "folder": str(self.runs), "live": True}
        with mock.patch.object(self.ai, "job_folder", lambda v: self.runs), \
                mock.patch.object(self.ai, "read_job", lambda f: {"status": "running"}), \
                mock.patch.object(self.ai, "running", lambda j: True), \
                mock.patch.object(self.ai, "stop", lambda f: None):
            code, reply = self.webapp._send(self.ai, view, {"mode": "stop"})
        self.assertEqual((code, reply["msg"]), (200, "Stopped."))
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["wake_note"]["text"], "Wake-up {when} cancelled: you stopped this chat.")
        self.assertEqual(self.rec()["wake_note"]["times"], [w["at"]])

    def test_W7_his_message_mid_run_resets(self):
        chats.update(self.runs, "c1", self_wakes=4, wake_note={"at": 1, "text": "x"})
        view = {"kind": "ai", "chat": "c1", "folder": str(self.runs), "live": True}
        with mock.patch.object(self.ai, "job_folder", lambda v: self.runs), \
                mock.patch.object(self.ai, "read_job", lambda f: {"status": "running"}), \
                mock.patch.object(self.ai, "running", lambda j: True), \
                mock.patch.object(self.ai, "say", lambda *a, **k: None):
            code, _ = self.webapp._send(self.ai, view, {"text": "how's the drain?"})
        self.assertEqual(code, 200)
        self.assertEqual(self.rec()["self_wakes"], 0)
        self.assertIsNone(self.rec()["wake_note"])

    def test_the_page_gets_them(self):
        self.add(30)
        chats.update(self.runs, "c1", wake_note={"at": 1, "text": "Stopped waking itself"})
        view = {"wakeups": self.rec()["wakeups"], "wake_note": self.rec()["wake_note"]}
        self.assertEqual(self.webapp._wakeups(view)[0]["note"], NOTE)
        self.assertEqual(self.webapp._wake_note(view), {"text": "Stopped waking itself", "times": []})
        self.assertIsNone(self.webapp._wake_note({}))
        src = inspect.getsource(self.webapp)
        self.assertIn('"wakeups": _wakeups(view) if not app else []', src)
        self.assertIn('/wakeup", path)', src)
        self.assertIn('for w in view.get("wakeups") or []', src)  # the page redraws when one comes or goes

    def test_the_view_carries_them(self):
        self.assertIn('"wakeups": c.get("wakeups") or [], "wake_note": c.get("wake_note")', inspect.getsource(self.ai))


PAGE = (ROOT / "web" / "app.html").read_text()


@unittest.skipUnless(shutil.which("node"), "needs node")
class Page(unittest.TestCase):
    def run_js(self, expr):
        a = PAGE.index("function wakeWhen(at){")
        code = PAGE[a:PAGE.index("async function offWakeup(", a)]
        stubs = 'const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
        js = stubs + code + "\nprocess.stdout.write(JSON.stringify(" + expr + "));\n"
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True,
                                         env={**os.environ, "TZ": "Europe/London"}).stdout)

    def test_W1_the_row(self):
        at = time.time() + 1800
        html = self.run_js(f'wakeupsHtml({{wakeups: [{{id: "w1", at: {at}, note: "check <drain> again"}}]}})')
        self.assertRegex(html, "⏰ Wakes (tomorrow )?at ")  # (half an hour on crosses midnight in London from 23:30)
        self.assertIn("check &lt;drain&gt; again", html)
        self.assertIn('data-wakeoff="w1"', html)
        self.assertIn(">Cancel</button>", html)

    def test_W3_a_due_one_while_running(self):
        html = self.run_js(f'wakeupsHtml({{running: true, wakeups: [{{id: "w1", at: {time.time() - 60}, note: "x"}}]}})')
        self.assertIn("Wakes after this run", html)

    def test_none_no_row(self):
        self.assertEqual(self.run_js("wakeupsHtml({wakeups: []}) + wakeupsHtml({})"), "")

    def test_tomorrow(self):
        self.assertTrue(self.run_js(f"wakeWhen({time.time() + 86400 * 1.05})").startswith(("tomorrow at", "Mon", "Tue", "Wed",
                                                                                           "Thu", "Fri", "Sat", "Sun")))

    def test_wired(self):
        self.assertIn("lineRemsHtml(c) + wakeupsHtml(c)", PAGE)
        self.assertIn('const wx = t.closest("[data-wakeoff]"); if (wx) { offWakeup(wx.dataset.wakeoff, wx); return; }', PAGE)
        self.assertIn("if (c.wake_note && !c.running) notes +=", PAGE)
        self.assertIn("/wakeup`, {id: wid}", PAGE)



# ---------- the reviews' findings (2026-11-24): each test fails on 20691fc ----------

class CancelWhileStarting(Fixture):
    """Cancel while the row says it's starting (xhigh review 0): never "cancelled" while the chat starts anyway."""

    def setUp(self):
        super().setUp()
        import ai
        import webapp
        self.ai, self.webapp = ai, webapp
        self.p = mock.patch.object(ai, "RUNS", self.runs)
        self.p.start()
        self.view = {"kind": "ai", "chat": "c1"}

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def cancel_by_page(self, wid):
        with mock.patch.object(self.ai, "find_view", lambda c: self.view), \
                mock.patch.object(self.ai, "_views_changed", lambda: None):
            code, body, _ = self.webapp.post(self.ai, "/api/chat/c1/wakeup", {"id": wid}, None)
        return code, json.loads(body)["msg"]

    def test_cancel_after_its_process_claimed_it_is_refused_and_it_starts_once(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()  # marked firing, its process spawned
        said, started = [], []

        def wake(chat, on, note=None):  # his tap lands while ai.start runs
            said.append(self.cancel_by_page(w["id"]))
            started.append(chat)
            return "woken"
        with mock.patch.object(self.ai, "wake_chat", wake):
            self.assertEqual(self.ai.wake_me_start("c1", w["id"]), "woken")
        self.assertEqual(said, [(409, "It's starting now: stop the chat instead.")])
        self.assertEqual(started, ["c1"])
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["self_wakes"], 1)

    def test_cancel_before_the_claim_wins_and_the_process_starts_nothing(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()  # firing: the row says "Starting now"
        self.assertEqual(wakeups.for_page(self.rec())[0]["state"], "starting")
        self.assertEqual(self.cancel_by_page(w["id"]), (200, "Wake-up cancelled."))
        with mock.patch.object(self.ai, "wake_chat", side_effect=AssertionError("started after Cancel")):
            self.assertEqual(self.ai.wake_me_start("c1", w["id"]), "gone")
        self.assertEqual(self.wakes(), [])


class Expiring(Fixture):
    """A start process that dies (xhigh review 2): bounded, never retried forever, never a second start."""

    def test_a_process_that_never_begins_is_dropped_after_three_tries(self):
        _, _, w = self.add()
        self.due_now()
        t = time.time()
        for n in range(6):  # six holds: before the fix, six spawns and counting
            self.tick(now=t + n * (wakeups.FIRING_HOLD + 5))
        self.assertEqual(len(self.spawned), wakeups.MAX_TRIES)
        self.assertEqual(self.wakes(), [])
        self.assertIn("couldn't start: its start process didn't begin", self.rec()["wake_note"]["text"])

    def test_a_claim_whose_process_died_is_never_fired_again(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.claim_by(w["id"], dead_pid())  # its process took it, then died
        later = time.time() + wakeups.FIRING_HOLD + 5
        self.tick(now=later)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.wakes(), [])
        self.assertIn("its start ended without a word", self.rec()["wake_note"]["text"])

    def test_a_claim_whose_process_died_after_the_run_began_counts_as_started(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.claim_by(w["id"], dead_pid())
        self.tick(running={"c1": wakeups.note_for(w)}, now=time.time() + wakeups.FIRING_HOLD + 5)  # its own turn runs
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["self_wakes"], 1)

    def test_an_error_in_the_process_is_a_try_not_left_claimed(self):
        import ai
        _, _, w = self.add()
        with mock.patch.object(ai, "RUNS", self.runs), \
                mock.patch.object(ai, "wake_chat", side_effect=RuntimeError("boom")), \
                mock.patch.object(ai, "find_view", lambda c: None):
            with self.assertRaises(RuntimeError):
                ai.wake_me_start("c1", w["id"])
        got = self.wakes()[0]
        self.assertEqual(got["tries"], 1)
        self.assertNotIn("claimed", got)


class BusyIsNotATry(Fixture):
    """A start refused because the chat or its project is busy waits; it isn't counted (xhigh review 7)."""

    def test_lanes_or_the_chat_busy_wait_without_counting(self):
        import ai
        _, _, w = self.add()
        whys = iter(["proj already has 6 chats working. Wait for one to finish."] * 5 +
                    ["That chat is still working. Steer it, or stop it first: ai stop proj"])

        def busy(chat, on, note=None):
            ai.WAKE_SKIP["why"] = next(whys)
            return "skipped"
        with mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "wake_chat", busy):
            for _ in range(6):
                self.assertEqual(ai.wake_me_start("c1", w["id"]), "skipped")
        got = self.wakes()[0]
        self.assertNotIn("tries", got)
        self.assertEqual(got["waits"], "running")
        self.assertIsNone(self.rec().get("wake_note"))

    def test_busy_too_long_is_dropped_after_12_h(self):
        _, _, w = self.add()
        self.due_now()
        wakeups.failed(self.runs, "c1", w["id"], "proj already has 6 chats working.", counted=False,
                       now=time.time() + wakeups.LATE_DROP + 60)
        self.assertEqual(self.wakes(), [])
        self.assertIn("waited over 12 h", self.rec()["wake_note"]["text"])


class Held(Fixture):
    """A chat whose last run hit its cap or failed isn't woken on its billing (medium review 2)."""

    def test_held_waits_with_why_then_drops_after_12_h(self):
        self.add()
        self.due_now()
        self.assertEqual(self.tick(state="held:hit cap"), [])
        self.assertEqual(self.spawned, [])
        row = wakeups.for_page(self.rec())[0]
        self.assertEqual((row["state"], row["held_why"]), ("held", "its last run hit its cap"))
        self.tick(state="held:hit cap", now=time.time() + wakeups.LATE_DROP + 60)
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.spawned, [])


class StartRace(unittest.TestCase):
    """ai.start for real (its job process not launched) in a temp runs folder and project."""

    def setUp(self):
        import io
        import ai
        self.ai = ai
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name) / "runs"
        self.runs.mkdir()
        self.proj = Path(self.d.name) / "proj"
        self.proj.mkdir()
        chats.save(self.runs, {"id": "c1", "folder": str(self.proj), "kind": "ai", "session": None,
                               "billing": "credits", "self_wakes": 4, "wake_note": {"at": 1, "text": "x"}, "test": True})
        self.launched, self.other = [], False
        real = subprocess.Popen

        def popen(args, *a, **kw):
            if isinstance(args, list) and "_job" in args:
                self.launched.append(args)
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
                   mock.patch.object(ai, "pull_first", self.between)]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in reversed(self.ps):
            p.stop()
        self.d.cleanup()

    def between(self, folder, timeout=15):
        """Between start's first look and the lane it takes: another process (the phone queue's _back, a peer's _wake)
        starts this chat right then."""
        if self.other:
            self.ai.write_job(self.proj, {"chat": "c1", "folder": str(self.proj), "status": "running",
                                          "started": time.time(), "pid": os.getpid(), "task": "the other start"})
        return ""

    def start(self, task, **kw):
        opts = {"model": "claude-haiku-5-5", "effort": None, "budget": 1.0, "mode": "edit"}
        return self.ai.start(self.proj, task, True, opts, foreground=False, chat="c1", billing="credits", **kw)

    def test_a_revived_run_keeps_the_count_in_a_row(self):
        import revive  # its start, as revive.sweep makes it (no internal=True)
        self.start(revive.NOTE.format(why="its process ended without a word"))
        self.assertEqual(len(self.launched), 1)
        rec = chats.load(self.runs, "c1")
        self.assertEqual(rec["self_wakes"], 4)
        self.assertEqual(rec["wake_note"], {"at": 1, "text": "x"})

    def test_his_own_words_reset_it(self):
        self.start("how's the battery drain now?")
        rec = chats.load(self.runs, "c1")
        self.assertEqual(rec["self_wakes"], 0)
        self.assertIsNone(rec["wake_note"])

    def test_a_second_start_at_the_same_moment_is_refused_under_the_lane_lock(self):
        self.other = True
        with self.assertRaises(SystemExit) as got:
            self.start("carry on", internal=True)
        self.assertIn("That chat is still working", str(got.exception))
        self.assertEqual(self.launched, [])
        self.assertFalse((self.runs / "proj~2.json").exists())  # (before: a second job in lane 2)

    def test_the_wake_paths_skip_when_raced(self):
        """_wake (a peer replied), _back (he's back: a parked chat) and _wakeme (its own wake-up) all start through
        wake_chat: each is refused, never a second job on the chat; _wakeme's wake-up waits again, no try counted."""
        self.other = True
        _, _, w = wakeups.add(self.runs, "c1", 5, NOTE)
        for argv in (["_wake", "c1", "the other chat"], ["_back", "c1", "he's back"], ["_wakeme", "c1", w["id"]]):
            (self.runs / "proj.json").unlink(missing_ok=True)
            self.ai.main(argv)
            self.assertEqual(self.launched, [], argv)
            self.assertFalse((self.runs / "proj~2.json").exists(), argv)
        got = wakeups.pending(chats.load(self.runs, "c1"))[0]
        self.assertNotIn("tries", got)
        self.assertNotIn("claimed", got)
        self.assertEqual(got["waits"], "running")


class Stops(Fixture):
    """Every Stop he makes drops the wake-ups (medium review 0); his mid-run words from any page reset the count
    (medium review 3)."""

    def setUp(self):
        super().setUp()
        import io
        import ai
        import remote
        self.ai, self.remote = ai, remote
        self.proj = self.runs / "proj"
        self.proj.mkdir()
        chats.update(self.runs, "c1", folder=str(self.proj))
        self.ps = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "con", ai.Console(file=io.StringIO())),
                   mock.patch.object(ai, "_views_changed", lambda: None)]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in reversed(self.ps):
            p.stop()
        super().tearDown()

    def running_job(self):
        """A real process for ai.stop to stop (reaped as it ends, so it's gone at once)."""
        import threading
        proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
        threading.Thread(target=proc.wait, daemon=True).start()
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.ai.write_job(self.proj, {"chat": "c1", "folder": str(self.proj), "status": "running",
                                      "started": time.time(), "pid": proc.pid, "task": "x"})

    def stopped_note(self):
        return (self.rec().get("wake_note") or {}).get("text") or ""

    def test_ai_stop_drops_them(self):  # ai stop, /stop, the list's s
        self.add()
        self.running_job()
        self.ai.stop(self.proj)
        self.assertEqual(self.wakes(), [])
        self.assertIn("cancelled: you stopped this chat", self.stopped_note())

    def test_the_old_phone_page_stop_drops_them(self):
        self.add()
        self.running_job()
        view = {"kind": "ai", "chat": "c1", "folder": str(self.proj), "live": True}
        code, _ = self.remote._send_to_chat(self.ai, view, "stop", "", "t")
        self.assertEqual(code, 200)
        self.assertEqual(self.wakes(), [])

    def test_the_project_page_stop_drops_them(self):
        self.add()
        self.running_job()
        self.assertEqual(self.remote.project_send(self.ai, self.proj, "stop", ""), (200, "Stopped proj."))
        self.assertEqual(self.wakes(), [])

    def test_ais_own_stop_keeps_them(self):  # an edit of his last message, a move to ai cloud
        self.add()
        self.running_job()
        self.ai.stop(self.proj, his=False)
        self.assertEqual(len(self.wakes()), 1)
        self.assertIn("ai.stop(folder, his=False)", (ROOT / "webapp.py").read_text())
        self.assertIn("ai.stop(lane, his=False)", (ROOT / "cloudmove.py").read_text())

    def test_his_mid_run_words_from_the_old_phone_page_and_the_project_page_reset(self):
        said = []
        fake = SimpleNamespace(RUNS=self.runs, job_folder=lambda v: self.proj, running=lambda j: True,
                               read_job=lambda f: {"status": "running", "chat": "c1"},
                               say=lambda *a, **k: said.append(a[1]))
        chats.update(self.runs, "c1", self_wakes=5, wake_note={"at": 1, "text": "x"})
        self.remote._send_to_chat(fake, {"kind": "ai", "chat": "c1", "live": True}, "auto", "how's it going?", "t")
        self.assertEqual(self.rec()["self_wakes"], 0)
        chats.update(self.runs, "c1", self_wakes=5)
        self.assertEqual(self.remote.project_send(fake, self.proj, "auto", "and now?")[0], 200)
        self.assertEqual(self.rec()["self_wakes"], 0)
        self.assertEqual(said, ["how's it going?", "and now?"])


class NoClockTimes(Fixture):
    """The agent is told "in N min", never the server's clock time (xhigh review 4: ai cloud runs on UTC)."""

    def test_the_tool_and_the_list_say_how_long(self):
        import re
        ok, text, _ = self.add(30)
        self.assertIn("in 30 min", text)
        self.assertIn("look again in about 30 min", text)
        self.assertIsNone(re.search(r"\b\d{1,2}:\d\d\b", text))
        self.add(150)
        self.add(600)
        _, full, _ = self.add(20)
        self.assertIn("in 30 min:", full)
        self.assertIn("in 2.5 h:", full)
        self.assertIsNone(re.search(r"\b\d{1,2}:\d\d\b", full))

    def test_the_stop_note_keeps_the_moment_not_a_clock_time(self):
        _, _, w = self.add(30)
        wakeups.stopped(self.runs, "c1")
        n = self.rec()["wake_note"]
        self.assertEqual((n["text"], n["times"]), ("Wake-up {when} cancelled: you stopped this chat.", [w["at"]]))


class Scan(Fixture):
    """wake_own's look doesn't parse every chat record each tick (xhigh review 7)."""

    def test_only_changed_records_and_ones_with_wake_ups_are_read(self):
        for n in range(40):
            chats.save(self.runs, {"id": f"x{n}", "folder": str(self.runs), "kind": "ai"})
        self.add()
        self.assertEqual([r["id"] for r in wakeups.due_records(self.runs)], ["c1"])
        reads = []
        real = json.loads
        with mock.patch.object(wakeups, "json", SimpleNamespace(loads=lambda t: reads.append(1) or real(t))):
            self.assertEqual([r["id"] for r in wakeups.due_records(self.runs)], ["c1"])
            self.assertEqual(len(reads), 1)  # only c1
            chats.update(self.runs, "x7", topic="changed")
            wakeups.due_records(self.runs)
            self.assertEqual(len(reads), 3)  # c1 again, and x7 once
        chats.update(self.runs, "x7", wakeups=[{"id": "q", "at": 1, "note": "n", "set": 0}])
        self.assertEqual(sorted(r["id"] for r in wakeups.due_records(self.runs)), ["c1", "x7"])

    def test_the_tick_reads_no_full_list(self):
        self.add()
        self.due_now()
        with mock.patch.object(chats, "all_records", side_effect=AssertionError("every record read")):
            self.assertEqual(self.tick(), ["c1"])


class Parked(Fixture):
    """W11: he's back and the phone queue starts a parked chat; its own wake-up goes after that start (xhigh 3)."""

    def test_just_unparked_waits_for_the_phone_queues_start(self):
        import remote
        remote._PARKED_SEEN.clear()
        self.add()
        self.due_now()
        view = {"kind": "ai", "chat": "c1", "folder": str(self.runs)}
        fake = SimpleNamespace(RUNS=self.runs, read_job_file=lambda f: None, running=lambda j: False, MAX_LANES=6,
                               find_view=lambda chat: view, state_of=lambda v: "done", question_answered=lambda v: True)
        parked = {"c1": {}}
        spawned = []
        t = time.time()
        with mock.patch("phonequeue.read", lambda runs: {"parked": dict(parked)}), \
                mock.patch.object(remote.subprocess, "Popen", lambda *a, **k: spawned.append(a)):
            self.assertEqual(remote.wake_own(fake, ROOT, now=t), [])  # parked
            parked.clear()  # he's back: the phone queue unparked it and is starting it
            self.assertEqual(remote.wake_own(fake, ROOT, now=t + 30), [])
            self.assertEqual(wakeups.for_page(self.rec())[0]["state"], "parked")
            self.assertEqual(remote.wake_own(fake, ROOT, now=t + remote.PARK_GRACE + 31), ["c1"])
        self.assertEqual(len(spawned), 1)

    def test_a_full_project_waits_without_a_start(self):
        import remote
        remote._PARKED_SEEN.clear()
        self.add()
        self.due_now()
        for n in range(6):
            (self.runs / f"p{n}.json").write_text("{}")
        view = {"kind": "ai", "chat": "c1", "folder": str(self.runs)}
        fake = SimpleNamespace(RUNS=self.runs, MAX_LANES=6, running=lambda j: True,
                               read_job_file=lambda f: {"folder": str(self.runs), "chat": f.stem, "status": "running"},
                               find_view=lambda chat: view, state_of=lambda v: "done", question_answered=lambda v: True)
        with mock.patch("phonequeue.read", lambda runs: {"parked": {}}), \
                mock.patch.object(remote.subprocess, "Popen", side_effect=AssertionError("spawned")):
            self.assertEqual(remote.wake_own(fake, ROOT), [])
        self.assertEqual(wakeups.for_page(self.rec())[0]["state"], "lanes")


class Endpoint(Fixture):
    """POST /api/chat/<id>/wakeup for real (xhigh review 6): 200, then 404; 409 once its process has it."""

    def test_200_then_404_and_409_when_starting(self):
        import ai
        import webapp
        _, _, a = self.add(10)
        _, _, b = self.add(20)
        view = {"kind": "ai", "chat": "c1"}
        with mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "find_view", lambda c: view), \
                mock.patch.object(ai, "_views_changed", lambda: None):
            post = lambda wid: (lambda r: (r[0], json.loads(r[1])["msg"]))(
                webapp.post(ai, "/api/chat/c1/wakeup", {"id": wid}, None))
            self.assertEqual(post(a["id"]), (200, "Wake-up cancelled."))
            self.assertEqual(post(a["id"]), (404, "That wake-up is gone already."))
            wakeups.claim(self.runs, "c1", b["id"])
            self.assertEqual(post(b["id"]), (409, "It's starting now: stop the chat instead."))
            self.assertEqual(len(self.wakes()), 1)
        with mock.patch.object(ai, "find_view", lambda c: None):
            self.assertEqual(webapp.post(ai, "/api/chat/zz/wakeup", {"id": "x"}, None)[0], 404)


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageWhy(unittest.TestCase):
    """The row says why a due one waits (xhigh review 5), and notes' times come out on his own clock (review 4)."""

    def run_js(self, expr, tz="Europe/London"):
        a = PAGE.index("function wakeWhen(at){")
        code = PAGE[a:PAGE.index("async function offWakeup(", a)]
        stubs = 'const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
        js = stubs + code + "\nprocess.stdout.write(JSON.stringify(" + expr + "));\n"
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True,
                                         env={**os.environ, "TZ": tz}).stdout)

    def test_each_reason(self):
        past = time.time() - 60
        for state, extra, want in (("starting", "", "Starting now"), ("asks", "", "Waits for your answer"),
                                   ("parked", "", "Waits until you're back"), ("lanes", "", "Waits for a free lane"),
                                   ("held", ', held_why: "its last run hit its cap"',
                                    "Held: its last run hit its cap, so it waits for you"),
                                   ("", "", "Waking now")):
            html = self.run_js(f'wakeupsHtml({{wakeups: [{{id: "w", at: {past}, note: "n", state: "{state}"{extra}}}]}})')
            self.assertIn(f"⏰ {want}:", html, state)
        html = self.run_js(f'wakeupsHtml({{running: true, wakeups: [{{id: "w", at: {past}, note: "n", state: "asks"}}]}})')
        self.assertIn("Wakes after this run", html)
        html = self.run_js(f'wakeupsHtml({{wakeups: [{{id: "w", at: {time.time() + 600}, note: "n", state: "starting"}}]}})')
        self.assertIn("Starting now", html)

    def test_the_stop_note_on_his_clock(self):
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        at = time.time() + 1800  # (today, so it says "at …")
        expr = f'wakeNoteText({{text: "Wake-up {{when}} cancelled: you stopped this chat.", times: [{at}]}})'
        hm = lambda tz: (lambda d: f"{d.hour % 12 or 12}:{d.minute:02d}")(datetime.fromtimestamp(at, tz))
        utc = self.run_js(expr, "UTC")
        ny = self.run_js(expr, "America/New_York")
        self.assertIn(hm(timezone.utc), utc)
        self.assertIn(hm(ZoneInfo("America/New_York")), ny)
        self.assertNotEqual(utc, ny)
        self.assertTrue(utc.startswith("Wake-up ") and utc.endswith(" cancelled: you stopped this chat."), utc)
        self.assertEqual(self.run_js('wakeNoteText("Stopped waking itself")'), "Stopped waking itself")


class LookAgainIsAnEnd(Fixture):
    """Found by the fix round's real run (2026-11-24): the agent set wake_me and ended "I'll look again in about 2
    minutes…"; ai's progress-note gate (agent.interim_answer) sent it back to wait inside the turn with sleep. With a
    wake-up to come, that answer is an end: both runners skip the send-back."""

    def test_an_answer_that_looks_again_is_an_end_while_a_wake_up_waits(self):
        import agent
        said = "I'll look again in about 2 minutes to append \"third look\" to notes.txt."
        self.assertTrue(agent.interim_answer(said))  # the gate alone would send it back
        (self.runs / "k.json").write_text(json.dumps({"chat": "c1"}))
        with mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)}):
            self.assertFalse(agent.waits_for_wakeup("k", []))
            _, _, w = self.add(2)  # this run set it (the runner keeps its id)
            self.assertTrue(agent.waits_for_wakeup("k", [w["id"]]))
            self.assertFalse(agent.waits_for_wakeup("nobody", [w["id"]]))
        self.assertFalse(wakeups.waiting(self.runs, "", [w["id"]]))

    def test_both_runners_ask_before_sending_it_back(self):
        import agent
        import codex_agent
        a = inspect.getsource(agent.run)
        gate = a[a.index("interim_state[\"n\"] < INTERIM_MAX and interim_answer(answer)"):][:200]
        self.assertIn("and not waits_for_wakeup(me_key, wakes_set)", gate)
        c = inspect.getsource(codex_agent.run)
        gate = c[c.index("agent.interim_answer(said_now)"):][:200]
        self.assertIn("and not agent.waits_for_wakeup(me_key, wakes_set)", gate)


# ---------- the second review of the wake-ups (2026-11-24): findings [0]-[9], each a test that fails on 23fc3c1 ----------

class GateOnlyForThisRunsWakeUps(Fixture):
    """[0]/[9]: an older wake-up, even one 23 h away, switched the progress-note gate off for every later turn."""

    def test_an_old_wake_up_leaves_the_gate_on(self):
        import agent
        said = "The release build is still running."
        self.assertTrue(agent.interim_answer(said))  # the gate sends this back to finish
        (self.runs / "k.json").write_text(json.dumps({"chat": "c1"}))
        _, _, old = self.add(1380, "check the overnight battery drain")  # set by an earlier run of the chat
        with mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)}):
            self.assertFalse(agent.waits_for_wakeup("k", []))  # this run set none: still sent back
            self.assertFalse(agent.waits_for_wakeup("k", ["abcd1234"]))
            self.assertTrue(agent.waits_for_wakeup("k", [old["id"]]))  # one this run set: its end stands

    def test_the_claude_tool_keeps_only_the_ids_it_set_and_a_cancelled_one_no_longer_counts(self):
        import asyncio
        import agent
        (self.runs / "k.json").write_text(json.dumps({"chat": "c1"}))
        out = SimpleNamespace(idle=lambda: None, print=lambda t: None)
        mine: list = []
        with mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)}):
            t = agent.wake_tool("k", out, mine)
            asyncio.run(t.handler({"minutes": 9999, "note": NOTE}))  # refused: nothing kept
            self.assertEqual(mine, [])
            asyncio.run(t.handler({"minutes": 5, "note": NOTE}))
            self.assertEqual([w["id"] for w in self.wakes()], mine)
            self.assertTrue(agent.waits_for_wakeup("k", mine))
            asyncio.run(t.handler({"cancel": mine[0]}))  # it took it off again: the gate is back on
            self.assertFalse(agent.waits_for_wakeup("k", mine))

    def test_the_chatgpt_and_gemini_runner_keeps_them_too(self):
        import codex_agent
        c = inspect.getsource(codex_agent.run)
        branch = c[c.index('if name == "wake_me":'):][:900]
        self.assertIn("wakes_set.append(w[\"id\"])", branch)
        self.assertIn('data.get("cancel")', branch)
        self.assertIn("wakes_set: list = []", c)


class SettleAfterARunEnds(Fixture):
    """[2]: run_job writes "done" before it starts its follow-up (a review's points, his leftover messages); a
    wake-up starting in that gap took the lane and the follow-up was refused."""

    def look(self, view, now):
        import ai
        import remote
        remote._PARKED_SEEN.clear()
        fake = SimpleNamespace(RUNS=self.runs, read_job_file=lambda f: None, running=lambda j: False, MAX_LANES=6,
                               find_view=lambda chat: view, state_of=ai.state_of, alive=ai.alive,
                               question_answered=lambda v: True)
        got = {}

        def tick(runs, running, look, spawn, now=None):
            got["look"] = look("c1")
            return []
        with mock.patch.object(wakeups, "tick", tick), mock.patch("phonequeue.read", lambda runs: {"parked": {}}):
            remote.wake_own(fake, ROOT, now=now)
        return got["look"]

    def test_the_gap_run_job_really_leaves_waits(self):
        """run_job for real (tests/test_run_endings' stand-ins), stopped at the moment it takes his leftover messages,
        just before carry_on_with: the job it left on disk, seen by the tick's look, waits."""
        import ai
        sys.path.insert(0, str(ROOT / "tests"))
        import test_run_endings as tre
        seen = []

        class Late:  # (leftover_messages' answer, read right before carry_on_with)
            def __iter__(self):
                seen.extend(ai.read_job_file(f) for f in ai.RUNS.glob("*.json") if "." not in f.stem)
                return iter(["and make it pinker"])
        r = tre.run(late=Late(), take=None)
        self.assertEqual(r["carried"][0]["msgs"], ["and make it pinker"])  # its follow-up
        job = seen[0]
        self.assertEqual((job["status"], job["pid"]), ("done", os.getpid()))  # "done", its own process still alive
        view = {**job, "kind": "ai", "chat": "c1", "live": True}
        import remote
        self.assertEqual(self.look(view, job["ended"] + 5), "running")  # before: None, and _wakeme was spawned
        # (this test's process stands in for the job's: its command line as start() launches it, ai.py _job <folder> 1)
        as_job = lambda pid: f"python -I ai.py _job {job['folder']} 1" if pid == os.getpid() else ""
        with mock.patch.object(wakeups, "_cmd", as_job):
            self.assertEqual(self.look(view, job["ended"] + remote.END_GRACE + 60), "running")  # still starting it
            self.assertIsNone(self.look({**view, "pid": dead_pid()}, job["ended"] + remote.END_GRACE + 60))
            self.assertIsNone(self.look(view, job["ended"] + remote.SETTLE_MAX + 5))  # (hung or reused: not forever)
        with mock.patch.object(wakeups, "_cmd", lambda pid: "python -I ai.py chat"):  # a foreground run's process
            self.assertIsNone(self.look(view, job["ended"] + remote.END_GRACE + 60))  # lives on: not waited for

    def test_the_tick_leaves_it_waiting_and_starts_it_after(self):
        import remote
        self.add()
        self.due_now()
        t = time.time()
        view = {"kind": "ai", "chat": "c1", "folder": str(self.runs), "status": "done", "ended": t - 3, "live": True}
        import ai
        fake = SimpleNamespace(RUNS=self.runs, read_job_file=lambda f: None, running=lambda j: False, MAX_LANES=6,
                               find_view=lambda chat: view, state_of=ai.state_of, alive=ai.alive,
                               question_answered=lambda v: True)
        spawned = []
        remote._PARKED_SEEN.clear()
        with mock.patch("phonequeue.read", lambda runs: {"parked": {}}), \
                mock.patch.object(remote.subprocess, "Popen", lambda *a, **k: spawned.append(a)):
            self.assertEqual(remote.wake_own(fake, ROOT, now=t), [])
            self.assertEqual(wakeups.for_page(self.rec())[0]["state"], "running")
            self.assertEqual(remote.wake_own(fake, ROOT, now=t + remote.END_GRACE + 1), ["c1"])
        self.assertEqual(len(spawned), 1)


class ClaimsFollowTheProcess(Fixture):
    """[3]/[7]: a claim lived 120 s by the clock: a slow start (the Mac asleep mid-start) was cancelled "successfully",
    dropped as dead and never counted; the tick acted on its stale copy."""

    def test_a_live_claim_outlasts_the_hold_and_cancel_stays_refused(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()
        wakeups.claim(self.runs, "c1", w["id"])  # (this process: alive)
        later = time.time() + wakeups.FIRING_HOLD + 600
        self.tick(now=later)
        got = self.wakes()
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].get("claimed"))
        self.assertNotIn("wake_note", self.rec() or {})
        self.assertEqual(wakeups.cancel(self.runs, "c1", w["id"], now=later), "starting")
        self.assertEqual(wakeups.for_page(self.rec(), now=later)[0]["state"], "starting")
        self.assertEqual(len(self.spawned), 1)
        wakeups.started_ok(self.runs, "c1", w["id"])  # its start finished
        self.assertEqual(self.rec()["self_wakes"], 1)  # counted (before: dropped, never counted)

    def test_a_claim_made_as_the_tick_read_its_copy_is_left_alone(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()
        stale = [self.rec()]  # the tick's copy: firing, not claimed
        wakeups.claim(self.runs, "c1", w["id"])  # its process claims it at the 120 s mark
        self.tick(now=time.time() + wakeups.FIRING_HOLD + 1, records=stale)
        got = self.wakes()
        self.assertTrue(got and got[0].get("claimed"))  # before: failed() erased the claim and it fired again
        self.assertNotIn("tries", got[0])
        self.assertEqual(len(self.spawned), 1)

    def test_a_pid_now_naming_another_process_is_a_dead_claim(self):
        import threading
        proc = subprocess.Popen(["sleep", "30"])
        threading.Thread(target=proc.wait, daemon=True).start()
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.claim_by(w["id"], proc.pid)  # alive, but not ai.py _wakeme
        self.tick(now=time.time() + wakeups.FIRING_HOLD + 5)
        self.assertEqual(self.wakes(), [])
        self.assertIn("its start ended without a word", self.rec()["wake_note"]["text"])

    def test_a_dead_claimant_with_his_own_run_going_is_not_counted_as_started(self):
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.claim_by(w["id"], dead_pid())
        self.tick(running={"c1": "what's the battery like now?"}, now=time.time() + wakeups.FIRING_HOLD + 5)
        self.assertEqual(self.wakes(), [])
        self.assertFalse(self.rec().get("self_wakes"))  # before: counted as one more in a row
        self.assertIn("its start ended without a word", self.rec()["wake_note"]["text"])

    def test_a_claimant_hung_past_the_limit_is_stopped_then_handled_as_dead(self):
        import threading
        proc = subprocess.Popen(["sleep", "30"])
        threading.Thread(target=proc.wait, daemon=True).start()
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.claim_by(w["id"], proc.pid, mono=wakeups._mono() - wakeups.CLAIM_MAX - 5)
        cmd = f"python -I ai.py _wakeme c1 {w['id']}"
        with mock.patch.object(wakeups, "_cmd", lambda pid: cmd if pid == proc.pid and proc.poll() is None else ""):
            self.tick(now=time.time() + 30)
            for _ in range(50):
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
            self.assertEqual(proc.poll(), -15)  # SIGTERM
            self.tick(now=time.time() + 31)
        self.assertEqual(self.wakes(), [])
        self.assertEqual(len(self.spawned), 1)

    def test_a_claimant_not_yet_at_the_limit_is_left(self):
        import threading
        proc = subprocess.Popen(["sleep", "30"])
        threading.Thread(target=proc.wait, daemon=True).start()
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        _, _, w = self.add()
        self.due_now()
        self.tick()
        self.claim_by(w["id"], proc.pid, mono=wakeups._mono() - 60)
        with mock.patch.object(wakeups, "_cmd", lambda pid: f"python -I ai.py _wakeme c1 {w['id']}"):
            self.tick(now=time.time() + 3600)  # an hour by the wall clock (the Mac slept): still its start
            self.assertEqual(wakeups.cancel(self.runs, "c1", w["id"]), "starting")
        self.assertIsNone(proc.poll())
        self.assertEqual(len(self.wakes()), 1)

    def test_an_error_while_his_own_run_goes_is_a_try_not_a_start(self):
        import ai
        _, _, w = self.add()
        lane = self.runs / "proj"
        with mock.patch.object(ai, "RUNS", self.runs), \
                mock.patch.object(ai, "wake_chat", side_effect=RuntimeError("boom")), \
                mock.patch.object(ai, "find_view", lambda c: {"folder": str(lane), "chat": "c1"}), \
                mock.patch.object(ai, "running_lane_of_chat", lambda f, c: lane), \
                mock.patch.object(ai, "read_job", lambda f: {"task": "how's the battery?", "chat": "c1"}):
            with self.assertRaises(RuntimeError):
                ai.wake_me_start("c1", w["id"])
        self.assertEqual(self.wakes()[0]["tries"], 1)
        self.assertFalse(self.rec().get("self_wakes"))  # before: counted as started

    def test_an_error_after_its_own_turn_began_counts_as_started(self):
        import ai
        _, _, w = self.add()
        lane = self.runs / "proj"
        with mock.patch.object(ai, "RUNS", self.runs), \
                mock.patch.object(ai, "wake_chat", side_effect=RuntimeError("boom")), \
                mock.patch.object(ai, "find_view", lambda c: {"folder": str(lane), "chat": "c1"}), \
                mock.patch.object(ai, "running_lane_of_chat", lambda f, c: lane), \
                mock.patch.object(ai, "read_job", lambda f: {"task": wakeups.note_for(w), "chat": "c1"}):
            with self.assertRaises(RuntimeError):
                ai.wake_me_start("c1", w["id"])
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.rec()["self_wakes"], 1)


class OnlyHisStopDrops(Fixture):
    """[4]/[8]: the tick dropped every wake-up with "you stopped this chat" after any run that ended "stopped": ai's own
    stop for an edit of his last message, a signal."""

    def setUp(self):
        super().setUp()
        import io
        import ai
        self.ai = ai
        self.proj = self.runs / "proj"
        self.proj.mkdir()
        chats.update(self.runs, "c1", folder=str(self.proj))
        self.ps = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "con", ai.Console(file=io.StringIO())),
                   mock.patch.object(ai, "_views_changed", lambda: None)]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in reversed(self.ps):
            p.stop()
        super().tearDown()

    def running_job(self):
        import threading
        proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
        threading.Thread(target=proc.wait, daemon=True).start()
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.ai.write_job(self.proj, {"chat": "c1", "folder": str(self.proj), "status": "running",
                                      "started": time.time(), "pid": proc.pid, "task": "x"})

    def wake_own(self, now):
        """The real wake_own, with the view the job file gives (as _build_views copies it for a live job)."""
        import remote
        remote._PARKED_SEEN.clear()
        job = self.ai.read_job(self.proj)
        view = {**job, "kind": "ai", "chat": "c1", "live": True}
        fake = SimpleNamespace(RUNS=self.runs, read_job_file=self.ai.read_job_file, running=self.ai.running,
                               MAX_LANES=6, find_view=lambda chat: view, state_of=self.ai.state_of,
                               alive=self.ai.alive, question_answered=lambda v: True)
        with mock.patch("phonequeue.read", lambda runs: {"parked": {}}), \
                mock.patch.object(remote.subprocess, "Popen", lambda *a, **k: self.spawned.append(a)):
            return remote.wake_own(fake, ROOT, now=now)

    def test_his_stop_is_marked_and_ais_own_isnt(self):
        self.running_job()
        self.ai.stop(self.proj)
        self.assertEqual(self.ai.read_job(self.proj).get("stopped_by"), "him")
        self.running_job()
        self.ai.stop(self.proj, his=False)
        self.assertNotIn("stopped_by", self.ai.read_job(self.proj))
        self.assertIn('"stopped_by")', inspect.getsource(self.ai._build_views))  # the view carries it

    def test_an_edits_stop_keeps_them_through_the_restart_gap_and_after(self):
        self.add()
        self.running_job()
        self.ai.stop(self.proj, his=False)  # webapp.edit_latest, before its new start
        self.due_now()
        t = time.time()
        self.assertEqual(self.wake_own(t + 5), [])  # (before: dropped, "you stopped this chat")
        self.assertEqual(len(self.wakes()), 1)
        self.assertNotIn("wake_note", self.rec())
        import remote
        self.assertEqual(self.wake_own(t + remote.END_GRACE + 5), [])  # its restart never came: held for him
        self.assertEqual(len(self.wakes()), 1)
        row = wakeups.for_page(self.rec())[0]
        self.assertEqual((row["state"], row["held_why"]), ("held", "its last run was stopped or paused"))
        self.assertEqual(self.spawned, [])

    def test_his_stop_still_drops_them_at_the_tick(self):
        self.running_job()
        self.ai.stop(self.proj)  # (ai.stop already dropped any)
        self.add()  # (as if one were left)
        self.due_now()
        import remote
        self.wake_own(time.time() + remote.END_GRACE + 5)
        self.assertEqual(self.wakes(), [])
        self.assertIn("cancelled: you stopped this chat", self.rec()["wake_note"]["text"])

    def test_a_signal_stop_is_held_not_dropped(self):
        self.add()
        self.due_now()
        self.ai.write_job(self.proj, {"chat": "c1", "folder": str(self.proj), "status": "stopped",
                                      "started": time.time() - 600, "ended": time.time() - 300, "pid": dead_pid(), "task": "x"})
        self.assertEqual(self.wake_own(time.time()), [])
        self.assertEqual(wakeups.for_page(self.rec())[0]["state"], "held")
        self.assertEqual(len(self.wakes()), 1)


class RowsAsTheCodeDoes(Fixture):
    """[5]: W14's "the project gone" had no note; W19 spawned a refused start every tick when a lane was held by a copy
    that couldn't merge."""

    def test_the_project_folder_gone_drops_them_with_why(self):
        import ai
        _, _, w = self.add()
        self.add(40, "a second")
        view = {"kind": "ai", "chat": "c1", "folder": str(self.runs / "gone-project")}
        with mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "find_view", lambda c: view):
            self.assertEqual(ai.wake_me_start("c1", w["id"]), "gone")
        self.assertEqual(self.wakes(), [])
        self.assertIn("its project folder gone-project isn't there any more", self.rec()["wake_note"]["text"])

    def test_the_chat_gone_drops_them_quietly(self):
        import ai
        _, _, w = self.add()
        with mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "find_view", lambda c: None):
            self.assertEqual(ai.wake_me_start("c1", w["id"]), "gone")
        self.assertEqual(self.wakes(), [])
        self.assertIsNone(self.rec().get("wake_note"))

    def test_a_full_project_refusal_is_tried_again_after_a_rest_not_every_tick(self):
        _, _, w = self.add()
        self.due_now()
        t = time.time()
        self.tick(now=t)
        wakeups.claim(self.runs, "c1", w["id"], now=t + 1)
        wakeups.failed(self.runs, "c1", w["id"], "proj already has 6 chats working. Wait for one to finish.",
                       counted=False, now=t + 2)
        for n in range(1, 9):  # four minutes of ticks
            self.tick(now=t + 2 + n * 30)
        self.assertEqual(len(self.spawned), 1)  # before: one more start every tick
        self.assertEqual(wakeups.for_page(self.rec(), now=t + 200)[0]["state"], "lanes")
        self.tick(now=t + 2 + wakeups.BUSY_RETRY + 1)
        self.assertEqual(len(self.spawned), 2)
        self.assertNotIn("tries", self.wakes()[0])


class AgentCancels(Fixture):
    """[6]: the agent couldn't take off or move a wake-up it no longer needed."""

    def test_cancel_alone_takes_one_off(self):
        _, set_a, a = self.add(10, "check the build")
        _, _, b = self.add(20, "check the drain")
        self.assertIn(f"Its id is {a['id']}", set_a)
        ok, text, w = wakeups.add(self.runs, "c1", None, None, cancel=a["id"])
        self.assertTrue(ok, text)
        self.assertIsNone(w)
        self.assertTrue(text.startswith("Cancelled: the wake-up «check the build» won't come"))
        self.assertIn(f"in 20 min: check the drain (id {b['id']})", text)
        self.assertEqual([x["id"] for x in self.wakes()], [b["id"]])

    def test_cancel_with_minutes_and_note_moves_it(self):
        _, _, a = self.add(10, "check the build")
        ok, text, w = wakeups.add(self.runs, "c1", 45, "check the build again", cancel=a["id"])
        self.assertTrue(ok, text)
        self.assertIn("in place of «check the build»", text)
        self.assertTrue(text.startswith("Set: ai wakes this chat in 45 min"))
        self.assertEqual([(x["id"], x["note"]) for x in self.wakes()], [(w["id"], "check the build again")])

    def test_moving_one_when_three_wait(self):
        ids = [self.add(m, f"n{m}")[2]["id"] for m in (10, 20, 30)]
        ok, text, _ = self.add(40, "a fourth")
        self.assertFalse(ok)
        for i in ids:
            self.assertIn(f"(id {i})", text)
        self.assertIn("wake_me with cancel", text)
        self.assertNotIn("Rohit can cancel one", text)
        ok, _, _ = wakeups.add(self.runs, "c1", 40, "a fourth", cancel=ids[0])
        self.assertTrue(ok)
        self.assertEqual(len(self.wakes()), 3)

    def test_a_wrong_id_or_one_starting_is_refused_and_nothing_changes(self):
        _, _, a = self.add(10)
        ok, text, _ = wakeups.add(self.runs, "c1", None, None, cancel="nope")
        self.assertFalse(ok)
        self.assertIn(f"no wake-up with id nope is waiting in this chat (waiting: in 10 min: {NOTE} (id {a['id']}))", text)
        ok, text, _ = wakeups.add(self.runs, "c1", 30, "new", cancel="nope")
        self.assertFalse(ok)
        self.assertTrue(text.startswith("Not set: no wake-up with id nope"))
        wakeups.claim(self.runs, "c1", a["id"])
        ok, text, _ = wakeups.add(self.runs, "c1", None, None, cancel=a["id"])
        self.assertFalse(ok)
        self.assertIn("starting this chat now", text)
        self.assertEqual([x["id"] for x in self.wakes()], [a["id"]])

    def test_cancel_works_after_six_in_a_row(self):
        _, _, a = self.add(10)
        chats.update(self.runs, "c1", self_wakes=6)
        self.assertTrue(wakeups.add(self.runs, "c1", None, None, cancel=a["id"])[0])
        self.assertEqual(self.wakes(), [])

    def test_the_woken_note_lists_the_others_with_their_ids(self):
        import ai
        _, _, a = self.add(10, "first")
        _, _, b = self.add(50, "second")
        notes = []
        with mock.patch.object(ai, "RUNS", self.runs), \
                mock.patch.object(ai, "wake_chat", lambda chat, on, note=None: notes.append(note) or "woken"):
            ai.wake_me_start("c1", a["id"])
        self.assertTrue(wakeups.NOTE_RE.match(notes[0]))
        self.assertIn(f"Still waiting in this chat: in 50 min: second (id {b['id']})", notes[0])
        self.assertNotIn(f"(id {a['id']})", notes[0])
        self.assertTrue(notes[0].endswith(")"))
        self.assertNotIn("Still waiting", wakeups.note_for({"note": "x", "set": 0}))  # none: nothing added

    def test_every_engine_gets_cancel_in_its_schema(self):
        import codex_agent
        spec = next(t for t in codex_agent.tool_specs(False) if t["name"] == "wake_me")
        self.assertIn("cancel", spec["inputSchema"]["properties"])
        self.assertEqual(spec["inputSchema"]["required"], [])
        self.assertIn("cancel", wakeups.DESCRIPTION)

    def test_the_chat_shows_a_cancel_as_a_note(self):
        rows = [{"type": "user", "message": {"role": "user", "content": "go"}},
                {"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": "w1", "name": "mcp__ai__wake_me", "input": {"cancel": "ab12cd34"}}]}},
                {"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "w1",
                     "content": [{"type": "text", "text": "Cancelled: the wake-up «check the build» won't come; none is waiting now."}]}]}}]
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", lambda sid: f):
            items = chats.transcript("s", 50, rich=True, live={}, running=False)[0]
        notes = [t for who, t in items if who == "note"]
        self.assertIn("⏰ Took off its own wake-up: check the build", notes)
        self.assertFalse(any(t.startswith("⏰ Wake-up not set") for t in notes))


if __name__ == "__main__":
    unittest.main()
