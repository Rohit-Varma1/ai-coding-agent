"""An answered question card keeps what it offered readable, folded (Rohit, 2026-11-17: he typed his own answer instead
of tapping one, and the three options and the explanation vanished: "sometimes I want to read them again").
CASES.md, "The page: how it looks". Runs the page's own function in node.
Run: .venv/bin/python -m unittest tests.test_answered_card -v   (from the claude-agent folder)"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
STUBS = ('const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
         'const answerer = () => "Claude"; const cardText = t => esc(t);\n')


def offered(card: dict) -> str:
    a = PAGE.index("function offeredHtml(card){")
    fn = PAGE[a:PAGE.index("\n}\n", a) + 3]
    js = STUBS + fn + "\nprocess.stdout.write(offeredHtml(" + json.dumps(card) + "));\n"
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(shutil.which("node"), "needs node")
class AnsweredCard(unittest.TestCase):
    def test_options_and_explanation_stay_readable(self):
        html = offered({"question": "Copy the Pixel's colours onto the Samsung?", "why": "Drops 3 is locked per phone.",
                        "options": ["Copy to Samsung", "Samsung and Oppo", "Leave it per phone"],
                        "details": ["One-time copy", "", "Change nothing"]})
        self.assertIn("What Claude offered · 3 options", html)
        self.assertIn("Drops 3 is locked per phone.", html)
        self.assertIn("<li>Copy to Samsung<span>One-time copy</span></li>", html)
        self.assertIn("<li>Samsung and Oppo</li>", html)
        self.assertNotIn("data-answer", html)  # read-only: nothing on it sends an answer

    def test_a_next_step_card_keeps_its_recap(self):
        html = offered({"wrap": True, "question": "Commit it?", "recap": "The fix is in.", "options": ["Commit"]})
        self.assertIn("· 1 option<", html)
        self.assertIn("The fix is in.", html)

    def test_nothing_to_show(self):
        self.assertEqual(offered({"question": "Which one?"}), "")

    def test_only_answered_cards_get_it(self):
        self.assertIn('(live ? "" : offeredHtml(card))', PAGE)
        self.assertIn(".ask .afold{display:none}", PAGE)
        self.assertIn(".ask.done .afold{display:block", PAGE)


if __name__ == "__main__":
    unittest.main()
