"""A new chat starts plain (Rohit, 2026-11-14: "if i start new chat that starts exactly in same mode as last chat..that
shouldnt happen"): Team, helpers and Fast off on a new-chat screen, whatever the last chat had; model and effort stay.
A chat keeps the helpers set on its own new-chat screen. CASES.md, "A new chat starts plain".
Run: .venv/bin/python -m unittest tests.test_new_chat_plain -v   (from the claude-agent folder)"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import helpers  # noqa: E402


class Helpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_another_chats_pick_doesnt_reach_a_new_chat(self):
        helpers.pick(self.runs, "old", 2, "claude-sonnet-5-5")
        self.assertEqual(helpers.choice(self.runs, None, {})["n"], 0)  # the new-chat screen
        self.assertEqual(helpers.adopt_new(self.runs, "fresh", {})["n"], 0)
        self.assertEqual(helpers.choice(self.runs, "fresh", {})["n"], 0)

    def test_a_new_chat_screens_pick_never_sits_on_the_server(self):
        """2026-11-22: it sat in one shared slot until its chat started, and another chat starting first took it
        (Rohit's first Workers chat began with none). It lives on the screen and goes with the message."""
        self.assertEqual(helpers.pick(self.runs, None, 1)["n"], 1)  # checked and handed back, not kept
        self.assertEqual(helpers.choice(self.runs, None, {})["n"], 0)
        self.assertEqual(helpers.adopt_new(self.runs, "someone-elses", {})["n"], 0)  # nothing there to take
        self.assertFalse((self.runs / "helper-picks.json").exists() and "_new" in (self.runs / "helper-picks.json").read_text())

    def test_the_setting_is_the_default(self):
        self.assertEqual(helpers.adopt_new(self.runs, "c1", {"helpers": 2})["n"], 2)

    def test_an_unsent_screen_pick_is_forgotten(self):
        helpers.pick(self.runs, None, 3)
        helpers.forget_new(self.runs)
        self.assertEqual(helpers.choice(self.runs, None, {})["n"], 0)

    def test_an_older_chat_without_its_own_pick_has_the_setting_never_another_chats(self):
        helpers.pick(self.runs, "other", 3, edit=True, workers=[{"model": "claude-opus-5-5"}])
        self.assertEqual(helpers.choice(self.runs, "older", {})["n"], 0)  # (it took "his last pick in any chat" before)
        self.assertEqual(helpers.choice(self.runs, "older", {"helpers": 2})["n"], 2)
        self.assertNotIn("_last", (self.runs / "helper-picks.json").read_text())

    def test_a_new_chat_adopts_it_when_made(self):
        src = (ROOT / "ai.py").read_text()
        at = src.index("helpers.adopt_new(RUNS, chat, settings.load())")
        self.assertIn("if made_now:  # its own helpers", src[at - 200:at])  # (any engine: a ChatGPT or Gemini lead too)
        self.assertLess(at, src.index('    job = {\n        "chat": chat, "resume_id": resume_id'))

    def test_the_page_resets_modes_on_a_new_chat(self):
        page = (ROOT / "web" / "app.html").read_text()
        at = page.index("function openFresh(keep){")
        body = page[at:at + 1500]
        self.assertIn('S.freshTeam = false; S.freshBoth = false; S.freshPlan = false; S.freshSpeed = "normal";', body)
        self.assertIn("S.freshWork = null;", body)  # workers: back to the setting; the pick never left the screen


if __name__ == "__main__":
    unittest.main()
