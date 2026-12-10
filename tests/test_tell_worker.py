"""The lead tells a worker that is still working (2026-11-22, Rohit: "once work given to worker and i ask lead
question..does lead tell workers know if any update needed ?"). It couldn't: give_task only started a piece, collected
reports or sent a finished one back, and his message reached the lead only once the workers had reported. Now:
- a message of his reaches the lead at once while it only waits for its workers (workers.Pool.lead_waiting);
- give_task with again: n for a piece still working is a note for it (workers.Pool.tell), which the worker's own turn
  takes in (team.py: ChatGPT/Gemini by turn/steer or one more turn, Claude through its input stream);
- the note with his message names each worker's task number and says how to tell it.
Run: .venv/bin/python -m unittest tests.test_tell_worker -v   (from the claude-agent folder)"""

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import helpers  # noqa: E402
import team  # noqa: E402
import workers  # noqa: E402

GPT, SONNET = "gpt-6.2-astra", "claude-sonnet-5-5"


def listening_worker(box_seen: list, secs=0.2, n=3):
    """A start(box) that plays a worker: it works for secs, reads every note the lead sent meanwhile, reports them."""
    def start(box):
        async def run():
            box.n, box.name = n, "GPT-6.2 Astra"
            box_seen.append(box)
            await asyncio.sleep(secs)
            got = []
            while not box.q.empty():
                got.append(box.q.get_nowait())
            return (f"report; notes: {got}", False)
        return run()
    return start


class ThePool(unittest.TestCase):
    def test_a_note_reaches_a_worker_still_on_its_piece(self):
        async def go():
            pool, seen = workers.Pool(), []
            data = {"worker": "gpt-6-2-astra", "title": "Gem pills", "task": "Build five gem pill looks"}
            call = asyncio.ensure_future(pool.run(data, listening_worker(seen), "gpt-6-2-astra: Gem pills"))
            await asyncio.sleep(0.05)
            self.assertTrue(pool.lead_waiting())  # inside give_task, waiting for it
            self.assertIn("task 3, gpt-6-2-astra: Gem pills", pool.note())
            self.assertIn("tell that worker now: give_task with its worker, again: its task number", pool.note())
            self.assertTrue(pool.has_task(3))
            told, failed = await pool.run({"worker": "gpt-6-2-astra", "again": 3,
                                           "task": "They must move at rest too, even thin."}, None)
            self.assertFalse(failed)
            self.assertIn("Told task 3 (GPT-6.2 Astra): it takes your note in at its next step", told)
            text, failed = await call
            self.assertIn("notes: ['They must move at rest too, even thin.']", text)  # the same run got it
            self.assertEqual(seen[0].told, ["They must move at rest too, even thin."])
            self.assertFalse(pool.lead_waiting())
            self.assertEqual((pool.note(), pool.has_task(3)), ("", False))
        asyncio.run(go())

    def test_a_note_after_it_finished_is_too_late_and_said_so(self):
        async def go():
            pool, seen = workers.Pool(), []
            data = {"worker": "gpt-6-2-astra", "title": "Gem pills", "task": "Build"}
            call = asyncio.ensure_future(pool.run(data, listening_worker(seen, secs=0.05), "gpt: Gem pills"))
            await asyncio.sleep(0.01)
            call.cancel()  # his message stopped the lead's step: the worker carries on and finishes
            with self.assertRaises(asyncio.CancelledError):
                await call
            self.assertTrue(pool.live)  # still working,
            self.assertFalse(pool.lead_waiting())  # but the lead isn't waiting for it now: his next message waits its step
            await asyncio.sleep(0.1)
            self.assertFalse(pool.lead_waiting())  # nothing waiting now
            self.assertIn("(finished, report waiting)", pool.note())
            self.assertFalse(pool.has_task(3))  # finished: no "note for task" line for it
            self.assertNotIn("tell that worker now", pool.note())  # none is still working
            text, failed = await pool.run({"worker": "gpt-6-2-astra", "again": 3, "task": "move at rest"}, None)
            self.assertTrue(failed)
            self.assertIn("had already finished before your note", text)
            self.assertIn("send it back with again: 3", text)
            text, _ = await pool.run({"waiting": True}, None)
            self.assertIn("notes: []", text)  # its report as it was
        asyncio.run(go())

    def test_a_note_names_the_right_worker(self):
        async def go():
            pool, seen = workers.Pool(), []
            call = asyncio.ensure_future(pool.run({"worker": "gpt-6-2-astra", "task": "Build"}, listening_worker(seen), "x"))
            await asyncio.sleep(0.03)
            text, failed = await pool.run({"worker": "gemini-4-neon", "again": 3, "task": "change"}, None)
            self.assertTrue(failed)
            self.assertIn("Task 3 is gpt-6-2-astra's, not gemini-4-neon's", text)
            text, failed = await pool.run({"again": 3, "task": "  "}, None)
            self.assertEqual((text, failed), ("Write the note: what changes for that worker.", True))
            await call
        asyncio.run(go())

    def test_again_for_a_reported_piece_still_sends_it_back(self):
        """again's old meaning: a piece that reported and was collected carries on in its conversation."""
        async def go():
            pool, started = workers.Pool(), []

            def start(box=None):
                async def run():
                    started.append(1)
                    return ("again report", False)
                return run()
            self.assertIsNone(pool.tell({"again": 2, "task": "fix x"}))  # not one of its pieces
            text, _ = await pool.run({"worker": "gpt", "again": 2, "task": "fix x"}, start)
            self.assertEqual((text, started), ("again report", [1]))
        asyncio.run(go())

    def test_a_start_without_a_mailbox_still_runs(self):
        async def go():
            pool = workers.Pool()

            async def run():
                return ("old style", False)
            text, _ = await pool.run({"worker": "gpt", "task": "t"}, lambda: run())
            self.assertEqual(text, "old style")
        asyncio.run(go())


class TheGive(unittest.TestCase):
    def test_give_numbers_the_mailbox_and_reports_the_notes(self):
        folder = Path(tempfile.mkdtemp()).resolve()
        runs = Path(tempfile.mkdtemp())
        gate = helpers.Gate(2, True, ["gpt"], folder)
        box = workers.Mailbox()
        seen = {}

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, **kw):
            seen["inbox"] = kw.get("inbox")
            box.put("Make them move at rest.")  # the lead's note while it works
            box.into_turn(box.q.get_nowait())  # (team.py: it went into the turn under way...)
            box.turn_done(True)  # ... which completed: delivered
            box.put("Also a README.")  # accepted, but its turn ended before it went in
            await asyncio.sleep(0)
            return {"text": "Built five looks; they move at rest.", "session": "th9", "steps": ["Edit pills.kt"]}
        out = [{"id": "gpt", "model": GPT, "engine": "chatgpt", "effort": None}]
        text, failed = asyncio.run(workers.give({"worker": "gpt", "task": "Build five looks"}, outside=out, gate=gate,
                                                folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs,
                                                chat=None, state={}, consult=consult, edit=False, mailbox=box))
        self.assertIs(seen["inbox"], box)
        self.assertEqual((box.n, box.name, box.open), (1, "GPT-6.2 Astra", False))
        self.assertIn("Your notes it got while it worked: Make them move at rest.. Check its report covers them.", text)
        self.assertIn('"told": 1', text)
        self.assertIn("Your notes that never reached it (its turn ended first): Also a README.. Send them with again: 1.", text)
        self.assertFalse(box.put("too late"))  # closed with its run


class FakeCodexThatWorks(object):
    """Codex playing a worker's turn that lasts long enough for the lead's note, and records steers."""

    def __init__(self, folder, on_request):
        self.events, self.asked, self.steer_fails = asyncio.Queue(), [], False
        self.turns = 0

    async def start(self):
        pass

    def notify(self, method, params):
        pass

    async def close(self, wait=1.5):
        pass

    async def request(self, method, params, timeout=120):
        self.asked.append((method, params))
        if method == "account/read":
            return {"account": {"type": "chatgpt"}}
        if method == "thread/start":
            return {"thread": {"id": "th1"}}
        if method == "turn/start":
            self.turns += 1
            asyncio.create_task(self.play(self.turns))
            return {"turn": {"id": f"tu{self.turns}"}}
        if method == "turn/steer":
            if self.steer_fails:
                raise RuntimeError("no turn under way")
            return {}
        return {}

    async def play(self, n):
        await asyncio.sleep(0.15)
        await self.events.put({"method": "item/completed", "params": {"threadId": "th1", "item": {
            "type": "agentMessage", "text": f"report of turn {n}"}}})
        await self.events.put({"method": "turn/completed", "params": {"threadId": "th1", "turn": {"status": "completed"}}})


class TheChatGPTWorkerTurn(unittest.TestCase):
    def run_turn(self, fails=False):
        import codex_agent
        made = []

        def make(folder, on_request):
            srv = FakeCodexThatWorks(folder, on_request)
            srv.steer_fails = fails
            made.append(srv)
            return srv
        folder = Path(tempfile.mkdtemp()).resolve()
        box = workers.Mailbox()

        async def go():
            async def tell():
                await asyncio.sleep(0.05)
                box.put("They must move at rest.")
            asyncio.ensure_future(tell())
            gate = helpers.Gate(2, True, ["w"], folder)
            return await team._consult_chatgpt(folder, "task", GPT, "low", None, lambda line: None, "rules",
                                               worker=workers.Outside("t", gate, folder, folder, False), inbox=box)
        with mock.patch.object(codex_agent, "AppServer", make), mock.patch.object(codex_agent, "save_limits", lambda s: None):
            found = asyncio.run(go())
        return found, made[0], box

    def test_a_note_goes_into_the_turn_under_way(self):
        found, srv, box = self.run_turn()
        steers = [p for m, p in srv.asked if m == "turn/steer"]
        self.assertEqual(len(steers), 1)
        self.assertEqual((steers[0]["threadId"], steers[0]["expectedTurnId"]), ("th1", "tu1"))
        self.assertIn("(From the lead, while you work: They must move at rest.)", steers[0]["input"][0]["text"])
        self.assertEqual((srv.turns, found["text"]), (1, "report of turn 1"))  # the same turn, no second one
        self.assertFalse(box.open)
        self.assertEqual(box.got, ["They must move at rest."])

    def test_a_note_that_cant_go_in_gets_one_more_turn(self):
        found, srv, box = self.run_turn(fails=True)
        starts = [p for m, p in srv.asked if m == "turn/start"]
        self.assertEqual(srv.turns, 2)
        self.assertIn("(From the lead, as you finished: They must move at rest.)", starts[1]["input"][0]["text"])
        self.assertIn("write your whole report for the lead again", starts[1]["input"][0]["text"])  # (the review)
        self.assertEqual(found["text"], "report of turn 2")  # its report after taking the note in
        self.assertEqual(box.got, ["They must move at rest."])

    def test_the_teammate_turn_is_as_before(self):
        src = (HERE / "team.py").read_text()
        self.assertIn("            if inbox is None:\n                ev = await srv.events.get()", src)


class TheClaudeWorkerTurn(unittest.TestCase):
    """A Claude worker takes a note only while a step of its own runs (Claude Code reads it at that step's end); one
    that comes while it writes its report waits for one more turn of the same conversation (the xhigh review: sent then,
    it became a turn of its own after the result, after its input had closed)."""

    def msgs(self):
        from claude_agent_sdk import (AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock,
                                      UserMessage)
        return AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage

    def test_a_note_during_a_step_goes_into_its_input(self):
        import claude_agent_sdk
        Assistant, Result, Text, ToolResult, ToolUse, User = self.msgs()
        folder = Path(tempfile.mkdtemp()).resolve()
        box = workers.Mailbox()
        got = []

        async def fake_query(prompt, options):
            it = prompt.__aiter__()
            got.append(await it.__anext__())  # the task
            yield Assistant(content=[ToolUse(id="t1", name="Bash", input={"command": "python3 -m unittest"})], model=SONNET)
            box.put("They must move at rest.")  # the lead's note while that step runs
            got.append(await asyncio.wait_for(it.__anext__(), 2))  # reaches the worker in the same stream
            yield User(content=[ToolResult(tool_use_id="t1", content="ok")])
            yield Assistant(content=[Text(text="Done, they move at rest.")], model=SONNET)
            yield Result(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=2,
                         session_id="s1", total_cost_usd=0.01, result="Done, they move at rest.")
            try:  # the stream ends once its turn is over
                await asyncio.wait_for(it.__anext__(), 1)
                got.append("still open")
            except StopAsyncIteration:
                got.append("closed")
        gate = helpers.Gate(2, True, [], folder)
        guard = workers.Outside("task 1", gate, folder, folder, False)
        with mock.patch.object(claude_agent_sdk, "query", fake_query), mock.patch.dict(os.environ, {}, clear=False):
            found = asyncio.run(team._consult_claude(folder, "Build five looks", SONNET, "low", None, lambda line: None,
                                                     "rules", worker=guard, same_account=True, inbox=box))
        self.assertEqual(got[0]["message"]["content"], "Build five looks")
        self.assertIn("(From the lead, while you work: They must move at rest.)", got[1]["message"]["content"])
        self.assertEqual(got[2], "closed")
        self.assertEqual(found["text"], "Done, they move at rest.")
        self.assertEqual((box.got, box.held), (["They must move at rest."], []))
        self.assertFalse(box.open)
        self.assertFalse(box.put("later"))  # too late: the lead is told so

    def test_a_note_while_it_writes_its_report_gets_one_more_turn(self):
        import claude_agent_sdk
        Assistant, Result, Text, ToolResult, ToolUse, User = self.msgs()
        folder = Path(tempfile.mkdtemp()).resolve()
        box = workers.Mailbox()
        calls = []

        async def fake_query(prompt, options):
            calls.append(options.resume)
            it = prompt.__aiter__()
            first = await it.__anext__()
            if len(calls) == 1:
                box.put("Also a README section.")  # no step under way: it writes its report
                await asyncio.sleep(0.05)
                yield Assistant(content=[Text(text="Report: built five looks.")], model=SONNET)
                yield Result(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                             session_id="s1", total_cost_usd=0.01, result="Report: built five looks.")
            else:
                calls.append(first["message"]["content"])
                yield Result(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                             session_id="s1", total_cost_usd=0.02, result="Whole report: five looks and the README.")
            try:
                await asyncio.wait_for(it.__anext__(), 1)
            except StopAsyncIteration:
                pass
        gate = helpers.Gate(2, True, [], folder)
        guard = workers.Outside("task 1", gate, folder, folder, False)
        with mock.patch.object(claude_agent_sdk, "query", fake_query), mock.patch.dict(os.environ, {}, clear=False):
            found = asyncio.run(team._consult_claude(folder, "Build five looks", SONNET, "low", None, lambda line: None,
                                                     "rules", worker=guard, same_account=True, inbox=box))
        self.assertEqual(calls[0], None)
        self.assertEqual(calls[1], "s1")  # the same conversation, carried on
        self.assertIn("(From the lead, as you finished: Also a README section.)", calls[2])
        self.assertIn("write your whole report for the lead again", calls[2])
        self.assertEqual(found["text"], "Whole report: five looks and the README.")
        self.assertAlmostEqual(found["cost"], 0.03)
        self.assertEqual(box.got, ["Also a README section."])

    def test_a_failed_turn_never_counts_its_note(self):
        box = workers.Mailbox()
        box.put("x")
        box.into_turn(box.q.get_nowait())
        box.turn_done(False)
        self.assertEqual((box.got, box.held), ([], ["x"]))  # for another turn, or listed as never reaching it
        self.assertEqual(box.drain(), ["x"])

    def test_without_a_mailbox_the_prompt_is_as_before(self):
        import claude_agent_sdk
        seen = {}

        async def fake_query(prompt, options):
            seen["prompt"] = prompt
            if False:
                yield None
        with mock.patch.object(claude_agent_sdk, "query", fake_query), mock.patch.dict(os.environ, {}, clear=False):
            asyncio.run(team._claude_turn(Path(tempfile.mkdtemp()), "q", SONNET, "low", None, lambda line: None, "rules",
                                          same_account=True))
        self.assertEqual(seen["prompt"], "q")


class TheReviewPoints(unittest.TestCase):
    """The medium review, 2026-11-22."""

    def test_a_chatgpt_leads_waits_end_with_its_turn(self):
        """Codex serves each tool call as a task of its own (AppServer._serve) that turn/interrupt never ended: the
        wait went on after the turn, counted as waiting (a later message stopped real work) and took the report."""
        src = (HERE / "codex_agent.py").read_text()
        self.assertIn("calls, me = worker_job.setdefault(\"calls\", set()), asyncio.current_task()", src)
        self.assertIn("for t in list((worker_job or {}).get(\"calls\") or ()):  # its waits for workers end with the turn",
                      src)

    def test_a_cancelled_wait_hands_the_report_to_the_next_collect(self):
        async def go():
            pool, seen = workers.Pool(), []
            call = asyncio.ensure_future(pool.run({"worker": "gpt", "task": "Build"}, listening_worker(seen, 0.05), "g"))
            await asyncio.sleep(0.01)
            call.cancel()  # interrupt(): the call ends with the turn
            with self.assertRaises(asyncio.CancelledError):
                await call
            self.assertEqual(pool.waiting, 0)
            text, _ = await pool.run({"waiting": True}, None)
            self.assertIn("report; notes: []", text)  # not lost to the cancelled call
        asyncio.run(go())

    def test_the_decision(self):
        """workers.read_now, as both leads call it (the xhigh review: it was only text checks before)."""
        pool = workers.Pool()
        pool.live = {("gpt", "k", ""): object()}
        msg = ["also round them"]
        self.assertFalse(workers.read_now(msg, False, False, pool))  # in a step of its own: not waiting
        pool.waiting = 1
        self.assertTrue(workers.read_now(msg, False, False, pool, other_steps=0, helpers_live=1))  # only waiting
        self.assertFalse(workers.read_now(msg, False, False, pool, other_steps=1))  # a Bash or an Agent step runs too
        self.assertFalse(workers.read_now(msg, False, False, pool, helpers_live=2))  # a Claude helper runs too
        self.assertFalse(workers.read_now(msg, False, True, pool))  # paused: his message lifts the pause as before
        self.assertFalse(workers.read_now(msg, True, False, pool))  # urgent already
        self.assertFalse(workers.read_now([], False, False, pool))  # no message of his (a teammate's note)
        self.assertFalse(workers.read_now(msg, False, False, None))  # no workers
        pool.live = {}
        self.assertFalse(workers.read_now(msg, False, False, pool))  # nothing working

    def test_both_leads_count_their_own_steps(self):
        a, c = (HERE / "agent.py").read_text(), (HERE / "codex_agent.py").read_text()
        self.assertIn("other_steps=sum(1 for t in open_tools.values() if t != GIVE_TASK_TOOL)", a)
        self.assertIn("open_tools.clear()", a)
        self.assertIn("other_steps=len(st.get(\"open_steps\") or ()))", c)
        self.assertIn("st[\"open_steps\"] = set()  # its turn ended", c)

    def test_a_chatgpt_lead_is_told_task_numbers_on_every_message(self):
        c = (HERE / "codex_agent.py").read_text()
        self.assertIn("query = mail_text(messages, MAIL_NOTE, numbers) + told", c)
        self.assertIn("queued_turns.append(mail_text(messages, LATE_NOTE) + told)", c)

    def test_the_waiting_flag(self):
        async def go():
            pool, seen, flags = workers.Pool(), [], []
            pool.on_change = flags.append
            call = asyncio.ensure_future(pool.run({"worker": "gpt", "task": "Build"}, listening_worker(seen, 0.05), "g"))
            await asyncio.sleep(0.01)
            self.assertEqual(flags[-1], True)
            await call
            self.assertEqual(flags[-1], False)
        asyncio.run(go())
        page, web = (HERE / "web" / "app.html").read_text(), (HERE / "webapp.py").read_text()
        self.assertIn('S.chat?.waiting_workers ? "Sent · the lead reads it now, its workers carry on"', page)
        self.assertIn('"waiting_workers": bool(live_run and status.get("waiting_workers")),', web)

    def test_the_page_knows_from_the_first_moment(self):
        for f in ("agent.py", "codex_agent.py"):
            self.assertIn("out.working(f\"Workers working: waiting for {data.get('worker') or 'their reports'}…\")",
                          (HERE / f).read_text(), f)

    def test_a_worker_s_note_is_closed_however_its_turn_ends(self):
        src = (HERE / "team.py").read_text()
        self.assertEqual(src.count("inbox.open = False  # however it ended"), 2)


class TheLeads(unittest.TestCase):
    """His message reaches the lead at once while it only waits for its workers, in both engines."""

    def test_the_claude_lead(self):
        src = (HERE / "agent.py").read_text()
        self.assertIn("waiting_only = workers_mod.read_now(", src)
        self.assertIn("WAITING_NOTE if waiting_only else URGENT_NOTE if urgent else", src)
        self.assertIn("edit=found[\"edit\"], minutes=settings.load().get(\"worker_minutes\"), mailbox=box)", src)
        self.assertIn("def start(box=None):", src)

    def test_the_chatgpt_and_gemini_lead(self):
        src = (HERE / "codex_agent.py").read_text()
        self.assertIn("waiting_only = w_mod.read_now(messages, urgent, st[\"paused\"],", src)
        self.assertIn("(WAITING_NOTE if waiting_only else URGENT_NOTE)", src)
        self.assertIn("lead=\"gemini\" if gemini else \"chatgpt\", mailbox=box)", src)

    def test_the_note_says_ai_stopped_only_the_wait(self):
        import agent
        self.assertIn("ai stopped your wait for your workers so you'd see this now; they carry on", agent.WAITING_NOTE)
        self.assertIn("If a step of yours was stopped with it and is still needed, run it again.", agent.WAITING_NOTE)

    def test_give_task_says_again_is_a_note_while_it_works(self):
        self.assertIn("Still working on it: your task text reaches it as a note at its next step", workers.AGAIN)
        self.assertEqual(workers.SCHEMA["properties"]["again"]["description"], workers.AGAIN)
        self.assertEqual(workers.schema([{"id": "g", "model": GPT}])["properties"]["again"]["description"], workers.AGAIN)

    def test_the_lead_is_told_give_task_s_full_name(self):
        import helpers as h
        found = {"n": 2, "edit": True, "kinds": {}, "outside": [{"id": "haiku", "model": "claude-haiku-5-5", "engine": "claude"}]}
        self.assertIn("may be listed as mcp__ai__give_task: call it by the name your tools list", h.lead_note(found, True))

    def test_the_page_keeps_make_urgent_unless_the_lead_waits(self):
        page = (HERE / "web" / "app.html").read_text()
        self.assertNotIn("/^Workers working/.test(S.chat?.activity", page)  # (a worker's step rewrote that line)
        self.assertIn('lab.startsWith("Sent · it reads")', page)  # ⚡ shows on every other "Sent · it reads…"


if __name__ == "__main__":
    unittest.main()
