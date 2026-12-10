"""The Claude teammate's conversation outgrowing Claude's window (team._consult_claude).

2026-11-11, Gesture Control chat: the teammate's conversation was about 805k tokens, ChatGPT's next question tipped it
over, and the card showed "Prompt is too long" as if Claude had answered."""
import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import team  # noqa: E402


def turns(*answers):
    calls = []

    async def fake(folder, prompt, model, effort, session, say, rules, pictures=(), fork=False, read_only=False, web=False):
        calls.append({"prompt": prompt, "session": session, "fork": fork})
        a = answers[len(calls) - 1]
        return {"text": a.get("text", ""), "error": a.get("error"), "session": a.get("session", "s1"),
                "steps": a.get("steps", [])}
    return fake, calls


def run(fake, **kw):
    said = []
    with mock.patch.object(team, "_claude_turn", fake), mock.patch.dict(os.environ, {"AI_TEST_MATE_TOO_LONG": ""}):
        got = asyncio.run(team._consult_claude(Path("."), "the question", "m", "low", kw.get("session", "s1"),
                                               said.append, "rules", fork=kw.get("fork", False)))
    return got, said


TOO_LONG = {"text": "Prompt is too long", "error": "Prompt is too long", "steps": ["Read a.kt"]}


class TooLong(unittest.TestCase):
    def test_compacts_then_asks_again(self):
        fake, calls = turns(TOO_LONG, {"text": "Compacted", "session": "s1"}, {"text": "The answer", "steps": ["Grep x"]})
        got, said = run(fake)
        self.assertEqual([c["prompt"].split()[0] for c in calls], ["the", "/compact", "the"])
        self.assertEqual(got["text"], "The answer")
        self.assertIsNone(got["error"])
        self.assertEqual(got["steps"], ["Read a.kt", "Grep x"])
        self.assertIn("compacting", said[0])

    def test_never_shown_as_its_answer(self):
        fake, _ = turns(TOO_LONG, {"text": "Compacted"}, TOO_LONG)
        got, _ = run(fake)
        self.assertEqual(got["text"], "")
        self.assertIn("too long for Claude, even compacted", got["error"])

    def test_compaction_fails(self):
        fake, _ = turns(TOO_LONG, {"error": "boom", "session": None})
        got, _ = run(fake)
        self.assertEqual(got["text"], "")
        self.assertIn("compacting it failed", got["error"])

    def test_fork_compacts_the_copy(self):
        # an earlier chat asked about its work: the copy is compacted and asked, never the chat itself
        fake, calls = turns({**TOO_LONG, "session": "copy"}, {"text": "Compacted", "session": "copy"}, {"text": "ok"})
        got, _ = run(fake, session="orig", fork=True)
        self.assertEqual([(c["session"], c["fork"]) for c in calls], [("orig", True), ("copy", False), ("copy", False)])
        self.assertEqual(got["text"], "ok")

    def test_normal_answer_untouched(self):
        fake, calls = turns({"text": "Fine"})
        got, said = run(fake)
        self.assertEqual((got["text"], len(calls), said), ("Fine", 1, []))


if __name__ == "__main__":
    unittest.main()
