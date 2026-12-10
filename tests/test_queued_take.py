"""A teammate's take or review waiting in a running job's mailbox isn't drawn as Rohit's own "Sent" message (2026-11-14:
Claude's take in a ChatGPT-led chat showed raw in a green bubble until ChatGPT read it). CASES.md, "Team: what the
teammate sees and says".
Run: .venv/bin/python -m unittest tests.test_queued_take -v   (from the claude-agent folder)"""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402


class QueuedTake(unittest.TestCase):
    def queued(self, *messages):
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "x.inbox"
            inbox.write_text("".join("\x1f".join(m.splitlines()) + "\n" for m in messages))  # as ai.say writes it
            return webapp._queued(SimpleNamespace(inbox_file=lambda folder: inbox, chats=chats), Path(d))

    def test_a_take_waiting_is_not_his_message(self):
        take = team.take_note("claude", "**My take**\n\n**Approach**\n1. Answer his question from the journal.", "Rohit")
        self.assertEqual(self.queued(take), [])

    def test_his_own_words_still_show(self):
        self.assertEqual([q["text"] for q in self.queued("is the card fixed?")], ["is the card fixed?"])

    def test_his_words_after_a_take_still_show(self):
        take = team.take_note("claude", "**Approach**\n1. Read the journal.", "Rohit")
        self.assertEqual([q["text"] for q in self.queued(take + "\n\nbut why no code change?")],
                         ["but why no code change?"])

    def test_a_late_take_too(self):
        take = team.take_note("claude", "**Approach**\n1. Read the journal.", "Rohit", late=True)
        self.assertEqual(self.queued(take), [])


if __name__ == "__main__":
    unittest.main()
