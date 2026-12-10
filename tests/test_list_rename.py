"""Rename from the chats list (Rohit, 2026-11-15: "Can you also give rename chat options from here?", the long-press
menu that had only Pin and Archive). The menu has Rename for every chat, running or archived; it opens a small box
that saves through the same /rename call as the chat's ✎. CASES.md, "Chats list: the long-press menu".
Run: .venv/bin/python -m unittest tests.test_list_rename -v   (from the claude-agent folder)"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PAGE = (ROOT / "web" / "app.html").read_text()


def body(name: str, end: str) -> str:
    at = PAGE.index(name)
    return PAGE[at:PAGE.index(end, at)]


class ListRename(unittest.TestCase):
    def test_the_menu_has_rename_for_every_chat(self):
        menu = body("function rowMenu(", "\nfunction renameRow(")
        self.assertIn('data-m="rename"', menu)
        rename_at = menu.index('data-m="rename"')
        # not inside the archived/running choices: an archived or a running chat has it too
        self.assertIn('`<button role="menuitem" data-m="rename">', menu[rename_at - 40:rename_at + 20])
        self.assertIn('renameRow(id, row.querySelector(".nm")?.textContent || "", x, y)', menu)

    def test_the_box_saves_through_the_same_call_as_the_chats_pencil(self):
        box = body("function renameRow(", "\nfunction closeRowMenu(")
        self.assertIn("post(`/api/chat/${encodeURIComponent(id)}/rename`, {title: want})", box)
        self.assertIn("if (want === was) return;", box)  # an unchanged name doesn't call the server
        self.assertIn('if (!d._ok) { if (nm) nm.textContent = was; toast(', box)  # a failure puts the name back, says so
        self.assertIn('toast("Back to its own name.")', box)  # an empty box: its own name, as the ✎ does
        self.assertIn("e.isComposing", box)  # Enter picking a word in an input method doesn't save
        self.assertIn('$("#h-title").textContent = d.name', box)  # the open chat's header follows

    def test_the_keyboard_doesnt_close_or_cover_it(self):
        self.assertIn('$("#list").addEventListener("scroll", () => { if (!$("#rowmenu .rnbox")) closeRowMenu(); }', PAGE)
        self.assertIn(".rowmenu.rowren{width:auto;max-width:none;top:calc(12px + env(safe-area-inset-top,0px))!important;bottom:auto}", PAGE)

    def test_an_open_box_stops_the_page_reloading(self):
        self.assertIn('!$("#rowmenu")', body("function safeToReload(", "\nfunction pageCheck("))


if __name__ == "__main__":
    unittest.main()
