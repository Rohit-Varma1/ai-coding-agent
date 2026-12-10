"""How the page looks where a browser draws it its own way (web/app.html)."""
import pathlib
import re
import unittest

PAGE = (pathlib.Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class DropdownLists(unittest.TestCase):
    """2026-11-11, Rohit on Windows: the model picker's list was white with white names; only the picked one showed.
    Windows draws the list with each option's own colours, and the picker's are see-through."""

    def test_options_have_solid_colours(self):
        rule = re.search(r"select option,select optgroup\{([^}]*)\}", PAGE)
        self.assertIsNotNone(rule, "dropdown options need their own colours")
        self.assertIn("background-color:var(--ground)", rule.group(1))
        self.assertIn("color:var(--text)", rule.group(1))

    def test_ground_is_solid_in_both_modes(self):
        # A see-through --ground would bring the white list back.
        grounds = re.findall(r"--ground:([^;]+);", PAGE)
        self.assertGreaterEqual(len(grounds), 2)
        for g in grounds[:2]:  # dark :root and the light-mode :root
            self.assertRegex(g.strip(), r"^#[0-9a-fA-F]{6}$")
        self.assertIn('"--ground": hex(bg)', PAGE)  # themes set it as a hex colour too


class AskedCard(unittest.TestCase):
    """2026-11-11: a question one engine asked the other sat in the card's heading, in the card's colour, and read as
    part of the answer."""

    def test_question_is_out_of_the_heading(self):
        self.assertIn('t.kind === "asked" ? `${esc(answerer())} asked ${name}`', PAGE)
        self.assertNotIn("asked ${name}: ${esc(t.q", PAGE)

    def test_question_box_and_answer_label(self):
        self.assertIn('<div class="ql">Question</div>', PAGE)
        self.assertIn("'s answer${t.late ? ", PAGE)  # (a late answer adds a few words: test_late_teammate_answer)
        self.assertIn("-webkit-line-clamp:3", PAGE)


if __name__ == "__main__":
    unittest.main()
