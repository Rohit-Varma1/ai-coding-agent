"""chats.transcript after a chat overflowed: Claude Code writes "Prompt is too long" as if Claude said it, then ai
compacts the chat and sends the same message again. Once the compaction follows, the chat shows the message once and
no error (Rohit saw both, and his message twice, on 2026-11-09).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402

ASK = "Release it\n\nis this wip?"


def user(text, ts, **kw):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}, **kw}


def said(text, ts, model="claude-opus-5-5"):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": model, "content": [{"type": "text", "text": text}]}}


TOO_LONG = said("Prompt is too long", "2026-11-10T01:13:40Z", model="<synthetic>")
SUMMARY = user("This session is being continued from a previous conversation...", "2026-11-10T01:14:49Z",
               isCompactSummary=True)
COMPACT = [user("<local-command-caveat>The command below was run directly</local-command-caveat>", "2026-11-10T01:13:40Z"),
           user("<command-name>/compact</command-name>", "2026-11-10T01:13:40Z"),
           user("<local-command-stdout>Compacted </local-command-stdout>", "2026-11-10T01:14:49Z")]


class OverflowView(unittest.TestCase):
    def items(self, lines):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            with mock.patch.object(chats, "session_file", return_value=f):
                return [(who, text) for who, text in chats.transcript("s")[0] if who in ("you", "claude")]

    def test_compacted_and_resent_shows_once_without_the_error(self):
        got = self.items([user(ASK, "2026-11-10T01:13:40Z"), TOO_LONG, SUMMARY, *COMPACT,
                          user(ASK, "2026-11-10T01:14:49Z"), said("Yes, that WIP commit is mine.", "2026-11-10T01:15:05Z")])
        self.assertEqual(got, [("you", ASK), ("claude", "Yes, that WIP commit is mine.")])

    def test_error_stays_when_no_compaction_follows(self):
        got = self.items([user(ASK, "2026-11-10T01:13:40Z"), TOO_LONG])
        self.assertEqual(got, [("you", ASK), ("claude", "Prompt is too long")])

    def test_a_new_message_after_compaction_is_shown(self):
        got = self.items([user(ASK, "2026-11-10T01:13:40Z"), TOO_LONG, SUMMARY, *COMPACT,
                          user("something else", "2026-11-10T01:14:49Z")])
        self.assertEqual(got, [("you", ASK), ("you", "something else")])

    def test_the_same_words_later_are_shown_again(self):
        # only the one message straight after the compaction is ai's resend; him saying it again later is his
        got = self.items([user(ASK, "2026-11-10T01:13:40Z"), TOO_LONG, SUMMARY, *COMPACT,
                          user(ASK, "2026-11-10T01:14:49Z"), said("Done.", "2026-11-10T01:15:05Z"),
                          user(ASK, "2026-11-10T01:20:00Z")])
        self.assertEqual(got, [("you", ASK), ("claude", "Done."), ("you", ASK)])

    def test_a_claude_line_saying_the_words_is_kept(self):
        got = self.items([user("hi", "2026-11-10T01:13:40Z"), said("Prompt is too long, so I cut it.", "2026-11-10T01:13:41Z"),
                          SUMMARY])
        self.assertEqual(got, [("you", "hi"), ("claude", "Prompt is too long, so I cut it.")])


if __name__ == "__main__":
    unittest.main()
