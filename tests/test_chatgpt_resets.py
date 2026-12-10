"""The ChatGPT plan's free limit resets on the usage card (Rohit, 2026-11-12: "Yes add it for chatgpt")."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import codex_agent
import webapp

ANSWER = {"rateLimits": {"limitId": "codex"}, "rateLimitResetCredits": {"availableCount": 1, "credits": [
    {"id": "RateLimitResetCredit_x", "resetType": "codexRateLimits", "status": "available", "grantedAt": 1793572713,
     "expiresAt": 1796164713, "title": "Full reset", "description": "Thanks for using Codex!"}]}}


class TheResetCredits(unittest.TestCase):
    def test_codex_answer_read(self):
        self.assertEqual(codex_agent.reset_credits(ANSWER), {"count": 1, "expires": [1796164713], "title": "Full reset"})

    def test_used_ones_and_no_expiry_left_out_of_expiries(self):
        got = codex_agent.reset_credits({"rateLimitResetCredits": {"availableCount": 2, "credits": [
            {"status": "redeemed", "expiresAt": 10, "grantedAt": 1, "id": "a", "resetType": "codexRateLimits"},
            {"status": "available", "expiresAt": None, "grantedAt": 1, "id": "b", "resetType": "codexRateLimits"},
            {"status": "available", "expiresAt": 300, "grantedAt": 1, "id": "c", "resetType": "codexRateLimits"}]}})
        self.assertEqual(got, {"count": 2, "expires": [300], "title": ""})

    def test_count_only(self):
        self.assertEqual(codex_agent.reset_credits({"rateLimitResetCredits": {"availableCount": 3, "credits": None}}),
                         {"count": 3, "expires": [], "title": ""})

    def test_codex_silent_or_odd(self):
        for answer in ({}, {"rateLimitResetCredits": None}, {"rateLimitResetCredits": "x"}, None):
            self.assertIsNone(codex_agent.reset_credits(answer))
        self.assertEqual(codex_agent.reset_credits({"rateLimitResetCredits": {"availableCount": "lots"}})["count"], 0)


class TheSavedFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "runs" / "codex-limits.json"
        self.patch = mock.patch.object(codex_agent, "LIMITS_FILE", self.file)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_a_job_update_keeps_the_last_resets_read(self):
        codex_agent.save_limits({"primary": {"usedPercent": 50}}, codex_agent.reset_credits(ANSWER))
        codex_agent.save_limits({"primary": {"usedPercent": 51}})  # account/rateLimits/updated: no resets in it
        saved = json.loads(self.file.read_text())
        self.assertEqual(saved["limits"]["primary"]["usedPercent"], 51)
        self.assertEqual(saved["resets"]["count"], 1)

    def test_a_new_read_replaces_them(self):
        codex_agent.save_limits({}, codex_agent.reset_credits(ANSWER))
        codex_agent.save_limits({}, {"count": 0, "expires": [], "title": ""})
        self.assertEqual(json.loads(self.file.read_text())["resets"]["count"], 0)

    def test_old_file_without_resets(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"at": 1, "limits": {}}))
        codex_agent.save_limits({"primary": {}})
        self.assertIsNone(json.loads(self.file.read_text())["resets"])


class TheCard(unittest.TestCase):
    def test_shown(self):
        self.assertEqual(webapp._gpt_resets({"resets": {"count": 1, "expires": [500], "title": "Full reset"}}, now=100),
                         {"count": 1, "expires": 500, "title": "Full reset"})

    def test_an_expired_one_stops_counting(self):
        saved = {"resets": {"count": 2, "expires": [50, 500], "title": ""}}
        self.assertEqual(webapp._gpt_resets(saved, now=100), {"count": 1, "expires": 500, "title": ""})
        self.assertIsNone(webapp._gpt_resets(saved | {"resets": {"count": 1, "expires": [50]}}, now=100))

    def test_none_left_or_unknown_hides_the_line(self):
        for saved in (None, {}, {"resets": None}, {"resets": {"count": 0, "expires": []}}, {"resets": {"count": "x"}}):
            self.assertIsNone(webapp._gpt_resets(saved, now=100))

    def test_count_without_expiry(self):
        self.assertEqual(webapp._gpt_resets({"resets": {"count": 3, "expires": []}}, now=100),
                         {"count": 3, "expires": None, "title": ""})


class ThePhoneStrip(unittest.TestCase):
    """Phones fold the usage card to a strip (Rohit picked draft A, 2026-11-12); checked on his Pixel. The page has no
    script tests, so this holds the wiring in place."""
    page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()

    def test_phones_get_the_strip_until_tapped(self):
        self.assertIn('el.classList.toggle("strip", !planFull)', self.page)
        self.assertIn("function planStripHtml(d, G, known, real)", self.page)

    def test_tap_opens_and_fold_closes(self):
        self.assertIn('if (target.closest("#pstrip")) { planFull = true;', self.page)
        self.assertIn('if (target.closest("#planfold")) { foldPlan();', self.page)
        self.assertIn('target.closest("button,a,input,select,textarea,form,[role=button]")', self.page)
        self.assertIn('if (togglePlanCard(t)) return;', self.page)
        self.assertIn('html += `<button class="planfold"', self.page)

    def test_the_strip_shows_chatgpt_resets(self):
        self.assertIn('G.resets?.count > 0 ? `<span class="sfree"', self.page)


if __name__ == "__main__":
    unittest.main()
