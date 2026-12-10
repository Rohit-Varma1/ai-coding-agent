"""Both review (team.py, ai.both_begin/both_end, chats.py): the notes ai sends read back as the window's cards and
notes, never as Rohit's words. No model is called.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import team  # noqa: E402

F = Path("/tmp/none.jsonl")
REVIEW = "FINDINGS (most serious first)\n1. [high · often] sync.py:41: boom\nCOVERAGE\nRead in full: sync.py"


class Notes(unittest.TestCase):
    def test_the_teammates_review_is_its_card(self):
        note = team.both_note("chatgpt", "claude", "Rohit", REVIEW, "1. CONFIRMED: sync.py:41 retries forever")
        items = chats._team_items(note, F)
        self.assertEqual(len(items), 1)
        card = json.loads(items[0][1])
        self.assertEqual((items[0][0], card["engine"], card["kind"]), ("partner", "chatgpt", "both"))
        self.assertEqual(card["text"], REVIEW)
        self.assertEqual(card["check"], "1. CONFIRMED: sync.py:41 retries forever")
        self.assertNotIn("last step", json.dumps(items))  # ai's instructions to the lead never show

    def test_his_words_sent_meanwhile_stay_his(self):
        note = team.both_note("claude", "chatgpt", "Rohit", REVIEW, "")
        items = chats._team_items(note + "\n\nalso look at export.py", F)
        self.assertEqual(items[-1], ("you", "also look at export.py"))
        self.assertEqual(json.loads(items[0][1])["engine"], "claude")
        self.assertEqual(json.loads(items[0][1])["check"], "")

    def test_opening_instructions_hidden(self):
        sent = team.BOTH_START.format(owner="Rohit", partner="ChatGPT") + "\n\nreview the core please"
        self.assertTrue(chats.both_start(sent))
        self.assertEqual(chats.both_start(sent, strip=True), "review the core please")
        self.assertFalse(chats.both_start("review the core please"))

    def test_missing_half(self):
        note = team.BOTH_MISSING.format(partner="ChatGPT", why="no answer within 45 minutes", owner="Rohit")
        self.assertEqual(chats.both_missing(note), "ChatGPT's own review didn't come back (no answer within 45 minutes)")
        self.assertEqual(chats.both_missing("hello"), "")

    def test_both_shapes_ask_for_coverage(self):
        self.assertIn("COVERAGE", team.BOTH_START)
        self.assertIn("COVERAGE", team.BOTH_ASK)
        self.assertIn("Don't call ask_teammate", team.BOTH_START)


if __name__ == "__main__":
    unittest.main()
