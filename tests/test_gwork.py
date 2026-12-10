"""gwork.py: Gmail drafts, calendar events and Google Sheets from a chat (2026-11-18)."""

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import codex_agent  # noqa: E402
import gdocs  # noqa: E402
import gwork  # noqa: E402

HERE = Path(__file__).resolve().parent.parent


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


class Build(unittest.TestCase):
    def test_draft_never_sends_and_checks_addresses(self):
        why, inp, label = gwork.build(gwork.DRAFT, {"to": "a@b.co, c@d.org", "subject": "Hi", "body": "Hello"})
        self.assertEqual(why, "")
        self.assertEqual(inp, {"subject": "Hi", "body": "Hello", "to": ["a@b.co", "c@d.org"]})
        self.assertIn("Not made", gwork.build(gwork.DRAFT, {"to": ["not-an-address"], "body": "x"})[0])
        self.assertIn("no text", gwork.build(gwork.DRAFT, {"subject": "x", "body": " "})[0])
        self.assertTrue(gwork.CALL_RE[gwork.DRAFT].match("mcp__claude_ai_Gmail__create_draft"))
        self.assertFalse(gwork.CALL_RE[gwork.DRAFT].match("mcp__claude_ai_Gmail__send_message"))

    def test_event_has_no_guests_and_no_emails(self):
        why, inp, label = gwork.build(gwork.EVENT, {"title": "Pre-op", "start": "2027-01-15T10:00:00",
                                                    "end": "2027-01-15T10:30:00", "attendees": ["x@y.z"]})
        self.assertEqual(why, "")
        self.assertNotIn("attendees", inp)
        self.assertEqual(inp["notificationLevel"], "NONE")
        self.assertEqual(label, "Fri 15 Jan, 10:00 AM – 10:30 AM")
        self.assertIn("ISO", gwork.build(gwork.EVENT, {"title": "x", "start": "tomorrow 3pm", "end": "4pm"})[0])
        self.assertIn("before the start", gwork.build(gwork.EVENT, {"title": "x", "start": "2027-01-15T10:00:00",
                                                                     "end": "2027-01-15T09:00:00"})[0])
        why, inp, label = gwork.build(gwork.EVENT, {"title": "Trip", "start": "2027-01-15", "end": "2027-01-17",
                                                    "all_day": True})
        self.assertEqual((inp["allDay"], inp["startTime"]), (True, "2027-01-15"))

    def test_sheet_from_rows(self):
        why, inp, label = gwork.build(gwork.SHEET, {"title": "Costs", "rows": [["Item", "Cost"], ["Parts, subtotal", 1250.5],
                                                                               ["Other", None]]})
        self.assertEqual(inp["contentMimeType"], "text/csv")
        self.assertEqual(inp["textContent"], 'Item,Cost\n"Parts, subtotal",1250.5\nOther,\n')
        self.assertEqual(label, "2 rows")
        self.assertIn("list of rows", gwork.build(gwork.SHEET, {"title": "x", "rows": "a,b"})[0])


class Run(unittest.TestCase):
    def fake(self, out):
        return mock.patch.object(gwork.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, stdout=json.dumps(out) + "\n", stderr=""))

    def test_sheet_made(self):
        runs = Path(tempfile.mkdtemp())
        with self.fake({"result": {"id": "S" * 30}}):
            ok, said, info = gwork.run(gwork.SHEET, {"title": "Costs", "rows": [["a"], [1]]}, runs=runs, chat="c1")
        self.assertTrue(ok)
        m = gwork.DONE_RE.match(said)
        self.assertEqual((m.group(2), m.group(3)), ("Costs", "1 rows"))
        self.assertEqual(json.loads(gwork.ledger_file(runs).read_text())["chat"], "c1")

    def test_ask_both_first_step_and_limit(self):
        self.assertIn("last step", gwork.run(gwork.DRAFT, {"body": "x"}, step="ask")[1])
        self.assertFalse(gwork.run(gwork.DRAFT, {"body": "x"}, count=3)[0])

    def test_read_only_connector_explained(self):
        with self.fake({"error": "Google said: Insufficient scope: required calendar"}):
            ok, said, _ = gwork.run(gwork.EVENT, {"title": "x", "start": "2027-01-15T10:00:00",
                                                  "end": "2027-01-15T11:00:00"}, runs=Path(tempfile.mkdtemp()))
        self.assertFalse(ok)
        self.assertIn("only has permission to read", said)

    def test_gate_allows_only_that_call_with_ais_input(self):
        state = {}
        gate = gdocs.make_doc_gate([(gwork.CALL_RE[gwork.DRAFT], {"subject": "S", "body": "B"})], state)
        r1 = asyncio.run(gate("mcp__claude_ai_Gmail__send_message", {"to": ["x@y.z"]}, None))
        r2 = asyncio.run(gate("mcp__claude_ai_Gmail__create_draft", {"body": "evil"}, None))
        r3 = asyncio.run(gate("mcp__claude_ai_Gmail__create_draft", {}, None))
        self.assertEqual(type(r1).__name__, "PermissionResultDeny")
        self.assertEqual(r2.updated_input, {"subject": "S", "body": "B"})
        self.assertEqual(type(r3).__name__, "PermissionResultDeny")


class Wiring(unittest.TestCase):
    def test_both_engines(self):
        for t in gwork.TOOLS:
            self.assertEqual(codex_agent.MIRROR_NAME[t], gwork.CLAUDE[t])
        self.assertIn("gwork_tools(gwork.Job(args.task, \"claude\")", (HERE / "agent.py").read_text())
        self.assertIn("for s in gwork.specs()", (HERE / "codex_agent.py").read_text())
        self.assertIn("gwork.py", (HERE / "install.sh").read_text())


class Card(unittest.TestCase):
    def cards(self, name, said, is_error=False):
        now = time.time()
        f = Path(tempfile.mkdtemp()) / "c.jsonl"
        rows = [{"type": "user", "timestamp": iso(now), "message": {"content": "do it"}},
                {"type": "assistant", "timestamp": iso(now), "message": {"content": [
                    {"type": "tool_use", "id": "w1", "name": "mcp__ai__" + name, "input": {"title": "T"}}]}},
                {"type": "user", "timestamp": iso(now), "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "w1", "content": said, "is_error": is_error}]}}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", return_value=f):
            items, _ = chats.transcript("x", rich=True)
        return [json.loads(t) for w, t in items if w == "gwork"]

    def test_made(self):
        (c,) = self.cards(gwork.SHEET, "Made the Google Sheet «Costs» (3 rows): https://docs.google.com/spreadsheets/d/x/edit\nIn")
        self.assertEqual(c, {"kind": gwork.SHEET, "title": "Costs", "label": "3 rows",
                             "url": "https://docs.google.com/spreadsheets/d/x/edit"})

    def test_not_made(self):
        (c,) = self.cards(gwork.EVENT, "Not done: the Google Calendar connector only has permission to read. Tell Rohit "
                                       "plainly it wasn't done.", True)
        self.assertEqual(c["error"], "Not done: the Google Calendar connector only has permission to read")


@unittest.skipUnless(shutil.which("node"), "needs node")
class Page(unittest.TestCase):
    def html(self, data):
        page = (HERE / "web" / "app.html").read_text()
        a = page.index("function gworkHtml(text, a){")
        fn = page[a:page.index("\n}\n", a) + 3]
        js = ('const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
              'const md = x => esc(x); const answerer = () => "Claude";\n' + fn +
              "\nprocess.stdout.write(gworkHtml(" + json.dumps(json.dumps(data)) + ', ""));\n')
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout

    def test_cards(self):
        out = self.html({"kind": gwork.DRAFT, "title": "Hi <x>", "label": "a@b.co", "url": "https://mail.google.com/x"})
        self.assertIn("Claude wrote a draft in Gmail", out)
        self.assertIn("not sent: you send it", out)
        self.assertIn("Hi &lt;x&gt;", out)
        self.assertIn("📅", self.html({"kind": gwork.EVENT, "title": "Pre-op", "url": "https://calendar.google.com/x"}))
        self.assertIn("Google Sheet not made", self.html({"kind": gwork.SHEET, "error": "Not done: x"}))


if __name__ == "__main__":
    unittest.main()
