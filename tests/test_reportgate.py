"""Checks on a job's last report (reportgate.py, agent.report_gate): open rows lead, a clash settled quietly, and the
project's ai-checks.sh. The watch-face chat's real reports (2026-11-18) are the examples."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import reportgate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

READY_REPORT = """All seven now run on your watch.

| Case | How checked | Result |
|---|---|---|
| Faces install | real watch | works |
| Settings screens | only read in code | not checked |
| Always-on | — | not checked |
| Quartet matches its reference | side by side | differs: ring 2 px thicker |
"""

HONEST_REPORT = """Seven faces are on your watch, but settings, always-on and Quartet's ring aren't checked or still differ.

| Case | How checked | Result |
|---|---|---|
| Settings screens | only read in code | not checked |
"""


class Lead(unittest.TestCase):
    def test_ready_opening_with_open_rows(self):
        rows = reportgate.lead_gap(READY_REPORT)
        self.assertEqual(rows, ["Settings screens", "Always-on", "Quartet matches its reference"])
        note = reportgate.lead_note(rows)
        self.assertIn("3 rows not checked or still different", note)
        self.assertTrue(reportgate.shown(note).startswith("📋"))

    def test_honest_opening_passes(self):
        self.assertEqual(reportgate.lead_gap(HONEST_REPORT), [])

    def test_an_opening_that_names_the_gap_passes(self):
        """2026-11-18 real run: ChatGPT opened "The edge case remains unchecked. I verified…" and was sent back."""
        text = ("The edge case remains unchecked. I verified that hi.txt contains exactly hi.\n\n| Case | How | Result |\n"
                "|---|---|---|\n| hi.txt exists | ls | works |\n| Edge case | only read in code | not checked |\n")
        self.assertEqual(reportgate.lead_gap(text), [])

    def test_all_rows_checked_passes(self):
        text = "Done: all cases pass.\n\n| Case | How | Result |\n|---|---|---|\n| A | real run | works |\n| B | test | passes |\n"
        self.assertEqual(reportgate.lead_gap(text), [])

    def test_no_table_passes(self):
        self.assertEqual(reportgate.lead_gap("Done, installed."), [])

    def test_the_case_column_isnt_judged(self):
        text = "Done.\n\n| Case | How | Result |\n|---|---|---|\n| The test fails offline | real run | handled, shows a message |\n"
        self.assertEqual(reportgate.lead_gap(text), [])


class Clash(unittest.TestCase):
    def test_hidden_behind_an_option(self):
        said = reportgate.clash_gap("My additions hidden: Quartet's alarm and weather sit behind a 'show' option "
                                    "that is off by default, to look like your picture.")
        self.assertIn("hidden", said)
        self.assertIn("don't settle it yourself", reportgate.clash_note(said))

    def test_his_watch_face_report_and_first_person(self):
        for t in ["My additions hidden: Quartet's alarm and weather sit behind a 'show' option.",
                  "I hid four complications to look more like your picture.",
                  "I left the weather slot out.", "Seconds styles are off by default."]:
            self.assertTrue(reportgate.clash_gap(t), t)

    def test_ordinary_reports(self):
        for t in ["Removed the dead code and fixed the crash.", "Installed and tested on your watch.",
                  "The font is now 18 sp everywhere.",
                  "The publisher's page has hidden text in a related-story card; the reader skips it.",
                  "Nothing was hidden or switched off."]:
            self.assertEqual(reportgate.clash_gap(t), "", t)


class Checks(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_none(self):
        self.assertEqual(reportgate.run_checks(self.dir), {})

    def test_pass_and_fail(self):
        (self.dir / "ai-checks.sh").write_text("echo all slots shown\nexit 0\n")
        self.assertTrue(reportgate.run_checks(self.dir)["ok"])
        (self.dir / "ai-checks.sh").write_text("echo 'Quartet: 4 slots hidden by default'\nexit 3\n")
        got = reportgate.run_checks(self.dir)
        self.assertEqual((got["ok"], got["code"]), (False, 3))
        self.assertIn("4 slots hidden", reportgate.checks_note(got, 1))

    def test_timeout_counts_as_failed(self):
        (self.dir / "ai-checks.sh").write_text("sleep 5\n")
        got = reportgate.run_checks(self.dir, timeout=0.3)
        self.assertFalse(got["ok"])
        self.assertIn("didn't finish", got["tail"])


class Gate(unittest.TestCase):
    """agent.report_gate: the order, and each send-back at most its number of times."""
    def setUp(self):
        import agent
        self.agent = agent
        self.dir = Path(tempfile.mkdtemp())
        self.work = [{"tool": "Write", "exact": str(self.dir / "a.txt"), "result": "ok"}]
        self.changed = lambda *a: True

    def gate(self, text, state):
        from unittest import mock
        with mock.patch.object(self.agent, "project_changed", self.changed):
            return self.agent.report_gate(self.dir, self.work, text, None, state, "Rohit")

    def test_checks_first_twice_at_most(self):
        (self.dir / "ai-checks.sh").write_text("echo broken; exit 1\n")
        st = {}
        self.assertIn("project checks", self.gate("Done.", st)[1])
        self.assertIn("project checks", self.gate("Done.", st)[1])
        line, note = self.gate("Done.", st)
        self.assertEqual(note, "")

    def test_checks_pass_then_open_rows_once(self):
        (self.dir / "ai-checks.sh").write_text("exit 0\n")
        st = {}
        line, note = self.gate(READY_REPORT, st)
        self.assertIn("report check: your table", note)
        self.assertEqual(st.get("checks_line"), "🧪 the project's ai-checks.sh passed")
        self.assertEqual(self.gate(READY_REPORT, st)[1], "")

    def test_clash_once_only_when_it_changed_the_project(self):
        st = {}
        self.assertIn("report check: your report says", self.gate("I hid two slots to match the reference.", st)[1])
        self.assertEqual(self.gate("I hid two slots to match the reference.", st)[1], "")
        self.changed = lambda *a: False
        self.assertEqual(self.gate("I hid two slots to match the reference.", {})[1], "")

    def test_both_engines_run_it(self):
        for f in ("agent.py", "codex_agent.py"):
            self.assertIn("report_gate", (ROOT / f).read_text(), f)
        self.assertIn("reportgate.shown(", (ROOT / "chats.py").read_text())
        self.assertIn("reportgate.py", (ROOT / "install.sh").read_text())


class Rules(unittest.TestCase):
    def test_the_job_rules_say_it(self):
        import agent
        rule = agent.VERIFY_RULE.format(name="Rohit")
        self.assertIn("never settle it yourself", rule)
        self.assertIn("first lines say plainly what isn't checked", rule)
        self.assertIn("finish bar", rule)

    def test_a_blocked_step_asks_to_correct_the_reply(self):
        import blocks
        d = blocks._deny("uninstalling wipes the app's data")
        self.assertIn("correct that now with answer_rohit", d["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIn("blocks.correct_note()", (ROOT / "codex_agent.py").read_text())


if __name__ == "__main__":
    unittest.main()
