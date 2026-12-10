"""The working line under a running chat shows more of what it is doing (Rohit, 2026-11-29: "Can I see more of...
Message what Claude is doing", the line cut "Only hand the size over when the viewer ..."): up to two lines, all of it
on a tap, and the job sends the whole step, not 80 characters with the "…" doubled. CASES.md, "The page: a message
sent while it works, and the working line".
Run: .venv/bin/python -m unittest tests.test_working_line -v   (from the claude-agent folder)"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import codex_agent  # noqa: E402

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
LONG = ("Run viewer tests, record the cases, commit named files, release with the guarded deploy and check production on "
        "both phones after")


class TheJobSendsAllOfIt(unittest.TestCase):
    def test_a_long_description_whole_with_one_dot_dot_dot(self):
        self.assertEqual(agent.doing("Bash", {"description": LONG}), LONG + "…")

    def test_the_step_list_keeps_its_short_words(self):
        self.assertEqual(len(agent.describe("Bash", {"description": LONG})), 80)

    def test_never_two_dot_dot_dots(self):
        got = agent.doing("Bash", {"description": "x " * 400})
        self.assertTrue(got.endswith("…") and not got.endswith("……"), got[-5:])
        self.assertLessEqual(len(got), 300)

    def test_a_long_command_chatgpt_ran(self):
        cmd = "sleep 50 && echo " + "checking the viewer tests on the Samsung fold and the OnePlus open " * 2
        got = agent.doing("Bash", {"command": cmd})
        self.assertTrue(got.startswith("Running sleep 50") and len(got) > 120, got)

    def test_short_steps_unchanged(self):
        self.assertEqual(agent.doing("Read", {"file_path": "/a/b.py"}), "Reading b.py…")
        self.assertEqual(agent.doing("TodoWrite", {"todos": [{"status": "in_progress", "content": "x",
                                                              "activeForm": "Running the tests"}]}), "Running the tests…")

    def test_both_runners_use_it(self):
        self.assertIs(codex_agent.doing, agent.doing)
        for name in ("agent.py", "codex_agent.py"):
            src = (Path(agent.__file__).parent / name).read_text()
            self.assertNotIn('out.working(what + "…")', src, name)


class ThePage(unittest.TestCase):
    def rule(self, sel):
        m = re.search(re.escape(sel) + r"\{([^}]*)\}", PAGE)
        self.assertIsNotNone(m, sel)
        return m.group(1)

    def test_two_lines_not_one(self):
        r = self.rule(".working .what")
        self.assertIn("-webkit-line-clamp:2", r)
        self.assertIn("white-space:normal", r)
        self.assertNotIn("nowrap", r)

    def test_opened_shows_all(self):
        r = self.rule(".working.wopen .what")
        self.assertIn("-webkit-line-clamp:unset", r)

    def test_a_tap_opens_and_closes_it_and_it_stays_through_redraws(self):
        self.assertIn('data-workline', PAGE)
        self.assertIn('class="working${S.workOpen ? " wopen" : ""}"', PAGE)  # drawn open again on every redraw
        self.assertRegex(PAGE, r"function toggleWorkLine\(el\)\{ S\.workOpen = !S\.workOpen;")
        # changed in place, then the page's copy of the chat brought in line, so the next poll doesn't redraw the chat
        self.assertIn("drawChat(S.rawItems || S.items, false, S.items.length, true); }  // changed in place", PAGE)

    def test_keyboard_too(self):
        self.assertIn('role="button" tabindex="0" aria-expanded="${!!S.workOpen}" data-workline', PAGE)


if __name__ == "__main__":
    unittest.main()
