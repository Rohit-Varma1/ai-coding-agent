"""Seen before: a bug that came back, or "which project had…", finds its earlier chat (seenbefore.py, 2026-11-20)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import chats  # noqa: E402
import seenbefore  # noqa: E402

GC = "/p/GestureControl"


def chat(i, name, folder=GC, did="", text=""):
    return {"id": i, "folder": folder, "project": Path(folder).name, "name": name, "when": 1795000000.0 + int(i[-1]),
            "text": [name, text], "did": did}


CHATS = [chat("c1", "Keyboard default dark skin flash", did="Fixed the white flash on open", text="keyboard skin flashes white dark"),
         chat("c2", "Dock round twelve", text="dock glass mercury"),
         chat("c3", "Per-app volume feature search", folder="/p/Audio Steps", text="audio volume per app"),
         chat("c4", "Quick Controls tile names", text="names under round keys")] + \
        [chat(f"x{i}", f"Unrelated chat {i}", text="lantern dunes moon") for i in range(10)]


class SeenBefore(unittest.TestCase):
    def test_a_bug_that_came_back_finds_its_chat(self):
        note = seenbefore.note(Path("/r"), "the keyboard dark skin flashes white again, i thought we fixed this", GC,
                               chats=CHATS)
        self.assertIn("«Keyboard default dark skin flash» in this project", note)
        self.assertIn("chat c1", note)
        self.assertIn("ask_earlier_chat", note)
        self.assertIn("came back means that fix was incomplete", note)

    def test_which_project_had_finds_another_project(self):
        note = seenbefore.note(Path("/r"), "which project of ours had audio volume per app", GC, chats=CHATS)
        self.assertIn("«Per-app volume feature search» in Audio Steps", note)
        self.assertIn("Tell him which project", note)

    def test_a_bug_is_matched_only_in_its_own_project_and_never_with_private_chats(self):
        # 2026-11-21: an Alarmy job was told about «Desk lamp brightness» in ask, matched on loose words
        pool = CHATS + [chat("p1", "Desk lamp brightness", folder="/p/ask", text="motion exact draft warn again"),
                        chat("o1", "Exact draft motion widget", folder="/p/Other", text="motion exact draft warn")]
        msg = "make brim, I will warn again I want the exact same motion as the draft"
        self.assertNotIn("Desk lamp", seenbefore.note(Path("/r"), msg, "/p/Alarmy", chats=pool))
        self.assertNotIn("Other", seenbefore.note(Path("/r"), msg, "/p/Alarmy", chats=pool))
        self.assertNotIn("Desk lamp", seenbefore.note(Path("/r"), "which project had the desk lamp motion draft", GC,
                                                         chats=pool))

    def test_an_ordinary_request_gets_nothing(self):
        self.assertEqual(seenbefore.note(Path("/r"), "make the dock glass more blue", GC, chats=CHATS), "")

    def test_a_bug_nothing_earlier_matches_gets_nothing(self):
        self.assertEqual(seenbefore.note(Path("/r"), "the zeppelin widget crashes", GC, chats=CHATS), "")

    def test_the_chat_itself_is_left_out(self):
        note = seenbefore.note(Path("/r"), "keyboard dark skin flashes white again", GC, me="c1", chats=CHATS)
        self.assertNotIn("chat c1", note)

    def test_his_message_shows_without_the_note(self):
        note = seenbefore.note(Path("/r"), "keyboard dark skin flashes white again", GC, chats=CHATS)
        text = "keyboard dark skin flashes white again\n\n" + note + "\n\n(Rohit's default device is his phone, adb -s P.)"
        self.assertEqual(chats.PHONE_NOTE.sub("", text).strip(), "keyboard dark skin flashes white again")
        alone = "which project had volume\n\n" + seenbefore.note(Path("/r"), "which project of ours had audio volume per app",
                                                                GC, chats=CHATS)
        self.assertEqual(chats.PHONE_NOTE.sub("", alone).strip(), "which project had volume")

    def test_another_projects_chat_can_be_asked_by_id(self):
        import history
        src = Path(history.__file__).read_text()
        self.assertIn("another project's chat, named by its exact id", src)


if __name__ == "__main__":
    unittest.main()
