"""A question card that points at something to look at shows its link as a big button (Rohit, 2026-11-14: five tap-to-play
drafts' link sat inside the card's explanation, and he saw only the still frames: "how will I even judge it?").
CASES.md, "The page: how it looks". Runs the page's own function in node.
Run: .venv/bin/python -m unittest tests.test_card_open -v   (from the claude-agent folder)"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
ESC = 'const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'


def card_open(card: dict) -> str:
    a = PAGE.index("function cardOpen(card){")
    fn = PAGE[a:PAGE.index("\n}\n", a) + 3]
    b = PAGE.index("function ownHref(href){")  # the card's links go through the page's own-address rewrite too
    own = PAGE[b:PAGE.index("\n}\n", b) + 3]
    stubs = 'const location = {host: "100.64.0.13:47615"}; const tq = () => "?t=TOK";\n'
    js = ESC + stubs + own + fn + "\nprocess.stdout.write(cardOpen(" + json.dumps(card) + "));\n"
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(shutil.which("node"), "needs node")
class CardOpen(unittest.TestCase):
    def test_the_drafts_link_is_a_button(self):
        html = card_open({"question": "Which of the five screenshot drafts should I build?",
                          "why": "Five tap-to-play drafts are at http://100.64.0.13:8861/index.html (Play, Slow x4)."})
        self.assertIn('href="http://100.64.0.13:8861/index.html"', html)
        self.assertIn("▶ Open the drafts", html)

    def test_no_link_no_button(self):
        self.assertEqual(card_open({"question": "Ship it?", "why": "Built and checked."}), "")

    def test_a_full_stop_after_the_link_is_left_out(self):
        self.assertIn('href="https://x.ts.net:8443/p"', card_open({"question": "Look?", "why": "See https://x.ts.net:8443/p."}))

    def test_drawn_on_every_card(self):
        self.assertIn("cardOpen(card) + `<div class=\"q\">", PAGE)


if __name__ == "__main__":
    unittest.main()



@unittest.skipUnless(shutil.which("node"), "needs node")
class CardOpenOwnAddress(unittest.TestCase):
    def test_an_ai_board_link_opens_on_the_pages_own_address(self):
        # 2026-11-21 review: the card's button kept the https link, "not signed in" on the Mac
        html = card_open({"question": "Which draft?", "why": "Drafts: https://mac.tail.ts.net:8443/d/cc5060be981fb234"})
        self.assertIn('href="/d/cc5060be981fb234?t=TOK"', html)
