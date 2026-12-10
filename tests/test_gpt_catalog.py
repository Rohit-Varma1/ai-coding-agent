"""ChatGPT's models from Codex's own model/list (2026-11-18: GPT-6.2 was out and the pickers only had a fixed list)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import codex_agent  # noqa: E402


class Catalog(unittest.TestCase):
    def setUp(self):
        self.saved = dict(chats.GPT_NAMES)

    def tearDown(self):
        chats.GPT_NAMES.clear()
        chats.GPT_NAMES.update(self.saved)

    def test_new_models_first_in_codex_order(self):
        new = chats.apply_gpt_catalog([
            {"id": "gpt-6.9-nova", "name": "GPT-6.9-Nova", "effort": "high"},
            {"id": "gpt-6-astra", "name": "GPT-6-Astra"},
            {"id": "gpt-6.8-hidden", "name": "x", "hidden": True},
            {"id": "gpt-5.6-sol", "name": "GPT-5.6-Sol"}])
        self.assertEqual(new, ["gpt-6.9-nova"])
        names = list(chats.GPT_NAMES)
        self.assertEqual(names[:2], ["gpt-6.9-nova", "gpt-6-astra"])
        self.assertNotIn("gpt-6.8-hidden", names)
        self.assertNotIn("gpt-5.6-sol", names)
        self.assertEqual(chats.GPT_NAMES["gpt-6.9-nova"], "GPT-6.9 Nova")
        self.assertEqual(chats.recommended_effort("gpt-6.9-nova"), "high")
        self.assertIn("gpt-6.1-sol", names)  # one ai knew stays

    def test_default_follows_the_newest_astra(self):
        chats.apply_gpt_catalog([{"id": "gpt-6.9-astra", "name": "GPT-6.9-Astra"}, {"id": "gpt-7-sol", "name": "x"}])
        self.assertEqual(chats.gpt_default(), "gpt-6.9-astra")
        import team
        self.assertEqual(team.partner_model("chatgpt", {}), "gpt-6.9-astra")
        self.assertEqual(team.partner_model("chatgpt", {"team_chatgpt_model": "gpt-6-luna"}), "gpt-6-luna")  # his pick wins

    def test_empty_list_changes_nothing(self):
        self.assertEqual(chats.apply_gpt_catalog([]), [])
        self.assertEqual(chats.GPT_NAMES, self.saved)

    def test_a_new_model_is_priced_as_its_kind(self):
        self.assertEqual(codex_agent.price_for("gpt-6.9-sol"), codex_agent.PRICES["gpt-6.1-sol"])
        self.assertEqual(codex_agent.price_for("gpt-6-astra"), codex_agent.PRICES["gpt-6-astra"])
        self.assertIsNone(codex_agent.price_for("o9-mini"))


if __name__ == "__main__":
    unittest.main()
