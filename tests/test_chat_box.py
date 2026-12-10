"""Each chat keeps its own message box (web/app.html boxSwap, 2026-11-24). Rohit: a running GestureControl chat, a new
chat in the same project, "ABC" typed and not sent, back to the running chat: "ABC" was in its box too. Every chat and
the new-chat screen shared one box that nothing swapped. The behaviour was checked in headless Chrome against the live
page (CASES.md, "The page: each chat keeps its own message box"); these keep the wiring from being lost in a later edit."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / "web" / "app.html").read_text()


def body(name):
    start = PAGE.index(f"function {name}(")
    return PAGE[start:PAGE.index("\n}\n", start)]


class EachChatItsOwnBox(unittest.TestCase):
    def test_opening_a_chat_swaps_the_box(self):
        b = body("openChat")
        self.assertIn("boxSwap();", b)
        # after S.current and S.fresh name the chat being opened, and after an edit of the old one has ended
        self.assertLess(b.index("S.current = id"), b.index("boxSwap();"))
        self.assertLess(b.index("endEdit(true)"), b.index("boxSwap();"))

    def test_the_new_chat_screen_has_its_own(self):
        b = body("openFresh")
        self.assertLess(b.index("S.fresh = true"), b.index("boxSwap();"))

    def test_text_and_pictures_both_move(self):
        b = body("boxSwap")
        self.assertIn("{text: box.value, atts: S.atts}", b)
        self.assertIn("S.atts = k?.atts || []", b)
        self.assertIn("drawAtts();", b)

    def test_the_store_exists_before_any_chat_opens(self):
        # (the first openChat runs at load: the store sits next to S, not lower in the script)
        self.assertLess(PAGE.index("const BOXES = "), PAGE.index("function openChat("))
        self.assertIn('function boxSlot(){ return S.fresh ? "new" : (S.current || "new"); }', PAGE)

    def test_a_failed_send_goes_back_to_its_own_chat(self):
        send = body("send")
        self.assertIn("boxBack(entry.chat, keep || text, pictures)", send)
        self.assertIn('boxBack("new", text, pictures)', send)
        self.assertNotRegex(send, re.escape("if (!d._ok) { box.value = keep || text"))


if __name__ == "__main__":
    unittest.main()
