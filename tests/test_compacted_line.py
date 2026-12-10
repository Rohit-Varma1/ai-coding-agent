""""Compacted chat · saved 181.1k tokens" above the memory card when a chat is compacted (Rohit, 2026-11-11: he liked
the Claude app's own line). The sizes come from Claude Code's compact_boundary record.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import pathlib
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


def boundary(pre, post, trigger="auto"):
    return {"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
            "timestamp": "2026-11-11T10:00:00Z",
            "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": post, "durationMs": 20}}


def summary(text="This session is being continued from a previous conversation...\n\nSummary:\nThe work so far."):
    return {"type": "user", "timestamp": "2026-11-11T10:00:01Z", "isCompactSummary": True,
            "message": {"role": "user", "content": text}}


def said(text, ts="2026-11-11T09:59:00Z"):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": text}]}}


def items(lines, rich=True):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.jsonl"
        f.write_text("".join(json.dumps(x) + "\n" for x in lines))
        with mock.patch.object(chats, "session_file", return_value=f):
            return chats.transcript("s", 50, live={}, rich=rich)[0]


class TheLine(unittest.TestCase):
    def test_same_figure_as_the_claude_app(self):
        # this session's own compaction: the Claude app said "saved 181.1k tokens"
        line = json.loads(chats.compacted_line({"trigger": "auto", "preTokens": 205577, "postTokens": 24512}))
        self.assertEqual(line["text"], "Compacted chat · saved 181.1k tokens")
        self.assertEqual((line["before"], line["after"], line["auto"]), (205577, 24512, True))

    def test_big_and_small(self):
        self.assertEqual(chats.k_tokens(1_260_000), "1.3M")
        self.assertEqual(chats.k_tokens(954_089), "954.1k")
        self.assertEqual(chats.k_tokens(800), "800")

    def test_an_estimate_says_about(self):
        line = json.loads(chats.compacted_line({"preTokens": 300000, "postTokens": 40000, "estimated": True}))
        self.assertEqual(line["text"], "Compacted chat · saved about 260.0k tokens")

    def test_sizes_missing_or_odd(self):
        self.assertIsNone(chats.compacted_line(None))
        self.assertIsNone(chats.compacted_line({}))
        for meta in ({"trigger": "manual"}, {"preTokens": 1000, "postTokens": 0}, {"preTokens": 100, "postTokens": 900},
                     {"preTokens": "x"}):
            got = chats.compacted_line(meta)
            if got is not None:
                self.assertEqual(json.loads(got)["text"], "Compacted chat")


class InTheChat(unittest.TestCase):
    def test_line_then_memory_card(self):
        got = items([said("Released."), boundary(205577, 24512), summary()])
        kinds = [w for w, _ in got]
        self.assertEqual(kinds, ["claude", "compacted", "memory"])
        self.assertEqual(json.loads(got[1][1])["text"], "Compacted chat · saved 181.1k tokens")
        self.assertEqual(got[2][1], "The work so far.")

    def test_each_compaction_its_own_figure(self):
        got = items([said("one"), boundary(800000, 25000), summary(), said("two", "2026-11-11T11:00:00Z"),
                     boundary(500000, 30000), summary()])
        lines = [json.loads(t)["text"] for w, t in got if w == "compacted"]
        self.assertEqual(lines, ["Compacted chat · saved 775.0k tokens", "Compacted chat · saved 470.0k tokens"])

    def test_no_boundary_no_line(self):
        # an older chat file with only the summary: the memory card, as before
        self.assertEqual([w for w, _ in items([said("hi"), summary()])], ["claude", "memory"])

    def test_a_boundary_without_summary_leaves_no_stray_line(self):
        got = items([said("hi"), boundary(205577, 24512), said("after", "2026-11-11T10:05:00Z")])
        self.assertNotIn("compacted", [w for w, _ in got])

    def test_attachments_between_are_fine(self):
        att = {"type": "attachment", "timestamp": "2026-11-11T10:00:00Z", "attachment": {"type": "x"}}
        got = items([said("hi"), boundary(205577, 24512), att, att, summary()])
        self.assertEqual([w for w, _ in got], ["claude", "compacted", "memory"])

    def test_plain_view_says_the_saving(self):
        got = items([said("hi"), boundary(205577, 24512), summary()], rich=False)
        self.assertIn(("step", "(the conversation was summarised here to make room, 181.1k tokens saved)"), got)


def codex_boundary(pre=None, trigger="auto"):
    meta = {"trigger": trigger, "estimated": True, "summary": False}
    if pre:
        meta["preTokens"] = pre
    return {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-11-11T10:00:00Z",
            "content": "Conversation compacted", "compactMetadata": meta}


def codex_after(post):
    return {"type": "system", "subtype": "compact_after", "timestamp": "2026-11-11T10:01:00Z", "postTokens": post}


class ChatGPTChats(unittest.TestCase):
    """Codex says neither its summary nor the size after; ai's copy of the chat (codex_agent.Mirror) has the size before
    on the boundary and the first real size after in its own row, maybe a job later."""

    def test_line_with_an_about_figure(self):
        got = items([said("one"), codex_boundary(300000), codex_after(40000), said("two", "2026-11-11T10:02:00Z")])
        self.assertEqual([w for w, _ in got], ["claude", "compacted", "claude"])
        line = json.loads(got[1][1])
        self.assertEqual(line["text"], "Compacted chat · saved about 260.0k tokens")
        self.assertTrue(line["estimated"])

    def test_no_memory_card(self):
        got = items([said("one"), codex_boundary(300000), codex_after(40000)])
        self.assertNotIn("memory", [w for w, _ in got])

    def test_size_after_not_yet(self):
        got = items([said("one"), codex_boundary(300000)])
        self.assertEqual(json.loads(got[-1][1])["text"], "Compacted chat")

    def test_size_after_a_job_later(self):
        # /compact, then his next message: the first real size comes in that job, after his words
        you = {"type": "user", "timestamp": "2026-11-11T11:00:00Z", "message": {"role": "user", "content": "carry on"}}
        got = items([said("one"), codex_boundary(300000, "manual"), you, codex_after(25000), said("ok", "2026-11-11T11:01:00Z")])
        self.assertEqual([w for w, _ in got], ["claude", "compacted", "you", "claude"])
        line = json.loads(got[1][1])
        self.assertEqual((line["text"], line["auto"]), ("Compacted chat · saved about 275.0k tokens", False))

    def test_tiny_chat_no_figure(self):
        got = items([said("one"), codex_boundary(14000), codex_after(14040)])
        self.assertEqual(json.loads(got[1][1])["text"], "Compacted chat")

    def test_size_before_unknown(self):
        got = items([said("one"), codex_boundary(None), codex_after(30000)])
        self.assertEqual(json.loads(got[1][1])["text"], "Compacted chat")

    def test_plain_view(self):
        got = items([said("one"), codex_boundary(300000), codex_after(40000)], rich=False)
        self.assertIn(("step", "(the conversation was compacted here to make room, about 260.0k tokens saved)"), got)


class TheMirrorWritesIt(unittest.TestCase):
    def mirror(self, d):
        import codex_agent
        with mock.patch.object(codex_agent, "MIRRORS", Path(d)), \
                mock.patch.object(codex_agent, "mirror_file", lambda t: Path(d) / f"{t}.jsonl"):
            return codex_agent.Mirror("t1", Path(d), "gpt-6")

    def test_rows_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            m = self.mirror(d)
            m.text("hello")
            m.end({"inputTokens": 300000, "cachedInputTokens": 250000, "outputTokens": 500})
            self.assertEqual(m.last_context(), 300500)
            m.compacted(m.last_context(), "manual")
            self.assertTrue(m.awaiting_size)
            again = self.mirror(d)  # the next job (/compact ended with no call after it)
            self.assertTrue(again.awaiting_size)
            again.compact_size(30000)
            self.assertFalse(self.mirror(d).awaiting_size)
            rows = [json.loads(l) for l in (Path(d) / "t1.jsonl").read_text().splitlines()]
            with mock.patch.object(chats, "session_file", return_value=Path(d) / "t1.jsonl"):
                got = chats.transcript("t1", 50, live={}, rich=True)[0]
            self.assertEqual(json.loads([t for w, t in got if w == "compacted"][0])["text"],
                             "Compacted chat · saved about 270.5k tokens")
            self.assertEqual([r.get("parentUuid") for r in rows[1:]], [r["uuid"] for r in rows[:-1]])  # one chain

    def test_zero_usage_end_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            m = self.mirror(d)
            m.end({"inputTokens": 120000, "outputTokens": 100})
            m.end({})  # the /compact turn's own end: nothing used
            self.assertEqual(m.last_context(), 120100)


class TheRunner(unittest.TestCase):
    SRC = (Path(__file__).resolve().parent.parent / "codex_agent.py").read_text()

    def test_compact_goes_to_codex(self):
        self.assertIn('"thread/compact/start"', self.SRC)
        self.assertRegex(self.SRC, r'"compact_cmd": bool\(re\.match\(r"\\s\*/compact\\b"')

    def test_compaction_written(self):
        self.assertIn("mirror.compacted(st.pop(\"compact_before\", None)", self.SRC)
        self.assertIn("mirror.compact_size(", self.SRC)


class OnThePage(unittest.TestCase):
    def test_drawn(self):
        self.assertIn('if (who === "compacted") return compactedHtml(text, a);', PAGE)
        self.assertRegex(PAGE, r"function compactedHtml\(text, a\)\{")
        self.assertRegex(PAGE, r"\.compacted\{[^}]*color:var\(--faint\)")


if __name__ == "__main__":
    unittest.main()
