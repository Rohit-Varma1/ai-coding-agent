"""A message sent while a job works shows once, never twice for a moment (Rohit, 2026-11-29: "sometimes for a second my
message shows up twice ... and then gets converted to 1"). The job takes his message from its mailbox into
<inbox>.taking (agent.take_messages), hands it to Claude, which writes it in its queue, and only deletes the .taking copy
at its next look at the mailbox: in between, the page read it from both lists. CASES.md, "Messages sent while it works".
Run: .venv/bin/python -m unittest tests.test_waiting_once -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import webapp  # noqa: E402

WORDS = "I got multiple phones bro .. like Samsung z fold 8 and one plus open unfolded portrait landscape lol 😂 😂😂😂"


class WaitingOnce(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.inbox = self.dir / "chat.inbox"
        self.session = self.dir / "s.jsonl"
        self.session.write_text("")
        self.ai = SimpleNamespace(inbox_file=lambda folder: self.inbox, chats=chats)
        chats._WAITING.clear()

    def send(self, words):  # as webapp's send writes it: one line, appended
        with open(self.inbox, "a") as f:
            f.write("\x1f".join(words.splitlines()) + "\n")

    def hand_to_claude(self, messages):  # what Claude Code writes when ai passes the job's mail in mid-step
        with open(self.session, "a") as f:
            f.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-11-29T07:04:00Z",
                                "content": agent.mail_text(messages)}) + "\n")

    def claude_reads(self):
        with open(self.session, "a") as f:
            f.write(json.dumps({"type": "queue-operation", "operation": "dequeue", "timestamp": "2026-11-29T07:05:00Z"}) + "\n")

    def shown(self):  # what the page gets: webapp's own join of the two lists
        with mock.patch.object(chats, "session_file", return_value=self.session):
            return [q["text"] for q in webapp._join_waiting(chats.waiting("s"), webapp._queued(self.ai, self.dir))]

    def test_once_in_the_mailbox(self):
        self.send(WORDS)
        self.assertEqual(self.shown(), [WORDS])

    def test_once_while_handed_over_and_the_taking_copy_is_still_there(self):
        self.send(WORDS)
        took = agent.take_messages(self.inbox)  # the job's real take: the copy stays in .taking
        self.assertTrue(self.inbox.with_suffix(".taking").exists())
        self.hand_to_claude(took)
        self.assertEqual(self.shown(), [WORDS])  # was [WORDS, WORDS]

    def test_once_after_the_next_look_deletes_the_copy(self):
        self.send(WORDS)
        self.hand_to_claude(agent.take_messages(self.inbox))
        agent.take_messages(self.inbox)  # its next look: the last batch was handed over
        self.assertFalse(self.inbox.with_suffix(".taking").exists())
        self.assertEqual(self.shown(), [WORDS])

    def test_gone_once_claude_reads_it(self):
        self.send(WORDS)
        self.hand_to_claude(agent.take_messages(self.inbox))
        agent.take_messages(self.inbox)
        self.claude_reads()
        self.assertEqual(self.shown(), [])

    def test_the_same_words_sent_twice_still_show_twice(self):
        self.send("ok")
        self.send("ok")
        self.hand_to_claude(agent.take_messages(self.inbox))
        self.assertEqual(self.shown(), ["ok", "ok"])

    def test_one_handed_over_and_the_same_words_again_still_in_the_mailbox(self):
        self.send("ok")
        self.hand_to_claude(agent.take_messages(self.inbox))
        self.send("ok")  # sent after the take: not handed over yet
        self.assertEqual(self.shown(), ["ok", "ok"])

    def test_several_taken_together(self):
        self.send("first")
        self.send("second")
        self.hand_to_claude(agent.take_messages(self.inbox))
        self.send("third")
        self.assertEqual(self.shown(), ["first", "second", "third"])

    def test_a_copy_left_by_a_job_that_died_before_handing_it_over_still_shows(self):
        self.inbox.with_suffix(".taking").write_text(WORDS + "\n")  # nothing in Claude's queue
        self.assertEqual(self.shown(), [WORDS])

    def test_a_picture_message_claude_queued_as_blocks_shows_once(self):
        # Claude Code writes a message with a picture with no text (content None): only the mailbox copy lists it
        self.send("look [picture: pics/a.png]")
        agent.take_messages(self.inbox)
        with open(self.session, "a") as f:
            f.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-11-29T07:04:00Z",
                                "content": None}) + "\n")
        self.assertEqual(self.shown(), ["look"])

    def test_urgent_once(self):
        self.send("!urgent stop that")
        took = agent.take_messages(self.inbox)
        with open(self.session, "a") as f:
            f.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-11-29T07:04:00Z",
                                "content": agent.mail_text([t[len("!urgent "):] for t in took]) + agent.URGENT_NOTE}) + "\n")
        with mock.patch.object(chats, "session_file", return_value=self.session):
            got = webapp._join_waiting(chats.waiting("s"), webapp._queued(self.ai, self.dir))
        self.assertEqual([(q["text"], q["urgent"]) for q in got], [("stop that", True)])

    def test_the_page_never_gets_the_inner_mark(self):
        self.send("hello")
        agent.take_messages(self.inbox)
        with mock.patch.object(chats, "session_file", return_value=self.session):
            got = webapp._join_waiting(chats.waiting("s"), webapp._queued(self.ai, self.dir))
        self.assertEqual(got, [{"text": "hello", "pictures": 0, "urgent": False}])


if __name__ == "__main__":
    unittest.main()
