"""Enter in the message box: a new line on a touch phone or tablet (iPhone and Pixel alike), Send on a computer (Rohit,
2026-12-01: "on pixel for sure it does newline but like on iphone it sends message... enter does newline").
CASES.md, "The page: Enter in the message box".
Run: .venv/bin/python -m unittest tests.test_enter_key -v   (from the claude-agent folder)"""

import re
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class EnterKey(unittest.TestCase):
    def test_touch_never_sends_on_enter(self):
        self.assertIn('const TOUCH_KEYS = matchMedia("(hover: none) and (pointer: coarse)");', PAGE)
        line = next(l for l in PAGE.splitlines() if 'send("auto", false, false, true)' in l and "e.key === \"Enter\"" in l)
        self.assertIn("!TOUCH_KEYS.matches", line)
        self.assertIn("!e.shiftKey", line)  # a computer: Shift+Enter is a new line

    def test_the_keyboard_shows_return(self):
        self.assertRegex(PAGE, r'<textarea id="msg"[^>]*enterkeyhint="enter"')

    def test_no_other_enter_sends_the_box(self):  # (the send button's own tap is the other send)
        enter_sends = [l for l in PAGE.splitlines() if 'e.key === "Enter"' in l and re.search(r"\bsend\(", l)]
        self.assertEqual(len(enter_sends), 1)


if __name__ == "__main__":
    unittest.main()
