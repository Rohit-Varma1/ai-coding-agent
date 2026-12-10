"""Send while speaking sends in one tap (Rohit, 2026-11-12). The page has no script tests, so this holds the wiring in
place; the flows were run on a copy of the page with a spoken clip through a fake microphone."""
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class OneTapVoiceSend(unittest.TestCase):
    def test_send_or_enter_while_speaking_marks_it_to_send(self):
        self.assertIn('if (VOICE.state === "rec") { VOICE.thenSend = true; micStop(); return true; }', PAGE)
        self.assertIn('if (VOICE.state === "busy") { VOICE.thenSend = true;', PAGE)
        self.assertIn("{ e.preventDefault(); voiceFirst(); return; }", PAGE)  # Enter, wherever the keyboard is

    def test_the_mic_button_still_only_fills_the_box(self):
        self.assertIn('if (VOICE.state === "rec") { micStop(); return; }', PAGE)

    def test_it_goes_once_written_in_the_same_chat_only(self):
        self.assertIn("const go = VOICE.thenSend; VOICE.thenSend = false;", PAGE)
        self.assertIn("const moved = VOICE.chat !== (S.fresh ? \"new\" : S.current);", PAGE)
        self.assertIn('if (go && !moved) { send("auto", false, false, true); return; }', PAGE)
        self.assertIn('if (moved) toast("Your words went into this chat\'s box: you changed chats while it wrote.");', PAGE)

    def test_a_voice_send_leaves_the_keyboard_shut(self):
        # Rohit, 2026-11-12: the keyboard opened after every voice send, because the box was focused before sending
        words = PAGE[PAGE.index("function putWords(text){"):PAGE.index("async function voiceToText(blob){")]
        self.assertLess(words.index('if (go && !moved) { send("auto", false, false, true); return; }'), words.index("box.focus()"))
        self.assertEqual(words.count("box.focus()"), 1)  # only for words kept in the box to read over

    def test_nothing_is_left_to_send_after_a_failure_or_a_dropped_recording(self):
        self.assertIn('VOICE.state = "idle"; VOICE.thenSend = false; setTools();', PAGE)  # Esc or too short
        self.assertIn('{ VOICE.thenSend = false; toast(j.msg || "Couldn\'t turn that into text."); }', PAGE)
        self.assertIn('} catch (e) { VOICE.thenSend = false; toast(e?.name === "AbortError"', PAGE)
        self.assertIn("VOICE.chunks = []; VOICE.cancel = false; VOICE.thenSend = false;", PAGE)


if __name__ == "__main__":
    unittest.main()
