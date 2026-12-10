"""A table cell in an answer never breaks inside a word (Rohit, 2026-12-09: a first column read "V er di ct" beside
two long columns). CASES.md, "The page: tables in an answer". The widths themselves were measured in headless Chrome.
Also in a teammate's card and every other place an answer is drawn (2026-12-10).
Run: .venv/bin/python -m unittest tests.test_table_cells -v   (from the claude-agent folder)"""

import re
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


def rule(sel):  # the body of a rule that starts a line, by its exact selector
    return re.search(r"^" + re.escape(sel) + r"\{([^}]*)\}", PAGE, re.M).group(1)


class Cells(unittest.TestCase):
    def test_cells_keep_words_whole(self):
        self.assertIn("\nth,td{word-break:normal;overflow-wrap:break-word}", PAGE)

    def test_the_rule_comes_after_the_answers_own(self):  # same weight would lose to nothing, but order keeps it plain
        self.assertLess(PAGE.index(".claude{word-break:break-word"), PAGE.index("\nth,td{word-break:normal"))

    def test_links_and_paths_in_a_cell_still_break(self):
        self.assertIn("td a,td code,th code{overflow-wrap:anywhere}", PAGE)

    def test_a_wide_table_still_scrolls(self):
        self.assertIn("overflow-x:auto", rule("table"))
        self.assertIn("max-width:100%", rule("table"))


class OutsideTheLeadsAnswer(unittest.TestCase):
    """Rohit, 2026-12-10: a table in ChatGPT's answer card on his phone had no lines, a centred heading, and ran off
    the side so the whole conversation slid sideways. The table and code-block rules were only for .claude."""

    def test_no_table_rule_is_only_for_the_leads_answer(self):
        for scoped in (".claude table", ".claude th", ".claude td"):
            self.assertNotIn(scoped, PAGE.replace("(.claude)", ""))

    def test_a_table_anywhere_has_lines_and_a_left_heading(self):
        self.assertIn("border:1px solid", rule("th,td"))
        self.assertIn("text-align:left", rule("th,td"))
        self.assertIn("display:block", rule("table"))

    def test_only_the_markdown_makes_tables(self):  # what lets the rules go without a scope
        self.assertEqual(PAGE.count('"<table'), 1)

    def test_a_code_block_anywhere_scrolls_inside_itself(self):
        self.assertNotIn(".claude .code", PAGE)
        self.assertIn("overflow:auto", rule("div.code pre"))
        self.assertIn("min-width:0", rule("div.code pre"))
        self.assertIn("display:flex", rule("div.code"))


if __name__ == "__main__":
    unittest.main()
