"""A project's rule file that grew too big: the warning, the tidy and its every-line check (rulefile.py, 2026-11-20)."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rulefile  # noqa: E402

OLD = """# Never hand over unverified work
- Rohit's rule one.
- Rohit's rule two.

# What Rohit likes
- No brown. Same blue/purple.

# Dock background
## Dock round ten (2026-10-21)
- Mercury caps were flat wedges; eased now.

## Dock round eleven
- Night cloud: a flat lavender mist.
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.proj = self.d / "Proj"
        self.proj.mkdir()
        self.runs = self.d / "runs"
        self.runs.mkdir()


class Check(Base):
    def test_a_big_file_is_over_and_says_what_chatgpt_misses(self):
        (self.proj / "AGENTS.md").write_text("x" * 99 + "\n" * 1 + ("line\n" * 20000))
        info = rulefile.check(self.proj)
        self.assertTrue(info["over"])
        self.assertIn("ChatGPT sees only the first 32 KB", rulefile.words(info))

    def test_a_small_file_is_fine(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        info = rulefile.check(self.proj)
        self.assertFalse(info["over"])
        self.assertNotIn("ChatGPT", rulefile.words(info))

    def test_no_rule_file(self):
        self.assertIsNone(rulefile.check(self.proj))

    def test_a_claude_md_counts_when_theres_no_agents_md(self):
        (self.proj / "CLAUDE.md").write_text(OLD)
        self.assertEqual(rulefile.check(self.proj)["file"], "CLAUDE.md")


class EveryLine(Base):
    def split(self, drop: str = ""):
        (self.proj / "AGENTS.md").write_text("# Never hand over unverified work\n- Rohit's rule one.\n- Rohit's rule two.\n"
                                             "\n# What Rohit likes\n- No brown. Same blue/purple.\n\n# Notes index\n"
                                             "- docs/notes/dock.md: the dock rounds\n")
        notes = self.proj / "docs" / "notes"
        notes.mkdir(parents=True)
        body = "# Dock background\n## Dock round ten (2026-10-21)\n-   Mercury caps were flat wedges; eased now.\n\n" \
               "## Dock round eleven\n- Night cloud: a flat lavender mist.\n"
        (notes / "dock.md").write_text(body.replace(drop, "") if drop else body)

    def test_a_split_that_moved_everything_keeps_every_line(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        copy = rulefile.snapshot(self.runs, self.proj)
        self.split()
        self.assertEqual(rulefile.lost(copy, self.proj), [])  # spacing evened out still counts

    def test_a_dropped_line_is_listed_and_put_back(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        copy = rulefile.snapshot(self.runs, self.proj)
        self.split(drop="- Night cloud: a flat lavender mist.\n")
        self.assertEqual(rulefile.lost(copy, self.proj), ["- Night cloud: a flat lavender mist."])
        self.assertEqual(rulefile.recover(copy, self.proj), 1)
        self.assertIn("Night cloud", (self.proj / "docs/notes/recovered.md").read_text())
        self.assertEqual(rulefile.lost(copy, self.proj), [])

    def test_a_line_edited_after_the_tidy_is_kept_but_a_long_line_gone_is_lost(self):
        # GestureControl, 2026-11-22: a later job turned "(…, in test build vc 566, uncommitted)" into "…; released" and
        # the sheet called it a lost line
        head = "## Prism family: the glass's light takes the wallpaper's colour (2026-11-20, in test build vc 566, uncommitted)"
        gone = "- The Roller's sheen was twice as strong as Prism's and nobody liked it on a white wallpaper."
        (self.proj / "AGENTS.md").write_text(OLD + head + "\n" + gone + "\n")
        copy = rulefile.snapshot(self.runs, self.proj)
        self.split()
        with (self.proj / "docs/notes/dock.md").open("a") as fh:
            fh.write(head.replace(", in test build vc 566, uncommitted)", ", test build vc 566; released 0.38.92-dev)") + "\n")
        self.assertEqual(rulefile.lost(copy, self.proj), [gone])

    def test_the_jobs_check_command(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        copy = rulefile.snapshot(self.runs, self.proj)
        self.split(drop="- Night cloud: a flat lavender mist.\n")
        tool = Path(rulefile.__file__)
        r = subprocess.run([sys.executable, str(tool), "check", str(copy), str(self.proj)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Night cloud", r.stdout)
        rulefile.recover(copy, self.proj)
        r = subprocess.run([sys.executable, str(tool), "check", str(copy), str(self.proj)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("every line kept", r.stdout)

    def test_the_sheet_status_counts_missing_lines(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        copy = rulefile.snapshot(self.runs, self.proj)
        rulefile.note_tidy(self.runs, self.proj, copy, "c1", len(OLD))
        self.split(drop="- Night cloud: a flat lavender mist.\n")
        st = rulefile.status(self.runs, self.proj)
        self.assertEqual((st["missing"], st["chat"], st["notes"]), (1, "c1", 1))
        self.assertEqual(st["lines"], ["- Night cloud: a flat lavender mist."])  # the sheet shows which line


class Jobs(Base):
    def test_jobs_are_told_to_write_notes_only_once_the_project_has_them(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        self.assertEqual(rulefile.job_rule(self.proj, "Rohit"), "")
        (self.proj / "docs" / "notes").mkdir(parents=True)
        rule = rulefile.job_rule(self.proj, "Rohit")
        self.assertIn("never to AGENTS.md", rule)

    def test_the_split_prompt_names_the_copy_and_the_check(self):
        (self.proj / "AGENTS.md").write_text(OLD * 2000)
        copy = rulefile.snapshot(self.runs, self.proj)
        text = rulefile.split_prompt(self.proj, copy, "Rohit")
        self.assertIn(str(copy), text)
        self.assertIn("rulefile.py check", text)
        self.assertIn("WORD FOR WORD", text)

    def test_claude_and_chatgpt_jobs_get_the_rule(self):
        (self.proj / "AGENTS.md").write_text(OLD)
        (self.proj / "docs" / "notes").mkdir(parents=True)
        import codex_agent
        with mock.patch("codex_agent.rule_files", return_value=[]):
            text = codex_agent.instructions(self.proj, "Rohit", False, None)
        self.assertIn("docs/notes/", text)
        src = (Path(rulefile.__file__).parent / "agent.py").read_text()
        self.assertIn("rulefile.job_rule(folder, owner)", src)


class Sheet(Base):
    def ai(self):
        ai = mock.Mock()
        ai.RUNS = self.runs
        ai.projects.return_value = [self.proj]
        ai.slug.side_effect = lambda p: p.name.lower()
        ai.project_label.side_effect = lambda p: p.name
        ai.chat_views.return_value = []
        ai.DEFAULTS = {"model": "m"}
        ai.settings.load.return_value = {"name": "Rohit"}
        ai.start.return_value = {"chat": "c9"}
        ai.find_view.return_value = None
        ai._VIEWS = {}
        return ai

    def test_tidy_keeps_a_copy_and_starts_a_chat(self):
        import projectsheet
        (self.proj / "AGENTS.md").write_text(OLD * 3000)
        ai = self.ai()
        code, reply = projectsheet.tidy(ai, self.proj)
        self.assertEqual((code, reply["go"]), (200, "c9"))
        rec = rulefile.records(self.runs)[str(self.proj)]
        self.assertTrue(Path(rec["snapshot"]).is_file())
        self.assertIn(rec["snapshot"], ai.start.call_args[0][1])
        self.assertEqual(projectsheet.badge(ai, self.proj), 1)

    def test_tidy_waits_for_a_chat_working_there(self):
        import projectsheet
        (self.proj / "AGENTS.md").write_text(OLD * 3000)
        ai = self.ai()
        ai.chat_views.return_value = [{"folder": str(self.proj), "chat": "c1"}]
        ai.state_of.return_value = "running"
        ai.job_name.return_value = "Dock round 12"
        code, reply = projectsheet.tidy(ai, self.proj)
        self.assertEqual(code, 409)
        self.assertIn("Dock round 12", reply["msg"])
        ai.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
