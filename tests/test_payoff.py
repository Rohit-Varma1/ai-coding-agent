"""Did the workers pay off? (payoff.py; Rohit, 2026-11-22: "i wanna know if this mode is helpful".) The run's last line
and the line under its answer: faster, cheaper, or neither, than the lead alone, which is an estimate from this run's
own numbers and is said as one. Cases in CASES.md, "Did the workers pay off?"."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import helpers  # noqa: E402
import payoff  # noqa: E402
import webapp  # noqa: E402
import workers  # noqa: E402

FABLE = "claude-fable-5-2"  # $40 out, $16 a 1-hour cache write, $0.20 a cache read, per million
GPT = "gpt-6.2-astra"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def at(self, seconds):
        self.t = 1000.0 + seconds


def call(m, clock, emit_at, report_at, out, cost=None, emits=True):
    """One model call of a lead whose engine reports per call (as Codex does): it began at the last report (or the
    turn's start), wrote until emit_at (asked for a step or said something), and its tokens came at report_at."""
    if emits:
        clock.at(emit_at)
        m.lead_emitted()
    clock.at(report_at)
    m.lead_output(out, cost)


def small_job(clock, worker_code=3600, worker_cost=0.50, worker_model=GPT, worker_engine="chatgpt"):
    """The lead writes 1000 tokens in 10 s (100 tokens a second) and a 400-character brief while no worker works; one
    worker works from 20 s to 80 s and writes `worker_code` characters; the lead reads its 800-character report, then
    makes one more call; the run takes 100 s."""
    m = payoff.Meter(FABLE, "claude", True, clock=clock)
    clock.at(0)
    m.turn_began()
    clock.at(10)
    m.lead_emitted()
    m.brief("b" * 400, False)
    clock.at(20)
    m.waiting(1)
    clock.at(80)
    m.worker("GPT-6.2 Astra", worker_model, worker_engine, 1020.0, 1080.0, worker_cost, worker_code)
    m.waiting(0)
    m.report("r" * 800)
    m.lead_output(1000)  # the call that handed it out: 0 to 10 s (its tokens come once its step is done)
    call(m, clock, 90, 90, 0)  # 80 to 90 s
    clock.at(100)
    return m


CLAUDE_T, CLAUDE_C = payoff.CHECKED["claude"]["time"], payoff.CHECKED["claude"]["cost"]


class TheEstimate(unittest.TestCase):
    def test_the_numbers_of_a_small_job(self):
        clock = Clock()
        m = small_job(clock)
        f = m.facts(100.0, 1.00)
        self.assertEqual(f["waited"], 60.0)
        self.assertEqual(f["busy_while_waiting"], 0.0)
        self.assertAlmostEqual(f["speed"], 100.0, places=1)  # too few calls to fit: its big one, 1000 tokens in 10 s
        # alone: 100 s, less 60 s waiting, less the brief (100 tokens), plus the worker's code (1000 tokens)
        self.assertAlmostEqual(f["alone_seconds"], 100 - 60 - 1 + 10, places=1)
        out, write, read = 40e-6, 16e-6, 0.2e-6
        hand = 100 * (out + write + read * 1) + 200 * (write + read * 1)
        self.assertAlmostEqual(f["alone_cost"], round(1.00 - hand + 1000 * (out + write + read * 1), 4), places=4)
        self.assertAlmostEqual(f["run_cost"], 1.50)
        self.assertAlmostEqual(f["claude_cost"], 1.00)  # the worker is on his ChatGPT plan

    def test_slower_and_dearer_says_no_with_the_sure_gap_and_how_far_off_it_runs(self):
        clock = Clock()
        f = small_job(clock).facts(100.0, 1.00)
        line, kind = payoff.words(f)
        self.assertEqual(kind, "no")
        sure_t = 100 - f["alone_seconds"] / CLAUDE_T[0]  # against the slowest the lead alone could have been
        sure_c = 1.50 - f["alone_cost"] / CLAUDE_C[0]
        self.assertTrue(line.startswith(f"👥 Did the workers pay off? No. Against Fable 5.2 alone: at least "
                                        f"{payoff._span(sure_t)} slower, at least ${sure_c:.2f} dearer"), line)
        self.assertIn("this run 1m 40s, $1.50 (Fable 5.2 $1.00, workers $0.50); Fable 5.2 alone ≈ 49s, ≈ $1.05", line)
        self.assertIn("an estimate, which for a Claude lead has come out up to 1.4× high and 6% low against real "
                      "alone runs", line)
        self.assertIn("Your Claude plan: too close to call.", line)  # $1.00 against ≈ $1.05
        self.assertLessEqual(len(line), payoff.LINE_MAX)

    def test_a_big_job_with_workers_side_by_side_says_yes(self):
        clock = Clock()
        m = payoff.Meter(FABLE, "claude", True, clock=clock)
        m.turn_began()
        clock.at(20)
        m.lead_emitted()
        clock.at(30)
        m.waiting(1)  # two workers at once: one wait
        m.waiting(2)
        clock.at(230)
        m.worker("GPT-6.2 Astra", GPT, "chatgpt", 1030, 1230, 0.30, 54000)
        m.worker("Sonnet 5.5", "claude-sonnet-5-5", "claude", 1030, 1220, 0.40, 54000)
        m.waiting(1)
        m.waiting(0)
        m.lead_output(1000)  # 50 tokens a second
        clock.at(300)
        f = m.facts(300.0, 1.00)
        self.assertEqual(f["waited"], 200.0)
        self.assertAlmostEqual(f["alone_seconds"], 300 - 200 + 30000 / 50, places=0)
        line, kind = payoff.words(f)
        self.assertEqual(kind, "yes")
        sure = f["alone_seconds"] / CLAUDE_T[1] - 300  # against the fastest the lead alone could have been
        self.assertIn(f"Yes. Against Fable 5.2 alone: at least {payoff._span(sure)} faster, at least $", line)
        self.assertAlmostEqual(f["claude_cost"], 1.40)  # Sonnet's share counts on his Claude plan, GPT's doesn't

    def test_between_the_bounds_is_cant_tell(self):
        f = {"lead": FABLE, "engine": "claude", "seconds": 100.0, "alone_seconds": 110.0, "run_cost": 1.02,
             "alone_cost": 1.00, "lead_cost": 0.90, "claude_cost": None}
        line, kind = payoff.words(f)
        self.assertEqual(kind, "close")
        self.assertIn("Can't tell. Against Fable 5.2 alone: too close to call on time, too close to call on cost", line)
        f["seconds"] = 130.0  # beyond the slowest it could have been alone (110 / 0.94, and 5% more)
        self.assertIn("No: slower. Against Fable 5.2 alone: at least 13s slower", payoff.words(f)[0])

    def test_a_chatgpt_lead_needs_a_far_bigger_win_for_a_yes(self):
        """Its estimate has run 3.4x high (GPT-6.2 Astra alone writes far less than its workers)."""
        f = {"lead": GPT, "engine": "chatgpt", "seconds": 120.0, "alone_seconds": 300.0, "run_cost": None,
             "alone_cost": None, "lead_cost": None, "claude_cost": None, "cost_why": "x"}
        self.assertEqual(payoff.words(f)[1], "close")  # 0.4 of the estimate: a yes for a Claude lead, not here
        f["engine"] = "claude"
        self.assertEqual(payoff.words(f)[1], "yes")
        line = payoff.words({**f, "engine": "chatgpt", "lead": GPT})[0]
        self.assertIn("an estimate, which for a ChatGPT lead has come out up to 3.4× high against real alone runs", line)

    def test_a_gemini_lead_isnt_checked_yet(self):
        f = {"lead": "gemini-4-neon", "engine": "gemini", "seconds": 120.0, "alone_seconds": 300.0, "run_cost": None,
             "alone_cost": None, "lead_cost": None, "claude_cost": None, "cost_why": "x"}
        line, kind = payoff.words(f)
        self.assertEqual(kind, "close")  # the widest bounds seen
        self.assertIn("an estimate not yet checked against a Gemini lead working alone (for other leads it has run up "
                      "to 3.4× high)", line)

    def test_mixed(self):
        f = {"lead": FABLE, "engine": "claude", "seconds": 100.0, "alone_seconds": 300.0, "run_cost": 3.0,
             "alone_cost": 1.0, "lead_cost": 1.0, "claude_cost": None}
        line, kind = payoff.words(f)
        self.assertEqual(kind, "mixed")
        self.assertIn("Faster, but dearer. Against Fable 5.2 alone: at least 2m 20s faster, at least $1.98 dearer", line)

    def test_the_honesty_check_is_said_apart_and_in_both(self):
        clock = Clock()
        f = small_job(clock).facts(100.0, 0.90, check_cost=0.10)
        self.assertAlmostEqual(f["run_cost"], 1.50)
        self.assertAlmostEqual(f["alone_cost"], small_job(Clock()).facts(100.0, 0.90)["alone_cost"] + 0.10, places=4)
        self.assertIn("(Fable 5.2 $0.90, the honesty check $0.10, workers $0.50)", payoff.words(f)[0])

    def test_a_chat_on_api_credits(self):
        clock = Clock()
        m = small_job(clock)
        m.on_plan = False
        self.assertIn("Your Claude API credits: too close to call.", payoff.words(m.facts(100.0, 1.00))[0])

    def test_chatgpts_fast_tier_prices_the_alone_side_the_same(self):
        clock = Clock()
        a, b = small_job(Clock()), small_job(Clock())
        b.price_times = 2.0
        fa, fb = a.facts(100.0, 1.00), b.facts(100.0, 1.00)
        self.assertGreater(fb["alone_cost"], fa["alone_cost"])

    def test_a_brief_written_while_a_worker_worked_isnt_taken_off_twice(self):
        clock = Clock()
        m = small_job(clock)
        before = m.facts(100.0, 1.00)["alone_seconds"]
        m.brief("x" * 4000, True)  # inside the wait already
        self.assertEqual(m.facts(100.0, 1.00)["alone_seconds"], before)
        m.brief("x" * 4000, False)
        self.assertLess(m.facts(100.0, 1.00)["alone_seconds"], before)

    def test_a_wait_still_open_counts_up_to_now(self):
        clock = Clock()
        m = payoff.Meter(FABLE, "claude", True, clock=clock)
        clock.at(10)
        m.waiting(1)
        clock.at(40)
        self.assertEqual(m.facts(40.0, 1.0)["waited"], 30.0)


class WhatIsntKnown(unittest.TestCase):
    """The medium review: three ways the line could claim what wasn't measured."""

    def test_generated_files_a_shell_command_wrote_arent_code(self):
        folder = Path(tempfile.mkdtemp())
        subprocess.run(["git", "-C", str(folder), "init", "-q"], check=True)
        (folder / "package-lock.json").write_text("{}" * 30000)
        (folder / "dist").mkdir()
        (folder / "dist" / "app.js").write_text("x" * 5000)
        (folder / "node_modules").mkdir()
        (folder / "node_modules" / "a.js").write_text("y" * 5000)
        (folder / "style.min.css").write_text("z" * 5000)
        (folder / "cli.py").write_text("print(1)\n")
        for name in ("package-lock.json", "dist/app.js", "node_modules/a.js", "style.min.css"):
            self.assertEqual(payoff.added_chars(folder, str(folder / name)), 0, name)
        self.assertEqual(payoff.added_chars(folder, str(folder / "cli.py")), len("print(1)\n"))

    def test_more_code_counted_only_makes_a_yes_easier_so_the_docs_say_so(self):
        clock = Clock()
        less, more = small_job(Clock()).facts(100.0, 1.0), small_job(Clock(), worker_code=3600 + 40000).facts(100.0, 1.0)
        self.assertGreater(more["alone_seconds"], less["alone_seconds"])
        self.assertIn('leans toward a "yes"', payoff.added_chars.__doc__)

    def test_a_worker_that_never_reported_its_use_isnt_counted_as_free(self):
        clock = Clock()
        m = small_job(clock)
        m.workers[0].update(cost=None, why="not reported")
        f = m.facts(100.0, 1.00)
        self.assertIsNone(f["run_cost"])
        self.assertIn("Cost not measured: GPT-6.2 Astra ended without reporting its use (it failed, ran out of time or "
                      "was stopped).", payoff.words(f)[0])
        m2 = payoff.Meter(FABLE, "claude", True)
        m2.worker("GPT-6.2 Astra", GPT, "chatgpt", 0, 1, None, 0)
        self.assertEqual((m2.workers[0]["cost"], m2.workers[0]["why"]), (None, "not reported"))

    def test_a_timed_out_worker_through_give_has_no_cost(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        gate.meter = payoff.Meter(FABLE, "claude", True)

        async def consult(*a, **k):
            await asyncio.sleep(5)
        outside = [{"id": "gpt-6-2-astra", "model": GPT, "effort": "", "engine": "chatgpt"}]
        asyncio.run(workers.give({"worker": "gpt-6-2-astra", "task": "y"}, outside=outside, gate=gate, folder=folder,
                                 project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None, state={},
                                 consult=consult, limit_seconds=0.2))
        self.assertEqual((gate.meter.started, gate.meter.workers[0]["cost"]), (1, None))

    def test_a_worker_stopped_with_the_job_is_counted_once_without_a_cost(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        gate.meter = payoff.Meter(FABLE, "claude", True)

        async def consult(*a, **k):
            await asyncio.sleep(5)

        async def go():
            t = asyncio.ensure_future(workers.give(
                {"worker": "gpt-6-2-astra", "task": "y"}, outside=[{"id": "gpt-6-2-astra", "model": GPT, "effort": "",
                                                                    "engine": "chatgpt"}],
                gate=gate, folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None, state={},
                consult=consult))
            await asyncio.sleep(0.1)
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
        asyncio.run(go())
        self.assertEqual(len(gate.meter.workers), 1)
        self.assertIsNone(gate.meter.workers[0]["cost"])

    def test_a_worker_still_working_when_the_run_ended(self):
        clock = Clock()
        m = small_job(clock)
        m.started = 2  # one reported, one never came back
        f = m.facts(100.0, 1.00)
        line = payoff.words(f)[0]
        self.assertIn("Not measured: 1 worker was still working when the run ended", line)

    def test_a_claude_leads_own_steps_while_waiting_count(self):
        """The medium review: a Bash step run in the same message as give_task is the lead's own work."""
        rows = [
            {"type": "user", "timestamp": "2026-11-22T10:00:00Z", "message": {"content": "go"}},
            {"type": "assistant", "timestamp": "2026-11-22T10:00:10Z", "message": {"id": "m1", "model": FABLE, "usage": {"output_tokens": 900},
             "content": [{"type": "tool_use", "id": "g1", "name": "mcp__ai__give_task", "input": {}},
                         {"type": "tool_use", "id": "b1", "name": "Bash", "input": {}}]}},
            {"type": "user", "timestamp": "2026-11-22T10:00:40Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "b1"}]}},
            {"type": "user", "timestamp": "2026-11-22T10:01:30Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "g1"}]}},
        ]
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        m = payoff.Meter(FABLE, "claude", True)
        m.calls_from_session(f, 0)
        self.assertEqual(list(m.steps), ["b1"])  # give_task isn't the lead's own step
        a, b, mine = m.steps["b1"]
        self.assertEqual((b - a, mine), (30.0, True))
        m.spans = [[a, a + 80]]
        m.worker("GPT-6.2 Astra", GPT, "chatgpt", a, a + 80, 0.1, 360)
        self.assertEqual(m.facts(100.0, 1.0)["busy_while_waiting"], 30.0)

    def test_a_new_files_own_plus_lines_count_whole(self):
        self.assertEqual(payoff.added_text({"diff": "line\n+1 point\nmore", "kind": {"type": "add"}}), "line\n+1 point\nmore")

    def test_the_record_rolls_over_and_keeps_the_old_one(self):
        runs = Path(tempfile.mkdtemp())
        (runs / "workers").mkdir()
        log = runs / "workers" / "payoff.jsonl"
        log.write_text("x" * 2_000_001)
        payoff.keep(runs, "c", {"a": 1}, "line")
        kept = list((runs / "workers").glob("payoff-*.jsonl"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].stat().st_size, 2_000_001)
        self.assertEqual(json.loads(log.read_text())["a"], 1)

    def test_a_broken_meter_never_costs_a_worker(self):
        class Broken:
            def __getattr__(self, name):
                raise RuntimeError("no")
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        gate.meter = Broken()

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, worker=None, **more):
            await worker.edit([{"path": str(folder_ / "a.py"), "diff": "x = 1\n", "kind": {"type": "add"}}])
            return {"text": "done", "session": "s", "steps": ["a"], "cost": 0.1}
        text, failed = asyncio.run(workers.give({"worker": "gpt-6-2-astra", "task": "y"}, outside=[
            {"id": "gpt-6-2-astra", "model": GPT, "effort": "", "engine": "chatgpt"}], gate=gate, folder=folder,
            project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None, state={}, consult=consult))
        self.assertFalse(failed)
        self.assertIn("done", text)
        gate.meter = Broken()
        asyncio.run(gate.before({"tool_input": {}}, "u1", None))
        gate.ended("u1")


class TheLeadsSpeedAndItsWaits(unittest.TestCase):
    """A real ChatGPT lead, 2026-11-22: it ran give_task inside Codex's exec tool and polled with wait every few
    seconds, 27 small calls while its workers worked; its speed read 10 tokens a second and the estimate said it alone
    would take 10m 16s (it took 1m 20s)."""

    def test_speed_is_a_delay_per_call_plus_tokens_a_second(self):
        clock = Clock()
        m = payoff.Meter(GPT, "chatgpt", True, clock=clock)
        m.turn_began()
        at = 0.0
        for out in (30, 60, 25, 300, 600, 40):
            emit = at + 3 + out / 100  # 3 s of delay a call, then 100 tokens a second
            call(m, clock, emit, emit + 1, out)  # its step takes 1 s, then the next call begins
            at = emit + 1
        self.assertAlmostEqual(m.speed(), 100.0, places=3)

    def test_only_calls_that_just_wait_are_overhead_and_its_own_work_meanwhile_counts(self):
        """The xhigh review: a ChatGPT lead checks one worker's files while another works (a real run: tests, a
        patch, the CLI, all inside the wait); those were all taken off at first."""
        clock = Clock()
        m = payoff.Meter(GPT, "chatgpt", True, clock=clock)
        m.turn_began()
        clock.at(13)
        m.lead_emitted()  # reading, then the brief: 0 to 13 s; its exec cell starts the worker and yields
        m.brief("x" * 400, False)
        m.waiting(1)
        clock.at(20)
        m.lead_output(1000, 0.10)
        for k in range(8):  # eight polls with Codex's wait (no step, nothing said)
            call(m, clock, None, 24 + k * 5, 25, 0.03, emits=False)
        clock.at(62)  # its own work while the worker works: a 6 s command after a 2 s call
        m.lead_emitted()
        m.step_began("cmd")
        clock.at(70)
        m.step_ended("cmd")
        m.lead_output(30, 0.04)
        call(m, clock, None, 80, 25, 0.03, emits=False)  # one more poll, till the worker reports
        m.worker("Sonnet 5.5", "claude-sonnet-5-5", "claude", 1020, 1080, 0.06, 3600)
        m.waiting(0)
        m.report("r" * 400)
        call(m, clock, 88, 89, 500, 0.08)
        clock.at(90)
        f = m.facts(90.0, 0.10 + 9 * 0.03 + 0.04 + 0.08)
        self.assertEqual(f["calls_while_waiting"], 9)
        self.assertAlmostEqual(f["polls_cost"], 0.27)
        self.assertAlmostEqual(f["busy_while_waiting"], 70 - 59)  # its call (59 to 62) and its command (62 to 70)
        self.assertGreater(f["speed"], 50)  # the polls aren't in it

    def test_a_step_started_while_the_model_is_idle_shifts_nothing(self):
        """The xhigh review: the second command of an exec cell made a call that wasn't there, and every later call
        got the one before's tokens."""
        clock = Clock()
        m = payoff.Meter(GPT, "chatgpt", True, clock=clock)
        m.turn_began()
        clock.at(5)
        m.lead_emitted()  # the cell's first command
        clock.at(9)
        m.lead_emitted()  # its second command, while the model waits
        clock.at(12)
        m.lead_output(300, 0.01)  # the call's tokens, once the cell is done
        call(m, clock, 15, 16, 20, 0.02)
        self.assertEqual([m.calls[k][:4] for k in m.order], [[1000.0, 1005.0, 300, 0.01], [1012.0, 1015.0, 20, 0.02]])


class NotMeasured(unittest.TestCase):
    def test_a_worker_with_no_price(self):
        clock = Clock()
        m = small_job(clock, worker_model="gpt-99-nova", worker_engine="chatgpt")
        f = m.facts(100.0, 1.00)
        self.assertIsNone(f["run_cost"])
        line, kind = payoff.words(f)
        self.assertEqual(kind, "no")  # time is still told
        self.assertIn(f"Slower. Against Fable 5.2 alone: at least {payoff._span(100 - f['alone_seconds'] / CLAUDE_T[0])} "
                      f"slower (", line)
        self.assertIn("Cost not measured: ai has no price for gpt-99-nova.", line)

    def test_a_lead_whose_speed_cant_be_told(self):
        clock = Clock()
        m = payoff.Meter(FABLE, "claude", True, clock=clock)
        m.worker("GPT-6.2 Astra", GPT, "chatgpt", 1000, 1010, 0.1, 100)
        f = m.facts(50.0, 1.0)
        self.assertIsNone(f["alone_seconds"])
        line, _ = payoff.words(f)
        self.assertIn("Time not measured: Fable 5.2's writing speed couldn't be measured in this run.", line)

    def test_a_lead_with_no_cost(self):
        clock = Clock()
        f = small_job(clock).facts(100.0, None)
        self.assertIsNone(f["run_cost"])
        self.assertIn("Cost not measured: Fable 5.2's cost wasn't measured in this run.", payoff.words(f)[0])

    def test_helpers_that_only_read(self):
        clock = Clock()
        m = payoff.Meter(FABLE, "claude", False, clock=clock)
        m.helper_began("h1")
        m.helper_began("h2")
        clock.at(60)
        m.helper_ended("h1")
        clock.at(80)
        m.helper_ended("h2")
        got = payoff.verdict(m, 120.0, 0.80, worker_costs={"Claude workers": 0.20}, word="helpers")
        line, kind = got
        self.assertEqual(kind, "unknown")
        self.assertIn("👥 Did the helpers pay off? Not measured: they only read, and ai estimates the lead alone only "
                      "for workers that write code.", line)
        self.assertIn("They worked 1m 20s side by side (2m 20s back to back).", line)
        self.assertIn("This run 2m, $1.00 (Fable 5.2 $0.80, helpers $0.20).", line)

    def test_none_used_says_nothing_more(self):
        self.assertIsNone(payoff.verdict(payoff.Meter(FABLE, "claude", True), 10.0, 1.0))
        self.assertIsNone(payoff.verdict(None, 10.0, 1.0))


class WhatTheMeterHears(unittest.TestCase):
    def test_chatgpt_calls_one_after_another(self):
        clock = Clock()
        m = payoff.Meter(GPT, "chatgpt", True, clock=clock)
        m.turn_began()
        call(m, clock, 10, 10, 300)
        call(m, clock, None, 16, 300, emits=False)  # said nothing, asked for nothing: timed to its report
        self.assertEqual([m.calls[k][:2] + [m.calls[k][4]] for k in m.order], [[1000.0, 1010.0, True], [1010.0, 1016.0, False]])

    def test_a_claude_leads_calls_come_from_claude_codes_own_record(self):
        """The SDK's stream gives a message's tokens as they stood when it began (a real run: 34 for a whole run)."""
        rows = [
            {"type": "user", "timestamp": "2026-11-22T10:00:00Z", "message": {"content": "old message"}},
            {"type": "assistant", "timestamp": "2026-11-22T10:00:05Z", "message": {"id": "old", "model": FABLE, "usage": {"output_tokens": 99999}}},
            {"type": "user", "timestamp": "2026-11-22T10:10:00Z", "message": {"content": "go"}},
            {"type": "assistant", "timestamp": "2026-11-22T10:10:13Z", "message": {"id": "m1", "model": FABLE, "usage": {"output_tokens": 5308}}},
            {"type": "assistant", "timestamp": "2026-11-22T10:10:50Z", "message": {"id": "m1", "model": FABLE, "usage": {"output_tokens": 5308}}},
            {"type": "assistant", "timestamp": "2026-11-22T10:10:51Z", "isSidechain": True, "message": {"id": "side", "model": FABLE, "usage": {"output_tokens": 7}}},
            {"type": "user", "timestamp": "2026-11-22T10:12:00Z", "message": {"content": [{"type": "tool_result"}]}},
            {"type": "assistant", "timestamp": "2026-11-22T10:12:10Z", "message": {"id": "m2", "model": FABLE, "usage": {"output_tokens": 1000, "cache_creation": {"ephemeral_5m_input_tokens": 9}}}},
        ]
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
        from datetime import datetime
        since = datetime.fromisoformat("2026-11-22T10:09:00+00:00").timestamp()
        m = payoff.Meter(FABLE, "claude", True)
        self.assertTrue(m.calls_from_session(f, since))
        self.assertEqual(m.order, ["m1", "m2"])  # the old run's and a sub-agent's left out
        self.assertEqual(m.calls["m1"][1] - m.calls["m1"][0], 50.0)  # from his message to its last block
        self.assertEqual(m.calls["m2"][1] - m.calls["m2"][0], 10.0)
        self.assertAlmostEqual(m.speed(), 6308 / 60)  # (two calls: its big ones)
        self.assertFalse(m.cache_1h)
        self.assertFalse(payoff.Meter(FABLE, "claude", True).calls_from_session(f.parent / "missing.jsonl", since))

    def test_a_gemini_lead_reports_once_a_turn(self):
        clock = Clock()
        m = payoff.Meter("gemini-4-neon", "gemini", True, clock=clock)
        m.turn_began()
        clock.at(10)
        m.step_began("s1")
        clock.at(40)  # its step ran 30 s of the turn
        m.step_ended("s1")
        clock.at(60)
        m.turn_output(3000)
        self.assertEqual(m.calls[m.order[0]], [1000.0, 1030.0, 3000, None, True])  # 60 s, less the step's 30
        self.assertAlmostEqual(m.speed(), 100.0)

    def test_a_gemini_leads_re_reads_count_by_its_steps(self):
        """The xhigh review: one call a turn made every re-read zero."""
        clock = Clock()
        m = payoff.Meter("gemini-4-neon", "gemini", True, clock=clock)
        m.turn_began()
        m.report("r" * 4000)
        for k in range(5):
            clock.at(10 + k)
            m.step_began(f"s{k}")
            m.step_ended(f"s{k}")
        clock.at(30)
        m.turn_output(500)
        m.worker("Sonnet 5.5", "claude-sonnet-5-5", "claude", 1000, 1005, 0.1, 360)
        a = m.facts(30.0, 1.0)["alone_cost"]
        m.steps.clear()
        self.assertLess(a, m.facts(30.0, 1.0)["alone_cost"])  # its five later steps re-read the report

    def test_a_five_minute_cache_is_priced_so(self):
        self.assertEqual(payoff.prices(FABLE, "claude", False)[1], 10e-6)
        self.assertEqual(payoff.prices(FABLE, "claude", True)[1], 16e-6)

    def test_prices_of_each_engine(self):
        self.assertIsNotNone(payoff.prices(GPT, "chatgpt"))
        self.assertIsNotNone(payoff.prices("gemini-4-neon", "gemini"))
        self.assertIsNone(payoff.prices("nope", "claude"))

    def test_what_a_change_wrote(self):
        self.assertEqual(payoff.added_text({"diff": "abc\ndef", "kind": {"type": "add"}}), "abc\ndef")
        self.assertEqual(payoff.added_text({"diff": "@@ -1 +1 @@\n-old\n+new\n+two", "kind": {"type": "update"}}),
                         "new\ntwo")
        self.assertEqual(payoff.added_text({"diff": "x", "kind": {"type": "delete"}}), "")
        self.assertEqual(payoff.added_text({"diff": "def f():\n    return 1"}), "def f():\n    return 1")  # Claude's

    def test_what_a_shell_command_wrote_by_git(self):
        folder = Path(tempfile.mkdtemp())
        run = lambda *a: subprocess.run(["git", "-C", str(folder), *a], capture_output=True, check=True)  # noqa: E731
        run("init", "-q")
        (folder / "a.py").write_text("one\n")
        run("add", "a.py")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
        (folder / "a.py").write_text("one\ntwo2\nthree\n")
        (folder / "b.py").write_text("x" * 50)
        self.assertEqual(payoff.added_chars(folder, str(folder / "a.py")), len("+two2") + len("+three"))
        self.assertEqual(payoff.added_chars(folder, str(folder / "b.py")), 50)

    def test_every_run_is_kept_for_checking_the_estimate(self):
        runs = Path(tempfile.mkdtemp())
        clock = Clock()
        line, _ = payoff.verdict(small_job(clock), 100.0, 1.0, runs, "chat1")
        row = json.loads((runs / "workers" / "payoff.jsonl").read_text().splitlines()[-1])
        self.assertEqual(row["chat"], "chat1")
        self.assertEqual(row["line"], line)
        self.assertEqual(row["lead"], FABLE)
        self.assertIn("alone_seconds", row)


class ThroughTheWorkers(unittest.TestCase):
    """The pool tells the meter its waits, the lead's briefs and the reports; give tells it each worker."""

    def test_the_pool_counts_waits_briefs_and_reports(self):
        clock = Clock()
        m = payoff.Meter(FABLE, "claude", True, clock=clock)
        pool = workers.Pool()
        pool.meter = m

        async def go():
            async def piece(box=None):
                clock.at(50)
                await asyncio.sleep(0)
                return "Task 1, its report: done", False
            clock.at(10)
            return await pool.run({"worker": "gpt", "title": "t", "task": "do the thing"}, piece)
        text, failed = asyncio.run(go())
        self.assertFalse(failed)
        self.assertEqual(len(m.briefs), 1)
        self.assertEqual(m.briefs[0][2], False)  # no worker was working yet
        self.assertEqual(len(m.reports), 1)
        self.assertEqual(m.facts(50.0, 1.0)["waited"], 40.0)
        self.assertEqual(m.waits, 0)

    def test_a_worker_and_what_it_wrote_reach_the_meter(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        gate.meter = payoff.Meter(FABLE, "claude", True)

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, worker=None, **more):
            why = await worker.edit([{"path": str(folder_ / "new.py"), "diff": "print(1)\n", "kind": {"type": "add"}}])
            assert why is None, why
            await worker.edit([{"path": str(folder_ / "old.py"), "diff": "@@ -1 +1 @@\n-a\n+bb", "kind": {"type": "update"}}])
            return {"text": "done", "session": "s", "steps": ["a"], "cost": 0.25}
        outside = [{"id": "gpt-6-2-astra", "model": GPT, "effort": "", "engine": "chatgpt"}]
        asyncio.run(workers.give({"worker": "gpt-6-2-astra", "title": "x", "task": "y"}, outside=outside, gate=gate,
                                 folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None,
                                 state={}, consult=consult))
        w = gate.meter.workers[0]
        self.assertEqual((w["model"], w["engine"], w["cost"]), (GPT, "chatgpt", 0.25))
        self.assertEqual(w["code"], len("print(1)\n") + len("bb"))

    def test_a_worker_that_failed_still_counts(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        gate.meter = payoff.Meter(FABLE, "claude", True)

        async def consult(*a, **k):
            raise RuntimeError("codex missing")
        outside = [{"id": "gpt-6-2-astra", "model": GPT, "effort": "", "engine": "chatgpt"}]
        text, failed = asyncio.run(workers.give({"worker": "gpt-6-2-astra", "task": "y"}, outside=outside, gate=gate,
                                                folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs,
                                                chat=None, state={}, consult=consult))
        self.assertTrue(failed)
        self.assertEqual(len(gate.meter.workers), 1)

    def test_pieces_handed_out_together_were_written_before_any_worker(self):
        """The xhigh review: a ChatGPT lead starts its workers in one exec cell; the second brief was marked as
        written while a worker worked, so its time was never taken off."""
        m = payoff.Meter(FABLE, "claude", True)
        pool = workers.Pool()
        pool.meter = m

        async def go():
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "Task, its report: done", False
            a = asyncio.ensure_future(pool.run({"worker": "a", "title": "one", "task": "first piece"}, piece))
            b = asyncio.ensure_future(pool.run({"worker": "b", "title": "two", "task": "second piece"}, piece))
            await asyncio.sleep(0.05)
            for k in pool.started_at:  # a worker that started a while ago
                pool.started_at[k] -= 10
            c = asyncio.ensure_future(pool.run({"worker": "c", "title": "three", "task": "third piece"}, piece))
            await asyncio.sleep(0.05)
            gate.set()
            await asyncio.gather(a, b, c)
        asyncio.run(go())
        self.assertEqual([b[2] for b in m.briefs], [False, False, True])
        self.assertEqual(pool.started_at, {})  # (forgotten as each ends)

    def test_a_meter_that_breaks_never_costs_a_report(self):
        class Broken:
            def __getattr__(self, name):
                raise RuntimeError("no")
        pool = workers.Pool()
        pool.meter = Broken()

        async def piece(box=None):
            return "Task 1, its report: done", False
        self.assertEqual(asyncio.run(pool.run({"worker": "a", "task": "x"}, piece)), ("Task 1, its report: done", False))

    def test_a_picture_or_a_binary_file_isnt_code(self):
        folder = Path(tempfile.mkdtemp())
        subprocess.run(["git", "-C", str(folder), "init", "-q"], check=True)
        (folder / "shot.png").write_bytes(b"x" * 300_000)
        (folder / "data.bin").write_bytes(b"ab\0cd" * 100)
        (folder / "huge.txt").write_text("y" * 300_000)
        self.assertEqual(payoff.added_chars(folder, str(folder / "shot.png")), 0)
        self.assertEqual(payoff.added_chars(folder, str(folder / "data.bin")), 0)
        self.assertEqual(payoff.added_chars(folder, str(folder / "huge.txt")), payoff.SHELL_FILE_MAX)

    def test_a_worker_out_of_time_still_counts(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        gate.meter = payoff.Meter(FABLE, "claude", True)

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, worker=None, **more):
            await worker.edit([{"path": str(folder_ / "a.py"), "diff": "x = 1\n", "kind": {"type": "add"}}])
            await asyncio.sleep(5)
        outside = [{"id": "gpt-6-2-astra", "model": GPT, "effort": "", "engine": "chatgpt"}]
        text, _ = asyncio.run(workers.give({"worker": "gpt-6-2-astra", "task": "y"}, outside=outside, gate=gate,
                                           folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs,
                                           chat=None, state={}, consult=consult, limit_seconds=0.2))
        self.assertIn("no report within", text)
        self.assertEqual(gate.meter.workers[0]["code"], len("x = 1\n"))

    def test_read_only_give_task_helpers(self):
        m = payoff.Meter(FABLE, "claude", False)
        m.worker("GPT-6.2 Astra", GPT, "chatgpt", 1000, 1060, 0.05, 0)
        line, kind = payoff.verdict(m, 90.0, 0.50, word="helpers")
        self.assertEqual(kind, "unknown")
        self.assertIn("Did the helpers pay off? Not measured: they only read", line)
        self.assertIn("They worked 1m side by side (1m back to back).", line)

    def test_a_claude_helper_is_timed_by_the_gate(self):
        gate = helpers.Gate(2, False, ["helper"], None)
        gate.meter = payoff.Meter(FABLE, "claude", False)
        asyncio.run(gate.before({"tool_input": {"subagent_type": "helper"}}, "u1", None))
        gate.ended("u1")
        self.assertEqual(list(gate.meter.helpers), ["u1"])
        self.assertIsNotNone(gate.meter.helpers["u1"][1])


class WiredIn(unittest.TestCase):
    def test_both_runners_feed_it_and_print_it(self):
        agent = (HERE / "agent.py").read_text()
        self.assertIn("helper_gate.meter = payoff.Meter(args.model, \"claude\", helper_plan[\"edit\"], on_plan=bool(args.plan))", agent)
        self.assertIn("helper_gate.meter.calls_from_session(lead_file, started - 5)", agent)
        self.assertIn("worker_pool.meter = helper_gate.meter", agent)
        self.assertIn("check_cost=check_cost_now)", agent)
        self.assertIn("if helper_gate.meter is not None and helper_gate.meter.used():", agent)  # no line when none ran
        self.assertIn("verdict = {\"skipped\": True}", agent)
        self.assertIn("verdict.update(workers_payoff=paid[0], workers_payoff_kind=paid[1])", agent)
        codex = (HERE / "codex_agent.py").read_text()
        self.assertIn("meter.lead_output(last.get(\"outputTokens\"), cost=c)", codex)
        self.assertIn("meter.turn_output(last.get(\"outputTokens\"), cost=c)", codex)
        self.assertIn("meter.step_began(it[\"id\"], own=not (it.get(\"type\") == \"dynamicToolCall\" and it.get(\"tool\") == \"give_task\"))", codex)
        self.assertIn("meter.lead_emitted()", codex)
        self.assertIn("worker_job[\"gate\"].meter.turn_began()", codex)
        self.assertIn("price_times=FAST.get(args.model, 2.0) if args.speed == \"fast\" else 1.0)", codex)
        self.assertIn("verdict.update(workers_payoff=paid[0], workers_payoff_kind=paid[1])", codex)
        self.assertIn("if w_gate.meter is not None and w_gate.meter.used():", codex)
        self.assertIn("verdict = {\"skipped\": True}", codex)
        # every meter call of the ChatGPT runner's is guarded
        for call_ in ("meter.turn_began()", "meter.lead_output(last.get(\"outputTokens\"), cost=c)", "meter.lead_emitted()",
                      "meter.step_ended("):
            at = codex.index(call_)
            self.assertIn("try:", codex[max(0, at - 400):at], call_)
        # a broken estimate never ends a job: it says so instead
        self.assertIn("pay off? Not measured: ai's \"", agent)
        self.assertIn("pay off? Not measured: ai's estimate \"", codex)

    def test_with_no_honesty_check_the_lines_still_go_under_the_answer(self):
        """The medium review: with no check (none asked for, nothing to check) the line was only in the log."""
        view = {"kind": "ai", "result": "All done here.", "honesty": {
            "skipped": True, "workers_line": "👥 2 workers used", "workers_payoff": "👥 Did the workers pay off? No. …",
            "workers_payoff_kind": "no"}}
        got = webapp._honesty(view, "done", [("claude", "All done here.")])
        self.assertIsNone(got)  # no check, and workers used: nothing under this answer (the chat's end adds it up)
        import report  # nothing reads the skipped one as a check (written in a scratch folder, never his reports)
        from unittest import mock
        with mock.patch.object(report, "REPORTS", Path(tempfile.mkdtemp())):
            page = report.write("payofftest", {"project": "p", "task": "t", "honesty": view["honesty"], "work": [],
                                               "answer": "a"})
        self.assertNotIn("Honesty check", Path(page).read_text())
        self.assertNotIn(str(Path.home() / ".config"), str(page))

    def test_the_page_gets_it_at_the_chats_end_not_under_each_answer(self):
        """Rohit, 2026-11-23: "Each and individual one is not that useful to me... I need a line at the end of it after
        2 days". One reply's payoff line isn't sent under its answer any more; the chat's end adds them all up."""
        view = {"kind": "ai", "result": "All done here.", "honesty": {
            "supported": True, "workers_line": "👥 2 workers used", "workers_payoff": "👥 Did the workers pay off? No: …",
            "workers_payoff_kind": "no"}}
        got = webapp._honesty(view, "done", [("claude", "All done here.")])
        self.assertNotIn("payoff", got)
        self.assertNotIn("workers", got)  # "2 workers used": the chat's end says it, with the rest
        page = (HERE / "web" / "app.html").read_text()
        self.assertNotIn("h.payoff", page)
        # the chat's very last thing, below a question card and Left for later (Rohit, 2026-11-23: "Very bottom"),
        # whether or not his last message got an answer
        # (2026-11-24: Start fresh's chip and the recap card sit just above it; it stays the very last thing)
        self.assertIn("lineRemsHtml(c) + wakeupsHtml(c) + looseCardHtml(c) +\n    freshHtml(c) + recapHtml(c) +", page)
        self.assertIn("recapHtml(c) +  // (Start fresh's chip or line, the recap card: just above the workers line)\n"
                      "    workersTotalHtml(c.workers_total);", page)
        self.assertNotIn("teamcheckHtml(c.teamcheck) + total", page)
        self.assertIn('`<div class="note wktotal ${{yes: "ok", no: "wkidle"}[t.kind] || "wkpay"}"><span>${esc(t.line)}</span></div>`', page)
        self.assertIn('"workers_total": _workers_total(ai, view, state)', (HERE / "webapp.py").read_text())


def _rec(chat, at, workers=2, seconds=600.0, run_cost=3.0, alone_seconds=400.0, alone_cost=2.0, lead=FABLE,
         engine="claude", **more):
    return {"at": at, "chat": chat, "workers": workers, "helpers": 0, "seconds": seconds, "run_cost": run_cost,
            "alone_seconds": alone_seconds, "alone_cost": alone_cost, "lead": lead, "engine": engine, **more}


class TheWholeChat(unittest.TestCase):
    """One line at the chat's end: every reply that used workers, added up (payoff.chat_total)."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        (self.runs / "workers").mkdir()
        (self.runs / "workers" / payoff.BEFORE).write_text("")  # (no backfill unless a test wants one)

    def write(self, *rows, name="payoff.jsonl"):
        with open(self.runs / "workers" / name, "a") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    def test_no_reply_with_workers_no_line(self):
        self.write(_rec("other", 1.0))
        self.assertIsNone(payoff.chat_total(self.runs, "c1"))
        self.assertIsNone(payoff.chat_total(self.runs, ""))

    def test_two_replies_added_up(self):
        self.write(_rec("c1", 1.0), _rec("c1", 2.0, workers=3, seconds=900.0, run_cost=4.0, alone_seconds=600.0, alone_cost=2.5))
        line, kind = payoff.chat_total(self.runs, "c1")
        self.assertEqual(kind, "no")
        self.assertIn("Did the workers pay off in this chat? No. 2 replies used them (5 workers): 25m and $7.00 in all, "
                      "against ≈ 16m 40s and ≈ $4.50 for Fable 5.2 alone, so at least", line)
        self.assertIn("The lead-alone numbers are estimates.", line)

    def test_one_reply_says_it_took(self):
        self.write(_rec("c1", 1.0, seconds=200.0, run_cost=1.0, alone_seconds=600.0, alone_cost=3.0))
        line, kind = payoff.chat_total(self.runs, "c1")
        self.assertEqual(kind, "yes")
        self.assertIn("Yes. 1 reply used them (2 workers): it took 3m 20s and cost $1.00, against ≈ 10m and ≈ $3.00", line)

    def test_two_leads_take_the_widest_bounds(self):
        # a ChatGPT lead's estimate has run up to 3.4x high: totals that are a "yes" with Claude leads alone can't tell
        self.write(_rec("c1", 1.0, seconds=300.0, alone_seconds=500.0, run_cost=1.2, alone_cost=2.0),
                   _rec("c1", 2.0, seconds=300.0, alone_seconds=500.0, run_cost=1.2, alone_cost=2.0))
        self.assertEqual(payoff.chat_total(self.runs, "c1")[1], "yes")
        self.write(_rec("c1", 3.0, seconds=300.0, alone_seconds=500.0, run_cost=1.2, alone_cost=2.0, lead=GPT, engine="chatgpt"))
        line, kind = payoff.chat_total(self.runs, "c1")
        self.assertIn("for the lead alone", line)
        self.assertEqual(kind, "close")

    def test_replies_before_it_was_measured(self):
        self.write({"at": 1.0, "chat": "c1", "workers": 8, "helpers": 0, "worker_cost": None, "before": True},
                   {"at": 2.0, "chat": "c1", "workers": 3, "helpers": 0, "worker_cost": 4.06, "before": True}, name=payoff.BEFORE)
        line, kind = payoff.chat_total(self.runs, "c1")
        self.assertEqual(kind, "unknown")
        self.assertEqual(line, "👥 Workers in this chat: 2 replies used them (11 workers; they cost ≈ $4.06, not all priced). "
                               "Whether they paid off isn't known: ai has measured that only since 23 Nov, 3 AM.")

    def test_measured_and_before_together(self):
        self.write({"at": 1.0, "chat": "c1", "workers": 3, "helpers": 0, "worker_cost": 4.06, "before": True}, name=payoff.BEFORE)
        self.write(_rec("c1", 2.0))
        line, _ = payoff.chat_total(self.runs, "c1")
        self.assertIn("1 reply used them (2 workers)", line)
        self.assertIn("Also 1 earlier reply with workers (3 workers; they cost ≈ $4.06) ran before ai measured this.", line)

    def test_helpers_only(self):
        self.write(_rec("c1", 1.0, workers=0, helpers=2))
        self.assertIn("Did the helpers pay off in this chat?", payoff.chat_total(self.runs, "c1")[0])

    def test_a_reply_that_couldnt_be_estimated(self):
        self.write(_rec("c1", 1.0, alone_seconds=None, alone_cost=None))
        line, kind = payoff.chat_total(self.runs, "c1")
        self.assertEqual(kind, "unknown")
        self.assertIn("Not known: 1 reply used them (2 workers), and the lead alone couldn't be estimated for it.", line)

    def test_a_new_reply_shows_at_once(self):
        self.write(_rec("c1", 1.0))
        self.assertIn("1 reply used them", payoff.chat_total(self.runs, "c1")[0])
        self.write(_rec("c1", 2.0))  # the file changed: read again
        self.assertIn("2 replies used them", payoff.chat_total(self.runs, "c1")[0])

    def test_the_line_stays_while_the_next_run_works(self):
        # Rohit, 2026-11-23: his tap on a card ("Start it") or a push started the next run and the line went at once
        from unittest import mock
        self.write(_rec("c1", 1.0))
        ai = mock.Mock(RUNS=self.runs)
        done = webapp._workers_total(ai, {"kind": "ai", "chat": "c1"}, "done")
        self.assertEqual(done["kind"], "no")
        self.assertTrue(done["line"].startswith("👥 Did the workers pay off in this chat?"))
        self.assertNotIn("so_far", done)
        going = webapp._workers_total(ai, {"kind": "ai", "chat": "c1"}, "running")
        self.assertEqual(going["kind"], "no")
        self.assertTrue(going["line"].startswith(done["line"]))  # the same numbers, the replies that have ended
        self.assertTrue(going["line"].endswith("The reply under way is added when it ends."))
        self.assertTrue(going["so_far"])
        self.write(_rec("c1", 2.0))  # the run ended and its record came in: it's counted
        self.assertIn("2 replies used them", webapp._workers_total(ai, {"kind": "ai", "chat": "c1"}, "done")["line"])
        self.assertIsNone(webapp._workers_total(ai, {"kind": "app", "chat": "c1"}, "done"))
        self.assertIsNone(webapp._workers_total(ai, {"kind": "ai", "chat": "c2"}, "running"))  # never used workers


    def test_only_the_replies_compared_are_added_up(self):
        """The medium review: totals from one reply read as the chat's, and "it took $3.00" when time wasn't known."""
        self.write(_rec("c1", 1.0), _rec("c1", 2.0, alone_seconds=None, alone_cost=None), _rec("c1", 3.0, alone_seconds=None))
        line, _ = payoff.chat_total(self.runs, "c1")
        self.assertIn("3 replies used them (6 workers): 1 of them took 10m against ≈ 6m 40s for Fable 5.2 alone, and 2 of "
                      "them cost $6.00 against ≈ $4.00, so at least 2m 54s slower and at least $1.92 dearer.", line)

    def test_cost_known_and_time_not(self):
        """A real run (2026-11-23, a ChatGPT lead): its writing speed went unmeasured, its cost was known."""
        self.write(_rec("c1", 1.0, seconds=104.0, alone_seconds=None, run_cost=0.66, alone_cost=0.51, lead=GPT,
                        engine="chatgpt", extra_cost=0.11))
        line, kind = payoff.chat_total(self.runs, "c1")
        self.assertIn("1 reply used them (2 workers): it cost $0.66 (the plan court ≈ $0.11 of it) against ≈ $0.51 for "
                      "GPT-6.2 Astra alone, so", line)
        self.assertIn("; its time couldn't be estimated. The lead-alone numbers are estimates.", line)
        self.assertIn(kind, ("no", "close"))

    def test_workers_and_helpers_said_apart(self):
        self.write(_rec("c1", 1.0, workers=0, helpers=3), _rec("c1", 2.0, workers=1))
        self.assertIn("2 replies used them (1 worker, 3 helpers)", payoff.chat_total(self.runs, "c1")[0])

    def test_an_old_row_without_its_kind_of_lead(self):
        """Two real rows (a GPT-6.2 Astra lead, no engine) read a sure "faster" with Claude's bounds."""
        self.write(_rec("c1", 1.0, seconds=300.0, alone_seconds=500.0, run_cost=1.2, alone_cost=2.0, lead=GPT, engine=None))
        self.assertEqual(payoff.chat_total(self.runs, "c1")[1], "close")
        self.assertEqual(payoff._engine({"lead": "gemini-4-neon"}), "gemini")
        self.assertEqual(payoff._engine({"lead": FABLE}), "claude")

    def test_workers_that_cost_nothing_much(self):
        self.write({"at": 1.0, "chat": "c1", "workers": 1, "helpers": 0, "worker_cost": 0.0, "before": True}, name=payoff.BEFORE)
        self.assertIn("(1 worker; they cost under $0.01)", payoff.chat_total(self.runs, "c1")[0])

    def test_a_run_whose_estimate_broke_still_counts(self):
        m = payoff.Meter(FABLE, "claude", True)
        payoff.broke(m, self.runs, "c1", 60.0, "ValueError")  # no worker: nothing kept
        self.assertIsNone(payoff.chat_total(self.runs, "c1"))
        m.worker("Sonnet 5.5", "claude-sonnet-5-5", "claude", 0.0, 10.0, 0.1, 100)
        payoff.broke(m, self.runs, "c1", 60.0, "ValueError")
        self.assertIn("Not known: 1 reply used them (1 worker)", payoff.chat_total(self.runs, "c1")[0])
        for f in ("agent.py", "codex_agent.py"):
            self.assertIn("payoff.broke(", (HERE / f).read_text())


    def test_a_run_stopped_with_workers_still_counts(self):
        """The xhigh review: a run stopped or crashed with workers never reached verdict and kept no row."""
        m = payoff.Meter(FABLE, "claude", True)
        payoff.unkept(m, self.runs, "c1", 30.0)  # no worker ever started: nothing
        self.assertIsNone(payoff.chat_total(self.runs, "c1"))
        m.worker_started()  # one still working when it was stopped
        payoff.unkept(m, self.runs, "c1", 30.0)
        self.assertIn("1 reply used them (1 worker), and the lead alone couldn't be estimated for it", payoff.chat_total(self.runs, "c1")[0])
        payoff.unkept(m, self.runs, "c1", 30.0)  # its finally runs once more, or after verdict kept it: not twice
        self.assertIn("1 reply used them", payoff.chat_total(self.runs, "c1")[0])
        for f in ("agent.py", "codex_agent.py"):
            self.assertIn("payoff.unkept(", (HERE / f).read_text())

    def test_a_verdict_keeps_its_row_once(self):
        m = payoff.Meter(FABLE, "claude", True)
        m.worker("Sonnet 5.5", "claude-sonnet-5-5", "claude", 0.0, 10.0, 0.1, 100)
        payoff.verdict(m, 60.0, 1.0, self.runs, "c1")
        payoff.unkept(m, self.runs, "c1", 60.0)  # the run's finally after a normal end
        self.assertEqual(len((self.runs / "workers" / "payoff.jsonl").read_text().splitlines()), 1)

    def test_the_plan_court_with_no_worker(self):
        """The xhigh review: the critics were paid, no worker ran, no row: their cost was nowhere."""
        m = payoff.Meter(FABLE, "claude", True)
        m.extra.append(("the plan court", 0.36))
        self.assertIsNone(payoff.verdict(m, 60.0, 1.0, self.runs, "c1"))
        self.assertEqual(payoff.chat_total(self.runs, "c1"),
                         ("👥 No workers ran in this chat. The plan court also sat in 1 reply where no worker ran (its critics ≈ $0.36).", "unknown"))
        self.write(_rec("c1", 5.0, extra_cost=0.2))
        line = payoff.chat_total(self.runs, "c1")[0]
        self.assertIn("it took 10m and cost $3.00 (the plan court ≈ $0.20 of it)", line)
        self.assertIn("The plan court also sat in 1 reply where no worker ran (its critics ≈ $0.36).", line)

    def test_helpers_only_and_never_estimated_say_nothing(self):
        self.write(_rec("c1", 1.0, workers=0, helpers=2, alone_seconds=None, alone_cost=None))
        self.assertIsNone(payoff.chat_total(self.runs, "c1"))


class TheRepliesBefore(unittest.TestCase):
    """backfill: the replies that used workers before ai kept their numbers, read once from their own logs."""

    def job(self, folder, chat, started, ended, log):
        folder.mkdir(parents=True)
        (folder / "job.json").write_text(json.dumps({"chat": chat, "started": started, "ended": ended, "model": FABLE,
                                                     "engine": "claude"}))
        (folder / "job.log").write_text(log)

    def test_read_once_from_the_logs(self):
        runs = Path(tempfile.mkdtemp())
        early = payoff.MEASURED_FROM - 5000
        used = "\x1b[35m  👥 3 workers used · workers ≈ $4.06 at API prices (Gemini 4 Neon ≈ $3.20)\x1b[0m\n"
        self.job(runs / "joblogs" / "c1" / "a-done", "c1", early, early + 600, "x\n" + used)
        self.job(runs / "joblogs" / "c1" / "b-done", "c1", early + 700, early + 900, "\x1b[1;33m  👥 workers were on for this run and none was used\x1b[0m\n")
        self.job(runs / "joblogs" / "c1" / "c-done", "c1", payoff.MEASURED_FROM + 10, payoff.MEASURED_FROM + 99, used)  # measured
        self.job(runs / "joblogs" / "c2" / "a-done", "c2", early, early + 300, "  👥 8 workers used\n")
        (runs / "lane.json").write_text(json.dumps({"chat": "c3", "started": early, "ended": early + 50}))  # a lane's own files
        (runs / "lane.log").write_text("  👥 2 helpers used\n")
        (runs / "workers").mkdir()
        (runs / "workers" / "payoff.jsonl").write_text(json.dumps(_rec("c2", early + 330)) + "\n")  # c2's run kept its numbers
        self.assertEqual(payoff.backfill(runs), 2)
        rows = [json.loads(x) for x in (runs / "workers" / payoff.BEFORE).read_text().splitlines()]
        self.assertEqual([(r["chat"], r["workers"], r["helpers"], r["worker_cost"]) for r in rows], [("c3", 0, 2, None), ("c1", 3, 0, 4.06)])  # by when they ended
        self.assertEqual(rows[1]["seconds"], 600)
        self.assertEqual(payoff.backfill(runs), 0)  # once
        self.assertIn("1 reply used them (3 workers; they cost ≈ $4.06)", payoff.chat_total(runs, "c1")[0])

    def test_a_quoted_line_doesnt_count(self):
        """The medium review, on his own logs: four replies of the chat that built this line quoted it in their answers
        ("│ ... the line "👥 3 workers used" under │", "• End-of-run line: "👥 2 workers used"") and counted."""
        runs = Path(tempfile.mkdtemp())
        early = payoff.MEASURED_FROM - 5000
        self.job(runs / "joblogs" / "c1" / "a-done", "c1", early, early + 60,
                 '│ ... the line "👥 3 workers used" under │\n• End-of-run line: "👥 2 workers used", done\n  ✓ done\n')
        self.job(runs / "joblogs" / "c1" / "b-done", "c1", early + 100, early + 160,
                 "\x1b[35m  👥 1 worker used\x1b[0m\nthen it said: 👥 7 workers used\n")
        self.assertEqual(payoff.backfill(runs), 1)
        self.assertIn("1 reply used them (1 worker)", payoff.chat_total(runs, "c1")[0])

    def test_chat_total_runs_it_the_first_time(self):
        runs = Path(tempfile.mkdtemp())
        early = payoff.MEASURED_FROM - 5000
        self.job(runs / "joblogs" / "c1" / "a-done", "c1", early, early + 60, "  👥 1 worker used\n")
        self.assertIn("1 reply used them (1 worker)", payoff.chat_total(runs, "c1")[0])
        self.assertTrue((runs / "workers" / payoff.BEFORE).exists())


if __name__ == "__main__":
    unittest.main()
