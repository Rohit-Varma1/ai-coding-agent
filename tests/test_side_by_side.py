"""With several steps given at once, the working line shows the one running and its own time, not "Thinking…" (Rohit,
2026-11-30: "thinking 8m step 45.. we dont know right..what they doing"). Claude runs most of them one after another (a
queued one's wait isn't its run), ChatGPT side by side. CASES.md, "The working line: several steps given at once".
Run: .venv/bin/python -m unittest tests.test_side_by_side -v   (from the claude-agent folder)"""

import inspect
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import codex_agent  # noqa: E402


class Line(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = agent.Out(str(Path(self.tmp.name) / "job.log"))
        self.addCleanup(lambda: self.out.log.file.close())
        self.now = 1000.0
        p = mock.patch.object(agent.time, "time", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def line(self):
        d = json.loads((Path(self.tmp.name) / "job.status").read_text())
        return d["what"], d["since"]

    def end(self, sid):
        self.out.step_ended(sid)
        self.out.thinking()

    def test_claudes_steps_given_together_run_one_after_another(self):  # his Alarmy chat, 2026-11-30: four waits
        for i, sid in enumerate("abc"):
            self.now = 1000.0 + i
            self.out.step_began(sid, f"Wait {sid}…")
            if sid == "a":
                self.out.step_running("a")
        self.assertEqual(self.line(), ("Wait a · 2 more after it…", 1000.0))
        self.now = 1570.0
        self.end("a")
        self.out.step_running("b")
        self.assertEqual(self.line(), ("Wait b · 1 more after it…", 1570.0))  # (its queue time isn't its run)
        self.now = 2140.0
        self.end("b")
        self.now = 2140.5
        self.out.step_running("c")
        self.assertEqual(self.line(), ("Wait c…", 2140.5))
        self.now = 2700.0
        self.end("c")
        self.assertEqual(self.line(), ("Thinking…", 2700.0))

    def test_side_by_side_the_newest_then_the_longest(self):  # ChatGPT's
        for i, (sid, words) in enumerate((("a", "Build the app…"), ("b", "Run the tests…"), ("c", "Reading x.py…"))):
            self.now = 1000.0 + i
            self.out.step_began(sid, words, running=True)
        self.assertEqual(self.line(), ("Reading x.py · 2 more running…", 1002.0))
        self.now = 1050.0
        self.end("c")
        self.assertEqual(self.line(), ("Build the app · 1 more running…", 1000.0))
        self.end("a")
        self.assertEqual(self.line(), ("Run the tests…", 1001.0))

    def test_one_left_open_behind_never_hides_the_steps_after_it(self):  # ChatGPT's emulator, a server (the reviews)
        self.out.step_began("emu", "Start the emulator…", running=True)
        self.now = 1030.0
        self.out.steps_left_open()  # its answer's count came: it thinks on while that runs
        self.assertEqual(self.line(), ("Thinking · 1 still running…", 1030.0))
        self.now = 1033.0
        self.out.thinking()  # (a thinking summary: the same think, its clock goes on)
        self.assertEqual(self.line(), ("Thinking · 1 still running…", 1030.0))
        self.now = 1040.0
        self.out.step_began("t", "Run the tests…", running=True)
        self.out.step_polled()  # (it gave a step: it doesn't wait for the emulator)
        self.assertEqual(self.line(), ("Run the tests · 1 more running…", 1040.0))
        self.now = 1100.0
        self.end("t")
        self.assertEqual(self.line(), ("Thinking · 1 still running…", 1100.0))
        self.out.steps_left_open()
        self.now = 1110.0
        self.out.step_polled()  # now it waits for it
        self.assertEqual(self.line(), ("Start the emulator…", 1000.0))
        self.now = 1120.0
        self.out.steps_left_open()  # it looked, and thinks on
        self.assertEqual(self.line(), ("Thinking · 1 still running…", 1120.0))
        self.now = 1130.0
        self.end("emu")  # it ends while ChatGPT thinks: the think's clock goes on
        self.assertEqual(self.line(), ("Thinking…", 1120.0))

    def test_a_polled_one_ends(self):
        self.out.step_began("emu", "Start the emulator…", running=True)
        self.out.steps_left_open()
        self.out.step_polled()
        self.now = 1200.0
        self.end("emu")
        self.assertEqual(self.line(), ("Thinking…", 1200.0))

    def test_nothing_under_way(self):
        self.out.steps_left_open()
        self.out.step_polled()
        self.assertFalse((Path(self.tmp.name) / "job.status").exists())

    def test_a_wait_seen_before_its_step(self):  # ChatGPT's permission question can come first
        self.out.step_waits("a", "Waiting for the build…")
        self.now = 1001.0
        self.out.step_began("a", "Build it…", running=True)
        self.assertEqual(self.line()[0], "Waiting for the build…")
        self.now = 1060.0
        self.out.step_goes("a")
        self.assertEqual(self.line(), ("Build it…", 1060.0))

    def test_a_wait_for_its_turn_is_said_and_isnt_its_run(self):  # the phone, a build, him (the reviews)
        self.out.step_began("a", "Swipe test on the Pixel…")
        self.out.step_running("a")
        self.out.step_waits("a", "Waiting for «Reddit» to finish with your Pixel…")
        self.now = 1001.0
        self.out.step_began("b", "Read the log…")
        self.assertEqual(self.line()[0], "Waiting for «Reddit» to finish with your Pixel · 1 more after it…")
        self.now = 1600.0
        self.out.step_goes("a", "adb shell input swipe")
        self.assertEqual(self.line(), ("Swipe test on the Pixel · 1 more after it…", 1600.0))

    def test_a_helpers_own_wait_and_go_as_before(self):  # its step isn't the lead's
        self.out.step_waits("helper", "Waiting for the build…")
        self.assertEqual(self.line()[0], "Waiting for the build…")
        self.out.step_goes("helper", "./gradlew test")
        self.assertEqual(self.line()[0], "./gradlew test")

    def test_go_with_no_wait_changes_nothing(self):
        self.out.step_began("a", "Run it…")
        self.out.step_running("a")
        self.now = 1050.0
        self.out.step_goes("a", "")
        self.assertEqual(self.line(), ("Run it…", 1000.0))

    def test_paused_stays_paused(self):  # the stopped steps' results come after it
        self.assertIn('if not paused and not switch["interrupted"]:  # (stopped steps end too', inspect.getsource(agent))

    def test_the_start_seen_before_the_step_itself(self):  # the hook can come before the message
        self.out.step_running("a")
        self.now = 1004.0
        self.out.step_began("a", "Run it…")
        self.assertEqual(self.line(), ("Run it…", 1000.0))

    def test_given_but_not_started_yet(self):  # (a hook that never came: the line still says what it was given)
        self.out.step_began("a", "Run it…")
        self.assertEqual(self.line(), ("Run it…", 1000.0))

    def test_one_step_at_a_time_is_as_before(self):
        self.out.step_began("a", "Reading x.py…")
        self.out.step_running("a")
        self.assertEqual(self.line()[0], "Reading x.py…")
        self.now = 1010.0
        self.end("a")
        self.assertEqual(self.line(), ("Thinking…", 1010.0))

    def test_both_runners(self):
        for mod in (agent, codex_agent):
            src = inspect.getsource(mod)
            self.assertIn("out.step_began(", src)
            self.assertIn("out.step_ended(", src)
            self.assertIn("out.under_way.clear()", src)  # a turn's end: nothing left over
        self.assertIn("hooks=[step_starts, reply_first_not_bash]", inspect.getsource(agent))  # Claude's true start
        self.assertIn("running=True)", inspect.getsource(codex_agent))


if __name__ == "__main__":
    unittest.main()
