"""A teammate's review that Claude takes in mid-step (Claude Code's queue, "absorbed_mid_turn") shows as the review's
card and then his own words, not as one bubble of his (2026-11-09: a review re-sent after a compaction, with his 4
comments, showed as one message of his in the One-handed chat).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import team  # noqa: E402


def items(lines):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.jsonl"
        f.write_text("".join(json.dumps(x) + "\n" for x in lines))
        with mock.patch.object(chats, "session_file", return_value=f):
            return [(w, t) for w, t in chats.transcript("s")[0] if w in ("you", "claude", "partner")]


class MidStepReview(unittest.TestCase):
    def test_review_taken_in_at_a_step_is_its_card_then_his_words(self):
        note = team.review_note("chatgpt", "CHANGES NEEDED\n- [must fix · sometimes · read in code · code] a.kt:1: x", 1, 5)
        got = items([{"type": "user", "timestamp": "2026-11-10T03:00:00Z", "message": {"role": "user", "content": "hi"}},
                     {"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                      "timestamp": "2026-11-10T03:20:19Z", "content": note + "\n\nalso put it on the handle?"}])
        self.assertEqual(got[0], ("you", "hi"))
        self.assertEqual((got[1][0], json.loads(got[1][1])["kind"]), ("partner", "review"))
        self.assertEqual(got[2], ("you", "also put it on the handle?"))

    def test_his_own_mid_step_message_is_unchanged(self):
        got = items([{"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                      "timestamp": "2026-11-10T03:20:19Z", "content": "just a note from me"}])
        self.assertEqual(got, [("you", "just a note from me")])


if __name__ == "__main__":
    unittest.main()
