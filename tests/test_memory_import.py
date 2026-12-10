"""Bringing in what ChatGPT and Claude remember about him (team.import_lines / import_preview / import_facts, the
Settings panel, /api/memory/import). 2026-11-17: "these tools have memories import as well... can we also do
something like import". CASES.md "Ask both remembers him". Run: .venv/bin/python -m unittest tests.test_memory_import -v"""

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import team  # noqa: E402
import webapp  # noqa: E402

CHATGPT = """Here's what I remember about you:

**Location & family**
- Lives in Portland, Oregon
- Has two cats, Olive and Pip
1. Prefers quality over the cheapest option
* **Owns a Pixel 11 Pro** and a Pixel Watch 3

Work:
- Works as a software engineer
- Has two cats, Olive and Pip

Let me know if you'd like me to update anything!"""


class Reading(unittest.TestCase):
    def test_only_the_list_items_without_headings_or_chatter(self):
        self.assertEqual(team.import_lines(CHATGPT), [
            "Lives in Portland, Oregon", "Has two cats, Olive and Pip", "Prefers quality over the cheapest option",
            "Owns a Pixel 11 Pro and a Pixel Watch 3", "Works as a software engineer"])

    def test_plain_lines_when_there_is_no_list(self):
        self.assertEqual(team.import_lines("Uses a split keyboard\nPrefers dark mode everywhere\nWant me to add more?"),
                         ["Uses a split keyboard", "Prefers dark mode everywhere"])

    def test_first_person_lines_and_a_mixed_list_all_kept(self):
        # Plain first-person lines (some "I have ..."), and he saw only 15 ticked of more
        facts = ["My editor is VS Code.", "I have used dark mode since 2012.", "I have preferred tabs since 2018.",
                 "I currently use a 27-inch monitor.", "My keyboard is a split layout.", "The keyboard weighs about 2 pounds.",
                 "I am a morning person.", "I have worked with Kotlin for years."]
        self.assertEqual(team.import_lines("\n".join(facts)), facts)
        mixed = ("Here's what I remember about you:\n\n**Personal**\n" + "\n".join(facts[:4]) + "\n\nPets\n" +
                 "\n".join("- " + f for f in facts[4:6]) + "\n\nWork:\n" + "\n".join("1. " + f for f in facts[6:]) +
                 "\n\nLet me know if you'd like me to update anything!")
        self.assertEqual(team.import_lines(mixed), facts)

    def test_nothing_in_it(self):
        self.assertEqual(team.import_lines(""), [])
        self.assertEqual(team.import_lines("Sure!\n\n"), [])

    def test_capped(self):
        self.assertEqual(len(team.import_lines("\n".join(f"- Fact number {i}" for i in range(team.IMPORT_MAX + 50)))), team.IMPORT_MAX)


class Saving(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = mock.patch.object(team, "MEMORY_FILE", Path(self.tmp.name) / "m.json")  # never his real memories
        self.m.start()

    def tearDown(self):
        self.m.stop()
        self.tmp.cleanup()

    def test_known_facts_are_marked_whatever_the_subject(self):
        team.remember_from("REMEMBER: He lives in Portland, Oregon", "claude")
        known = {i["fact"]: i["known"] for i in team.import_preview(CHATGPT)}
        self.assertTrue(known["Lives in Portland, Oregon"])
        self.assertFalse(known["Works as a software engineer"])

    def test_kept_facts_join_the_memory_marked_imported(self):
        saved = team.import_facts(["Works as a software engineer", "Has two cats, Olive and Pip"], "chatgpt")
        self.assertEqual(len(saved), 2)
        self.assertEqual({m["by"] for m in team.learned()}, {"ChatGPT (imported)"})
        self.assertEqual(team.import_facts(["Works as a software engineer"], "claude"), [])  # known already
        self.assertIn("Works as a software engineer", team.ask_memory("claude"))  # both engines read it

    def test_a_fuller_fact_replaces_what_it_covers(self):
        team.remember_from("REMEMBER: He has two cats", "claude")
        team.import_facts(["Has two cats named Olive and Pip"], "claude")
        self.assertEqual([m["fact"] for m in team.learned()], ["Has two cats named Olive and Pip"])

    def test_room_for_both_his_imports(self):
        # 2026-11-17: ChatGPT 100 + Claude 84 = 184, and 34 were pushed out unseen when Ask both kept 150
        team.import_facts([f"Fact number {i} from chatgpt" for i in range(100)], "chatgpt")
        team.import_facts([f"Fact number {i} from claude" for i in range(84)], "claude")
        self.assertEqual(len(team.learned()), 184)

    def test_a_paste_longer_than_100_lines(self):
        self.assertEqual(len(team.import_lines("\n".join(f"- Fact number {i}" for i in range(250)))), 250)

    def test_letting_old_facts_go_is_said(self):
        with mock.patch.object(team, "MEMORY_MAX", 5):
            ai = types.SimpleNamespace(CONFIG={})
            webapp.post(ai, "/api/memory/import", {"facts": [f"Old fact {i}" for i in range(4)], "source": "claude"}, None)
            code, body, _ = webapp.post(ai, "/api/memory/import", {"facts": ["New fact a", "New fact b"], "source": "claude"}, None)
            d = json.loads(body)
            self.assertEqual(d["dropped"], 1)
            self.assertIn("the 1 oldest were let go", d["msg"])

    def test_the_endpoint_previews_then_saves(self):
        ai = types.SimpleNamespace(CONFIG={})
        code, body, _ = webapp.post(ai, "/api/memory/import", {"text": CHATGPT}, lambda *a: None)
        items = json.loads(body)["items"]
        self.assertEqual(code, 200)
        self.assertEqual(len(items), 5)
        code, body, _ = webapp.post(ai, "/api/memory/import", {"facts": [items[0]["fact"]], "source": "claude"}, lambda *a: None)
        d = json.loads(body)
        self.assertEqual(d["saved"], ["Lives in Portland, Oregon"])
        self.assertEqual(d["memories"][0]["by"], "Claude (imported)")
        code, body, _ = webapp.post(ai, "/api/memory/import", {"text": "Sure! Let me check.\n\n"}, lambda *a: None)
        self.assertIn("No facts found", json.loads(body)["msg"])


class ThePanel(unittest.TestCase):
    def test_settings_has_the_import_steps(self):
        page = (ROOT / "web" / "app.html").read_text()
        for bit in ('data-simp="open"', 'data-simp="copy"', 'data-simp="read"', 'data-simp="save"', "data-simpk",
                    '"/api/memory/import"', '"chatgpt.com", "claude.ai"'):
            self.assertIn(bit, page)
        self.assertIn("One fact per line", team.IMPORT_PROMPT)


if __name__ == "__main__":
    unittest.main()
