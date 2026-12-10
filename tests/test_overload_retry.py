"""Claude's servers overloaded (API error 529): ai waits and starts the turn again, a few times, before the job fails
(Rohit, 2026-11-13: an outage ended his themes job as failed with a promise and three pictures unanswered; "yes" to ai
waiting and trying again by itself). CASES.md, "Every run: Claude's servers overloaded".
The wait itself runs in agent.py's live loop, which needs Claude: that is the real run in CASES.md
(AI_TEST_OVERLOADED=1 AI_OVERLOAD_WAITS=8). Here: what counts as an overload, the words, and the chat's line.
Run: .venv/bin/python -m unittest tests.test_overload_retry -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import lessons  # noqa: E402

SOURCE = (Path(__file__).resolve().parent.parent / "agent.py").read_text()
REAL = ("API Error: 529 Overloaded. This is a server-side issue, usually temporary — try again in a moment. If it "
        "persists, check https://status.claude.com.")  # the themes job's own result, 2026-11-13


def result(text, error=True):
    return types.SimpleNamespace(is_error=error, result=text)


class WhatCounts(unittest.TestCase):
    def test_the_real_one(self):
        self.assertTrue(agent.is_overloaded(result(REAL)))

    def test_its_other_wordings(self):
        for text in ('API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}',
                     "API Error: Repeated 529 Overloaded errors", "API Error: Overloaded"):
            self.assertTrue(agent.is_overloaded(result(text)), text)

    def test_other_endings_are_left_alone(self):
        for text in ("API Error: 400 prompt is too long: 1200000 tokens > 1000000 maximum",
                     "You've hit your session limit · resets 3pm", "API Error: 401 authentication_error",
                     "API Error: 500 Internal server error", "", None):
            self.assertFalse(agent.is_overloaded(result(text)), text)

    def test_an_answer_that_talks_about_it_is_not_one(self):
        self.assertFalse(agent.is_overloaded(result(REAL, error=False)))
        self.assertFalse(agent.is_overloaded(result("The job failed earlier with API Error: 529 Overloaded.")))


class TheWaits(unittest.TestCase):
    def test_three_tries_a_minute_two_five(self):
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("AI_OVERLOAD_WAITS", None)
            self.assertEqual(agent.overload_waits(), (60, 120, 300))

    def test_tests_can_shorten_them(self):
        with mock.patch.dict("os.environ", {"AI_OVERLOAD_WAITS": "2, 3"}):
            self.assertEqual(agent.overload_waits(), (2.0, 3.0))
        with mock.patch.dict("os.environ", {"AI_OVERLOAD_WAITS": "soon"}):
            self.assertEqual(agent.overload_waits(), (60, 120, 300))

    def test_what_it_says_when_they_run_out(self):
        said = agent.overload_gave_up(3, 480)
        self.assertIn("tried again 3 times over 8m 00s", said)
        self.assertIn("Nothing is lost", said)
        self.assertIn("tried again 1 time over", agent.overload_gave_up(1, 60))


class TheLoop(unittest.TestCase):
    """Read in the source: the loop can't run without Claude (the real run covers it)."""

    def branch(self):
        at = SOURCE.index("# Claude's servers are overloaded (529): wait, then start the turn again")
        return SOURCE[SOURCE.rindex("elif (isinstance(message, ResultMessage)", 0, at):SOURCE.index("elif (isinstance(message, ResultMessage)", at)]

    def test_only_while_tries_are_left_and_never_a_reminders_turn_a_pause_or_a_background_compact(self):
        head = self.branch().split("# Claude's servers are overloaded")[0]
        for need in ('retry["n"] < len(retry["waits"])', 'not mail["kept"]', "not paused", '"background", False)',
                     "overloaded(message)"):
            self.assertIn(need, head)
        self.assertLess(head.index("overloaded(message)"), head.index('retry["n"] <'))  # a stand-in counts every result

    def test_it_comes_before_the_ending_and_after_compaction(self):
        at = SOURCE.index("# Claude's servers are overloaded (529): wait, then start the turn again")
        self.assertLess(SOURCE.index('compacting["state"] == "no" and too_long(message)'), at)
        self.assertLess(at, SOURCE.index("skipped = message\n                        continue"))

    def test_the_chat_is_kept_before_the_wait_and_the_cut_off_result_is_dropped(self):
        b = self.branch()
        self.assertLess(b.index("remember_session(folder, message.session_id)"), b.index("await asyncio.sleep"))
        self.assertLess(b.index("final, skipped, pending = None, None, \"\""), b.index("await client.query(overload_note(time.time() - began, owner))"))
        self.assertIn('retry["waiting"] = False', b.split("finally:")[1])

    def test_his_messages_wait_in_the_inbox_meanwhile(self):
        self.assertIn('if compacting["state"] == "compacting" or retry["waiting"]:', SOURCE)

    def test_said_in_the_answer_when_the_tries_ran_out(self):
        at = SOURCE.index('if retry["n"] and is_overloaded(final):')
        self.assertIn('overload_gave_up(retry["n"], retry["waited"])', SOURCE[at:at + 300])
        self.assertLess(at, SOURCE.index("out.print(Panel(Markdown(answer)", at))  # before the answer is shown and saved

    def test_a_tests_stand_in_is_the_apis_own_529(self):
        at = SOURCE.index('if retry["fake"] > 0:')
        said = SOURCE[at:at + 400].split('message.result = True, "')[1].split('"')[0]
        self.assertTrue(agent.is_overloaded(result(said)))


def user(text, ts="2026-11-13T08:23:00Z"):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}


def claude(text, ts="2026-11-13T08:22:00Z"):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-fable-5-2", "content": [{"type": "text", "text": text}]}}


def items(lines):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.jsonl"
        f.write_text("".join(json.dumps(x) + "\n" for x in lines))
        with mock.patch.object(chats, "session_file", return_value=f):
            return chats.transcript("s", 50, live={}, rich=True)[0]


class InTheChat(unittest.TestCase):
    NOTE = agent.overload_note(60, "Rohit")

    def test_the_words_and_the_pattern_agree(self):
        self.assertTrue(chats.OVERLOAD_RE.match(self.NOTE))
        self.assertEqual(chats.OVERLOAD_RE.sub("", self.NOTE), "")
        self.assertTrue(chats.OVERLOAD_RE.match(agent.overload_note(300, "")))

    def test_a_note_not_his_message(self):
        got = items([user("Check every piece of text.", "2026-11-13T08:19:00Z"), claude(REAL), user(self.NOTE),
                     claude("All 14 pieces of text measure as readable.", "2026-11-13T08:30:00Z")])
        self.assertIn(("note", "⟳ Claude's servers were overloaded: ai waited 1m 00s and carried on"), got)
        self.assertEqual([t for who, t in got if who == "you"], ["Check every piece of text."])

    def test_taken_in_at_a_step(self):
        got = items([user("Check every piece of text.", "2026-11-13T08:19:00Z"),
                     {"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                      "timestamp": "2026-11-13T08:23:00Z", "content": self.NOTE},
                     claude("Done.", "2026-11-13T08:30:00Z")])
        self.assertIn(("note", "⟳ Claude's servers were overloaded: ai waited 1m 00s and carried on"), got)
        self.assertEqual([t for who, t in got if who == "you"], ["Check every piece of text."])

    def test_not_a_lesson_from_his_words(self):
        self.assertEqual(lessons.his_words(self.NOTE, Path("/nonexistent.jsonl")), "")


if __name__ == "__main__":
    unittest.main()
