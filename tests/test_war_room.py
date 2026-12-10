"""The war room (2026-11-23, idea 1 of Rohit's orchestration list; early look approved: "War room approved to build I
just checked looks cute"). A live board of every worker, a lane each, where he can message one worker, pause it, or
hand its piece to another model while the lead carries on (workers.WarRoom, workers.give, web/app.html warRoomHtml).
Run: .venv/bin/python -m unittest tests.test_war_room -v   (from the claude-agent folder)"""

import asyncio
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import chats  # noqa: E402
import helpers  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402
import workers  # noqa: E402

GPT, SONNET, GEMINI = "gpt-6.2-astra", "claude-sonnet-5-5", "gemini-4-neon"
OUT = [{"id": "gpt", "model": GPT, "engine": "chatgpt", "effort": None},
       {"id": "sonnet", "model": SONNET, "engine": "claude", "effort": None},
       {"id": "gemini", "model": GEMINI, "engine": "gemini", "effort": None}]


def setup():
    folder = Path(tempfile.mkdtemp()).resolve()
    runs = Path(tempfile.mkdtemp())
    return folder, runs, helpers.Gate(3, True, [], folder)


def give(data, folder, runs, gate, consult, box, state=None, limit_seconds=None):
    return workers.give(data, outside=OUT, gate=gate, folder=folder, project=folder, in_copy=False, owner="Rohit",
                        runs=runs, chat=None, state=state if state is not None else {}, consult=consult, edit=True,
                        mailbox=box, limit_seconds=limit_seconds)


class Pause(unittest.TestCase):
    def test_a_paused_worker_waits_at_its_next_step_and_carries_on_when_resumed(self):
        folder, runs, gate = setup()
        box = workers.Mailbox()
        seen = []

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, **kw):
            for k in range(3):
                say(f"step {k}")
                await asyncio.sleep(0.1)  # (thinking between its steps)
                why = await worker.command(f"touch f{k}.txt")
                seen.append((k, time.time(), why))
            return {"text": "made three files", "session": "s1", "steps": ["a", "b", "c"]}

        async def go():
            run = asyncio.ensure_future(give({"worker": "gpt", "title": "Files", "task": "Make files"}, folder, runs,
                                             gate, consult, box))
            await asyncio.sleep(0.05)
            self.assertTrue(box.pause())
            got = workers.progress(runs, "Make files")
            self.assertTrue(got["paused"])  # its lane says paused at once
            self.assertEqual(got["tn"], 1)  # (the job's task number: the controls name it)
            await asyncio.sleep(1.1)
            self.assertLess(len(seen), 3)  # held at its next step
            held_at = len(seen)
            self.assertTrue(box.resume())
            self.assertFalse(workers.progress(runs, "Make files")["paused"])
            text, failed = await run
            return text, failed, held_at
        text, failed, held_at = asyncio.run(go())
        self.assertFalse(failed)
        self.assertEqual(len(seen), 3)
        self.assertIn("Rohit paused it for", text)  # the lead knows why it was slower
        self.assertIn('"paused":', text)

    def test_time_paused_doesnt_count_against_its_limit(self):
        folder, runs, gate = setup()
        box = workers.Mailbox()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, **kw):
            await asyncio.sleep(0.05)
            await worker.command("touch a.txt")
            await asyncio.sleep(0.3)
            return {"text": "done", "session": "s1", "steps": ["a"]}

        async def go():
            run = asyncio.ensure_future(give({"worker": "gpt", "task": "A"}, folder, runs, gate, consult, box,
                                             limit_seconds=0.8))
            await asyncio.sleep(0.01)
            box.pause()
            await asyncio.sleep(1.2)  # longer than its whole limit
            box.resume()
            return await run
        text, failed = asyncio.run(go())
        self.assertFalse(failed)
        self.assertNotIn("no report within", text)
        self.assertIn("done", text)

    def test_pause_and_resume_answer_honestly(self):
        box = workers.Mailbox()
        self.assertFalse(box.resume())  # wasn't paused
        self.assertTrue(box.pause())
        self.assertFalse(box.pause())  # already
        self.assertTrue(box.paused)
        box.open = False
        box.go.set()
        self.assertFalse(box.pause())  # its run has ended


class HandOff(unittest.TestCase):
    def test_a_handed_piece_goes_to_the_new_model_from_the_first_ones_changes(self):
        folder, runs, gate = setup()
        (folder / "receipt.py").write_text("x = 1\n")
        box = workers.Mailbox()
        calls = []

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, rules="", **kw):
            calls.append({"engine": engine, "model": model, "task": task, "session": session, "rules": rules})
            if model == GPT:  # the first: works on until it's stopped
                say("Edit receipt.py")
                await worker.edit([{"path": str(folder / "receipt.py"), "diff": "+x = 2"}])
                while True:
                    say("thinking")
                    await asyncio.sleep(0.05)
            say("git diff receipt.py")
            return {"text": "Finished the receipt module.", "session": "claude-1", "steps": ["git diff", "Edit"],
                    "cost": 0.12}
        state = {}

        async def go():
            run = asyncio.ensure_future(give({"worker": "gpt", "title": "Receipt builder", "task": "Build receipt.py"},
                                             folder, runs, gate, consult, box, state))
            await asyncio.sleep(0.2)
            self.assertTrue(box.hand_to(OUT[1]))
            self.assertFalse(box.hand_to(OUT[2]))  # one at a time
            return await run
        text, failed = asyncio.run(go())
        self.assertFalse(failed)
        self.assertEqual([c["model"] for c in calls], [GPT, SONNET])
        second = calls[1]
        self.assertIsNone(second["session"])  # a new conversation, on the same piece
        self.assertIn("Build receipt.py", second["task"])
        self.assertIn("Rohit handed this piece to you from GPT-6.2 Astra", second["task"])
        self.assertIn("receipt.py", second["task"].split("from GPT-6.2 Astra")[1])  # what the first changed
        self.assertIn("You are Sonnet 5.5, a worker", second["rules"])
        self.assertIn("Task 1, Sonnet 5.5's report:", text)
        self.assertIn("Rohit handed this piece from GPT-6.2 Astra to Sonnet 5.5 after", text)
        self.assertIn("isn't known", text)  # never $0 for the first
        self.assertEqual(state["sessions"][1][0], "sonnet")  # again: 1 goes to the new worker
        meta = workers.meta_of(text)[1]
        self.assertEqual((meta["model"], meta["from"]), (SONNET, ["GPT-6.2 Astra"]))
        self.assertIn("receipt.py", " ".join(meta["files"]))  # the first one's change is the piece's
        self.assertIn("h", meta["kinds"])
        self.assertEqual(meta["worker0"], "gpt")  # a collected report finds its card by the first worker

    def test_a_hand_off_ends_a_pause(self):
        folder, runs, gate = setup()
        box = workers.Mailbox()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, **kw):
            if model == GPT:
                say("ls")
                await worker.command("touch a")  # paused here
                await asyncio.sleep(10)
            await worker.command("touch b")  # the new worker isn't held by the old pause
            return {"text": "ok", "session": "g1", "steps": ["touch b"]}

        async def go():
            run = asyncio.ensure_future(give({"worker": "gpt", "task": "T"}, folder, runs, gate, consult, box))
            await asyncio.sleep(0.01)
            box.pause()
            await asyncio.sleep(0.1)
            box.hand_to(OUT[2])
            return await asyncio.wait_for(run, 5)
        text, failed = asyncio.run(go())
        self.assertFalse(failed)
        self.assertIn("Gemini 4 Neon's report", text)
        self.assertFalse(box.paused)

    def test_a_hand_off_as_it_finishes_leaves_its_report(self):
        folder, runs, gate = setup()
        box = workers.Mailbox()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, **kw):
            box.hand_to(OUT[1])  # tapped as its report came
            return {"text": "all done", "session": "g1", "steps": ["x"]}
        text, failed = asyncio.run(give({"worker": "gpt", "task": "T"}, folder, runs, gate, consult, box))
        self.assertIn("GPT-6.2 Astra's report", text)
        self.assertIn("Rohit asked to hand this piece to Sonnet 5.5 just as it finished: its own report stands", text)


class HisMessage(unittest.TestCase):
    def test_his_message_reaches_one_worker_and_the_lead_reads_it_in_the_report(self):
        folder, runs, gate = setup()
        box = workers.Mailbox()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, inbox=None, **kw):
            await asyncio.sleep(0.1)
            note = inbox.q.get_nowait()
            inbox.into_turn(note)
            inbox.turn_done(True)
            self.assertIn("(Rohit, to you only, while you work: Use Decimal, not float.)", team.worker_note(note))
            return {"text": "Used Decimal.", "session": "s", "steps": ["Edit"]}

        async def go():
            run = asyncio.ensure_future(give({"worker": "gpt", "task": "T"}, folder, runs, gate, consult, box))
            await asyncio.sleep(0.02)
            self.assertTrue(box.put(workers.ROHIT + "Use Decimal, not float."))
            got = workers.progress(runs, "T")
            self.assertIn("📨 you: Use Decimal, not float.", got["recent"])  # its lane shows it
            self.assertEqual(got["kinds"][-1], "m")
            return await run
        text, failed = asyncio.run(go())
        self.assertIn("Rohit's messages to it from the war room, which it took in: Use Decimal, not float.", text)
        self.assertNotIn("Your notes it got", text)  # his, not the lead's
        meta = workers.meta_of(text)[1]
        self.assertEqual((meta["rohit"], meta["rohit_got"]), (["Use Decimal, not float."], 1))

    def test_one_that_never_reached_it_is_said_so(self):
        folder, runs, gate = setup()
        box = workers.Mailbox()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, inbox=None, **kw):
            inbox.put(workers.ROHIT + "Add a README too.")  # accepted, its turn ended before it went in
            return {"text": "done", "session": "s", "steps": ["Edit"]}
        text, _ = asyncio.run(give({"worker": "gpt", "task": "T"}, folder, runs, gate, consult, box))
        self.assertIn("Rohit's messages to it that never reached it (its turn ended first): Add a README too.", text)

    def test_late_wording(self):
        self.assertIn("as you finished", team.worker_note(workers.ROHIT + "x", late=True))


class TheControlFile(unittest.TestCase):
    def _pool_with(self, n=3, worker="gpt", name="GPT-6.2 Astra"):
        pool = workers.Pool()
        box = workers.Mailbox()
        box.n, box.name, box.worker = n, name, worker
        key = (worker, "k", "t")
        pool.boxes[key] = box
        return pool, box, key

    def test_controls_are_applied_and_answered(self):
        async def go():
            runs = Path(tempfile.mkdtemp())
            path = runs / "lane.workers"
            pool, box, key = self._pool_with()
            fut = asyncio.get_event_loop().create_future()
            pool.live[key] = fut
            room = workers.WarRoom(pool, path, OUT)
            for c in ({"id": "a", "n": 3, "do": "say", "text": "Round half up."}, {"id": "b", "n": 3, "do": "pause"},
                      {"id": "c", "n": 3, "do": "resume"}, {"id": "d", "n": 9, "do": "pause"},
                      {"id": "e", "n": 3, "do": "hand", "to": "nobody"}, {"id": "f", "n": 3, "do": "hand", "to": "gpt"},
                      {"id": "g", "n": 3, "do": "hand", "to": "gemini"}):
                with path.open("a") as f:
                    f.write(json.dumps(c) + "\n")
            room.wake()
            await asyncio.sleep(0.2)
            acks = {j["id"]: j for j in map(json.loads, Path(str(path) + ".ack").read_text().splitlines())}
            fut.set_result(("x", False))
            pool.live.clear()
            await asyncio.sleep(1.2)
            return acks, box, room
        acks, box, room = asyncio.run(go())
        self.assertTrue(acks["a"]["ok"])
        self.assertIn("Sent to GPT-6.2 Astra only: it takes it in at its next step", acks["a"]["said"])
        self.assertEqual(box.told, [workers.ROHIT + "Round half up."])
        self.assertIn("stops before its next command or edit and waits", acks["b"]["said"])
        self.assertIn("carries on from where it stopped", acks["c"]["said"])
        self.assertFalse(acks["d"]["ok"])  # no such piece
        self.assertFalse(acks["e"]["ok"])
        self.assertFalse(acks["f"]["ok"])  # it has it already
        self.assertTrue(acks["g"]["ok"])
        self.assertIn("Handing task 3 to Gemini 4 Neon", acks["g"]["said"])
        self.assertEqual(box.hand["id"], "gemini")
        self.assertTrue(room.task.done())  # nothing working: it stops reading

    def test_a_worker_that_reported_is_too_late(self):
        pool, box, key = self._pool_with()
        room = workers.WarRoom(pool, Path(tempfile.mkdtemp()) / "l.workers", OUT)
        ok, said = room.apply({"n": 3, "do": "say", "text": "hi"})
        self.assertFalse(ok)
        self.assertIn("had already reported: tell the lead instead", said)

    def test_gemini_takes_it_when_its_pass_ends_and_read_only_cant_be_handed(self):
        pool, box, key = self._pool_with(worker="gemini", name="Gemini 4 Neon")
        pool.live[key] = object()
        room = workers.WarRoom(pool, Path(tempfile.mkdtemp()) / "l.workers", OUT, edit=False)
        self.assertIn("when its current pass ends", room.apply({"n": 3, "do": "say", "text": "hi"})[1])
        self.assertEqual(room.apply({"n": 3, "do": "hand", "to": "gpt"}), (False, "Only workers that edit can be handed on."))

    def test_a_handed_piece_is_named_by_its_new_worker_for_the_lead(self):
        pool, box, key = self._pool_with()
        pool.live[key] = object()
        box.worker = "sonnet"  # handed on
        got = pool.tell({"worker": "sonnet", "again": 3, "task": "x"})
        self.assertNotIn("not sonnet's", (got or ("", False))[0])
        got = pool.tell({"worker": "gpt", "again": 3, "task": "x"})
        self.assertIn("is sonnet's, not gpt's", got[0])


class TheServer(unittest.TestCase):
    def _ai(self, runs, running=True):
        folder = Path(tempfile.mkdtemp())
        ai = mock.Mock()
        ai.job_folder.return_value = folder
        ai.read_job.return_value = {"chat": "c1"}
        ai.running.return_value = running
        ai.inbox_file.return_value = runs / "lane.inbox"
        return ai

    def test_the_jobs_answer_is_what_he_is_told(self):
        runs = Path(tempfile.mkdtemp())
        ai = self._ai(runs)

        def job():  # the job's WarRoom, a moment later
            for _ in range(40):
                time.sleep(0.05)
                try:
                    line = (runs / "lane.workers").read_text().splitlines()[0]
                except (OSError, IndexError):
                    continue
                c = json.loads(line)
                (runs / "lane.workers.ack").write_text(json.dumps({"id": c["id"], "ok": True, "said": "Sent."}) + "\n")
                return
        threading.Thread(target=job).start()
        code, reply = webapp.worker_control(ai, {"live": True, "chat": "c1"}, {"n": 2, "do": "say", "text": "Use Decimal."})
        self.assertEqual((code, reply["msg"], reply["ok"]), (200, "Sent.", True))

    def test_no_answer_is_said_and_the_control_taken_back(self):
        runs = Path(tempfile.mkdtemp())
        ai = self._ai(runs)
        with mock.patch.object(webapp, "WR_WAIT", 0.3):
            code, reply = webapp.worker_control(ai, {"live": True, "chat": "c1"}, {"n": 2, "do": "pause"})
        self.assertEqual(code, 409)
        self.assertIn("ai didn't take it", reply["msg"])
        self.assertFalse((runs / "lane.workers").exists())  # never applied later as a surprise

    def test_bad_or_idle(self):
        runs = Path(tempfile.mkdtemp())
        self.assertEqual(webapp.worker_control(self._ai(runs), {"live": True, "chat": "c1"}, {"n": 2, "do": "x"})[0], 400)
        self.assertEqual(webapp.worker_control(self._ai(runs), {"live": True, "chat": "c1"}, {"n": 2, "do": "say"})[0], 400)
        code, reply = webapp.worker_control(self._ai(runs, running=False), {"live": True, "chat": "c1"}, {"n": 2, "do": "pause"})
        self.assertEqual(code, 409)


class TheCards(unittest.TestCase):
    def test_a_working_card_gets_its_lane(self):
        runs = Path(tempfile.mkdtemp())
        workers._write_progress(runs, "Build it", 4, "Edit cli.py", True,
                                {"tn": 2, "model": SONNET, "paused": True, "recent": ["ls", "Edit cli.py"], "kinds": ["s", "b"],
                                 "files": ["shop/cli.py"], "began": 1.0, "last": 2.0, "from": "GPT-6.2 Astra", "worker": "sonnet"})
        card = ("helper", json.dumps({"n": 1, "task": "Build it", "state": "working", "kind": "worker", "outside": "gpt"}))
        items = [card]
        real = workers.progress
        with mock.patch.object(workers, "progress", lambda r, t: real(runs, t)):
            chats.task_progress({"x": card}, items)
        c = json.loads(items[0][1])
        self.assertEqual((c["n"], c["tn"], c["paused"], c["model"], c["from"], c["files"]), (1, 2, True, SONNET, "GPT-6.2 Astra", ["shop/cli.py"]))
        self.assertEqual(c["recent"], ["ls", "Edit cli.py"])

    def test_a_done_card_keeps_its_record(self):
        meta = {"n": 2, "state": "done", "ms": 5000, "steps": 3, "model": SONNET, "files": ["a.py"], "edit": True,
                "rohit": ["Use Decimal."], "rohit_got": 1, "from": ["GPT-6.2 Astra"], "paused": 70, "kinds": "ssm"}
        card = ("helper", json.dumps({"n": 1, "task": "T", "state": "working", "kind": "worker", "outside": "gpt",
                                      "recent": ["x"], "paused": True}))
        block = {"content": "Task 2, Sonnet 5.5's report:\n\nDone." + f"\n{workers.META_OPEN}{json.dumps(meta)}{workers.META_CLOSE}"}
        c = json.loads(chats.task_done(card, block)[1])
        self.assertEqual((c["n"], c["tn"], c["rohit"], c["from"], c["paused_s"]), (1, 2, ["Use Decimal."], ["GPT-6.2 Astra"], 70))
        self.assertNotIn("recent", c)
        self.assertNotIn("paused", c)


class TheClaudeWorker(unittest.TestCase):
    def test_every_step_of_a_claude_worker_can_be_held(self):
        seen = {}

        async def fake_query(prompt, options):
            seen["hooks"] = options.hooks
            if False:
                yield None

        class W:
            async def hold(self):
                return None

            async def command(self, c):
                return None

            async def edit(self, c):
                return None
        with mock.patch("claude_agent_sdk.query", fake_query):
            asyncio.run(team._claude_turn(Path(tempfile.mkdtemp()), "t", SONNET, None, None, lambda x: None, "r",
                                          worker=W(), same_account=True))
        pre = seen["hooks"]["PreToolUse"]
        self.assertIsNone(pre[0].matcher)  # every tool
        self.assertGreaterEqual(pre[0].timeout, 3600)  # a pause outlasts the hook's default minute


if __name__ == "__main__":
    unittest.main()


class ThePage(unittest.TestCase):
    """web/app.html: the war room's block (the real page was also clicked in headless Chrome: CASES.md)."""
    page = (HERE / "web" / "app.html").read_text()

    def assertIn(self, bit, page, msg=None):  # (a miss names the bit, not the whole page)
        if page is self.page:
            return self.assertTrue(bit in page, f"not on the page: {bit}")
        return super().assertIn(bit, page, msg)

    def assertNotIn(self, bit, page, msg=None):
        return self.assertTrue(bit not in page, f"on the page: {bit}")

    def test_a_turns_workers_are_one_block_where_the_first_was(self):
        self.assertIn("if (wrCard(it)) {", self.page)
        self.assertIn('if (p[0] === "you") break; if (wrCard(p)) { group.push(p); wrDone.add(p); }', self.page)
        self.assertIn('return t.kind === "worker" && !!t.outside;', self.page)  # helpers that only read keep their card

    def test_each_lane_says_what_he_would_act_on(self):
        for bit in ("working · step ${l.steps || 0}", '"⏸ paused"', "no step for ${wrSecs(idle)}", '"✓ reported"',
                    'class="wfile"', " of ${ls.length} priced)", "waits for its workers: a message to it is read now",
                    'from ${esc(from.join(", "))}'):
            self.assertIn(bit, self.page)

    def test_controls_only_while_its_run_goes_here(self):
        self.assertIn("const live = !!S.chat?.running && !S.chat?.moved", self.page)
        self.assertIn('if (!(live && (st === "working" || st === "paused")) || !tn || l.shared) {', self.page)
        self.assertIn("const tn = Number(l.tn) || 0;", self.page)  # the job's number, never the card's (the xhigh review)
        self.assertIn("(S.chat?.wr_targets || []).filter(o => o.model !== id && o.id !== l.worker)", self.page)

    def test_a_control_goes_to_the_job_and_he_is_told_its_answer(self):
        self.assertIn("await post(`/api/chat/${encodeURIComponent(S.current)}/worker`, body)", self.page)
        self.assertIn('toast(r.msg || (r._ok ? "Done." : "That didn\'t go through."));', self.page)

    def test_what_he_types_survives_the_redraws(self):
        self.assertIn('if (x?.classList?.contains("wrin")) { WR.draft[x.dataset.wrk] = x.value; WR.at = Date.now(); }', self.page)
        self.assertIn('const wrBusy = !opening && !!wrIn && Date.now() - (WR.at || 0) < (wrIn.value.trim() ? 180000 : 20000);', self.page)
        self.assertIn('if (act !== "say" && document.activeElement?.classList?.contains("wrin")) document.activeElement.blur();', self.page)
        self.assertNotIn("x.dataset.wrk === k)?.focus(", self.page)  # opening a lane never raises the phone's keyboard
        self.assertIn("&& !stripBusy && !wrBusy) {", self.page)

    def test_make_urgent_counts_the_war_rooms_workers(self):
        self.assertIn('document.querySelectorAll("#col .helper.run, #col .wroom .wlane.wl-run")', self.page)

    def test_clear_mode_backing(self):
        self.assertIn("html.clearwords .wroom{background:color-mix(in srgb,#8b7cf6 12%,var(--back2))}", self.page)
        # his clear look over Molten Opal (Readability 0.05), measured 2026-11-23: the placeholder was 2.75:1 and the
        # pink "working" pill 6.38:1; now every word 9:1 or better
        for bit in ("html.clearwords .wroom .wl-working .wstate,html.clearwords .wroom .wnow.m{color:color-mix(in srgb,var(--teal) 45%,#fff)}",
                    "html.clearwords .wroom .wrin{background:var(--back2)}",
                    "html.clearwords .wroom .wrin::placeholder{color:color-mix(in srgb,var(--text) 78%,transparent)}",
                    "html.clearwords .wroom .wmodel{color:color-mix(in srgb,var(--c) 45%,#fff)}"):
            self.assertIn(bit, self.page)


class TheXhighReview(unittest.TestCase):
    """The xhigh review's points (2026-11-23)."""
    page = (HERE / "web" / "app.html").read_text()

    def test_a_step_left_waiting_in_a_pause_is_refused_after_a_hand_off(self):
        """Codex's and agy's questions are tasks of their own: one parked in a pause outlived its run and went on for
        the next worker after Resume, claiming files for an edit that never ran."""
        folder, runs, gate = setup()
        box = workers.Mailbox()
        stray = {}

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, **kw):
            if model == GPT:  # its approval runs apart from its run, as Codex's do
                stray["t"] = asyncio.ensure_future(worker.edit([{"path": str(folder / "x.py"), "diff": "+x"}]))
                await asyncio.sleep(10)
            await asyncio.sleep(0.05)
            return {"text": "ok", "session": "s2", "steps": ["Edit y.py"]}

        async def go():
            box.pause()
            run = asyncio.ensure_future(give({"worker": "gpt", "task": "T"}, folder, runs, gate, consult, box))
            await asyncio.sleep(0.05)
            box.hand_to(OUT[1])
            text = (await run)[0]
            return text, await stray["t"]
        text, why = asyncio.run(go())
        self.assertEqual(why, workers.GONE_NO)
        self.assertNotIn("x.py", workers.meta_of(text)[1]["files"])  # never claimed for the next worker

    def test_his_note_during_a_hand_off_waits_for_the_next_worker(self):
        box = workers.Mailbox()
        box.open, box.handing = False, True
        self.assertTrue(box.put(workers.ROHIT + "x"))
        self.assertFalse(box.pause())  # a pause waits until the next worker has started
        pool = workers.Pool()
        key = ("gpt", "k", "t")
        pool.boxes[key], pool.live[key] = box, object()
        box.n, box.name, box.hand = 3, "GPT-6.2 Astra", OUT[1]
        self.assertTrue(pool.has_task(3))  # the lead's note isn't told "too late"
        room = workers.WarRoom(pool, Path(tempfile.mkdtemp()) / "l.workers", OUT)
        self.assertTrue(room.apply({"n": 3, "do": "say", "text": "hi"})[0])
        self.assertIn("being handed to another model", room.apply({"n": 3, "do": "pause"})[1])

    def test_a_pause_is_refused_for_helpers_that_only_read(self):
        pool = workers.Pool()
        box = workers.Mailbox()
        box.n, box.name = 3, "GPT-6.2 Astra"
        pool.boxes[("gpt", "k", "t")], pool.live[("gpt", "k", "t")] = box, object()
        room = workers.WarRoom(pool, Path(tempfile.mkdtemp()) / "l.workers", OUT, edit=False)
        ok, said = room.apply({"n": 3, "do": "pause"})
        self.assertFalse(ok)
        self.assertIn("Only workers that edit can be paused", said)

    def test_its_card_says_how_its_run_ended_until_the_lead_collects_it(self):
        folder, runs, gate = setup()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, **kw):
            return {"text": "done", "session": "s", "steps": ["x"]}
        asyncio.run(give({"worker": "gpt", "task": "Reported piece"}, folder, runs, gate, consult, workers.Mailbox()))
        self.assertEqual(workers.progress(runs, "Reported piece")["end"], "reported")
        card = ("helper", json.dumps({"n": 1, "task": "Reported piece", "state": "working", "kind": "worker", "outside": "gpt"}))
        items = [card]
        real = workers.progress
        with mock.patch.object(workers, "progress", lambda r, t: real(runs, t)):
            chats.task_progress({"x": card}, items, running=True)
        self.assertEqual(json.loads(items[0][1])["state"], "reported")  # not "working · step 0" with live controls
        items = [card]
        with mock.patch.object(workers, "progress", lambda r, t: real(runs, t)):
            chats.task_progress({"x": card}, items, running=False)
        self.assertEqual(json.loads(items[0][1])["state"], "stopped")

    def test_two_pieces_with_one_brief_are_marked_shared(self):
        runs = Path(tempfile.mkdtemp())
        workers._write_progress(runs, "Same", 1, "a", True, {"tn": 1})
        workers._write_progress(runs, "Same", 1, "b", True, {"tn": 2})
        self.assertTrue(workers.progress(runs, "Same")["shared"])
        self.assertIn("Another worker has the same brief, so its controls are off", self.page)

    def test_every_hook_that_holds_a_claude_worker_waits_as_long_as_a_pause(self):
        seen = {}

        async def fake_query(prompt, options):
            seen["hooks"] = options.hooks
            if False:
                yield None

        class W:
            async def hold(self):
                return None
        with mock.patch("claude_agent_sdk.query", fake_query):
            asyncio.run(team._claude_turn(Path(tempfile.mkdtemp()), "t", SONNET, None, None, lambda x: None, "r",
                                          worker=W(), same_account=True))
        for m in seen["hooks"]["PreToolUse"]:
            self.assertGreaterEqual(m.timeout or 0, team.HOLD_MAX, m.matcher)  # (Bash and Write|Edit too)

    def test_a_control_the_job_took_as_the_page_gave_up_gets_the_jobs_answer(self):
        runs = Path(tempfile.mkdtemp())
        ai = TheServer._ai(TheServer(), runs)

        def job():  # takes it late (just before the page's wait ends) and answers a moment after
            time.sleep(0.25)
            (runs / "lane.workers").unlink()
            time.sleep(0.4)
            (runs / "lane.workers.ack").write_text(json.dumps({"id": cid["id"], "ok": True, "said": "Paused."}) + "\n")
        cid = {}
        orig = webapp.secrets.token_hex if hasattr(webapp, "secrets") else None
        import secrets
        with mock.patch.object(secrets, "token_hex", lambda n: cid.setdefault("id", "abc123")):
            threading.Thread(target=job).start()
            with mock.patch.object(webapp, "WR_WAIT", 0.35):
                code, reply = webapp.worker_control(ai, {"live": True, "chat": "c1"}, {"n": 2, "do": "pause"})
        self.assertEqual((code, reply["msg"]), (200, "Paused."))

    def test_the_page_points(self):
        for bit in ('class="wlane wl-${st}', ".wroom .wl-working .wstate", "wrTick();", 'data-since="${Number(l.began) || 0}"',
                    "if (b && !b.disabled) wrControl(b);", "Worker ${Number(l.n) || \"\"}", 'data-mk="wa${wrHash(l.task)}"'):
            self.assertTrue(bit in self.page, bit)
        for gone in ("wtrack", "so far`", 'class="wlane ${st}'):  # the tick track and "so far": nothing he'd act on
            self.assertTrue(gone not in self.page, gone)

    def test_a_collected_report_finds_its_card_by_its_first_worker(self):
        src = (HERE / "chats.py").read_text()
        self.assertIn('first = str(meta.get("worker0") or "")', src)


class FromHisRealChat(unittest.TestCase):
    """2026-11-23, his GestureControl Workers chat (Fable lead, two pieces at once), via the parent session."""
    page = (HERE / "web" / "app.html").read_text()

    def test_the_contract_board_is_a_card_on_his_screen(self):
        card = chats.board_card({"pieces": [
            {"title": "Settings toggle", "worker": "gpt-6-2-astra", "owns": ["app/src/main/SettingsComponents.kt"],
             "exposes": "fun ToggleRow(checked: Boolean)"},
            {"title": "Overlay spike", "worker": "gemini-4-neon", "owns": "tools/overlayspike.dex"}], "shared": "Kotlin 2.1"})
        self.assertEqual([p["id"] for p in card["pieces"]], ["P1", "P2"])
        self.assertEqual(card["pieces"][1]["owns"], ["tools/overlayspike.dex"])  # one file given as a string
        self.assertEqual(card["shared"], "Kotlin 2.1")
        self.assertIsNone(chats.board_card({"pieces": []}))
        self.assertTrue('if (who === "contract") return contractHtml(text, a, live);' in self.page)
        self.assertTrue("if (newer) continue;" in self.page)  # only the turn's latest board (a lead rewrites it after the court)
        self.assertEqual(self.page.count("function boardHtml("), 1)  # the draft board's card is untouched
        self.assertIn('items.append(("contract", json.dumps(card)))', (HERE / "chats.py").read_text())
        self.assertTrue('<b>Contract board</b>' in self.page)
        src = (HERE / "chats.py").read_text()
        self.assertIn('said_board.startswith("Posted the contract board")', src)  # a refused one isn't shown

    def test_links_to_files_on_the_mac_show_the_files_name(self):
        self.assertTrue("(?:file:|\\/(?:Users|private|tmp|var|Volumes|opt|home)\\/)" in self.page)  # web links stay links
        for bit in ("md(fileLinks(l.report))", "md(fileLinks(l.task))", "md(fileLinks(t.report))"):
            self.assertTrue(bit in self.page, bit)

    def test_a_long_step_never_runs_past_its_lane(self):
        for bit in (".wroom .wlane,.wroom .wtick,.wroom .wlrow{min-width:0}.wroom .wtick{overflow:hidden}",
                    ".wroom .wnow{color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"):
            self.assertTrue(bit in self.page, bit)


class ThePageRedraws(unittest.TestCase):
    def test_a_control_the_job_applied_changes_the_chats_stamp(self):
        """Two real runs (2026-11-23): Haiku's lane said paused 15 s after Resume, the job had resumed it at the tap
        (paused_s 28): nothing the page's stamp counted had changed, so it didn't redraw."""
        async def go():
            runs = Path(tempfile.mkdtemp())
            pool, seen = workers.Pool(), []
            box = workers.Mailbox()
            box.n, box.name, box.worker = 3, "Haiku 5.5", "haiku"
            key = ("haiku", "k", "t")
            pool.boxes[key] = box
            fut = asyncio.get_event_loop().create_future()
            pool.live[key] = fut
            room = workers.WarRoom(pool, runs / "lane.workers", OUT)
            room.notify = seen.append
            (runs / "lane.workers").write_text(json.dumps({"id": "a", "n": 3, "do": "pause"}) + "\n"
                                               + json.dumps({"id": "b", "n": 9, "do": "pause"}) + "\n")
            room.wake()
            await asyncio.sleep(0.2)
            fut.set_result(("x", False))
            pool.live.clear()
            await asyncio.sleep(1.2)
            return seen
        self.assertEqual(asyncio.run(go()), [1])  # the applied one, not the refused one
        self.assertIn('status.get("wr_rev"),', (HERE / "webapp.py").read_text())
        for f in ("agent.py", "codex_agent.py"):
            self.assertIn("room.notify = lambda rev: out.set_meta(wr_rev=rev)", (HERE / f).read_text())


class TheMediumReview(unittest.TestCase):
    """The medium review's points (2026-11-23)."""

    def test_two_pieces_with_one_brief_stay_shared_while_both_work(self):
        runs = Path(tempfile.mkdtemp())
        for tn in (1, 2, 2, 2):  # (the mark dropped after one step of either)
            workers._write_progress(runs, "Same", 1, "x", True, {"tn": tn, "pid": 7})
            if tn == 2:
                self.assertTrue(workers.progress(runs, "Same").get("shared"))
        workers._write_progress(runs, "Same", 1, "x", True, {"tn": 1, "pid": 7, "end": "reported"})
        self.assertTrue(workers.progress(runs, "Same").get("shared"))  # the other still works
        workers._write_progress(runs, "Alone", 1, "x", True, {"tn": 3, "pid": 7})
        workers._write_progress(runs, "Alone", 2, "y", True, {"tn": 3, "pid": 7})
        self.assertFalse(workers.progress(runs, "Alone").get("shared"))

    def test_a_dead_jobs_piece_reads_stopped_with_no_controls(self):
        runs = Path(tempfile.mkdtemp())
        workers._write_progress(runs, "Old piece", 3, "Edit a.py", True, {"tn": 1, "pid": 999999, "began": 1.0})
        card = ("helper", json.dumps({"n": 1, "task": "Old piece", "state": "working", "kind": "worker", "outside": "gpt"}))
        items = [card]
        real = workers.progress
        with mock.patch.object(workers, "progress", lambda r, t: real(runs, t)):
            chats.task_progress({"x": card}, items, running=True)  # (the chat's next job is running)
        c = json.loads(items[0][1])
        self.assertEqual(c["state"], "stopped")
        self.assertNotIn("tn", c)

    def test_a_control_from_another_jobs_lane_is_refused(self):
        pool = workers.Pool()
        box = workers.Mailbox()
        box.n, box.name = 1, "GPT-6.2 Astra"
        pool.boxes[("gpt", "k", "t")], pool.live[("gpt", "k", "t")] = box, object()
        room = workers.WarRoom(pool, Path(tempfile.mkdtemp()) / "l.workers", OUT)
        ok, said = room.apply({"n": 1, "do": "pause", "job": "12345"})
        self.assertFalse(ok)
        self.assertIn("from an earlier run", said)
        self.assertTrue(room.apply({"n": 1, "do": "pause", "job": str(__import__("os").getpid())})[0])

    def test_one_control_that_breaks_never_stops_the_reader(self):
        async def go():
            runs = Path(tempfile.mkdtemp())
            pool = workers.Pool()
            box = workers.Mailbox()
            box.n, box.name = 1, "GPT-6.2 Astra"
            key = ("gpt", "k", "t")
            pool.boxes[key] = box
            fut = asyncio.get_event_loop().create_future()
            pool.live[key] = fut
            room = workers.WarRoom(pool, runs / "l.workers", OUT)
            real = room.apply
            room.apply = lambda c: (_ for _ in ()).throw(RuntimeError("x")) if c.get("id") == "bad" else real(c)
            (runs / "l.workers").write_text(json.dumps({"id": "bad", "n": 1, "do": "pause"}) + "\n")
            room.wake()
            await asyncio.sleep(0.3)
            (runs / "l.workers").write_text(json.dumps({"id": "ok", "n": 1, "do": "pause"}) + "\n")
            await asyncio.sleep(1.3)
            fut.set_result(("x", False))
            pool.live.clear()
            return {j["id"]: j for j in map(json.loads, (runs / "l.workers.ack").read_text().splitlines())}
        acks = asyncio.run(go())
        self.assertFalse(acks["bad"]["ok"])
        self.assertTrue(acks["ok"]["ok"])

    def test_a_pause_never_outlasts_the_hooks_that_hold_a_claude_worker(self):
        self.assertLess(workers.PAUSE_MAX, team.HOLD_MAX)
        folder, runs, gate = setup()
        box = workers.Mailbox()

        async def consult(engine, folder_, task, model, effort, session, say, owner, lead, worker=None, **kw):
            await worker.command("touch a")
            return {"text": "ok", "session": "s", "steps": ["touch a"]}

        async def go():
            box.pause()
            box.paused_since -= workers.PAUSE_MAX + 1  # (as if paused that long)
            with mock.patch.object(asyncio, "wait", wraps=asyncio.wait):
                return await asyncio.wait_for(give({"worker": "gpt", "task": "T"}, folder, runs, gate, consult, box), 15)
        text, failed = asyncio.run(go())
        self.assertFalse(failed)
        self.assertIn("ai resumed it then: a pause can't last longer than 2 hours", text)

    def test_a_slow_old_run_never_closes_the_next_runs_mailbox(self):
        box = workers.Mailbox()
        self.assertTrue(team._mine(box, 0))
        box.epoch += 1  # handed on
        self.assertFalse(team._mine(box, 0))
        team._keep(box, 0, "a note the old run took")
        self.assertEqual(box.q.get_nowait(), "a note the old run took")  # the next run's, not held for the old one

    def test_the_board_cards_ids_are_the_boards_own(self):
        said = ("Posted the contract board (2 pieces). Each worker gets it with its task. Give each piece with give_task "
                "under its title here. Its pieces: P1 = Receipt and tests; P4 = Docs.")
        card = chats.board_card({"pieces": [{"title": "Docs", "worker": "haiku", "owns": []},
                                            {"title": "Receipt and tests", "worker": "sonnet", "owns": []}]}, said)
        self.assertEqual([p["id"] for p in card["pieces"]], ["P4", "P1"])
        import board as board_mod
        b = board_mod.Board(Path(tempfile.mkdtemp()), ["sonnet", "haiku"], Path(tempfile.mkdtemp()))
        text, refused = b.post({"pieces": [{"title": "Receipt", "worker": "sonnet", "owns": ["a.py"]},
                                           {"title": "Docs", "worker": "haiku", "owns": ["README.md"]}]})
        self.assertIn("Its pieces: P1 = Receipt; P2 = Docs.", text)
        self.assertEqual([p["id"] for p in chats.board_card({"pieces": [{"title": "Docs"}, {"title": "Receipt"}]}, text)["pieces"]], ["P2", "P1"])

    def test_the_page_points(self):
        page = (HERE / "web" / "app.html").read_text()
        for bit in ('const body = {n, do: act, job: btn.dataset.job || ""};', 'data-job="${Number(l.pid) || ""}"',
                    "`${S.current}|${l.turn || \"\"}|${l.n || 0}|", "JSON.parse(text) || {}"):
            self.assertTrue(bit in page, bit)
