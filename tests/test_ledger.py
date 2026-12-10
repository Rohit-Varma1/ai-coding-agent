"""ledger.py: the task ledger a compaction can't summarise away (2026-11-18)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ledger  # noqa: E402
import team  # noqa: E402

HERE = Path(__file__).resolve().parent.parent


class Ledger(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_goal_is_the_first_message_and_the_last_three_kept(self):
        for t in ["Build the login screen", "use blue buttons", "no, green", "and add a logo", "make it bigger"]:
            ledger.said("c1", t, self.runs)
        d = ledger.load("c1", self.runs)
        self.assertEqual(d["goal"], "Build the login screen")
        self.assertEqual([x["text"] for x in d["said"]], ["no, green", "and add a logo", "make it bigger"])

    def test_note_word_for_word(self):
        ledger.said("c1", "Build the login screen", self.runs)
        ledger.said("c1", "no, green buttons", self.runs)
        ledger.changed("c1", "app/Login.kt", self.runs)
        n = ledger.note("c1", "", self.runs)
        self.assertIn("GOAL (his first message in this chat):\nBuild the login screen", n)
        self.assertIn("2. no, green buttons", n)
        self.assertIn("FILES THIS CHAT CHANGED: app/Login.kt", n)
        self.assertIn("the ledger wins", n)

    def test_no_ledger_falls_back_to_the_task(self):
        self.assertIn("Fix the crash", ledger.note("new", "Fix the crash", self.runs))
        self.assertEqual(ledger.note("", "", self.runs), "")

    def test_ais_own_turns_are_not_his_words(self):
        self.assertEqual(ledger.his_words("(From ai: the run ended without an answer) carry on"), "")
        ask = team.ASK_START.format(owner="Claude", partner="ChatGPT") + "\n\nBest desk lamp?"
        self.assertEqual(ledger.his_words(ask), "Best desk lamp?")
        merge = "ChatGPT said...\n\n" + team.ASK_MERGE.format(partner="ChatGPT", owner="Rohit", **team.pair("claude", "chatgpt"))
        self.assertEqual(ledger.his_words(merge), "")
        ledger.said("c2", "", self.runs)
        ledger.said("c2", "/compact", self.runs)
        self.assertEqual(ledger.load("c2", self.runs), {})

    def test_chat_shows_a_note_not_his_message(self):
        ledger.said("c1", "Plan Lisbon", self.runs)
        shown = ledger.note("c1", "", self.runs) + "\n\nnow no museums"
        self.assertEqual(ledger.split_shown(shown), (True, "now no museums"))
        self.assertEqual(ledger.split_shown("hello"), (False, "hello"))

    def test_both_engines_hand_it_over_after_a_compaction(self):
        a, c = (HERE / "agent.py").read_text(), (HERE / "codex_agent.py").read_text()
        self.assertIn('kept_note = ledger.note(chat_now(), ledger.his_words(args.task))', a)
        # (since 2026-11-22 with ai's notes that differ from the instructions after it: turnnotes.after_compaction)
        self.assertIn('resend["query"] = "\\n\\n".join(x for x in (kept_note, turnnotes.strip(resend["query"]),', a)
        self.assertIn('await client.query("\\n\\n".join(x for x in (kept_note, again) if x))', a)  # mid-turn
        self.assertIn('(kept_note or again) and await steer("\\n\\n".join(x for x in (kept_note, again) if x))', c)
        self.assertIn("ledger.said(chat_now(), m)", a)
        self.assertIn("ledger.said(chat_now(), m)", c)


if __name__ == "__main__":
    unittest.main()
