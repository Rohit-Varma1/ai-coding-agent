"""A question typed as text with answers to pick becomes a card (Rohit, 2026-11-14: "sometimes it seems like the agent
is sending me question, but it doesn't gets turned into actual question"). CASES.md, "a question typed as text".
Run: .venv/bin/python -m unittest tests.test_typed_question -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent  # noqa: E402
import chats  # noqa: E402

ASTRA = """I found that the existing touch log can show when a gesture reaches the handle.

When the first gesture does nothing, do you still see the swipe animation coming out of the handle?
- Yes, the animation appears but no panel opens
- No, there is no response at all
- I haven't noticed yet"""


class TypedQuestion(unittest.TestCase):
    def test_the_astra_question(self):
        card = agent.typed_question(ASTRA)
        self.assertEqual(card["question"], "When the first gesture does nothing, do you still see the swipe animation "
                                           "coming out of the handle?")
        self.assertEqual(card["options"], ["Yes, the animation appears but no panel opens",
                                           "No, there is no response at all", "I haven't noticed yet"])

    def test_other_shapes(self):
        self.assertEqual(agent.typed_question("Which way?\n1. Keep it\n2. Drop it")["options"], ["Keep it", "Drop it"])
        self.assertEqual(agent.typed_question("Done the build. **Which look do you want?**\n* **Glass**\n* Melt")
                         ["question"], "Which look do you want?")
        self.assertEqual(agent.typed_question("Shall I release it?\n- Yes\n- Not yet\nI'll keep testing meanwhile.")
                         ["options"], ["Yes", "Not yet"])
        self.assertEqual(agent.typed_question("Which phone?\na) Pixel\nb) Fold")["options"], ["Pixel", "Fold"])

    def test_choices_inside_the_closing_sentence(self):
        # 2026-11-14, his list's #5: "Teal, Amber or Plum?" got no card
        self.assertEqual(agent.typed_question("Done the build. Which look do you want: Glass, Melt or Drops?")["options"],
                         ["Glass", "Melt", "Drops"])
        self.assertEqual(agent.typed_question("Both work. Should I keep it or drop it?")["options"], ["keep it", "drop it"])
        self.assertEqual(agent.typed_question("Do you want Teal, Amber or Plum for the title?")["question"],
                         "Do you want Teal, Amber or Plum for the title?")
        self.assertTrue(agent.typed_question("Built.\n\nRelease it to your Pixel now, or keep testing on the emulator?"))

    def test_an_or_that_is_not_a_choice_for_him(self):
        self.assertIsNone(agent.typed_question("I fixed it. Is the cache or the blur the cause? I checked both: the blur."))
        self.assertIsNone(agent.typed_question("Report done. Was it two or three seconds?"))  # not to him
        self.assertIsNone(agent.typed_question("It stutters on open or close. Anything else?"))
        self.assertIsNone(agent.typed_question("Should I keep going or something?"))
        self.assertIsNone(agent.typed_question("Do you want the long one, which covers every case, the short one, or "
                                               "the one in the middle that skips the rare cases nobody hits?"))

    def test_not_a_question(self):
        self.assertIsNone(agent.typed_question("Done. What changed:\n- the band\n- the glass"))  # no question
        self.assertIsNone(agent.typed_question("Why did it stutter? Two reasons.\n- the cache\n- the blur"))  # head isn't a question
        self.assertIsNone(agent.typed_question("Fixed the crash.\n\n**What was wrong?**\n- the adapter was null\n- the list was empty"))
        self.assertIsNone(agent.typed_question("Why did it fail before?\n1. the cache\n2. the blur\nAll verified."))  # (review, 2026-11-14)
        self.assertIsNone(agent.typed_question("Which?\n- a1\n- b2\n- c3\n- d4\n- e5"))  # five answers
        self.assertIsNone(agent.typed_question("Which?\n- " + "x" * 120 + "\n- short one"))  # an answer too long
        self.assertIsNone(agent.typed_question("Which one?\n- only one"))
        self.assertIsNone(agent.typed_question("Which one?\n- yes\n- no\n\nThen a whole paragraph of report follows, "
                                               "long enough that this was clearly not the message's closing question, "
                                               "running well past one short closing line of text."))
        self.assertIsNone(agent.typed_question(""))

    def test_note_is_hidden(self):
        note = agent.typed_note(agent.typed_question(ASTRA))
        self.assertTrue(note.startswith(agent.TYPED_HEAD))
        self.assertIn("call ask_rohit", note.lower())
        self.assertTrue(chats.OFFER_RE.match(note))  # the chat drops it: it isn't his message
        self.assertTrue(note.startswith(agent.AI_CARD_NOTES))

    def test_turn_ai_started_counts_as_explained(self):
        # a turn ai began with the note: the card is judged with the answer before it, as for OFFER_NOTE
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "t.jsonl"
            rows = [{"type": "assistant", "message": {"content": [{"type": "text", "text": ASTRA}]}},
                    {"type": "user", "message": {"content": agent.typed_note(agent.typed_question(ASTRA))}}]
            path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            said = agent.text_before_card(str(path))
        self.assertEqual(said, agent.OFFER_NOTE)
        self.assertIsNone(agent.card_hold("Is there a swipe animation?", said, 0, ASTRA * 2))

    def test_capped(self):
        self.assertEqual(agent.TYPED_MAX, 2)
        src = (ROOT / "agent.py").read_text()
        self.assertIn('typed["told"] < TYPED_MAX', src)
        self.assertIn('not typed["end"]', src)
        csrc = (ROOT / "codex_agent.py").read_text()
        self.assertIn('st["typed_told"] < agent.TYPED_MAX', csrc)
        self.assertIn('not st["typed_end"]', csrc)

    def test_both_engines_clear_it_on_a_card(self):
        src = (ROOT / "agent.py").read_text()
        at = src.index('asked_text["before"] = pending')
        self.assertIn('typed["q"] = typed["last"] = None', src[at:at + 200])
        self.assertIn('.endswith(\n                    ("ask_rohit", "answer_rohit"))', src)  # the hook skips cards
        csrc = (ROOT / "codex_agent.py").read_text()
        at = csrc.index("if name == ASK_TOOL:")
        self.assertIn('st["typed_q"] = st["typed_last"] = None', csrc[at:at + 200])

    def test_both_engines_clear_it_at_turn_end(self):
        src = (ROOT / "agent.py").read_text()
        self.assertIn('final = message\n                        typed["q"] = None', src)
        csrc = (ROOT / "codex_agent.py").read_text()
        self.assertEqual(csrc.count('said_since_step="", typed_q=None)'), 2)  # (error_kind reset beside it)

    def test_an_ignored_note_is_asked_again_at_the_end(self):
        # 2026-11-14, real run: Astra took the note mid-run, then finished with no card
        src = (ROOT / "agent.py").read_text()
        self.assertIn('typed["last"] = card', src)
        self.assertIn('(typed_question(answer) or typed["last"])', src)
        csrc = (ROOT / "codex_agent.py").read_text()
        self.assertIn('st["typed_last"] = card', csrc)
        self.assertIn('or st["typed_last"]):', csrc)

    def view(self, lines):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            with mock.patch.object(chats, "session_file", return_value=f):
                return chats.transcript("s", live={}, rich=True)[0]

    @staticmethod
    def row(kind, content, ts):
        if kind == "user":
            return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}
        return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "model": "claude-sonnet-5-5",
                                                                   "content": content}}

    def test_a_one_line_reply_to_the_note_is_not_shown(self):
        # 2026-11-14, real run: a quoted recap matched, ai asked for a card, Sonnet answered "Understood."
        note = agent.typed_note({"question": "What does this project hold?", "options": ["a", "b"]})
        items = self.view([self.row("user", "Summarise it", "2026-11-14T13:00:00Z"),
                           self.row("assistant", [{"type": "text", "text": "Summary.\n\nWhat does it hold?\n- a\n- b"}],
                                    "2026-11-14T13:00:05Z"),
                           self.row("user", note, "2026-11-14T13:00:06Z"),
                           self.row("assistant", [{"type": "text", "text": "Understood."}], "2026-11-14T13:00:08Z")])
        self.assertEqual([w for w, _ in items], ["you", "claude"])
        self.assertNotIn("Understood", json.dumps(items))

    def test_the_card_and_a_long_answer_still_show(self):
        note = agent.typed_note({"question": "Which colour?", "options": ["Teal", "Amber"]})
        ask = {"type": "tool_use", "id": "k1", "name": "mcp__ai__ask_rohit",
               "input": {"question": "Which colour?", "options": ["Teal", "Amber"], "why": "x" * 210}}
        items = self.view([self.row("user", "Pick a colour", "2026-11-14T13:00:00Z"),
                           self.row("assistant", [{"type": "text", "text": "Which colour?\n- Teal\n- Amber"}],
                                    "2026-11-14T13:00:05Z"),
                           self.row("user", note, "2026-11-14T13:00:06Z"),
                           self.row("assistant", [ask], "2026-11-14T13:00:08Z"),
                           self.row("user", [{"type": "tool_result", "tool_use_id": "k1", "content": "Shown"}],
                                    "2026-11-14T13:00:09Z"),
                           self.row("assistant", [{"type": "text", "text": "Pick one on the card."}],
                                    "2026-11-14T13:00:10Z")])
        self.assertEqual([w for w, _ in items], ["you", "claude", "ask", "claude"])
        self.assertNotIn("you typed a question", json.dumps(items))

    def test_hook_is_registered(self):
        src = (ROOT / "agent.py").read_text()
        self.assertIn("post.append(HookMatcher(matcher=None, hooks=[typed_after]))", src)


if __name__ == "__main__":
    unittest.main()
