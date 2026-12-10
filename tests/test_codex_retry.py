"""A ChatGPT chat whose turn fails on ChatGPT's servers waits and carries on (Rohit, 2026-11-14, top of his list: Claude
chats did since 2026-11-13, ChatGPT chats just failed). CASES.md, "Every run: the servers fail".
Run: .venv/bin/python -m unittest tests.test_codex_retry -v   (from the claude-agent folder)"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent  # noqa: E402
import chats  # noqa: E402


class WhichFailuresPass(unittest.TestCase):
    def test_server_trouble_passes(self):
        for kind, words in [("responseStreamDisconnected", "stream disconnected before completion"),
                            ("internalServerError", ""), ("httpConnectionFailed", "error sending request"),
                            ("responseTooManyFailedAttempts", "exceeded retry limit"), ("serverOverloaded", ""),
                            (None, "unexpected status 503 Service Unavailable"), ("other", "Server overloaded, try again later"),
                            ("httpStatusCode", "502 Bad Gateway")]:
            self.assertTrue(agent.codex_passing(kind, words), (kind, words))

    def test_what_waiting_wont_fix_ends_the_job(self):
        for kind, words in [("usageLimitExceeded", "You've hit your usage limit"), ("badRequest", "invalid request"),
                            ("contextWindowExceeded", ""), ("unauthorized", "please sign in"), ("cyberPolicy", ""),
                            (None, "Your input exceeds the context window"), (None, "rate limit reached, 503"),
                            ("other", "something odd happened"), (None, "")]:
            self.assertFalse(agent.codex_passing(kind, words), (kind, words))


class TheChat(unittest.TestCase):
    def test_the_note_shows_as_a_line_not_as_his_message(self):
        note = agent.codex_note(60, "Rohit", "stream disconnected (x)")
        self.assertTrue(chats.OVERLOAD_RE.match(note))
        self.assertEqual(chats.overload_said(note), "⟳ ChatGPT's servers failed: ai waited 1m 00s and carried on")

    def test_claudes_line_is_unchanged(self):
        self.assertEqual(chats.overload_said(agent.overload_note(120, "Rohit")),
                         "⟳ Claude's servers were overloaded: ai waited 2m 00s and carried on")

    def test_giving_up_says_so(self):
        said = agent.codex_gave_up(3, 480, "stream disconnected")
        self.assertIn("tried again 3 times", said)
        self.assertIn("Nothing is lost", said)


class Wiring(unittest.TestCase):
    src = (ROOT / "codex_agent.py").read_text()

    def test_same_waits_as_claude(self):
        self.assertIn('"waits": agent.overload_waits()', self.src)

    def test_his_message_during_the_wait_goes_first(self):
        at = self.src.index("'s servers failed: trying again in")
        self.assertIn("if queued_turns:  # his message carries it on now", self.src[at:at + 900])

    def test_the_error_kind_is_read_from_an_object_too(self):
        self.assertIn("next(iter(info), None) if isinstance(", self.src)

    def test_each_turn_starts_with_no_error(self):
        self.assertEqual(self.src.count('turn_error="", error_kind=None,'), 2)


if __name__ == "__main__":
    unittest.main()
