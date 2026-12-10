""""Recommended" effort (Rohit, 2026-11-11, as the Claude app marks one level per model): new chats start on it, the
picker names the level, and a job on it runs at that level, said outright (sent nothing, Claude Code ran Opus 5.5 at
high, not the recommended medium).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ai  # noqa: E402
import chats  # noqa: E402
import settings  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()


class TheLevels(unittest.TestCase):
    def test_as_the_apps_mark_them(self):
        self.assertEqual(chats.recommended_effort("claude-fable-5-2"), "medium")  # the Claude app, 2026-11-11
        self.assertEqual(chats.recommended_effort("claude-opus-5-5"), "medium")
        self.assertEqual(chats.recommended_effort("claude-fable-5-1"), "high")
        self.assertEqual(chats.recommended_effort("gpt-6.1-sol"), "low")  # Codex's model/list
        self.assertEqual(chats.recommended_effort("gpt-6-astra"), "medium")
        self.assertIsNone(chats.recommended_effort("claude-new-9"))
        self.assertIsNone(chats.recommended_effort(None))

    def test_every_model_offered_has_one(self):
        for m in ai.models():
            level = chats.recommended_effort(m)
            self.assertIn(level, ai.efforts_for(m), m)


class NewChats(unittest.TestCase):
    def test_default_is_recommended(self):
        self.assertEqual(settings.DEFAULTS["effort"], "default")
        import webapp
        src = (ROOT / "webapp.py").read_text()
        self.assertIn('{"key": "effort", "group": "New chats", "label": "Effort", "kind": "choice", "default": "default",', src)
        self.assertIn('"recommended": ai.chats.recommended_effort(m) or ""', src)
        self.assertTrue(webapp)

    def test_the_page_sends_no_effort_for_it(self):
        import webapp
        from unittest import mock
        # never his real chats: building the live list wrote records and started Codex (2026-11-21 review)
        with mock.patch.object(ai, "arranged_chats", return_value=[]), mock.patch.object(ai, "chat_views", return_value=[]):
            p = webapp.chats_payload(ai)
        if (settings.load().get("effort") or "default") == "default":
            self.assertEqual(p["effort"], "")
        by_id = {m["id"]: m for m in p["models"]}
        self.assertEqual(by_id["claude-fable-5-2"]["recommended"], "medium")


class AJobOnIt(unittest.TestCase):
    def test_the_level_is_sent(self):
        src = (ROOT / "ai.py").read_text()
        self.assertIn('effort = job.get("effort") or chats.recommended_effort(job["model"])', src)
        self.assertIn('cmd += ["--effort", effort]', src)

    def test_the_teammate_too(self):
        src = (ROOT / "team.py").read_text()
        self.assertIn("effort = chats.recommended_effort(model)", src)


class ThePicker(unittest.TestCase):
    def test_names_the_level(self):
        self.assertIn('cur?.recommended ? `Recommended · ${cap(cur.recommended)}` : "Recommended effort"', PAGE)
        self.assertNotIn('"Default effort"', PAGE)


if __name__ == "__main__":
    unittest.main()
