"""A Gemini chat whose conversation began in another folder starts a fresh one in this run's folder (2026-11-25, his
«Gemini takes over: Native recents» chat: begun in a temporary copy of GestureControl, which ai removed after merging
it back; agy kept running every command there and each failed with "no such directory")."""
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agy_server  # noqa: E402
import codex_agent  # noqa: E402


class WhereItBegan(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.state = Path(self.d.name)
        (self.state / "runs" / "codex-chats").mkdir(parents=True)
        self.p = mock.patch.object(agy_server, "STATE", self.state)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.d.cleanup()

    def mirror(self, sid, lines):
        (self.state / "runs" / "codex-chats" / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")

    def test_the_first_folder_it_recorded(self):
        self.mirror("s1", [{"type": "summary"}, {"type": "user", "cwd": "/copies/gc-1"}, {"type": "assistant", "cwd": "/proj"}])
        self.assertEqual(agy_server.session_folder("s1"), "/copies/gc-1")

    def test_unknown_is_empty(self):
        self.assertEqual(agy_server.session_folder("nope"), "")
        self.mirror("s2", [{"type": "user"}, "not json"])
        self.assertEqual(agy_server.session_folder("s2"), "")


class TheRunner(unittest.TestCase):
    def test_another_folder_starts_fresh_and_carries_the_chat(self):
        src = inspect.getsource(codex_agent.run)
        self.assertIn("born = agy_server.session_folder(resume)", src)
        self.assertIn("if born and Path(born).expanduser().resolve() != folder:", src)
        self.assertIn("carried_from, resume = resume, None", src)
        self.assertIn("lead_text += carry_note(carried_from, folder, owner)", src)
        self.assertIn("prior_sessions=[*(rec.get(\"prior_sessions\") or []), carried_from][-6:]", src)  # still shown
        # decided before anything reads resume (tools, notes, the edited-message branch)
        self.assertLess(src.index("carried_from, resume = resume, None"), src.index("tools_then = thread_tools(resume)"))

    def test_only_gemini(self):
        self.assertIn("if resume and gemini:\n            import agy_server", inspect.getsource(codex_agent.run))

    def test_the_note_carries_his_words_and_the_folder(self):
        items = [("you", "Make the empty tap close instantly"), ("claude", "Built vc 679; Wi-Fi still open.")]
        with mock.patch.object(codex_agent.chats, "transcript", return_value=(items, 0)):
            note = codex_agent.carry_note("old1", Path("/Users/r/AndroidStudioProjects/GestureControl"), "Rohit")
        self.assertIn("fresh conversation working in /Users/r/AndroidStudioProjects/GestureControl", note)
        self.assertIn("Make the empty tap close instantly", note)
        self.assertIn("Built vc 679", note)


if __name__ == "__main__":
    unittest.main()
