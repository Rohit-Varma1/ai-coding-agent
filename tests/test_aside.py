"""Side questions that don't steer a running job (aside.py, 2026-11-24, CASES.md "Side questions"): "/btw <question>"
or Ask aside is answered by a read-only, one-turn copy of the chat, never by the job; its answer is its own bubble.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import ai  # noqa: E402
import aside  # noqa: E402
import chats  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402


class Question(unittest.TestCase):
    def test_btw_and_its_words(self):
        self.assertEqual(aside.question("/btw why that colour?"), "why that colour?")
        self.assertEqual(aside.question("  /BTW: what version\n is on my Pixel?"), "what version is on my Pixel?")
        self.assertEqual(aside.question("/btw"), "")
        self.assertIsNone(aside.question("/btwx no"))
        self.assertIsNone(aside.question("btw why that colour?"))  # only the command: a plain "btw" is a message
        self.assertIsNone(aside.question("why /btw"))
        self.assertIsNone(aside.question(None))


class Model(unittest.TestCase):
    def test_the_quick_one_of_the_same_engine(self):
        offered = ai.models()
        self.assertEqual(aside.pick_model("claude", None, offered), "claude-haiku-5-5")
        self.assertEqual(aside.pick_model("chatgpt", "", offered), "gpt-6-luna")

    def test_his_pick_of_the_same_engine_only(self):
        offered = ["claude-opus-5-5", "claude-haiku-5-5", "gpt-6-astra", "gpt-6-luna", "gemini-3.8-flash"]
        self.assertEqual(aside.pick_model("claude", "claude-opus-5-5", offered), "claude-opus-5-5")
        self.assertEqual(aside.pick_model("claude", "gpt-6-astra", offered), "claude-haiku-5-5")  # another engine's
        self.assertEqual(aside.pick_model("claude", "claude-nope", offered), "claude-haiku-5-5")  # not offered
        self.assertEqual(aside.pick_model("gemini", None, offered), "gemini-3.8-flash")

    def test_the_quick_one_not_offered(self):
        self.assertEqual(aside.quick_model("gemini", ["gemini-4-neon", "gemini-4-argon"], "gemini-4-neon"), "gemini-4-neon")
        self.assertEqual(aside.quick_model("gemini", ["gemini-4-neon", "gemini-3.9-flash"], "gemini-4-neon"), "gemini-3.9-flash")
        self.assertEqual(aside.quick_model("chatgpt", ["gpt-6-astra"], None), "gpt-6-astra")


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name) / "runs"
        self.runs.mkdir()
        self.folder = Path(self.d.name) / "proj"
        self.folder.mkdir()
        chats.save(self.runs, {"id": "c1", "folder": str(self.folder), "kind": "ai", "session": "s-old",
                               "model": "claude-opus-5-5", "billing": "plan", "task": "make the watch face"})
        self.job = {"chat": "c1", "status": "running", "started": time.time() - 60, "model": "claude-opus-5-5"}
        self.spawned = []
        self.patches = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "read_job", lambda f: self.job),
                        mock.patch.object(ai, "running", lambda j: bool(j) and j.get("status") == "running"),
                        mock.patch.object(ai, "job_folder", return_value=self.folder),
                        mock.patch.object(ai, "say"), mock.patch.object(ai, "start"),
                        mock.patch.object(aside, "spawn", lambda a, chat, aid: self.spawned.append((chat, aid)) or 4242)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.d.cleanup()

    def view(self, **more):
        return {"chat": "c1", "kind": "ai", "live": True, "folder": str(self.folder), "model": "claude-opus-5-5",
                "engine": "claude", "session": "s-old", **more}


class Send(Base):
    def test_btw_while_a_job_runs_never_reaches_it(self):
        (self.runs / f"{ai.run_key(self.folder)}.session").write_text("s-live")  # the conversation the job writes now
        code, reply = webapp.send(ai, self.view(), {"mode": "auto", "text": "/btw why that colour?"})
        self.assertEqual(code, 200, reply)
        ai.say.assert_not_called()
        ai.start.assert_not_called()
        self.assertFalse(ai.inbox_file(self.folder).exists())
        recs = aside.records(self.runs, "c1")
        self.assertEqual(len(recs), 1)
        a = recs[0]
        self.assertEqual((a["q"], a["status"], a["model"], a["session"], a["running"], a["billing"]),
                         ("why that colour?", "thinking", "claude-haiku-5-5", "s-live", True, "plan"))
        self.assertEqual(self.spawned, [("c1", a["id"])])
        self.assertIn("never sees it", reply["msg"])

    def test_urgent_btw_is_still_an_aside(self):
        code, _ = webapp.send(ai, self.view(), {"mode": "urgent", "text": "/btw what's left?"})
        self.assertEqual(code, 200)
        ai.say.assert_not_called()

    def test_no_job_running_nothing_is_started(self):
        self.job = {"chat": "c1", "status": "done"}
        code, reply = webapp.send(ai, self.view(live=True), {"mode": "auto", "text": "/btw what did we pick?"})
        self.assertEqual(code, 200, reply)
        ai.start.assert_not_called()
        ai.say.assert_not_called()
        a = aside.records(self.runs, "c1")[0]
        self.assertEqual((a["session"], a["running"]), ("s-old", False))
        self.assertIn("nothing is started", reply["msg"])

    def test_the_aside_endpoint_takes_the_box_words_and_his_model(self):
        with mock.patch.object(ai, "find_view", return_value=self.view()):
            code, body, _ = webapp.post(ai, "/api/chat/c1/aside", {"text": "why that colour?", "aside_model": "claude-sonnet-5-5"}, None)
        self.assertEqual(code, 200, body)
        a = aside.records(self.runs, "c1")[0]
        self.assertEqual((a["q"], a["model"]), ("why that colour?", "claude-sonnet-5-5"))
        ai.say.assert_not_called()

    def test_a_chatgpt_chat_asks_on_its_own_engine_and_plan(self):
        code, _ = webapp.send(ai, self.view(model="gpt-6-astra", engine="chatgpt"), {"text": "/btw why?"})
        self.assertEqual(code, 200)
        a = aside.records(self.runs, "c1")[0]
        self.assertEqual((a["engine"], a["model"], a["billing"]), ("chatgpt", "gpt-6-luna", "plan"))

    def test_a_credits_chat_stays_on_credits(self):
        chats.update(self.runs, "c1", billing="credits")
        webapp.send(ai, self.view(), {"text": "/btw why?"})
        self.assertEqual(aside.records(self.runs, "c1")[0]["billing"], "credits")

    def test_at_most_three(self):
        for i in range(3):
            self.assertEqual(webapp.send(ai, self.view(), {"text": f"/btw q{i}"})[0], 200)
        with mock.patch.object(aside, "_alive", return_value=True):
            code, reply = webapp.send(ai, self.view(), {"text": "/btw q4"})
        self.assertEqual(code, 429)
        self.assertEqual(len(aside.records(self.runs, "c1")), 3)
        self.assertEqual(len(self.spawned), 3)

    def test_refusals(self):
        code, reply = webapp.send(ai, self.view(), {"text": "/btw"})
        self.assertEqual(code, 400)
        self.assertIn("after /btw", reply["msg"])
        code, reply = webapp.send(ai, self.view(), {"text": "/btw what's this?", "pictures": ["data:image/png;base64,AAAA"]})
        self.assertEqual(code, 400)
        self.assertIn("words only", reply["msg"])
        code, reply = webapp.send(ai, {"chat": "app-x", "kind": "app", "session": "x", "folder": str(self.folder)},
                                  {"text": "/btw why?"})
        self.assertEqual(code, 404)
        chats.update(self.runs, "c1", moved={"url": "https://box"})
        code, reply = webapp.send(ai, self.view(), {"text": "/btw why?"})
        self.assertEqual(code, 409)
        self.assertEqual(aside.records(self.runs, "c1"), [])
        ai.say.assert_not_called()
        ai.start.assert_not_called()

    def test_the_old_phone_page_routes_btw_too(self):
        import remote
        code, _ = remote.send_to_chat(ai, self.view(), "auto", "/btw why?", "t")
        self.assertEqual(code, 200)
        ai.say.assert_not_called()
        self.assertEqual(len(aside.records(self.runs, "c1")), 1)

    def test_a_plain_message_still_steers(self):
        webapp.send(ai, self.view(), {"text": "make it blue"})
        ai.say.assert_called_once()
        self.assertEqual(aside.records(self.runs, "c1"), [])


class FakeConsult:
    def __init__(self, found=None, sleep=0.0):
        self.calls, self.found, self.sleep = [], found, sleep

    async def __call__(self, *args, **kw):
        self.calls.append((args, kw))
        if self.sleep:
            await asyncio.sleep(self.sleep)
        return dict(self.found or {"text": "Teal, because the drafts' blue clashed with the Pixel's wallpaper.",
                                   "session": "s-fork", "steps": [], "error": None, "cost": 0.0123})


class Run(Base):
    def ask(self, text="/btw why that colour?", **view):
        code, reply = webapp.send(ai, self.view(**view), {"text": text})
        self.assertEqual(code, 200, reply)
        return reply["aside"]

    def test_a_read_only_fork_on_the_quick_model_answers(self):
        aid = self.ask()
        fake = FakeConsult()
        with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork") as forked, \
                mock.patch("agent.clean_environment") as env:
            a = aside.run(ai, "c1", aid)
        (engine, folder, prompt, model, effort, session, _say, owner, lead), kw = fake.calls[0]
        self.assertEqual((engine, model, effort, session, lead), ("claude", "claude-haiku-5-5", "low", "s-old", "claude"))
        self.assertEqual(Path(folder), self.folder)
        self.assertIn("why that colour?", prompt)
        self.assertIn("never sees this question", prompt)
        self.assertEqual((kw["fork"], kw["read_only"], kw["shell"], kw["keep_env"]), (True, True, False, False))
        env.assert_called_once_with(None)  # on the plan: Claude Code's own sign-in
        forked.assert_called_once_with("s-fork", self.runs)
        self.assertEqual((a["status"], a["fork"]), ("answered", "s-fork"))
        self.assertIn("Teal", a["answer"])
        ai.say.assert_not_called()
        self.assertFalse(ai.inbox_file(self.folder).exists())

    def test_cost_counts_in_the_chat_spend_on_the_plan(self):
        chats.update(self.runs, "c1", plan_cost=1.0, total_cost=2.0)
        aid = self.ask()
        with mock.patch.object(team, "consult", FakeConsult()), mock.patch("history.note_fork"), \
                mock.patch("agent.clean_environment"):
            aside.run(ai, "c1", aid)
        rec = chats.load(self.runs, "c1")
        self.assertAlmostEqual(rec["plan_cost"], 1.0123)
        self.assertEqual(rec["total_cost"], 2.0)
        self.assertAlmostEqual(aside.records(self.runs, "c1")[0]["cost"], 0.0123)

    def test_cost_on_credits_and_the_api_key(self):
        chats.update(self.runs, "c1", billing="credits", total_cost=2.0)
        aid = self.ask()
        fake = FakeConsult()
        with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork"), \
                mock.patch("agent.clean_environment") as env, mock.patch("agent.load_key", return_value="sk-ant-x"):
            aside.run(ai, "c1", aid)
        env.assert_called_once_with("sk-ant-x")
        self.assertTrue(fake.calls[0][1]["keep_env"])
        self.assertAlmostEqual(chats.load(self.runs, "c1")["total_cost"], 2.0123)

    def test_no_api_key_is_said_on_the_bubble(self):
        chats.update(self.runs, "c1", billing="credits")
        aid = self.ask()
        with mock.patch.object(team, "consult", FakeConsult()) as fake, \
                mock.patch("agent.load_key", side_effect=SystemExit("No API key yet.")):
            a = aside.run(ai, "c1", aid)
        self.assertEqual((a["status"], a["error"]), ("error", "No API key yet."))

    def test_failure_is_said_and_nothing_else_changes(self):
        aid = self.ask()
        fake = FakeConsult({"text": "", "session": None, "error": "You've hit your 5-hour limit", "steps": []})
        before = chats.load(self.runs, "c1")
        with mock.patch.object(team, "consult", fake), mock.patch("agent.clean_environment"):
            a = aside.run(ai, "c1", aid)
        self.assertEqual((a["status"], a["error"]), ("error", "You've hit your 5-hour limit"))
        self.assertEqual(chats.load(self.runs, "c1"), before)
        ai.say.assert_not_called()
        ai.start.assert_not_called()

    def test_failure_said_as_if_answered_is_an_error(self):
        """Claude Code puts "Not logged in" or a limit in its text with an error result (the loopback check)."""
        aid = self.ask()
        fake = FakeConsult({"text": "Not logged in · Please run /login", "session": "s-f",
                            "error": "Not logged in · Please run /login", "steps": [], "cost": 0.0})
        with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork"), mock.patch("agent.clean_environment"):
            a = aside.run(ai, "c1", aid)
        self.assertEqual((a["status"], a["error"], a["answer"]), ("error", "Not logged in · Please run /login", ""))

    def test_failure_when_it_takes_too_long(self):
        aid = self.ask()
        with mock.patch.object(team, "consult", FakeConsult(sleep=5)), mock.patch("agent.clean_environment"):
            a = aside.run(ai, "c1", aid, timeout=0.2)
        self.assertEqual(a["status"], "error")
        self.assertIn("no answer within", a["error"])

    def test_a_chat_with_no_conversation_yet_gets_its_task(self):
        chats.update(self.runs, "c1", session=None)
        aid = self.ask(session=None)
        fake = FakeConsult()
        with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork"), mock.patch("agent.clean_environment"):
            aside.run(ai, "c1", aid)
        args, kw = fake.calls[0]
        self.assertIsNone(args[5])
        self.assertFalse(kw["fork"])
        self.assertIn("make the watch face", args[2])

    def test_gemini_and_chatgpt_on_their_own_engines(self):
        for model, engine, quick in (("gemini-4-neon", "gemini", "gemini-3.8-flash"), ("gpt-6-astra", "chatgpt", "gpt-6-luna")):
            aid = self.ask(model=model, engine=engine)
            fake = FakeConsult()
            with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork"):
                aside.run(ai, "c1", aid)
            args, kw = fake.calls[0]
            self.assertEqual((args[0], args[3], kw["shell"], kw["read_only"], kw["keep_env"]), (engine, quick, False, True, False))

    def test_run_only_once(self):
        aid = self.ask()
        with mock.patch.object(team, "consult", FakeConsult()) as fake, mock.patch("history.note_fork"), \
                mock.patch("agent.clean_environment"):
            aside.run(ai, "c1", aid)
            aside.run(ai, "c1", aid)  # answered already: not asked again
        self.assertEqual(len(fake.calls), 1)


class Records(Base):
    def test_dead_process_is_said_after_the_grace(self):
        aside._change(self.runs, "c1", add={"id": "a1", "q": "q", "at": time.time() - 100, "status": "thinking",
                                             "pid": 999999})
        aside._change(self.runs, "c1", add={"id": "a2", "q": "q", "at": time.time(), "status": "thinking", "pid": 999999})
        got = {r["id"]: r for r in aside.records(self.runs, "c1")}
        self.assertEqual(got["a1"]["status"], "error")
        self.assertIn("stopped before it answered", got["a1"]["error"])
        self.assertEqual(got["a2"]["status"], "thinking")  # just begun: its process may only be slow to show
        with mock.patch.object(aside, "_alive", return_value=True):
            self.assertEqual(aside.records(self.runs, "c1")[0]["status"], "thinking")

    def test_kept_to_the_last_ones(self):
        for i in range(aside.KEEP + 5):
            aside._change(self.runs, "c1", add={"id": f"a{i}", "q": "q", "at": i, "status": "answered"})
        got = aside.records(self.runs, "c1")
        self.assertEqual((len(got), got[0]["id"]), (aside.KEEP, "a5"))

    def test_the_stamp_changes(self):
        before = aside.stamp(self.runs, "c1")
        aside._change(self.runs, "c1", add={"id": "a1", "q": "q", "at": 1, "status": "thinking"})
        mid = aside.stamp(self.runs, "c1")
        time.sleep(0.01)
        aside._change(self.runs, "c1", "a1", status="answered", answer="yes")
        self.assertEqual(len({before, mid, aside.stamp(self.runs, "c1")}), 3)


class Place(unittest.TestCase):
    def test_where_he_asked(self):
        items = [("you", "do it"), ("claude", "on it"), ("step", "x"), ("claude", "done")]
        times = [10, 11, 20, 30]
        got, t = aside.place(items, times, [{"id": "a", "q": "why?", "at": 15, "status": "answered", "answer": "because"}])
        self.assertEqual([w for w, _ in got], ["you", "claude", "aside", "step", "claude"])
        self.assertEqual(t, [10, 11, 15, 20, 30])
        card = json.loads(got[2][1])
        self.assertEqual((card["q"], card["answer"], card["status"]), ("why?", "because", "answered"))

    def test_after_everything_said_and_without_times(self):
        got, t = aside.place([("you", "a")], [10], [{"id": "a", "at": 50}])
        self.assertEqual(([w for w, _ in got], t), (["you", "aside"], [10, 50]))
        got, t = aside.place([("you", "a"), ("claude", "b")], [], [{"id": "a", "at": 50}])
        self.assertEqual(([w for w, _ in got], t), (["you", "claude", "aside"], []))


class ReadOnly(unittest.TestCase):
    """team.consult with shell=False: no command runs at all."""

    def test_claude_gets_no_bash(self):
        import claude_agent_sdk
        seen = {}

        async def fake_query(prompt, options):
            seen["tools"], seen["allowed"] = list(options.tools), list(options.allowed_tools)
            seen["fork"], seen["resume"] = options.fork_session, options.resume
            if False:
                yield None
        env = {k: v for k, v in os.environ.items()}
        try:
            with mock.patch.object(claude_agent_sdk, "query", fake_query):
                asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", "s1", lambda l: None, "Rohit",
                                         "claude", fork=True, rules="r", read_only=True, shell=False))
            self.assertEqual(seen["tools"], ["Read", "Glob", "Grep"])
            self.assertEqual(seen["allowed"], ["Read", "Glob", "Grep"])
            self.assertEqual((seen["fork"], seen["resume"]), (True, "s1"))
            with mock.patch.object(claude_agent_sdk, "query", fake_query):  # the teammate, as before
                asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", None, lambda l: None, "Rohit",
                                         "claude", rules="r"))
            self.assertIn("Bash", seen["tools"])
        finally:
            os.environ.clear()
            os.environ.update(env)

    def test_keep_env_leaves_the_api_key(self):
        import claude_agent_sdk

        async def fake_query(prompt, options):
            if False:
                yield None
        env = {k: v for k, v in os.environ.items()}
        try:
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test"
            with mock.patch.object(claude_agent_sdk, "query", fake_query):
                asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", None, lambda l: None, "Rohit",
                                         "claude", rules="r", read_only=True, shell=False, keep_env=True))
            self.assertEqual(os.environ.get("ANTHROPIC_API_KEY"), "sk-ant-test")
            with mock.patch.object(claude_agent_sdk, "query", fake_query):
                asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", None, lambda l: None, "Rohit",
                                         "claude", rules="r", read_only=True, shell=False))
            self.assertNotIn("ANTHROPIC_API_KEY", os.environ)  # the plan: never an API key
        finally:
            os.environ.clear()
            os.environ.update(env)

    def test_chatgpt_and_gemini_run_no_command_and_fork_the_thread(self):
        import codex_agent

        class Fake:
            def __init__(self, folder, on_request):
                self.on_request, self.events, self.asked, self.decisions = on_request, asyncio.Queue(), [], {}

            async def start(self):
                pass

            def notify(self, method, params):
                pass

            async def close(self, wait=1.5):
                pass

            async def request(self, method, params, timeout=120):
                self.asked.append((method, params))
                if method == "account/read":
                    return {"account": {"type": "google" if FAKES and FAKES[0] == "gemini" else "chatgpt"}}
                if method in ("thread/fork", "thread/start"):
                    return {"thread": {"id": "fork1"}}
                if method == "turn/start":
                    asyncio.get_running_loop().create_task(self.play())
                    return {"turn": {"id": "t1"}}
                return {}

            async def play(self):
                for i, c in enumerate(("/bin/zsh -lc 'cat README.md'", "/bin/zsh -lc 'adb shell getprop'",
                                       "/bin/zsh -lc './gradlew build'")):
                    self.decisions[i] = (await self.on_request("item/commandExecution/requestApproval",
                                                               {"itemId": f"c{i}", "command": c}))["decision"]
                self.decisions["f"] = (await self.on_request("item/fileChange/requestApproval", {"itemId": "f"}))["decision"]
                await self.events.put({"method": "item/completed", "params": {"threadId": "fork1", "item": {
                    "type": "agentMessage", "text": "Because of the wallpaper."}}})
                await self.events.put({"method": "turn/completed", "params": {"threadId": "fork1", "turn": {"status": "completed"}}})
        made = []
        FAKES = []

        def make(folder, on_request):
            made.append(Fake(folder, on_request))
            return made[-1]
        with mock.patch.object(codex_agent, "AppServer", make), mock.patch.object(codex_agent, "save_limits", lambda s: None), \
                mock.patch.object(codex_agent, "rule_files", lambda f: []):
            found = asyncio.run(team.consult("chatgpt", Path("."), "q", "gpt-6-luna", "low", "th-chat", lambda l: None,
                                             "Rohit", "chatgpt", fork=True, rules="r", read_only=True, shell=False))
        srv = made[0]
        self.assertEqual(found["text"], "Because of the wallpaper.")
        self.assertEqual(list(srv.decisions.values()), ["decline"] * 4)
        fork = next(p for m, p in srv.asked if m == "thread/fork")
        self.assertEqual((fork["threadId"], fork["sandbox"], fork["model"]), ("th-chat", "read-only", "gpt-6-luna"))
        self.assertFalse(any(m == "thread/resume" for m, _ in srv.asked))  # the chat's own thread is never carried on
        # Gemini: agy can't fork; a fresh conversation given the chat's record, every command declined too
        import agy_server
        FAKES.append("gemini")
        with mock.patch.object(agy_server, "AgyServer", make), mock.patch.object(codex_agent, "save_limits", lambda s: None), \
                mock.patch.object(codex_agent, "rule_files", lambda f: []), \
                mock.patch.object(agy_server, "transcript_text", lambda s: "Rohit: make it teal\n\nYou: done"):
            found = asyncio.run(team.consult("gemini", Path("."), "why teal?", "gemini-3.8-flash", "low", "agy-chat",
                                             lambda l: None, "Rohit", "gemini", fork=True, rules="r", read_only=True,
                                             shell=False))
        srv = made[1]
        self.assertEqual(list(srv.decisions.values()), ["decline"] * 4)
        self.assertFalse(any(m in ("thread/fork", "thread/resume") for m, _ in srv.asked))
        turn = next(p for m, p in srv.asked if m == "turn/start")
        self.assertIn("make it teal", turn["input"][-1]["text"])


class ReviewFixes(Base):
    """The F2 reviews' findings (2026-11-24, a medium and an xhigh review), one test each (CASES.md, Side questions)."""

    def ask(self, text="/btw why that colour?", **view):
        code, reply = webapp.send(ai, self.view(**view), {"text": text})
        self.assertEqual(code, 200, reply)
        return reply["aside"]

    def run_aside(self, aid, fake, **more):
        with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork") as forked, \
                mock.patch("agent.clean_environment"), mock.patch("agent.load_key", return_value="sk-ant-x"), \
                mock.patch("agent.restored_cost", return_value=more.get("restored")):
            a = aside.run(ai, "c1", aid, **({"timeout": more["timeout"]} if "timeout" in more else {}))
        return a, forked

    # (xhigh 0) Claude Code puts the conversation's cost so far back into a resumed or copied run's total
    def test_a_claude_aside_books_only_its_own_cost(self):
        chats.update(self.runs, "c1", plan_cost=5.0)
        aid = self.ask()
        fake = FakeConsult({"text": "Teal.", "session": "s-fork", "steps": [], "error": None, "cost": 5.0123})
        a, _ = self.run_aside(aid, fake, restored=5.0)
        self.assertAlmostEqual(a["cost"], 0.0123)
        rec = chats.load(self.runs, "c1")
        self.assertAlmostEqual(rec["plan_cost"], 5.0123)
        self.assertAlmostEqual(rec["aside_cost"], 0.0123)

    def test_no_saved_cost_books_what_it_reports(self):
        aid = self.ask()
        a, _ = self.run_aside(aid, FakeConsult(), restored=None)
        self.assertAlmostEqual(a["cost"], 0.0123)

    def test_chatgpt_cost_is_not_reduced(self):  # (a Codex turn's cost is priced from that turn's own tokens)
        aid = self.ask(model="gpt-6-astra", engine="chatgpt")
        with mock.patch("agent.restored_cost", return_value=3.0) as restored:
            a, _ = self.run_aside(aid, FakeConsult(), restored=3.0)
        self.assertAlmostEqual(a["cost"], 0.0123)

    # (xhigh 1) credits an aside spends reach ai's own credit meter; a plan aside is a plan run
    def test_a_credits_aside_reaches_the_credit_meter(self):
        import apicredits
        chats.update(self.runs, "c1", billing="credits")
        aid = self.ask()
        self.run_aside(aid, FakeConsult(), restored=0.0)
        self.assertAlmostEqual(apicredits.spent_since(self.runs, 0), 0.0123)
        self.assertFalse((self.runs / "plan-runs.jsonl").exists())

    def test_a_plan_aside_is_noted_as_a_plan_run_not_credits(self):
        import apicredits
        aid = self.ask()
        self.run_aside(aid, FakeConsult(), restored=0.0)
        self.assertEqual(apicredits.spent_since(self.runs, 0), 0.0)
        line = json.loads((self.runs / "plan-runs.jsonl").read_text().splitlines()[0])
        self.assertEqual(line["session"], "s-fork")
        self.assertLessEqual(line["from"], line["to"])

    # (xhigh 2) a credits aside: the Pricey warning, a dollar cap and a step cap, as a message has
    def test_a_pricey_credits_aside_asks_first(self):
        chats.update(self.runs, "c1", billing="credits")
        facts = {"tokens": 400_000, "model": "claude-opus-5-5"}
        with mock.patch.object(chats, "session_facts", return_value=facts):
            code, reply = webapp.send(ai, self.view(), {"text": "/btw why?", "aside_model": "claude-opus-5-5"})
            self.assertEqual(code, 409, reply)
            self.assertIn("Pricey aside", reply["msg"])
            self.assertIn("Haiku 5.5", reply["msg"])  # what the quick one would cost
            self.assertGreaterEqual(reply["confirm"]["dollars"], 1.0)
            self.assertEqual(aside.records(self.runs, "c1"), [])
            self.assertEqual(self.spawned, [])
            code, reply = webapp.send(ai, self.view(), {"text": "/btw why?", "aside_model": "claude-opus-5-5",
                                                        "confirm_cost": True})
            self.assertEqual(code, 200, reply)
            a = aside.records(self.runs, "c1")[0]
            self.assertEqual(a["model"], "claude-opus-5-5")
            self.assertGreaterEqual(a["budget"], 2.0)
            code, _ = webapp.send(ai, self.view(), {"text": "/btw why?"})  # the quick one: well under $1
            self.assertEqual(code, 200)

    def test_on_the_plan_no_warning(self):
        with mock.patch.object(chats, "session_facts", return_value={"tokens": 900_000}):
            code, _ = webapp.send(ai, self.view(), {"text": "/btw why?", "aside_model": "claude-opus-5-5"})
        self.assertEqual(code, 200)

    def test_its_caps_reach_claude(self):
        chats.update(self.runs, "c1", billing="credits")
        aid = self.ask()
        fake = FakeConsult()
        self.run_aside(aid, fake, restored=0.0)
        limits = fake.calls[0][1]["limits"]
        self.assertEqual((limits["max_turns"], limits["no_compact"]), (aside.MAX_TURNS, True))
        self.assertEqual(limits["max_budget_usd"], aside.records(self.runs, "c1")[0]["budget"])
        import claude_agent_sdk
        seen = {}

        async def fake_query(prompt, options):
            seen["max_turns"], seen["budget"] = options.max_turns, options.max_budget_usd
            if False:
                yield None
        env = dict(os.environ)
        try:
            with mock.patch.object(claude_agent_sdk, "query", fake_query):
                asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", "s1", lambda l: None,
                                         "Rohit", "claude", fork=True, rules="r", read_only=True, shell=False,
                                         limits={"max_turns": 10, "max_budget_usd": 2.5}))
        finally:
            os.environ.clear()
            os.environ.update(env)
        self.assertEqual((seen["max_turns"], seen["budget"]), (10, 2.5))

    def test_too_many_steps_and_the_cap_are_said_plainly(self):
        aid = self.ask()
        a, _ = self.run_aside(aid, FakeConsult({"text": "", "session": "s-f", "error": "error_max_turns", "cost": 0.01}))
        self.assertIn(f"more than {aside.MAX_TURNS} steps", a["error"])

    # (medium 1) a Claude copy that times out or breaks is still noted as a fork
    def test_a_fork_that_times_out_is_still_noted(self):
        aid = self.ask()

        async def slow(*args, **kw):
            kw["limits"]["on_session"]("s-fork-late")
            await asyncio.sleep(5)
        a, forked = self.run_aside(aid, slow, timeout=0.2)
        self.assertEqual(a["status"], "error")
        self.assertIn("no answer within", a["error"])
        forked.assert_any_call("s-fork-late", self.runs)
        self.assertEqual(a["fork"], "s-fork-late")

    def test_a_fork_that_breaks_is_still_noted(self):
        aid = self.ask()

        async def broken(*args, **kw):
            kw["limits"]["on_session"]("s-fork-x")
            raise RuntimeError("the CLI died")
        a, forked = self.run_aside(aid, broken)
        self.assertIn("RuntimeError", a["error"])
        forked.assert_any_call("s-fork-x", self.runs)

    def test_the_original_is_never_noted_as_a_fork(self):
        aid = self.ask()
        fake = FakeConsult({"text": "x", "session": "s-old", "steps": [], "error": None, "cost": 0.0})
        a, forked = self.run_aside(aid, fake)
        forked.assert_not_called()

    def test_claude_names_the_copy_at_its_start(self):
        import claude_agent_sdk
        from claude_agent_sdk import SystemMessage
        told = []

        async def fake_query(prompt, options):
            yield SystemMessage(subtype="init", data={"session_id": "s-new"})
            raise RuntimeError("broke after starting")
        env = dict(os.environ)
        try:
            with mock.patch.object(claude_agent_sdk, "query", fake_query):
                found = asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", "s1", lambda l: None,
                                                 "Rohit", "claude", fork=True, rules="r", read_only=True, shell=False,
                                                 limits={"on_session": told.append}))
        finally:
            os.environ.clear()
            os.environ.update(env)
        self.assertEqual(told, ["s-new"])
        self.assertIn("RuntimeError", found["error"])

    # (medium 3) a chat too long for the model: said on the bubble, never a compaction
    def test_too_long_is_said_and_never_compacted(self):
        import claude_agent_sdk
        calls = []

        async def fake_query(prompt, options):
            calls.append(prompt)
            if False:
                yield None
        env = dict(os.environ)
        try:
            os.environ["AI_TEST_MATE_TOO_LONG"] = "1"
            with mock.patch.object(claude_agent_sdk, "query", fake_query), \
                    mock.patch.object(team, "_claude_turn", wraps=team._claude_turn) as turn:
                found = asyncio.run(team.consult("claude", Path("."), "q", "claude-haiku-5-5", "low", "s1",
                                                 lambda l: None, "Rohit", "claude", fork=True, rules="r",
                                                 read_only=True, shell=False, limits={"no_compact": True}))
        finally:
            os.environ.clear()
            os.environ.update(env)
        self.assertEqual(turn.call_count, 1)  # no /compact turn, no second ask
        self.assertTrue(found["too_long"])
        self.assertEqual(found["text"], "")
        aid = self.ask()
        a, _ = self.run_aside(aid, FakeConsult({"text": "", "session": "s-f", "error": "Prompt is too long",
                                                "too_long": True, "cost": 0.0}))
        self.assertIn("too long for Haiku 5.5", a["error"])

    # (medium 7) a ChatGPT aside counts in the chat's share of his ChatGPT week: once, by aside.run (_meter_week; the
    # second review's [7]: team.consult's meter booked the account-wide rise), never by team.consult as well
    def test_a_chatgpt_aside_counts_in_his_chatgpt_week(self):
        aid = self.ask(model="gpt-6-astra", engine="chatgpt")
        noted = []

        async def fake_chatgpt(*a, **k):
            return {"text": "x", "session": "t", "week": {"before": {"pct": 10}, "after": {"pct": 11}, "tokens": 5}}
        with mock.patch.object(team, "_consult_chatgpt", fake_chatgpt), \
                mock.patch.object(team, "note_use", lambda *a: noted.append(a)), \
                mock.patch("codex_agent.rule_files", lambda f: []), mock.patch("history.note_fork"), \
                mock.patch.object(ai, "all_jobs", lambda: []):
            aside.run(ai, "c1", aid)
            self.assertEqual(len(noted), 1)
            self.assertEqual(noted[0][:2], (self.runs, "c1"))
            self.assertEqual(noted[0][2]["week"]["tokens"], 5)
            asyncio.run(team.consult("chatgpt", Path("."), "q", "gpt-6-luna", "low", "t0", lambda l: None, "Rohit",
                                     "chatgpt", fork=True, rules="r", read_only=True, shell=False, meter=(self.runs, "c1")))
        self.assertEqual(len(noted), 1)  # team.consult doesn't meter a read-only turn with shell off itself

    # (xhigh 5) a job working in its own copy of the project: the aside reads there
    def test_a_job_in_its_own_copy(self):
        work = Path(self.d.name) / "copy"
        work.mkdir()
        self.job = {**self.job, "workdir": str(work)}
        aid = self.ask()
        a = aside.records(self.runs, "c1")[0]
        self.assertEqual((a["folder"], a["project"]), (str(work), str(self.folder)))
        fake = FakeConsult()
        self.run_aside(aid, fake)
        self.assertEqual(Path(fake.calls[0][0][1]), work)

    def test_a_copy_of_a_finished_job_isnt_used(self):
        work = Path(self.d.name) / "copy"
        work.mkdir()
        self.job = {"chat": "c1", "status": "done", "workdir": str(work)}
        self.ask()
        self.assertEqual(aside.records(self.runs, "c1")[0]["folder"], str(self.folder))

    # (medium 6, xhigh 4) "thinking" past its time limit is said as failed, whatever its pid says
    def test_thinking_past_its_time_limit(self):
        now = time.time()
        aside._change(self.runs, "c1", add={"id": "a1", "q": "q", "at": now - aside.TIMEOUT - aside.GRACE - 1,
                                             "status": "thinking", "pid": os.getpid()})
        aside._change(self.runs, "c1", add={"id": "a2", "q": "q", "at": now - 60, "status": "thinking",
                                             "pid": os.getpid()})
        with mock.patch.object(aside, "_alive", return_value=True):  # its pid reused by a live process
            got = {r["id"]: r for r in aside.records(self.runs, "c1")}
        self.assertEqual((got["a1"]["status"], got["a1"]["error"]), ("error", aside.FAILED["timeout"]))
        self.assertEqual(got["a2"]["status"], "thinking")
        self.assertEqual(webapp.send(ai, self.view(), {"text": "/btw q"})[0], 200)  # its slot is free again

    # (medium 4, xhigh 6) a /btw from another path leaves his notification, a parked chat and a reminder alone
    def test_btw_leaves_the_notification_a_parked_chat_and_a_reminder(self):
        import phonequeue
        import remote
        for send in (lambda v: webapp.send(ai, v, {"text": "/btw why?", "_tapped": True}),
                     lambda v: webapp.send(ai, v, {"mode": "urgent", "text": "/btw why?"}),
                     lambda v: remote.send_to_chat(ai, v, "auto", "/btw why?", "t")):
            with mock.patch.object(remote, "clear_push") as cleared, mock.patch.object(phonequeue, "unpark") as unparked, \
                    mock.patch.object(ai, "set_reminder", create=True) as reminder:
                code, _ = send(self.view(remind_at=time.time() + 600))
                self.assertEqual(code, 200)
                cleared.assert_not_called()
                unparked.assert_not_called()
                reminder.assert_not_called()
        with mock.patch.object(remote, "clear_push") as cleared, mock.patch.object(phonequeue, "unpark") as unparked:
            webapp.send(ai, self.view(), {"text": "make it blue"})  # a plain message does clear and unpark
        cleared.assert_called_once()
        unparked.assert_called_once()


class Review2Fixes(Base):
    """The second round's findings (review2-side-questions.txt, 2026-11-24), by their [index]; each fails on 421bd71."""

    def ask(self, text="/btw why that colour?", **view):
        code, reply = webapp.send(ai, self.view(**view), {"text": text})
        self.assertEqual(code, 200, reply)
        return reply["aside"]

    def run_aside(self, aid, fake, restored=None):
        with mock.patch.object(team, "consult", fake), mock.patch("history.note_fork"), \
                mock.patch("agent.clean_environment"), mock.patch("agent.load_key", return_value="sk-ant-x"), \
                mock.patch("agent.restored_cost", **({"side_effect": restored} if isinstance(restored, list)
                                                     else {"return_value": restored})):
            return aside.run(ai, "c1", aid)

    # [1] a failure worked out as it's read (process gone, past its time limit) changes the chat's stamp too
    def test_the_stamp_changes_when_its_process_is_found_gone(self):
        now = time.time()
        aside._change(self.runs, "c1", add={"id": "a1", "q": "q", "at": now - 5, "status": "thinking", "pid": 999999})
        f = aside.path(self.runs, "c1")
        written = f.stat().st_mtime_ns
        early = aside.stamp(self.runs, "c1")
        with mock.patch("time.time", return_value=now + aside.GRACE), mock.patch.object(aside, "_alive", return_value=False):
            late = aside.stamp(self.runs, "c1")
            self.assertEqual(aside.records(self.runs, "c1")[0]["status"], "error")
        self.assertEqual(f.stat().st_mtime_ns, written)  # nothing wrote the file
        self.assertNotEqual(early, late)  # so a watching page gets the error bubble, not {same: true}
        with mock.patch.object(aside, "_alive", return_value=True):  # alive: the same stamp until its time limit
            with mock.patch("time.time", return_value=now + aside.GRACE):
                self.assertEqual(aside.stamp(self.runs, "c1"), early)
            with mock.patch("time.time", return_value=now + aside.TIMEOUT + aside.GRACE):
                self.assertNotEqual(aside.stamp(self.runs, "c1"), early)
        src = (HERE / "webapp.py").read_text()  # (the chat's stamp has it)
        self.assertIn('aside.stamp(ai.RUNS, view["chat"]) if view.get("kind") == "ai" else "-"', src)

    # [2] a job that ends in the seconds the copy takes to start: its cost isn't booked to the aside too
    def test_a_job_ending_as_the_aside_starts_isnt_booked_twice(self):
        chats.update(self.runs, "c1", billing="credits", total_cost=3.0)
        aid = self.ask()

        async def fork_after_the_job_ended(*args, **kw):  # the job wrote $3.80 before the CLI copied the conversation
            kw["limits"]["on_session"]("s-fork")
            return {"text": "Teal.", "session": "s-fork", "steps": [], "error": None, "cost": 3.802}
        a = self.run_aside(aid, fork_after_the_job_ended, restored=[3.0, 3.8])
        self.assertAlmostEqual(a["cost"], 0.002)
        self.assertAlmostEqual(chats.load(self.runs, "c1")["total_cost"], 3.002)
        aid = self.ask()  # a later reading that fails or is lower never books more
        a = self.run_aside(aid, fork_after_the_job_ended, restored=[3.0, None])
        self.assertAlmostEqual(a["cost"], 0.802)

    # [3] the job's own copy of the project removed (the job ended) before the aside starts: it runs in the project
    def test_the_jobs_copy_gone_before_it_starts(self):
        work = Path(self.d.name) / "copy"
        work.mkdir()
        self.job = {**self.job, "workdir": str(work)}
        aid = self.ask()
        work.rmdir()  # copies.remove, as the job ends
        fake = FakeConsult()
        a = self.run_aside(aid, fake)
        self.assertEqual(Path(fake.calls[0][0][1]), self.folder)
        self.assertEqual(a["status"], "answered")

    # [5] Haiku's long-prompt price (over 100k tokens) in the estimate and the Pricey card's figure
    def test_haikus_long_prompt_price(self):
        with mock.patch.object(chats, "session_facts", return_value={"tokens": 400_000}):
            self.assertAlmostEqual(aside.estimate("s", "claude-haiku-5-5")["dollars"], 0.26)
            self.assertAlmostEqual(aside.estimate("s", "claude-opus-5-5")["dollars"], 2.08)
            chats.update(self.runs, "c1", billing="credits")
            code, reply = webapp.send(ai, self.view(), {"text": "/btw why?", "aside_model": "claude-opus-5-5"})
        self.assertEqual(code, 409)
        self.assertIn(f"On Haiku 5.5: about {ai.money(0.26)}.", reply["msg"])
        with mock.patch.object(chats, "session_facts", return_value={"tokens": 50_000}):  # under 100k: the usual price
            self.assertAlmostEqual(aside.estimate("s", "claude-haiku-5-5")["dollars"], 0.0083, places=4)

    # [7] a ChatGPT aside's share of his week: its tokens, and the percent only when nothing else of ai's ran meanwhile
    def chatgpt_aside(self, others):
        reset = time.time() + 3 * 86400
        aid = self.ask(model="gpt-6-astra", engine="chatgpt")

        async def fake_chatgpt(*a, **k):
            return {"text": "x", "session": "t-fork", "steps": [], "error": None, "cost": 0.002,
                    "week": {"before": {"pct": 10.0, "resets": reset}, "after": {"pct": 13.0, "resets": reset},
                             "tokens": 500}}
        with mock.patch.object(team, "_consult_chatgpt", fake_chatgpt), mock.patch("codex_agent.rule_files", lambda f: []), \
                mock.patch("history.note_fork"), mock.patch.object(ai, "all_jobs", lambda: others):
            aside.run(ai, "c1", aid)
        return team.chat_use(self.runs, "c1")

    def test_a_chatgpt_aside_while_a_job_runs_books_only_its_tokens(self):
        use = self.chatgpt_aside([{"folder": "x", "chat": "c2", "status": "running", "started": time.time() - 30}])
        self.assertEqual((use["pct"], use["unknown"], use["tokens"], use["turns"], use["week"]), (0.0, 1, 500, 1, 13.0))

    def test_a_chatgpt_aside_alone_books_its_share(self):
        use = self.chatgpt_aside([{"folder": "x", "chat": "c2", "status": "done", "started": 10, "ended": 20}])
        self.assertEqual((use["pct"], use["unknown"], use["tokens"]), (3.0, 0, 500))

    def test_another_chatgpt_aside_meanwhile_counts_too(self):
        aside._change(self.runs, "c9", add={"id": "o1", "q": "q", "at": time.time(), "status": "thinking",
                                             "engine": "chatgpt", "pid": os.getpid()})
        with mock.patch.object(aside, "_alive", return_value=True):
            use = self.chatgpt_aside([])
        self.assertEqual((use["pct"], use["unknown"]), (0.0, 1))

    # [8] the limit of 3: two requests at once (the phone server answers in parallel) can't both pass it
    def test_two_at_once_cant_both_take_the_last_slot(self):
        import threading
        for i in range(2):
            self.assertEqual(webapp.send(ai, self.view(), {"text": f"/btw q{i}"})[0], 200)
        both = threading.Barrier(2, timeout=5)
        real_models = ai.models

        def models():  # both have counted 2 open and are making theirs ready
            both.wait()
            return real_models()
        codes = []
        with mock.patch.object(ai, "models", models), mock.patch.object(aside, "_alive", return_value=True):
            ts = [threading.Thread(target=lambda: codes.append(webapp.send(ai, self.view(), {"text": "/btw q"})[0]))
                  for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
            self.assertEqual(sorted(codes), [200, 429])
            self.assertEqual(len(aside.records(self.runs, "c1")), 3)
        self.assertEqual(len(self.spawned), 3)

    # [9] an aside's .err file: gone when it ends empty, kept with something in it until its record is let go
    def test_its_err_file_is_tidied(self):
        aid = self.ask()
        err = self.runs / "asides" / f"{aid}.err"
        err.write_text("")  # (spawn opens it for the process's stderr)
        self.run_aside(aid, FakeConsult())
        self.assertFalse(err.exists())
        aid = self.ask()
        err = self.runs / "asides" / f"{aid}.err"
        err.write_text("Traceback: something broke\n")
        self.run_aside(aid, FakeConsult())
        self.assertTrue(err.exists())  # evidence of what went wrong stays
        for i in range(aside.KEEP):
            aside._change(self.runs, "c1", add={"id": f"n{i}", "q": "q", "at": time.time() + i, "status": "answered"})
        self.assertFalse(err.exists())  # its record was let go (KEEP): its .err with it

    # (the rebase onto main's idle compaction) an aside while the chat compacts idle: nothing he sees is running
    def test_while_it_compacts_idle_the_chat_counts_as_idle(self):
        (self.runs / f"{ai.run_key(self.folder)}.session").write_text("s-compacting")
        self.job = {**self.job, "background_compact": True}
        code, reply = webapp.send(ai, self.view(), {"text": "/btw what did we pick?"})
        self.assertEqual(code, 200, reply)
        a = aside.records(self.runs, "c1")[0]
        self.assertEqual((a["session"], a["running"]), ("s-old", False))
        self.assertIn("nothing is started", reply["msg"])


class WhereItsCostShows(Base):
    """[4] CASES row 9 says what is really shown: a ChatGPT aside's week share is recorded but no chip shows it in a
    ChatGPT-led chat (webapp._mate_use is a Claude-led chat's teammate or workers only); the Usage page's period totals
    come from history.jsonl jobs only, while its per-chat list (lifetime) and the credit meter count asides. These pin
    that wording (no behaviour was changed for it)."""

    def test_a_chatgpt_asides_week_share_is_recorded_not_shown(self):
        reset = time.time() + 86400
        team.note_use(self.runs, "c1", {"week": {"before": {"pct": 1.0, "resets": reset},
                                                 "after": {"pct": 2.0, "resets": reset}, "tokens": 9}})
        self.assertEqual(team.chat_use(self.runs, "c1")["pct"], 1.0)
        self.assertIsNone(webapp._mate_use(ai, self.view(model="gpt-6-astra", engine="chatgpt", team=False)))

    def test_the_usage_pages_period_totals_leave_asides_out(self):
        import apicredits
        import usage
        chats.update(self.runs, "c1", billing="credits", total_cost=0.5, aside_cost=0.5, updated=time.time())
        apicredits.note(0.5, "aside", self.runs)
        with mock.patch.object(usage, "openai_spend", lambda runs, since: 0.0), \
                mock.patch.object(usage, "_gemini_limits", lambda: []), mock.patch.object(apicredits, "status", lambda a: {}):
            got = usage.payload(ai, "week")
        self.assertEqual((got["totals"]["credits"], got["totals"]["jobs"]), (0.0, 0))
        self.assertEqual([c["credits"] for c in got["chats"] if c["id"] == "c1"], [0.5])
        self.assertAlmostEqual(apicredits.spent_since(self.runs, 0), 0.5)


class PlaceReviewFixes(unittest.TestCase):
    """(medium 5) place(): old asides no longer pile up at the top; untimed items no longer send every aside to the end."""

    def test_older_than_the_window_is_left_for_when_it_loads(self):
        items = [("you", "do it"), ("claude", "done")]
        times = [100, 110]
        old = [{"id": f"o{i}", "at": i} for i in range(5)]
        got, t = aside.place(items, times, old + [{"id": "n", "at": 105}], earlier_hidden=True)
        self.assertEqual([w for w, _ in got], ["you", "aside", "claude"])
        self.assertEqual(t, [100, 105, 110])
        got, _ = aside.place(items, times, old, earlier_hidden=False)  # the whole chat shown: at its start
        self.assertEqual([w for w, _ in got], ["aside"] * 5 + ["you", "claude"])

    def test_times_known_for_the_last_items_only(self):
        # a conversation the servers rejected is put in front without times (webapp.chat_payload: prior_sessions)
        items = [("you", "old 1"), ("claude", "old 2"), ("you", "new"), ("claude", "on it"), ("claude", "done")]
        times = [100, 101, 200]
        got, t = aside.place(items, times, [{"id": "a", "at": 150}])
        self.assertEqual([x[1] if x[0] != "aside" else "ASIDE" for x in got],
                         ["old 1", "old 2", "new", "on it", "ASIDE", "done"])
        self.assertEqual(t, [100, 101, 150, 200])


class Page(unittest.TestCase):
    """web/app.html: /btw and Ask aside go to /aside, never to /send."""

    def test_the_page_sends_btw_as_an_aside(self):
        src = (HERE / "web" / "app.html").read_text()
        self.assertIn('if (!retry && (mode === "aside" || (mode !== "stop" && isBtw(text)))) { await askAside(text); return; }', src)
        self.assertIn('/aside`, {text: q, aside_model: model, ...(retry ? {confirm_cost: true} : {})}', src)
        self.assertIn('if (who === "aside") return asideHtml(text, a);', src)
        self.assertIn('data-send="aside"', src)
        # the aside check comes before the slash commands and the typed-away check
        send = src[src.index("async function send(mode"):]
        self.assertLess(send.index("askAside(text)"), send.index("slash(text)"))
        self.assertLess(send.index("askAside(text)"), send.index("awayTyped(text, mode)"))


    def test_the_model_is_the_one_he_can_see(self):
        """(xhigh 2) Ask aside with plain words (the strip hidden) asks the quick model, never a pricier pick kept from
        another day; a Pricey aside warning's Send anyway sends that same aside again with confirm_cost."""
        src = (HERE / "web" / "app.html").read_text()
        ask = src[src.index("async function askAside(text, retry)"):src.index("function asideHtml(")]
        self.assertIn('model = retry ? retry.model : ($("#asidem")?.value || S.chat?.aside_model || "")', ask)
        self.assertNotIn("asidePick()", ask)
        self.assertIn('if (d.confirm) { S.asideRetry = {chat, q, model}; S.costRetry = null; askCost(d); return; }', ask)
        self.assertIn('const r = S.asideRetry; S.asideRetry = null; if (r) { $("#costask")?.remove(); if (r.chat === S.current) askAside("/btw " + r.q, r); return; }', src)
        self.assertIn('S.costRetry = null; S.asideRetry = null; $("#costask")?.remove()', src)
        # the strip drawn again when a refused aside's words come back to the box (it came back empty: loopback check)
        self.assertIn('if (!on) { if (!bar.hidden) { bar.hidden = true; bar.innerHTML = ""; } bar.dataset.h = ""; return; }', src)


ASK_AND_POLL = r"""(async () => {
  const timers = [];
  const setTimeout = (fn) => { timers.push(fn); return timers.length; }, clearTimeout = () => {};
  const box = {value: "/btw what did we decide?", focus(){}, setSelectionRange(){}};
  const $ = sel => sel === "#msg" ? box : null;
  // an idle Sonnet chat; he switched the picker to Opus at high effort for his next message (not sent yet: on an idle
  // chat that pick lives only in S.model / S.effort)
  const S = {current: "c1", fresh: false, chat: {id: "c1", kind: "ai", engine: "claude", aside_model: "claude-haiku-5-5",
             model_id: "claude-sonnet-5-5", effort_id: "medium"}, atts: [], sent: [], recall: -1, items: [],
             model: "claude-opus-5-5", effort: "high", opening: 1, openedFor: 1, stamp: "s0", turns: 40,
             chats: {models: [{id: "claude-opus-5-5"}, {id: "claude-sonnet-5-5"}]}};
  const grow = () => {}, asideBar = () => {}, toast = () => {}, stickToEnd = () => {}, tickActivity = () => {};
  const LAUNCH = null, requestAnimationFrame = () => {}, launchAction = () => {}, askCost = () => {}, esc = x => x;
  const document = {hidden: true};  // (poll's look flag, recap.py: a page in the background isn't looking)
  const drawn = [], posted = [], asked = [];
  const drawChat = (items, opening) => drawn.push(!!opening);
  const post = async (url, body) => { posted.push([url, body]); return {_ok: true, msg: "Asked aside", aside: "a1"}; };
  const api = async (url) => { asked.push(url); return {_ok: true, stamp: "s1", items: [["aside", "{}"]], times: [1],
    chat: {id: "c1", kind: "ai", model_id: "claude-sonnet-5-5", effort_id: "medium", running: false}}; };
  CODE
  await askAside(box.value);
  await timers.shift()();  // the refresh askAside asks for
  process.stdout.write(JSON.stringify({model: S.model, effort: S.effort, posted, asked, drawn, box: box.value}));
})();"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class AskingKeepsHisPicks(unittest.TestCase):
    """[0] Asking an aside leaves a model or effort he picked for his next message (not sent yet) as it is: askAside
    refreshed with poll(true), an opening, which set S.model and S.effort back to the chat's own. Runs the page's own
    askAside and poll in node."""

    def test_a_model_and_effort_picked_but_not_sent_stay(self):
        src = (HERE / "web" / "app.html").read_text()

        def cut(start, end):
            a = src.index(start)
            return src[a:src.index(end, a)]
        code = (cut("function isBtw(s)", "function asideKeyName()") +
                cut("async function askAside(text, retry)", "function asideHtml(") +
                cut("async function poll(opening)", "function drawHead()"))
        out = subprocess.run(["node", "-e", ASK_AND_POLL.replace("CODE", code)], capture_output=True, text=True,
                             timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout)
        self.assertEqual(got["posted"][0][1], {"text": "what did we decide?", "aside_model": "claude-haiku-5-5"})
        self.assertEqual((got["model"], got["effort"]), ("claude-opus-5-5", "high"))  # his picks, not the chat's own
        self.assertIn("&stamp=s0", got["asked"][0])  # a plain refresh: the aside's new record changes the stamp
        self.assertEqual((got["drawn"], got["box"]), ([False], ""))


if __name__ == "__main__":
    unittest.main()
