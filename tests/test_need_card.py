"""The chats list's Needs you card opens its chat from anywhere on it, not only the question (Rohit, 2026-11-18: "need
you card should be clickable through entirety of the card"); its answer buttons still answer. CASES.md, "Chats list:
Needs you". Runs the page's own needCard in node.
Run: .venv/bin/python -m unittest tests.test_need_card -v   (from the claude-agent folder)"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
STUBS = ('const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
         'const engTag = () => ""; const fmtAt = () => "Yesterday"; const S = {needShow: {}, needGone: {}};\n')


def need_card(chat: dict) -> str:
    a = PAGE.index("function needCard(c){")
    fn = PAGE[a:PAGE.index("\n}\n", a) + 3]
    js = STUBS + fn + "\nprocess.stdout.write(needCard(" + json.dumps(chat) + "));\n"
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(shutil.which("node"), "needs node")
class NeedCard(unittest.TestCase):
    def test_the_whole_card_opens_the_chat(self):
        # (2026-11-28: folded to one line that a tap opens, "like suggested rule 1 sleek line which can be opened"; once
        # open, the whole card opens the chat, as on 2026-11-18)
        html = need_card({"id": "c9", "project": "Audio Steps", "name": "Sound panels", "at": 1,
                          "ask": {"question": "Does it look right?", "options": ["Looks good", "Change something"]}})
        self.assertIn('data-needtoggle="c9"', html)
        self.assertIn('<div class="mrbody" data-mopen="c9">', html)
        self.assertEqual(len(re.findall(r'data-mans="c9"', html)), 2)  # each answer still answers

    def test_an_answer_is_handled_before_the_card(self):
        a = PAGE.index('const ma = pressed(t, "[data-mans]")')
        self.assertLess(a, PAGE.index('const mo = t.closest("[data-mopen]")'))


if __name__ == "__main__":
    unittest.main()
