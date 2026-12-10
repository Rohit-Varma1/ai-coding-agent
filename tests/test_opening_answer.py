"""A question in the message that starts a job, answered early (2026-11-12, Rohit: "go ahead and do it, but also
answer me this question" got 11 minutes of work and no answer until the end). Either engine answers it with
answer_rohit, message 0, as soon as it knows, and the chat shows that answer under the message.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402

FIRST = "Build Mercury and Night cloud. Also, do the other looks move on their own or only when touched?"


def user(content, ts):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}


def said(text, ts):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-fable-5-2", "content": [{"type": "text", "text": text}]}}


def step(tid, ts, name="Read", inp=None):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-fable-5-2",
                        "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp or {"file_path": "x"}}]}}


def answer(tid, ts, n, reply, kind="answer"):
    return step(tid, ts, "mcp__ai__answer_rohit", {"message": n, "kind": kind, "reply": reply})


def result(tid, ts, error=False):
    return user([{"type": "tool_result", "tool_use_id": tid, "content": "ok", **({"is_error": True} if error else {})}], ts)


class TheTool(unittest.TestCase):
    def mail(self):
        return {"n": 3, "sent": {3: "hi"}, "answers": {}, "done": {1}}

    def test_message_zero_takes_one_answer(self):
        m = self.mail()
        self.assertIsNone(agent.reply_refused(0, "answer", "On their own.", m))
        m["answers"][0] = {"kind": "answer", "reply": "On their own."}
        self.assertIn("already answered", agent.reply_refused(0, "answer", "Again", m))

    def test_message_zero_never_a_promise_nor_empty(self):
        self.assertIn("only kind answer", agent.reply_refused(0, "promise", "Later", self.mail()))
        self.assertEqual(agent.reply_refused(0, "answer", "", self.mail()), "Write the reply he should read.")

    def test_an_earlier_jobs_answer_to_its_first_message_doesnt_block_this_one(self):
        m = self.mail()
        m["done"] = {0, 1}  # answered_before can count 0 from an earlier job
        self.assertIsNone(agent.reply_refused(0, "answer", "Yes", m))

    def test_numbered_messages_unchanged(self):
        m = self.mail()
        self.assertIsNone(agent.reply_refused(3, "answer", "ok", m))
        self.assertIn("no message #4", agent.reply_refused(4, "answer", "ok", m))
        self.assertIn("no message #-1", agent.reply_refused(-1, "answer", "ok", m))  # a garbled number
        self.assertIn("already has your answer", agent.reply_refused(1, "answer", "ok", m))


class BothEngines(unittest.TestCase):
    def test_claude_gets_the_rule(self):
        src = (Path(agent.__file__)).read_text()
        self.assertIn('OPENING_RULE.format(name=owner)', src)
        self.assertIn("message 0", agent.OPENING_RULE)
        self.assertIn("message 0", agent.ANSWER_DESC)

    def test_chatgpt_gets_the_rule_and_the_tool_text(self):
        text = codex_agent.instructions(Path(tempfile.mkdtemp()), "Rohit", False, None)
        self.assertIn(agent.OPENING_RULE.format(name="Rohit").strip()[:80], text)
        spec = next(t for t in codex_agent.tool_specs(False, True) if t["name"] == "answer_rohit")
        self.assertEqual(spec["description"], agent.ANSWER_DESC)


class TheChat(unittest.TestCase):
    def view(self, lines):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            live = {}
            with mock.patch.object(chats, "session_file", return_value=f):
                items = chats.transcript("s", live=live, rich=True)[0]
            return items, live.get("questions") or []

    def test_answer_shows_under_the_first_message(self):
        items, qs = self.view([user(FIRST, "2026-11-12T18:23:00Z"), step("r1", "2026-11-12T18:23:10Z"),
                               result("r1", "2026-11-12T18:23:11Z"),
                               answer("a1", "2026-11-12T18:24:00Z", 0, "Only when touched."),
                               result("a1", "2026-11-12T18:24:01Z"), step("r2", "2026-11-12T18:24:10Z"),
                               result("r2", "2026-11-12T18:24:11Z"), said("Both built.", "2026-11-12T18:30:00Z")])
        self.assertEqual(len(qs), 1)
        q = qs[0]
        self.assertLess(q["n"], 0)  # never a real [#n]
        self.assertEqual((q["status"], q["reply"], q["q"]), ("answered", "Only when touched.", FIRST))
        self.assertEqual(items[q["at"]], ("you", FIRST))
        self.assertIn(q["n"], items[q["at"]][1].numbers)
        self.assertIn("answer", [w for w, _ in items])  # and a line where it was said, as for numbered ones

    def test_each_job_answers_its_own_first_message(self):
        _, qs = self.view([user(FIRST, "2026-11-12T18:23:00Z"), answer("a1", "2026-11-12T18:24:00Z", 0, "One"),
                           result("a1", "2026-11-12T18:24:01Z"), said("Done.", "2026-11-12T18:25:00Z"),
                           user("Next task. Why is it slow?", "2026-11-12T18:30:00Z"),
                           answer("a2", "2026-11-12T18:31:00Z", 0, "Two"), result("a2", "2026-11-12T18:31:01Z")])
        self.assertEqual([(q["q"], q["reply"]) for q in qs], [(FIRST, "One"), ("Next task. Why is it slow?", "Two")])
        self.assertEqual(len({q["n"] for q in qs}), 2)

    def test_a_turned_down_answer_shows_nothing(self):
        items, qs = self.view([user(FIRST, "2026-11-12T18:23:00Z"),
                               answer("a1", "2026-11-12T18:24:00Z", 0, "Later", kind="promise"),
                               result("a1", "2026-11-12T18:24:01Z", error=True)])
        self.assertEqual(qs, [])
        self.assertNotIn("answer", [w for w, _ in items])

    def test_a_mid_run_message_doesnt_take_message_zero(self):
        mid = agent.mail_text(["Also make it blue"], numbers=[1])
        _, qs = self.view([user(FIRST, "2026-11-12T18:23:00Z"), user(mid, "2026-11-12T18:23:30Z"),
                           answer("a1", "2026-11-12T18:24:00Z", 1, "Will do."), result("a1", "2026-11-12T18:24:01Z"),
                           answer("a2", "2026-11-12T18:24:05Z", 0, "On their own."), result("a2", "2026-11-12T18:24:06Z")])
        got = {q["q"]: q["reply"] for q in qs}
        self.assertEqual(got, {"Also make it blue": "Will do.", FIRST: "On their own."})


if __name__ == "__main__":
    unittest.main()
