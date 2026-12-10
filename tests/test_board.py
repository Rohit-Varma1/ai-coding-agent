"""The contract board: workers ask each other (board.py; idea 4 of Rohit's orchestration list, 2026-11-22). Cases in
CASES.md, "Workers ask each other: the contract board"."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import board  # noqa: E402
import chats  # noqa: E402
import helpers  # noqa: E402
import team  # noqa: E402
import workers  # noqa: E402

GPT, SONNET = "gpt-6.2-astra", "claude-sonnet-5-5"
OUTSIDE = [{"id": "gpt-6-2-astra", "model": GPT, "effort": "", "engine": "chatgpt"},
           {"id": "sonnet", "model": SONNET, "effort": "", "engine": "claude"}]
PIECES = {"pieces": [
    {"title": "CLI", "worker": "gpt-6-2-astra", "owns": ["shop/cli.py"],
     "exposes": "def main(argv: list[str] | None = None) -> int; exit 2 on bad input"},
    {"title": "Tests", "worker": "sonnet", "owns": ["tests/test_cli.py"], "exposes": "nothing"}],
    "shared": "money as Decimal, two places"}


def fresh(folder=None):
    folder = Path(folder or tempfile.mkdtemp()).resolve()
    b = board.Board(folder, [o["id"] for o in OUTSIDE])
    pool = workers.Pool()
    pool.board, b.pool = b, pool
    return folder, b, pool


def live_box(pool, n, worker="gpt-6-2-astra", title="CLI"):
    """A worker under way in the pool: its mailbox open, its task running."""
    key = (worker, f"k{n}", title.lower())
    box = workers.Mailbox()
    box.n, box.name = n, worker
    pool.boxes[key] = box
    pool.live[key] = asyncio.get_event_loop().create_future()
    return key, box


class ThePost(unittest.TestCase):
    def test_pieces_and_their_files(self):
        folder, b, _ = fresh()
        text, refused = b.post(PIECES)
        self.assertFalse(refused)
        self.assertIn("Posted the contract board (2 pieces)", text)
        self.assertEqual([p["id"] for p in b.pieces], ["P1", "P2"])
        self.assertEqual(b.pieces[0]["owns"], [str(folder / "shop" / "cli.py")])
        self.assertEqual(b.shared, "money as Decimal, two places")

    def test_what_it_refuses(self):
        _, b, _ = fresh()
        self.assertTrue(b.post({})[1])
        self.assertIn("Two pieces own", b.post({"pieces": [{"title": "a", "owns": ["x.py"]},
                                                           {"title": "b", "owns": ["./x.py"]}]})[0])
        self.assertIn("No worker \"nobody\"", b.post({"pieces": [{"title": "a", "worker": "nobody", "owns": []}]})[0])
        self.assertIn("has no title", b.post({"pieces": [{"owns": ["y.py"]}]})[0])
        self.assertEqual(b.pieces, [])

    def test_a_worker_sees_its_own_piece_the_others_and_how_to_ask(self):
        _, b, _ = fresh()
        b.post(PIECES)
        text = b.text_for(b.pieces[1])
        self.assertIn("- P2 (YOURS) \"Tests\"", text)
        self.assertIn("- P1 \"CLI\" (worker gpt-6-2-astra): owns shop/cli.py. Exposes: def main(argv", text)
        self.assertIn("Shared conventions: money as Decimal, two places", text)
        self.assertIn("board ask P1 \"your question\"", text)
        self.assertIn("board answer Q1 \"your answer\"", text)
        runs = Path(tempfile.mkdtemp())
        b2 = board.Board(Path(tempfile.mkdtemp()), [], runs)
        b2.post(PIECES)
        own = b2.text_for(b2.pieces[0], n=4)
        script = b2.script_for(4)
        self.assertIn(f"{script} ask P1 \"your question\"", own)
        self.assertTrue(Path(script).name == "board-t4" and Path(script).stat().st_mode & 0o111)

    def test_a_change_reaches_the_workers_already_working(self):
        async def go():
            _, b, pool = fresh()
            _, box = live_box(pool, 1)
            seen = []
            box.on_told = seen.append
            text, _ = b.post(PIECES)
            self.assertIn("the 1 already working got it as a note", text)
            note = box.q.get_nowait()
            self.assertTrue(note.startswith(board.MARK + "The lead changed the contract board."))
            self.assertIn("P2 \"Tests\"", note)
            self.assertEqual(seen, [note])
        asyncio.run(go())


class TheHold(unittest.TestCase):
    """A second piece while another works, and no board: held once."""

    def test_held_once_then_it_starts(self):
        async def go():
            _, b, pool = fresh()
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "Task, its report: done", False
            first = asyncio.ensure_future(pool.run({"worker": "gpt-6-2-astra", "title": "CLI", "task": "do the cli"}, piece))
            await asyncio.sleep(0.01)
            text, failed = await pool.run({"worker": "sonnet", "title": "Tests", "task": "write tests"}, piece)
            self.assertTrue(failed)
            self.assertTrue(text.startswith("Not started yet: another worker is already working, and pieces"))
            self.assertTrue(chats.HELPER_NOT_STARTED_RE.search(text))  # no card for it
            self.assertEqual(len(pool.live), 1)
            second = asyncio.ensure_future(pool.run({"worker": "sonnet", "title": "Tests", "task": "write tests"}, piece))
            await asyncio.sleep(0.01)
            self.assertEqual(len(pool.live), 2)  # given again unchanged: it starts
            gate.set()
            await asyncio.gather(first, second)
        asyncio.run(go())

    def test_never_with_a_board_one_piece_or_none_to_hold(self):
        async def go():
            async def piece(box=None):
                return "Task, its report: done", False
            _, b, pool = fresh()
            self.assertFalse((await pool.run({"worker": "sonnet", "task": "one piece"}, piece))[1])  # nothing working
            self.assertFalse(b.held)
            _, b, pool = fresh()
            b.post(PIECES)
            gate = asyncio.Event()

            async def slow(box=None):
                await gate.wait()
                return "done", False
            a = asyncio.ensure_future(pool.run({"worker": "gpt-6-2-astra", "title": "CLI", "task": "x"}, slow))
            c = asyncio.ensure_future(pool.run({"worker": "sonnet", "title": "Tests", "task": "y"}, slow))
            await asyncio.sleep(0.01)
            self.assertEqual(len(pool.live), 2)
            gate.set()
            await asyncio.gather(a, c)
            plain = workers.Pool()  # no board (read-only helpers, an old ChatGPT conversation): never held
            g2 = asyncio.Event()

            async def slow2(box=None):
                await g2.wait()
                return "done", False
            d = asyncio.ensure_future(plain.run({"worker": "a", "task": "x"}, slow2))
            e = asyncio.ensure_future(plain.run({"worker": "b", "task": "y"}, slow2))
            await asyncio.sleep(0.01)
            self.assertEqual(len(plain.live), 2)
            g2.set()
            await asyncio.gather(d, e)
        asyncio.run(go())


class Questions(unittest.TestCase):
    def test_the_owner_answers_while_it_works(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            _, owner = live_box(pool, 1, "gpt-6-2-astra", "CLI")
            _, asker = live_box(pool, 2, "sonnet", "Tests")
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")
            b.started(b.pieces[1], 2, "Sonnet 5.5")
            owner.q.get_nowait() if not owner.q.empty() else None
            self.assertIsNone(b.take(2, "Sonnet 5.5", "ask", "P1", "Does main return 2 on a bad percent?"))
            note = owner.q.get_nowait()
            self.assertTrue(note.startswith(board.MARK + "Q1, a question for your piece P1"))
            self.assertIn("board answer Q1", note)
            self.assertIsNone(b.take(1, "GPT-6.2 Astra", "answer", "q1", "Yes: exit code 2, message on stderr"))
            got = asker.q.get_nowait()
            self.assertEqual(got, board.MARK + "The answer to your question Q1 on the contract board, from piece P1 "
                                               "(task 1, GPT-6.2 Astra): \"Yes: exit code 2, message on stderr\"")
            self.assertEqual(b.questions[0]["by"], "piece P1 (task 1, GPT-6.2 Astra)")
            self.assertIn("Board questions: Q1 task 2 to P1", b.summary_for(2))
            self.assertIn("answered by piece P1", b.summary_for(1))
        asyncio.run(go())

    def test_a_question_for_the_lead_ends_its_wait_and_the_workers_carry_on(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            gate = asyncio.Event()
            box_holder = {}

            async def first(box=None):
                box.n = 1
                box_holder["b"] = box
                b.started(b.pieces[0], 1, "GPT-6.2 Astra")
                await gate.wait()
                return "Task 1, GPT-6.2 Astra's report: the CLI is done", False
            call = asyncio.ensure_future(pool.run({"worker": "gpt-6-2-astra", "title": "CLI", "task": "do it"}, first))
            await asyncio.sleep(0.01)
            self.assertIsNone(b.take(1, "GPT-6.2 Astra", "ask", "lead", "Should total() accept negatives?"))
            text, failed = await asyncio.wait_for(call, 1)
            self.assertFalse(failed)
            self.assertIn("A worker asks you on the contract board: Q1 from task 1 (GPT-6.2 Astra)", text)
            self.assertIn("worker \"gpt-6-2-astra\", again: 1", text)
            self.assertEqual(len(pool.live), 1)  # it carries on
            told, bad = await pool.run({"worker": "gpt-6-2-astra", "again": 1, "task": "Q1: No: refuse them"}, first)
            self.assertFalse(bad)
            self.assertEqual(box_holder["b"].q.get_nowait(), "Q1: No: refuse them")  # a note from the lead
            self.assertEqual((b.questions[0]["answer"], b.questions[0]["by"]), ("No: refuse them", "the lead"))
            gate.set()
            text, failed = await pool.run({"waiting": True}, first)
            self.assertIn("the CLI is done", text)
        asyncio.run(go())

    def test_one_question_reaches_one_of_the_leads_waits(self):
        """A real run, 2026-11-22: the lead waited on three workers at once and read the same question three times."""
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            gate = asyncio.Event()

            def piece_for(n):
                async def piece(box=None):
                    box.n, box.name = n, f"w{n}"
                    await gate.wait()
                    return f"Task {n}, its report: done", False
                return piece
            calls = [asyncio.ensure_future(pool.run({"worker": w, "title": t, "task": t}, piece_for(n)))
                     for n, (w, t) in enumerate((("gpt-6-2-astra", "CLI"), ("sonnet", "Tests"), ("sonnet", "Docs")), 1)]
            await asyncio.sleep(0.05)
            b.take(3, "w3", "ask", "lead", "which flag name?")
            await asyncio.sleep(0.05)
            texts = [c.result()[0] for c in calls if c.done()]
            self.assertEqual(len(texts), 3)  # all its waits return, so a Claude lead can answer now (the xhigh review)
            self.assertEqual(sum("which flag name?" in t for t in texts), 1)  # the question in exactly one
            self.assertEqual(sum(t == board.OTHER_WAIT for t in texts), 2)
            self.assertEqual(len(pool.live), 3)  # the workers carry on
            self.assertEqual(b.for_lead, [])
            gate.set()
            text, _ = await pool.run({"waiting": True}, None)
            self.assertEqual(text.count("its report: done"), 3)
        asyncio.run(go())

    def test_a_question_taken_by_a_wait_that_ended_otherwise_goes_back(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            fut = asyncio.get_event_loop().create_future()
            fut.set_result(("report", False))
            b.take(1, "w1", "ask", "lead", "q?")
            got, question = await pool._until(fut)  # both ready at once: the report wins, the question waits
            self.assertEqual((got, question), (("report", False), None))
            self.assertEqual(len(b.for_lead), 1)
        asyncio.run(go())

    def test_a_question_waiting_reaches_the_lead_at_its_next_wait(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")
            b.take(1, "GPT-6.2 Astra", "ask", "P2", "what file name for the tests?")  # P2 not started: the lead's
            self.assertEqual(b.questions[0]["routed"], "lead")
            gate = asyncio.Event()

            async def piece(box=None):
                box.n, box.name = 2, "Sonnet 5.5"  # (as give() numbers it before its first wait)
                await gate.wait()
                return "done", False
            text, _ = await asyncio.wait_for(pool.run({"worker": "sonnet", "title": "Tests", "task": "tests"}, piece), 1)
            self.assertIn("Q1 from task 1", text)
            self.assertIn("(From ai: your workers carry on; task 2 (sonnet) is working on this piece.)", text)
            self.assertIn("worker \"gpt-6-2-astra\", again: 1", text)  # the asker's id, from the board
            gate.set()
            await pool.run({"waiting": True}, piece)
        asyncio.run(go())

    def test_an_owner_that_ends_without_answering_passes_it_to_the_lead(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            live_box(pool, 1)
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")
            b.started(b.pieces[1], 2, "Sonnet 5.5")
            b.take(2, "Sonnet 5.5", "ask", "P1", "which exit code?")
            self.assertEqual(b.questions[0]["routed"], "piece")
            b.ended(1)
            self.assertEqual(b.questions[0]["routed"], "lead")
            self.assertEqual(b.for_lead, [b.questions[0]])
        asyncio.run(go())

    def test_what_isnt_passed_on(self):
        async def go():
            _, b, pool = fresh()
            self.assertIn("there's no contract board", b.take(1, "x", "ask", "P1", "q"))
            b.post(PIECES)
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")
            self.assertIn("no piece P9 on the board. The pieces: P1 \"CLI\", P2 \"Tests\"", b.take(2, "x", "ask", "P9", "q"))
            self.assertIn("write the question", b.take(2, "x", "ask", "P1", "  "))
            self.assertIn("that piece is yours", b.take(1, "x", "ask", "P1", "q"))
            self.assertIn("no question Q5", b.take(1, "x", "answer", "Q5", "a"))
            live_box(pool, 2, "sonnet", "Tests")  # the asker, still working
            b.take(2, "x", "ask", "lead", "q")
            self.assertIn("it was asked of the lead, not your piece", b.take(1, "x", "answer", "Q1", "a"))
            b.take(2, "x", "ask", "P1", "q2")
            self.assertIsNone(b.take(1, "x", "answer", "Q2", "a"))
            self.assertIn("answered already", b.take(1, "x", "answer", "Q2", "again"))
            b.started(b.pieces[1], 2, "Sonnet")
            b.take(2, "x", "ask", "P1", "q3")
            self.assertIn("asked of piece P1, not your piece", b.take(2, "x", "answer", "Q3", "a"))
        asyncio.run(go())

    def test_a_workers_own_command_from_any_shell_form_reaches_the_board(self):
        """A real run, 2026-11-22: a Haiku worker ran `B=…/board; $B ask P1 "…"` and was told "posted" while ai,
        reading only the command line, never saw it. Now the command itself writes to the board's inbox."""
        async def go():
            runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
            b = board.Board(folder, [o["id"] for o in OUTSIDE], runs)
            pool = workers.Pool()
            pool.board, b.pool = b, pool
            b.post(PIECES)
            _, owner = live_box(pool, 1, "gpt-6-2-astra", "CLI")
            _, asker = live_box(pool, 3, "sonnet", "Tests")
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")
            b.started(b.pieces[1], 3, "Sonnet 5.5")
            while not owner.q.empty():
                owner.q.get_nowait()
            mine = b.script_for(3)
            out = subprocess.run(["sh", "-c", f'B={mine}; cd /tmp && $B ask P1 "Which exit code for a bad percent?"'],
                                 capture_output=True, text=True, timeout=30)
            self.assertIn("Posted to the contract board", out.stdout)
            self.assertEqual(b.drain(), 1)
            self.assertTrue(owner.q.get_nowait().startswith(board.MARK + "Q1, a question for your piece P1 on the "
                                                               "contract board, from task 3 (Sonnet 5.5)"))
            out = subprocess.run([b.script_for(1), "answer", "Q1", "exit 2, a message on stderr"], capture_output=True,
                                 text=True, timeout=30)
            self.assertIn("Answer posted", out.stdout)
            b.drain()
            self.assertIn("exit 2, a message on stderr", asker.q.get_nowait())
            bad = subprocess.run([mine, "ask", "P9", "x"], capture_output=True, text=True, timeout=30)
            self.assertEqual(bad.returncode, 1)
            self.assertIn("Not posted: there is no piece P9 on the board. The pieces: P1, P2, or lead.", bad.stdout)
            self.assertEqual(b.drain(), 0)
            usage = subprocess.run([mine, "ask"], capture_output=True, text=True, timeout=30)
            self.assertIn("usage: board ask P1", usage.stdout)
            b.remove()
            self.assertFalse(b.dir.exists())
        asyncio.run(go())

    def test_a_broken_inbox_line_is_skipped_and_a_half_written_one_waits(self):
        runs = Path(tempfile.mkdtemp())
        b = board.Board(Path(tempfile.mkdtemp()), [], runs)
        b.post(PIECES)
        (b.dir / "inbox.jsonl").write_text("not json\n" + json.dumps({"task": 1, "verb": "ask", "to": "lead", "text": "q"}) + "\n{\"task\": 2")
        self.assertEqual(b.drain(), 1)  # the half-written last line is read once it ends
        self.assertEqual(len(b.questions), 1)

    def test_the_lead_wait_reads_the_inbox_by_itself(self):
        async def go():
            runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
            b = board.Board(folder, [o["id"] for o in OUTSIDE], runs)
            pool = workers.Pool()
            pool.board, b.pool = b, pool
            b.post(PIECES)
            gate = asyncio.Event()

            async def first(box=None):
                box.n, box.name = 1, "GPT-6.2 Astra"
                b.started(b.pieces[0], 1, "GPT-6.2 Astra")
                await asyncio.sleep(0.2)
                subprocess.run([b.script_for(1), "ask", "lead", "Decimal or float?"], capture_output=True, timeout=30)
                await gate.wait()
                return "done", False
            text, _ = await asyncio.wait_for(pool.run({"worker": "gpt-6-2-astra", "title": "CLI", "task": "x"}, first), 5)
            self.assertIn("\"Decimal or float?\"", text)
            gate.set()
            await pool.run({"waiting": True}, first)
        asyncio.run(go())

    def test_a_follow_up_task_may_change_a_finished_workers_file(self):
        """A real run, 2026-11-22: the lead's fix for README.md went to a new task while another worker still worked,
        and was refused: "another worker is changing it" (the finished one's claim was kept)."""
        gate = helpers.Gate(3, True, [], Path(tempfile.mkdtemp()))
        gate.began("task 1 (Haiku)")
        gate.began("task 2 (Gemini)")
        gate.take(), gate.take()
        self.assertEqual(gate.claim("task 1 (Haiku)", "README.md"), "")
        gate.ended_task("task 1 (Haiku)")
        gate.give()  # task 1 reported; task 2 still works, so the claims are kept
        self.assertEqual(gate.holder("task 2 (Gemini)", "README.md"), "another worker")  # already working: still no
        import time as t
        t.sleep(0.01)
        gate.began("task 5 (Haiku)")
        self.assertEqual(gate.holder("task 5 (Haiku)", "README.md"), "")
        self.assertEqual(gate.claim("task 5 (Haiku)", "README.md"), "")
        self.assertEqual(gate.holder("task 2 (Gemini)", "README.md"), "another worker")  # now task 5's


class TheReviewPoints(unittest.TestCase):
    """The xhigh review of the contract board (2026-11-23)."""

    def test_a_worker_working_before_the_board_takes_its_piece(self):
        async def go():
            folder, b, pool = fresh()
            gate = helpers.Gate(3, True, [], folder)
            gate.board = b
            key, box = live_box(pool, 1, "gpt-6-2-astra", "CLI")
            b.post(PIECES)
            self.assertEqual((b.pieces[0]["task"], b.pieces[0]["name"]), (1, "gpt-6-2-astra"))
            mine = workers.Outside("task 1 (GPT)", gate, folder, folder, False)
            mine.n, mine.worker_id = 1, "gpt-6-2-astra"
            self.assertIsNone(await mine.edit([{"path": str(folder / "shop" / "cli.py"), "diff": "x", "kind": {"type": "add"}}]))
            b.ended(1)
            self.assertTrue(b.pieces[0]["done"])
        asyncio.run(go())

    def test_an_answer_to_a_worker_that_has_reported_is_said_once_not_a_new_run(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")
            b.take(1, "GPT-6.2 Astra", "ask", "lead", "negatives?")
            q = await b.question_for_lead()
            b.hand_to_lead(q, "gpt-6-2-astra")
            b.ended(1)  # it reports before the lead answers

            async def never(box=None):
                raise AssertionError("no new run")
            text, failed = await pool.run({"worker": "gpt-6-2-astra", "again": 1, "task": "No."}, never)
            self.assertTrue(failed)
            self.assertIn("Task 1 has already reported, so your answer can't reach it as a note", text)
            self.assertEqual(q["closed"], "the worker had reported before the lead answered")
            self.assertTrue(chats.NOTE_RESULT_RE.match(text))  # no card for it
        asyncio.run(go())

    def test_a_question_of_a_worker_that_finished_first_is_closed_not_handed(self):
        _, b, _ = fresh()
        b.post(PIECES)
        b.started(b.pieces[0], 1, "GPT")
        b.take(1, "GPT", "ask", "lead", "q?")
        b.ended(1)
        self.assertEqual(b.for_lead, [])
        self.assertIn("not answered: the worker finished first", b.summary_for(1))

    def test_a_note_never_swallows_a_question_the_lead_hasnt_seen(self):
        _, b, _ = fresh()
        b.post(PIECES)
        b.started(b.pieces[0], 1, "GPT")
        b.take(1, "GPT", "ask", "lead", "which colour?")
        b.lead_answered(1, "use blue")  # his message passed on, before the question reached the lead
        self.assertIsNone(b.questions[0]["answer"])
        self.assertEqual(len(b.for_lead), 1)

    def test_a_board_note_that_comes_as_it_finishes_reads_as_the_boards(self):
        late = team.worker_note(board.MARK + "Q4, a question", late=True)
        self.assertTrue(late.startswith("(From ai's contract board, as you finished: Q4"))
        self.assertNotIn(board.MARK, late)
        self.assertTrue(team.worker_note("x", late=True).startswith("(From the lead, as you finished: x)"))
        src = (HERE / "team.py").read_text()
        self.assertNotIn("LATE_NOTE.format(note=x) for x in", src)

    def test_a_board_written_again_keeps_each_pieces_id(self):
        _, b, _ = fresh()
        b.post(PIECES)
        b.started(b.pieces[0], 1, "GPT")
        b.take(2, "Sonnet", "ask", "P1", "q")
        b.post({"pieces": [{"title": "Docs", "owns": ["README.md"]}, PIECES["pieces"][1], PIECES["pieces"][0]]})
        ids = {p["title"]: p["id"] for p in b.pieces}
        self.assertEqual((ids["CLI"], ids["Tests"], ids["Docs"]), ("P1", "P2", "P3"))
        self.assertEqual(b._piece_of_task(1)["id"], "P1")

    def test_an_unrelated_task_doesnt_take_a_piece_but_one_naming_its_files_does(self):
        _, b, _ = fresh()
        b.post(PIECES)
        self.assertIsNone(b.piece_for("review prices.py", "gpt-6-2-astra", "Read shop/prices.py and report"))
        self.assertEqual(b.piece_for("the command line", "gpt-6-2-astra", "Write shop/cli.py: main()")["id"], "P1")
        self.assertEqual(b.piece_for("cli", "", "")["id"], "P1")  # the same title, near enough

    def test_a_file_another_pieces_worker_owns_isnt_claimed_by_a_shell_write(self):
        folder = Path(tempfile.mkdtemp()).resolve()
        subprocess.run(["git", "-C", str(folder), "init", "-q"], check=True)
        _, b, _ = fresh(folder)
        gate = helpers.Gate(3, True, [], folder)
        gate.board = b
        b.post(PIECES)
        (folder / "shop").mkdir()
        import time as t
        since = t.time()
        (folder / "shop" / "cli.py").write_text("x")
        (folder / "notes.txt").write_text("y")
        got = gate.shell_changes("task 2 (Sonnet)", since)
        self.assertEqual([Path(x).name for x in got], ["notes.txt"])
        self.assertEqual(gate.claim("task 1 (GPT)", str(folder / "shop" / "cli.py")), "")

    def test_owns_given_as_one_string(self):
        folder, b, _ = fresh()
        b.post({"pieces": [{"title": "CLI", "owns": "shop/cli.py"}]})
        self.assertEqual(b.pieces[0]["owns"], [str(folder / "shop" / "cli.py")])

    def test_old_board_folders_go_after_two_days(self):
        runs = Path(tempfile.mkdtemp())
        old = runs / "workers" / "board" / "old-1"
        old.mkdir(parents=True)
        import os
        os.utime(old, (1, 1))
        recent = runs / "workers" / "board" / "recent-1"
        recent.mkdir()
        board.Board(Path(tempfile.mkdtemp()), [], runs)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())


class TheMediumReview(unittest.TestCase):
    """The medium review of the contract board (2026-11-23)."""

    def test_overlapping_titles_never_swap_pieces(self):
        _, b, _ = fresh()
        b.post({"pieces": [{"title": "Receipt module", "owns": ["shop/receipt.py"]},
                           {"title": "Receipt module tests", "owns": ["tests/test_receipt.py"]}]})
        self.assertEqual([p["id"] for p in b.pieces], ["P1", "P2"])
        self.assertEqual(b.piece_for("Receipt module tests", "", "")["id"], "P2")
        self.assertEqual(b.piece_for("receipt module", "", "")["id"], "P1")
        self.assertIsNone(b.piece_for("receipt", "", ""))  # near both: neither
        b.post({"pieces": [{"title": "Receipt module", "owns": ["shop/receipt.py"]},
                           {"title": "Receipt module tests", "owns": ["tests/test_receipt.py"]}]})
        self.assertEqual([p["id"] for p in b.pieces], ["P1", "P2"])  # written again: no two the same

    def test_a_worker_linked_after_the_board_has_its_files_held(self):
        async def go():
            folder, b, pool = fresh()
            gate = helpers.Gate(3, True, [], folder)
            gate.board, b.gate = b, gate
            _, box = live_box(pool, 1, "gpt-6-2-astra", "CLI")
            box.name = "GPT-6.2 Astra"
            b.post(PIECES)
            other = workers.Outside("task 2 (Sonnet 5.5)", gate, folder, folder, False)
            other.n = 2
            why = await other.edit([{"path": str(folder / "shop" / "cli.py"), "diff": "x", "kind": {"type": "add"}}])
            self.assertIn("is changing", why)
        asyncio.run(go())

    def test_the_hold_holds_every_new_piece_of_the_step_and_lets_the_lead_act_now(self):
        async def go():
            _, b, pool = fresh()
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "Task, its report: done", False
            first = asyncio.ensure_future(pool.run({"worker": "gpt-6-2-astra", "title": "CLI", "task": "cli"}, piece))
            await asyncio.sleep(0.01)
            second = asyncio.ensure_future(pool.run({"worker": "sonnet", "title": "Tests", "task": "tests"}, piece))
            third = asyncio.ensure_future(pool.run({"worker": "sonnet", "title": "Docs", "task": "docs"}, piece))
            await asyncio.sleep(0.05)
            self.assertTrue(second.result()[1] and third.result()[1])  # both held
            self.assertEqual(first.result(), (board.OTHER_WAIT, False))  # the running piece's wait returned too
            self.assertEqual(len(pool.live), 1)  # its worker carries on
            again = asyncio.ensure_future(pool.run({"worker": "sonnet", "title": "Tests", "task": "tests"}, piece))
            await asyncio.sleep(0.01)
            self.assertEqual(len(pool.live), 2)  # given again: it starts
            gate.set()
            await again
            await pool.run({"waiting": True}, piece)
        asyncio.run(go())

    def test_the_leads_answer_names_its_question(self):
        _, b, _ = fresh()
        b.post(PIECES)
        b.started(b.pieces[0], 3, "Gemini")
        b.take(3, "Gemini", "ask", "lead", "which flag?")
        b.take(3, "Gemini", "ask", "lead", "which errors?")
        for q in list(b.for_lead):
            b.for_lead.remove(q)
            b.hand_to_lead(q, "gemini")
        b.lead_answered(3, "Q2: ValueError, always")  # answered in the other order (a real run swapped them)
        b.lead_answered(3, "Q1: only --discount")
        b.lead_answered(3, "and use blue")  # names no question: answers none
        self.assertEqual([(q["id"], q["answer"]) for q in b.questions], [("Q1", "only --discount"), ("Q2", "ValueError, always")])

    def test_an_owners_answer_after_the_asker_reported_isnt_said_delivered(self):
        _, b, pool = fresh()
        b.post(PIECES)
        b.started(b.pieces[0], 1, "GPT")
        b.started(b.pieces[1], 2, "Sonnet")
        b.take(2, "Sonnet", "ask", "P1", "exit code?")
        b.ended(2)
        why = b.take(1, "GPT", "answer", "Q1", "2")
        self.assertIn("wasn't delivered: task 2, which asked, has already reported", why)
        self.assertIsNone(b.questions[0]["answer"])
        self.assertIn("its owner's answer, too late: \"2\"", b.summary_for(1))

    def test_a_note_card_leaves_the_numbers_right(self):
        rows = [TheCards.row("user", "go"),
                TheCards.row("assistant", [{"type": "tool_use", "id": "t1", "name": "mcp__ai__give_task",
                                             "input": {"worker": "gpt-6-2-astra", "again": 1, "task": "use blue"}},
                                            {"type": "tool_use", "id": "t2", "name": "mcp__ai__give_task",
                                             "input": {"worker": "sonnet", "title": "Docs", "task": "docs"}}]),
                TheCards.row("user", [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text":
                    workers.TOLD.format(n=1, name="GPT", when="at its next step")}]}])]
        self.assertEqual([(c["n"], c["what"]) for c in TheCards.items(rows)], [(1, "Docs")])


class SendingBack(unittest.TestCase):
    def test_again_without_the_worker_is_task_ns_own(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(3, True, [], folder)
        seen = []

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, **more):
            seen.append((model, session))
            return {"text": "done", "session": "s1", "steps": ["a"], "cost": 0.1}
        state = {}
        go = lambda data: asyncio.run(workers.give(data, outside=OUTSIDE, gate=gate, folder=folder, project=folder,  # noqa: E731
                                                   in_copy=False, owner="Rohit", runs=runs, chat=None, state=state,
                                                   consult=consult))
        go({"worker": "sonnet", "title": "x", "task": "first"})
        text, failed = go({"again": 1, "task": "fix the name"})  # no worker given
        self.assertFalse(failed, text)
        self.assertEqual(seen[-1], (SONNET, "s1"))  # the same worker, its own conversation
        self.assertTrue(go({"again": 9, "task": "x"})[1])  # a task that never was: still refused

    def test_the_pool_names_it_by_that_worker_not_none(self):
        """A real run (2026-11-23, GPT-6.2 Astra lead): a piece sent back with again: 4 and no worker was keyed and named
        by worker None, so ai's note with his next message said "task 4, None"; the callers fill the worker first."""
        state = {"n": 1, "sessions": {1: ("sonnet", "s1")}}
        data = workers.with_worker({"again": 1, "title": "Points CLI", "task": "fix it"}, OUTSIDE, state)
        self.assertEqual(data["worker"], "sonnet")
        self.assertEqual(workers.with_worker({"again": 9, "task": "x"}, OUTSIDE, state).get("worker"), None)
        self.assertEqual(workers.with_worker({"worker": "gemini", "again": 1}, OUTSIDE, state)["worker"], "gemini")
        pool, release = workers.Pool(), asyncio.Event()

        async def start(box=None):
            box.n = 2
            await release.wait()
            return "done", False

        async def run():
            label = f"{data.get('worker')}: Points CLI"  # what both leads pass
            t = asyncio.ensure_future(pool.run(data, start, label))
            await asyncio.sleep(0.01)
            names = pool.pending()
            release.set()
            await t
            return names
        names = asyncio.run(run())
        self.assertEqual(names, ["task 2, sonnet: Points CLI"])
        self.assertNotIn("None", " ".join(names))


class TheCards(unittest.TestCase):
    """The xhigh review: a worker's card read "done" with the board question as its report, the report then lost."""

    @staticmethod
    def items(rows):
        from unittest import mock
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", lambda sid: f):
            got = chats.transcript("s", 50, rich=True, live={}, running=True)[0]
        return [json.loads(t) for who, t in got if who == "helper"]

    @staticmethod
    def row(kind, content):
        return {"type": kind, "message": {"role": kind, "content": content}}

    def test_a_question_result_keeps_the_card_working_and_the_report_lands_on_it(self):
        task = {"type": "tool_use", "id": "t1", "name": "mcp__ai__give_task",
                "input": {"worker": "gpt-6-2-astra", "title": "CLI", "task": "do the cli"}}
        question = board.QUESTION_FOR_LEAD.format(started="", qid="Q1", n=1, name="GPT", text="q?", worker="gpt-6-2-astra")
        collect = {"type": "tool_use", "id": "t2", "name": "mcp__ai__give_task", "input": {"waiting": True}}
        report, _ = workers.result_text("GPT-6.2 Astra", 1, {"text": "the CLI is done", "session": "s"}, 1000, GPT)
        res = lambda i, t: {"type": "tool_result", "tool_use_id": i, "content": [{"type": "text", "text": t}]}  # noqa: E731
        mid = self.items([self.row("user", "go"), self.row("assistant", [task]), self.row("user", [res("t1", question)])])
        self.assertEqual([c["state"] for c in mid], ["working"])
        cards = self.items([self.row("user", "go"), self.row("assistant", [task]), self.row("user", [res("t1", question)]),
                            self.row("assistant", [collect]), self.row("user", [res("t2", workers.CARRIED + report)])])
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["state"], "done")
        self.assertIn("the CLI is done", cards[0]["report"])
        self.assertNotIn("asks you on the contract board", cards[0]["report"])

    def test_a_note_to_a_worker_draws_no_card(self):
        task = {"type": "tool_use", "id": "t1", "name": "mcp__ai__give_task",
                "input": {"worker": "gpt-6-2-astra", "again": 1, "task": "use blue"}}
        told = workers.TOLD.format(n=1, name="GPT-6.2 Astra", when="at its next step")
        cards = self.items([self.row("user", "go"), self.row("assistant", [task]),
                            self.row("user", [{"type": "tool_result", "tool_use_id": "t1",
                                               "content": [{"type": "text", "text": told}]}])])
        self.assertEqual(cards, [])


class Files(unittest.TestCase):
    def test_another_pieces_file_is_its_own(self):
        async def go():
            folder, b, pool = fresh()
            gate = helpers.Gate(3, True, [], folder)
            gate.board = b
            b.post(PIECES)
            cli = str(folder / "shop" / "cli.py")
            tests = workers.Outside("task 2 (Sonnet)", gate, folder, folder, False)
            tests.n = 2
            why = await tests.edit([{"path": cli, "diff": "x", "kind": {"type": "add"}}])
            self.assertIn("the contract board gives shop/cli.py to piece P1 (\"CLI\"), which hasn't started", why)
            b.started(b.pieces[0], 1, "GPT-6.2 Astra")  # it starts: give() holds its files for it
            gate.take()
            gate.claim("task 1 (GPT)", cli)
            why = await tests.edit([{"path": cli, "diff": "x", "kind": {"type": "add"}}])
            self.assertIn("is changing", why)
            gate.give()
            b.ended(1)  # reported: the lead's later pieces may change it
            self.assertIsNone(await tests.edit([{"path": cli, "diff": "x", "kind": {"type": "add"}}]))
        asyncio.run(go())

    def test_give_hands_the_board_to_the_worker_and_holds_its_files(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        _, b, pool = fresh(folder)
        gate = helpers.Gate(3, True, [], folder)
        gate.board = b
        b.post(PIECES)
        seen = {}

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, worker=None, **more):
            seen["prompt"] = prompt
            seen["claimed"] = gate.holder("someone else", str(folder / "shop" / "cli.py"))
            gate.board.take(1, "GPT-6.2 Astra", "ask", "lead", "is Decimal right?")
            return {"text": "done", "session": "s", "steps": ["a"], "cost": 0.1}
        text, failed = asyncio.run(workers.give(
            {"worker": "gpt-6-2-astra", "title": "CLI", "task": "Write shop/cli.py"}, outside=OUTSIDE, gate=gate,
            folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None, state={}, consult=consult))
        self.assertTrue(seen["prompt"].startswith("Write shop/cli.py\n\n(From ai: the contract board for this job"))
        self.assertIn("- P1 (YOURS) \"CLI\" (task 1, GPT-6.2 Astra)", seen["prompt"])
        self.assertEqual(seen["claimed"], "another worker")
        self.assertIn("Board questions: Q1 task 1 to lead: \"is Decimal right?\" — not answered: the worker finished "
                      "first.", text)
        self.assertTrue(b.pieces[0]["done"])
        self.assertEqual(workers.progress(runs, "Write shop/cli.py").get("end"), "reported")  # its card's key is still its task


class TheEngines(unittest.TestCase):
    def test_a_board_note_reads_as_the_boards(self):
        self.assertTrue(team.worker_note(board.MARK + "Q1, a question").startswith("(From ai's contract board, while you work: Q1"))
        self.assertTrue(team.worker_note("round to 2 places").startswith("(From the lead, while you work: round"))
        src = (HERE / "team.py").read_text()
        self.assertEqual(src.count("worker_note(note)"), 2)  # both engines' turns

    def test_the_lead_is_told_only_when_it_has_the_tool(self):
        plan = helpers.plan({"n": 2, "edit": True, "workers": [{"model": GPT, "effort": ""}]}, "claude-fable-5-2", True, True)
        self.assertIn("contract_board", helpers.lead_note(plan, True, board=True))
        self.assertNotIn("contract_board", helpers.lead_note(plan, True))
        agent = (HERE / "agent.py").read_text()
        self.assertIn("board=bool(helper_plan[\"edit\"] and helper_plan[\"outside\"])", agent)
        self.assertIn("if helper_plan[\"edit\"]:  # the contract board: workers ask each other (board.py)", agent)
        self.assertIn("[\"mcp__ai__contract_board\"] if helper_plan and helper_plan[\"outside\"] and helper_plan[\"edit\"]", agent)
        codex = (HERE / "codex_agent.py").read_text()
        self.assertIn("not resume or (tools_then is not None and board_mod.TOOL in tools_then))", codex)
        self.assertIn("if name == \"contract_board\":", codex)
        import codex_agent
        self.assertIn("contract_board", [t["name"] for t in codex_agent.tool_specs(False, True)])
        self.assertEqual(codex_agent.MIRROR_NAME["contract_board"], "mcp__ai__contract_board")

    def test_stop_leaves_nothing_of_the_board_running(self):
        async def go():
            _, b, pool = fresh()
            b.post(PIECES)
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "done", False
            call = asyncio.ensure_future(pool.run({"worker": "gpt-6-2-astra", "title": "CLI", "task": "x"}, piece))
            await asyncio.sleep(0.01)
            call.cancel()
            pool.close()
            await asyncio.sleep(0.01)
            left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
            self.assertEqual(left, [])
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
