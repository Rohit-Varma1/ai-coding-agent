"""Long work a lead waits for itself (a test set, a build) runs in the background, never detached with wait loops
(Rohit, 2026-11-30: his Alarmy chat sat 38 and 36 minutes in four queued wait loops; plain Claude Code, given the same
task, ran it in the background). CASES.md, "Every run: long work it waits for itself".
Run: .venv/bin/python -m unittest tests.test_long_work -v   (from the claude-agent folder)"""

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
import chats  # noqa: E402
import codex_agent  # noqa: E402
import turnnotes  # noqa: E402
import wakeups  # noqa: E402


class TheRule(unittest.TestCase):
    def test_claude(self):
        rule = agent.LONG_WORK_RULE.format(name="Rohit")
        for part in ("run_in_background", "told\n  the moment it ends", "Rohit's messages reach you at once",
                     "Never start it in its own session", "sleep loop", "several waits together",
                     "Ask Rohit a card only after it ended", "the whole set once", "TaskStop", "Never stop it with pkill -f"):
            self.assertIn(part, rule)

    def test_chatgpt_and_gemini_stay_in_their_turn(self):  # nothing tells them when a left command ends
        rule = codex_agent.LONG_WORK_RULE.format(name="Rohit")
        self.assertIn("stay in your turn until it ends", rule)
        self.assertNotIn("run_in_background", rule)
        self.assertIn("one look at a time", rule)
        self.assertIn(agent.LONG_NEVER.format(name="Rohit"), rule)

    def test_told_to_chats_from_before_it_too(self):  # a note that changes (turnnotes.py), both runners, with a shell
        self.assertIn('notes["long_work"] = LONG_WORK_RULE', inspect.getsource(agent.turn_notes))
        n = codex_agent.rule_notes(Path("/p/x"), "Rohit", True, None)
        self.assertEqual(n["long_work"], codex_agent.LONG_WORK_RULE.format(name="Rohit"))
        self.assertNotIn("long_work", codex_agent.rule_notes(Path("/p/x"), "Rohit", False, None))
        self.assertIn("long_work", turnnotes.ORDER)
        told, rec = turnnotes.plan({"long_work": "x"}, {})
        self.assertEqual(told, [("long_work", "x")])
        self.assertEqual(turnnotes.plan({"long_work": "x"}, rec)[0], [])

    def test_in_a_fresh_chats_instructions(self):
        self.assertIn('"long_work"', inspect.getsource(codex_agent.instructions))
        self.assertIn('notes["long_work"]', inspect.getsource(agent.run))

    def test_the_own_session_rule_is_only_for_after_the_run(self):
        rule = agent.VERIFY_RULE.format(name="Rohit")
        self.assertIn("isn't this: it ends inside your run", rule)
        self.assertNotIn("stopped when your\nturn ends", rule)
        self.assertIn("not for a test set or build you started yourself", wakeups.DESCRIPTION)


class TheLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = agent.Out(str(Path(self.tmp.name) / "job.log"))
        self.addCleanup(lambda: self.out.log.file.close())

    def line(self):
        d = json.loads((Path(self.tmp.name) / "job.status").read_text())
        return d["what"], d["since"]

    def test_names_it_with_its_own_time(self):
        self.out.waits_for([("Run all 43 tests", 1000.0)])
        self.assertEqual(self.line(), ("In the background: Run all 43 tests…", 1000.0))

    def test_several(self):
        self.out.waits_for([("Watch for a failure", 1010.0), ("Run all 43 tests", 1000.0)])
        self.assertEqual(self.line(), ("In the background: Run all 43 tests · 1 more running…", 1000.0))


class TheLimit(unittest.TestCase):
    def test_what_it_is_asked(self):
        with mock.patch.object(agent.time, "time", lambda: 1000.0 + 45 * 60):
            note = agent.background_note([("Run all 43 tests", 1000.0)])
        self.assertIn("«Run all 43 tests» (45 min)", note)
        self.assertIn("takes the place of the one before", note)
        self.assertTrue(note.startswith(chats.SENT_BACK))  # never shown as his words
        self.assertIn("still waits", chats.sent_back_line(note))
        self.assertIsNotNone(chats.sent_back_line(chats.SENT_BACK[0] + "…"))

    def test_bounded_and_never_past_a_card_a_pause_or_an_error(self):
        src = inspect.getsource(agent.run)
        self.assertIn("BACKGROUND_ASKS = 3", src)
        i = src.index("if (background and final is not None and not final.is_error and not paused and not asked")
        cond = src[i:i + 320]
        for part in ('not switch["interrupted"]', 'wait_asks["n"] < BACKGROUND_ASKS', "asyncio.TimeoutError"):
            self.assertIn(part, cond)


if __name__ == "__main__":
    unittest.main()
