"""create_google_doc (gdocs.py): a chat makes a Google Doc in Rohit's Drive when he asks (2026-11-18: "Can I ask them
to create a Google doc on write questions in there combined", "Build it into AI let's do it proper way").
CASES.md, "Google Docs". The real Drive call is tested by real runs, not here.
Run: .venv/bin/python -m unittest tests.test_gdocs -v   (from the claude-agent folder)"""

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
import team  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
DOC_ID = "1frYj09CWrg4GjdQZKDfs2gIYlU36MGJzBDHNW53Ok98"


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


_REAL = mock.patch.object(gdocs, "_run_child_once",
                          side_effect=lambda req, timeout: {"title": "Stand-in", "mime": gdocs.GDOC_MIME})


def setUpModule():  # never a real Claude run on his plan from a test (2026-11-21 review: one ran on every suite run)
    _REAL.start()


def tearDownModule():
    _REAL.stop()


class Checks(unittest.TestCase):
    def test_refusals(self):
        self.assertIn("give the doc a title", gdocs.check(" ", "x"))
        self.assertIn("no text", gdocs.check("T", "  "))
        self.assertIn("the limit is 300,000", gdocs.check("T", "x" * 300_001))
        self.assertIn("made 3 docs already", gdocs.check("T", "x", count=3))
        self.assertIn("last step", gdocs.check("T", "x", step="ask"))
        self.assertEqual(gdocs.check("T", "x", count=2), "")

    def test_ask_both_step(self):
        start = team.ASK_START.format(owner="Rohit", partner="ChatGPT") if "{owner}" in team.ASK_START else team.ASK_START
        self.assertTrue(team.ASK_START_RE.match(start), "ASK_START_RE should match ASK_START")
        self.assertEqual(gdocs.step_of(start + "\n\nmake a google doc"), "ask")
        self.assertEqual(gdocs.step_of("make a google doc"), "")
        merge = team.ASK_MERGE_RE.pattern
        self.assertTrue(merge)
        last = "\n(From ai: Ask both, last step. Above are x. Don't change any files.)"
        self.assertTrue(team.ASK_MERGE_RE.search(last))
        self.assertEqual(gdocs.step_of(start + last), "")

    def test_title_cleaned(self):
        self.assertEqual(gdocs.clean_title("  Questions\n for   the surgeon "), "Questions for the surgeon")
        self.assertEqual(len(gdocs.clean_title("x" * 400)), gdocs.MAX_TITLE)


class Create(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def run_with(self, stdout="", exc=None, **kw):
        def fake(cmd, **k):
            self.cmd, self.env, self.req = cmd, k["env"], json.loads(Path(cmd[-1]).read_text())
            if exc:
                raise exc
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        with mock.patch.object(gdocs.subprocess, "run", side_effect=fake):
            return gdocs.create("Questions for the surgeon", "# Q\n\n1. Is it definite?", "c1", "claude", self.runs, **kw)

    def test_made(self):
        ok, text, info = self.run_with(json.dumps({"id": DOC_ID}) + "\n")
        self.assertTrue(ok)
        self.assertEqual(info["url"], f"https://docs.google.com/document/d/{DOC_ID}/edit")
        got = gdocs.MADE_RE.match(text)
        self.assertEqual(got.groups(), ("Questions for the surgeon", info["url"]))
        self.assertEqual(self.req, {"title": "Questions for the surgeon", "text": "# Q\n\n1. Is it definite?"})
        self.assertEqual(self.cmd[-2], "_create")
        (rec,) = gdocs.made(self.runs)
        self.assertEqual((rec["title"], rec["chat"], rec["engine"], rec["id"]), ("Questions for the surgeon", "c1", "claude", DOC_ID))

    def test_small_run_uses_the_sign_in_with_connectors_on(self):
        with mock.patch.dict(gdocs.os.environ, {"ANTHROPIC_API_KEY": "sk-ant-x", "CLAUDECODE": "1",
                                                "ENABLE_CLAUDEAI_MCP_SERVERS": "false", "USE_STAGING_OAUTH": "1"}):
            self.run_with(json.dumps({"id": DOC_ID}))
        self.assertNotIn("ANTHROPIC_API_KEY", self.env)
        self.assertNotIn("CLAUDECODE", self.env)
        self.assertNotIn("USE_STAGING_OAUTH", self.env)
        self.assertEqual(self.env["ENABLE_CLAUDEAI_MCP_SERVERS"], "true")

    def test_not_reached(self):
        ok, text, info = self.run_with(json.dumps({"error": "the Google Drive connector wasn't reached"}))
        self.assertFalse(ok)
        self.assertTrue(text.startswith("Not made: the Google Drive connector wasn't reached"))
        self.assertIn("Tell Rohit plainly", text)
        self.assertEqual((info, gdocs.made(self.runs)), ({}, []))

    def test_garbled_or_silent(self):
        ok, text, _ = self.run_with("")
        self.assertFalse(ok)
        self.assertTrue(text.startswith("Not made:"))

    def test_timeout(self):
        ok, text, _ = self.run_with(exc=subprocess.TimeoutExpired("x", 180))
        self.assertFalse(ok)
        self.assertIn("didn't answer within 180 s", text)

    def test_refused_before_any_call(self):
        with mock.patch.object(gdocs.subprocess, "run") as run:
            ok, text, _ = gdocs.create("T", "x", runs=self.runs, step="ask")
        run.assert_not_called()
        self.assertFalse(ok)

    def test_a_run_stops_after_three(self):
        job = gdocs.Job("make docs", "chatgpt")
        with mock.patch.object(gdocs.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, json.dumps({"id": DOC_ID}), "")), \
                mock.patch.object(gdocs, "runs_dir", return_value=self.runs):
            got = [asyncio.run(job.call({"title": f"D{i}", "text": "x"}, "c1"))[0] for i in range(4)]
        self.assertEqual(got, [True, True, True, False])


class Gate(unittest.TestCase):
    """The small run may only create one doc, with ai's own title and text."""

    def decide(self, gate, name, inp=None):
        return asyncio.run(gate(name, inp or {}, None))

    def test_only_one_create_with_ais_input(self):
        state: dict = {}
        gate = gdocs.make_gate("Questions", "# ai's text", state)
        got = self.decide(gate, "mcp__claude_ai_Google_Drive__create_file", {"title": "other", "textContent": "junk"})
        self.assertEqual(got.behavior, "allow")
        self.assertEqual(got.updated_input, {"title": "Questions", "textContent": "# ai's text",
                                             "contentMimeType": "text/markdown"})
        self.assertEqual(self.decide(gate, "mcp__claude_ai_Google_Drive__create_file").behavior, "deny")  # a second

    def test_everything_else_refused(self):
        gate = gdocs.make_gate("T", "x", {})
        for name in ("mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Google_Drive__share_file",
                     "mcp__claude_ai_Google_Drive__trash_file", "mcp__claude_ai_Google_Drive__update_file",
                     "mcp__claude_ai_Google_Drive__read_file_content", "mcp__claude_ai_Google_Calendar__create_event",
                     "Bash", "Write", "mcp__evil__create_file"):
            self.assertEqual(self.decide(gate, name).behavior, "deny", name)


class DriveReady(unittest.TestCase):
    """The small run waits for Drive to connect before its model starts (2026-11-18, a real job: Drive was still
    "pending" at the first turn, so the model had no create_file), and switches every other connector off."""

    class Client:
        def __init__(self, drive_states):
            self.states, self.off = list(drive_states), []

        async def get_mcp_status(self):
            st = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return {"mcpServers": [{"name": "claude.ai Gmail", "status": "pending"},
                                   {"name": "claude.ai Google Calendar", "status": "connected"},
                                   {"name": "claude.ai Postman", "status": "needs-auth"},
                                   {"name": gdocs.DRIVE, "status": st}]}

        async def toggle_mcp_server(self, name, on):
            self.off.append((name, on))

    def ready(self, states, wait=5):
        c = self.Client(states)
        with mock.patch.object(gdocs.asyncio, "sleep", side_effect=lambda _: asyncio.sleep(0)):
            return asyncio.run(gdocs._drive_ready(c, wait)), c

    def test_waits_for_connected(self):
        why, c = self.ready(["pending", "pending", "connected"])
        self.assertEqual(why, "")
        self.assertEqual(sorted(c.off), [("claude.ai Gmail", False), ("claude.ai Google Calendar", False)])

    def test_needs_sign_in(self):
        why, _ = self.ready(["needs-auth"])
        self.assertIn("needs signing in again", why)

    def test_never_connects(self):
        why, _ = self.ready(["pending"], wait=0.05)
        self.assertIn("didn't connect within", why)

    def test_job_settings_left_out(self):
        with mock.patch.dict(gdocs.os.environ, {"MCP_CONNECTION_NONBLOCKING": "true", "MCP_SERVER_CONNECTION_BATCH_SIZE": "8"}):
            env = gdocs.child_env()
        self.assertFalse([k for k in env if k.startswith("MCP_")])


class Wiring(unittest.TestCase):
    def test_both_engines_offer_it(self):
        self.assertIn(gdocs.TOOL, [t["name"] for t in codex_agent.tool_specs(False)])
        self.assertIn(gdocs.TOOL, [t["name"] for t in codex_agent.tool_specs(True, True)])
        self.assertEqual(codex_agent.MIRROR_NAME[gdocs.TOOL], gdocs.CLAUDE_TOOL)
        src = (HERE / "agent.py").read_text()
        self.assertIn("moving.append(gdoc_tool(gdocs.Job(args.task, \"claude\"), me_key, out))", src)
        self.assertIn("HISTORY_TOOLS + [gdocs.CLAUDE_TOOL", src)  # allowed without a prompt

    def test_old_chatgpt_conversations_are_told(self):
        src = (HERE / "codex_agent.py").read_text()
        self.assertIn("if resume and not (tools_then is not None and gwork.SHEET in tools_then):", src)
        self.assertIn("can't make it in this chat", gdocs.NO_TOOL_NOTE)

    def test_only_when_he_asks(self):
        self.assertIn("Only when he asks for a Google Doc", gdocs.DESCRIPTION)
        self.assertIn("never on your own idea", gdocs.DESCRIPTION)


class Card(unittest.TestCase):
    def transcript(self, said, is_error=False, name="mcp__ai__create_google_doc"):
        now = time.time()
        f = Path(tempfile.mkdtemp()) / "c.jsonl"
        rows = [{"type": "user", "timestamp": iso(now), "message": {"content": "make a google doc of the questions"}},
                {"type": "assistant", "timestamp": iso(now), "message": {"content": [
                    {"type": "tool_use", "id": "g1", "name": name, "input": {"title": "Questions", "text": "# Q"}}]}},
                {"type": "user", "timestamp": iso(now), "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "g1", "content": said, "is_error": is_error}]}}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", return_value=f):
            items, _ = chats.transcript("x", rich=True)
        return [json.loads(t) for w, t in items if w == "gdoc"]

    def test_made(self):
        info = {"url": f"https://docs.google.com/document/d/{DOC_ID}/edit"}
        self.assertEqual(self.transcript(gdocs.answer("Questions", info)), [{"title": "Questions", "url": info["url"]}])

    def test_chatgpt_mirror_name(self):  # a ChatGPT chat's mirror names it create_google_doc alone
        info = {"url": f"https://docs.google.com/document/d/{DOC_ID}/edit"}
        self.assertEqual(len(self.transcript(gdocs.answer("Questions", info), name="create_google_doc")), 1)

    def test_not_made(self):
        (card,) = self.transcript("Not made: Google Drive didn't answer within 180 s. Tell Rohit plainly it wasn't made; "
                                  "don't retry more than once.", is_error=True)
        self.assertEqual(card, {"title": "Questions", "error": "Not made: Google Drive didn't answer within 180 s"})


# --- edit_google_doc (2026-11-18: "Is doc updated?" -> it couldn't; "you did to create but not to edit") -------------

class Markdown(unittest.TestCase):
    def test_blocks(self):
        b = gdocs.blocks("# T\n\nline one\nline two\n\n1. a\n   - b\n2. c\n\n| H | I |\n|---|---|\n| 1 | 2 |\n\n```\nx = 1\n```\n")
        self.assertEqual([x["kind"] for x in b], ["h", "p", "li", "li", "li", "table", "code"])
        self.assertEqual(b[1]["text"], "line one line two")
        self.assertEqual([(x["ordered"], x["level"]) for x in b[2:5]], [(True, 0), (False, 1), (True, 0)])
        self.assertEqual(b[5]["rows"], [["H", "I"], ["1", "2"]])

    def test_inline_spans_count_utf16(self):
        plain, spans = gdocs.inline("📄 **bold** and [link](https://x.y) \\*not italic\\*")
        self.assertEqual(plain, "📄 bold and link *not italic*")
        self.assertIn((3, 7, "bold", ""), spans)   # 📄 is 2 UTF-16 units, then a space
        self.assertIn((12, 16, "link", "https://x.y"), spans)
        self.assertFalse([s for s in spans if s[2] == "italic"])

    def test_drive_read_escapes_come_back_plain(self):
        self.assertEqual(gdocs.inline("1\\. Costs \\& fees")[0], "1. Costs \\& fees".replace("\\&", "\\&"))


class CleanRead(unittest.TestCase):
    def test_drive_doubled_bold_marks_collapsed(self):  # seen on a real doc whose text had no asterisks
        self.assertEqual(gdocs.clean_read("1.  **\\*\\*Why?\\*\\***\n2.  a \\* b <comment_start id=\"1\">c<comment_end id=\"1\">"),
                         "1.  **Why?**\n2.  a \\* b c")


class Changes(unittest.TestCase):
    def test_lines_added_and_removed(self):
        b = "# T\n1.  one\n2.  **two**\n| A | B |\n| :- | :- |\n| x | y |"
        a = "# T\n1.  one\n2.  **two, longer**\n3.  three\n| A | B |\n| :- | :- |\n| x | z |"
        self.assertEqual(gdocs.changes(b, a), (["two, longer", "three", "x · z"], ["two", "x · y"]))

    def test_capped(self):
        added, _ = gdocs.changes("", "\n".join(f"line {i}" for i in range(15)), cap=10)
        self.assertEqual(len(added), 11)
        self.assertEqual(added[-1], "…and 5 more")


class Rewrite(unittest.TestCase):
    def test_replaces_the_body_then_writes(self):
        r = gdocs.rewrite_requests("# T\n\nHello **you**", 40)
        self.assertEqual(r[0], {"deleteContentRange": {"range": {"startIndex": 1, "endIndex": 39}}})
        ins = [x["insertText"] for x in r if "insertText" in x]
        self.assertEqual(ins, [{"location": {"index": 1}, "text": "T\nHello you"}])
        self.assertIn({"updateParagraphStyle": {"range": {"startIndex": 1, "endIndex": 3}, "paragraphStyle": {
            "namedStyleType": "HEADING_1"}, "fields": "namedStyleType"}}, r)
        self.assertIn({"updateTextStyle": {"range": {"startIndex": 9, "endIndex": 12}, "textStyle": {"bold": True},
                                           "fields": "bold"}}, r)

    def test_empty_doc_has_nothing_to_delete(self):
        self.assertNotIn("deleteContentRange", gdocs.rewrite_requests("x", 2)[0])

    def test_table_cells_at_googles_positions(self):
        # measured on live Google Docs (2026-11-18, and the google-workspace skill): a table inserted at i, cell (r, c)
        # text at i + 4 + r(2C+1) + 2c, filled last cell first
        r = gdocs.rewrite_requests("a\n\n| H | I |\n|---|---|\n| 1 | 2 |\n\nafter", 2)
        t = next(x["insertTable"] for x in r if "insertTable" in x)
        self.assertEqual(t, {"rows": 2, "columns": 2, "location": {"index": 2}})
        cells = [x["insertText"] for x in r if "insertText" in x][1:5]
        self.assertEqual([(c["location"]["index"], c["text"]) for c in cells], [(13, "2"), (11, "1"), (8, "I"), (6, "H")])
        last = [x["insertText"] for x in r if "insertText" in x][-1]
        self.assertEqual(last, {"location": {"index": 2 + 3 + 2 * 5 + 4 + 1}, "text": "after"})  # after a blank line

    def test_a_bullet_under_a_numbered_item_stays_a_bullet(self):
        r = gdocs.rewrite_requests("1. a\n   - b\n2. c", 2)  # "a\n\tb\nc" at 1: b is [3, 6) before its tab goes
        tail = r[-4:]
        self.assertEqual(tail[0]["createParagraphBullets"]["bulletPreset"], "NUMBERED_DECIMAL_ALPHA_ROMAN")
        self.assertEqual(tail[1], {"deleteParagraphBullets": {"range": {"startIndex": 3, "endIndex": 5}}})
        self.assertEqual(tail[2]["createParagraphBullets"]["bulletPreset"], "BULLET_DISC_CIRCLE_SQUARE")
        self.assertEqual(tail[3]["updateParagraphStyle"]["paragraphStyle"]["indentStart"]["magnitude"], 72)

    def test_blank_line_after_a_table(self):
        r = gdocs.rewrite_requests("| H |\n|---|\n| 1 |\n\nafter", 2)
        ins = [x["insertText"]["text"] for x in r if "insertText" in x]
        self.assertEqual(ins[-2:], ["\n", "after"])

    def test_bullets_last_and_last_list_first(self):
        r = gdocs.rewrite_requests("- a\n- b\n\npara\n\n1. c\n   - d", 2)
        bullets = [x["createParagraphBullets"] for x in r if "createParagraphBullets" in x]
        # the last list first (its nested bullet right after it), then the first list
        self.assertEqual([b["bulletPreset"] for b in bullets],
                         ["NUMBERED_DECIMAL_ALPHA_ROMAN", "BULLET_DISC_CIRCLE_SQUARE", "BULLET_DISC_CIRCLE_SQUARE"])
        self.assertIn("createParagraphBullets", r[-1])
        self.assertIn("\td", [x["insertText"]["text"] for x in r if "insertText" in x][0])  # tab = nesting level

    def test_doc_shape(self):
        doc = {"revisionId": "r", "tabs": [{"documentTab": {"body": {"content": [{"endIndex": 1}, {"endIndex": 30}]}}}]}
        self.assertEqual(gdocs.doc_shape(doc), (1, 30, ""))
        doc["tabs"].append({"documentTab": {}})
        self.assertIn("more than one tab", gdocs.doc_shape(doc)[2])


class Edit(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        url = f"https://docs.google.com/document/d/{DOC_ID}/edit"
        gdocs.ledger_file(self.runs).write_text(json.dumps({"id": DOC_ID, "url": url, "title": "Questions"}) + "\n")
        self.url = url

    def test_only_docs_ai_made(self):
        ok, said, _ = gdocs.edit("https://docs.google.com/document/d/" + "Z" * 44 + "/edit", None, None, runs=self.runs)
        self.assertFalse(ok)
        self.assertIn("ai changes Google Docs it made, or his own after he allows it", said)

    def test_his_own_doc_waits_for_allow(self):
        other = "https://docs.google.com/document/d/" + "Z" * 44 + "/edit"
        with mock.patch.object(gdocs, "_run_child", return_value={"title": "Packing", "mime": gdocs.GDOC_MIME}) as rc:
            ok, said, info = gdocs.edit(other, None, None, runs=self.runs, chat="c1")
        self.assertEqual(rc.call_args[0][0]["op"], "meta")
        self.assertFalse(ok)
        m = gdocs.ASKED_RE.match(said)
        self.assertEqual(m.group(1), "Packing")
        ask = m.group(3)
        self.assertEqual(gdocs.ask_status(ask, self.runs), "asked")
        ok, said, _ = gdocs.edit(other, None, None, runs=self.runs, chat="c1")  # not asked twice
        self.assertIn("hasn't answered", said)
        ok, said, _ = gdocs.edit(other, None, None, runs=self.runs, chat="c2")  # another chat: its own card
        self.assertFalse(ok)
        self.assertEqual(gdocs.decide(ask, "allow", self.runs)["ask"]["status"], "allowed")
        with mock.patch.object(gdocs, "_run_child", return_value={"revision": "r9", "markdown": "x"}):
            ok, said, _ = gdocs.edit(other, None, None, runs=self.runs, chat="c1")
        self.assertTrue(ok)
        self.assertIn('revision "r9"', said)

    def test_declined_is_left_alone(self):
        other = "https://docs.google.com/document/d/" + "Y" * 44 + "/edit"
        with mock.patch.object(gdocs, "_run_child", return_value={"title": "T", "mime": gdocs.GDOC_MIME}):
            _, said, _ = gdocs.edit(other, None, None, runs=self.runs, chat="c1")
        gdocs.decide(gdocs.ASKED_RE.match(said).group(3), "decline", self.runs)
        ok, said, _ = gdocs.edit(other, "r", "# x", runs=self.runs, chat="c1")
        self.assertFalse(ok)
        self.assertIn("Leave that doc alone", said)

    def test_not_a_google_doc(self):
        other = "https://docs.google.com/document/d/" + "X" * 44 + "/edit"
        with mock.patch.object(gdocs, "_run_child", return_value={"title": "T", "mime": "application/pdf"}):
            ok, said, _ = gdocs.edit(other, None, None, runs=self.runs, chat="c1")
        self.assertIn("isn't a Google Doc", said)

    def test_pictures_are_never_rewritten_away(self):
        doc = {"revisionId": "r", "body": {"content": [{"endIndex": 1}, {"endIndex": 9, "paragraph": {
            "elements": [{"textRun": {}}, {"inlineObjectElement": {}}]}}]}}
        self.assertIn("pictures", gdocs.doc_shape(doc)[2])

    def test_not_in_ask_boths_first_step(self):
        ok, said, _ = gdocs.edit(self.url, "r1", "# new", runs=self.runs, step="ask")
        self.assertFalse(ok)
        self.assertIn("last step", said)

    def test_read_gives_text_and_revision(self):
        with mock.patch.object(gdocs, "_run_child", return_value={"revision": "r1", "markdown": "# Q\n1. a"}) as rc:
            ok, said, info = gdocs.edit(self.url, None, None, runs=self.runs)
        self.assertTrue(ok)
        self.assertEqual(rc.call_args[0][0], {"op": "read", "id": DOC_ID})
        self.assertIn('revision "r1"', said)
        self.assertIn("# Q\n1. a", said)
        self.assertNotIn("updated", info)

    def test_text_without_revision_only_reads(self):
        with mock.patch.object(gdocs, "_run_child", return_value={"revision": "r1", "markdown": "x"}) as rc:
            ok, said, _ = gdocs.edit(self.url, "", "# new", runs=self.runs)
        self.assertEqual(rc.call_args[0][0]["op"], "read")
        self.assertIn("nothing was changed", said)

    def test_write_updates_same_link(self):
        with mock.patch.object(gdocs, "_run_child", return_value={"ok": True, "missing": []}) as rc:
            ok, said, info = gdocs.edit(self.url, "r1", "# new", runs=self.runs, chat="c1")
        self.assertEqual(rc.call_args[0][0], {"op": "write", "id": DOC_ID, "revision": "r1", "text": "# new"})
        self.assertTrue(ok and info["updated"])
        self.assertRegex(said, gdocs.UPDATED_RE)
        self.assertEqual(gdocs.made(self.runs)[-1]["edit"], True)

    def test_changed_meanwhile_is_not_overwritten(self):
        with mock.patch.object(gdocs, "_run_child", return_value={"error": "the doc changed since you read it"}):
            ok, said, _ = gdocs.edit(self.url, "r1", "# new", runs=self.runs)
        self.assertFalse(ok)
        self.assertTrue(said.startswith("Not changed: the doc changed since you read it"))

    def test_a_run_stops_after_three_changes(self):
        job = gdocs.EditJob("", "claude")
        job.count = 3
        with mock.patch.object(gdocs, "ours", return_value={"title": "Q"}):
            ok, said, _ = asyncio.run(job.call({"doc": self.url, "revision": "r", "text": "x"}, ""))
        self.assertFalse(ok)


class DocGate(unittest.TestCase):
    def run_gate(self, steps, calls, state=None):
        state = state if state is not None else {}
        gate = gdocs.make_doc_gate(steps, state)
        return [asyncio.run(gate(n, {"documentId": "evil"}, None)) for n in calls], state

    def test_in_order_with_ais_input(self):
        steps = [(gdocs.READ_DOC_RE, {"documentId": DOC_ID}), (gdocs.READ_FILE_RE, {"fileId": DOC_ID})]
        res, _ = self.run_gate(steps, ["mcp__claude_ai_Google_Drive__read_file_content",
                                       "mcp__claude_ai_Google_Docs__read_doc",
                                       "mcp__claude_ai_Google_Drive__trash_file",
                                       "mcp__claude_ai_Google_Drive__read_file_content",
                                       "mcp__claude_ai_Google_Docs__read_doc"])
        self.assertEqual([type(r).__name__ for r in res],
                         ["PermissionResultDeny", "PermissionResultAllow", "PermissionResultDeny",
                          "PermissionResultAllow", "PermissionResultDeny"])
        self.assertEqual(res[1].updated_input, {"documentId": DOC_ID})

    def test_update_built_from_the_read(self):
        state = {"ready": 0, "results": {0: "x"}}
        steps = [(gdocs.READ_DOC_RE, {}), (gdocs.UPDATE_DOC_RE, lambda st: {"documentId": DOC_ID, "requests": [1]})]
        state["step"] = 1
        res, _ = self.run_gate(steps, ["mcp__claude_ai_Google_Docs__update_doc"], state)
        self.assertEqual(res[0].updated_input, {"documentId": DOC_ID, "requests": [1]})

    def test_update_refused_when_input_says_why(self):
        state = {"ready": 0, "step": 1}
        steps = [(gdocs.READ_DOC_RE, {}), (gdocs.UPDATE_DOC_RE, lambda st: "the doc changed")]
        res, st = self.run_gate(steps, ["mcp__claude_ai_Google_Docs__update_doc"], state)
        self.assertEqual(type(res[0]).__name__, "PermissionResultDeny")
        self.assertEqual(st["error"], "the doc changed")


class EditWiring(unittest.TestCase):
    def test_both_engines_offer_it(self):
        self.assertEqual(codex_agent.MIRROR_NAME[gdocs.EDIT_TOOL], gdocs.CLAUDE_EDIT_TOOL)
        src = (HERE / "agent.py").read_text()
        self.assertIn("gdoc_edit_tool(gdocs.EditJob(args.task, \"claude\")", src)
        self.assertIn("gdocs.CLAUDE_EDIT_TOOL]", src)
        self.assertIn("gdocs.EDIT_TOOL, \"description\": gdocs.EDIT_DESCRIPTION", (HERE / "codex_agent.py").read_text())

    def test_create_points_to_edit(self):
        self.assertIn("edit_google_doc", gdocs.DESCRIPTION)
        self.assertIn("edit_google_doc", team.ASK_RULES)


class EditCard(Card):
    def edit_transcript(self, said, text="# new", is_error=False):
        now = time.time()
        f = Path(tempfile.mkdtemp()) / "c.jsonl"
        inp = {"doc": DOC_ID} if text is None else {"doc": DOC_ID, "revision": "r", "text": text}
        rows = [{"type": "user", "timestamp": iso(now), "message": {"content": "update the doc"}},
                {"type": "assistant", "timestamp": iso(now), "message": {"content": [
                    {"type": "tool_use", "id": "e1", "name": "mcp__ai__edit_google_doc", "input": inp}]}},
                {"type": "user", "timestamp": iso(now), "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "e1", "content": said, "is_error": is_error}]}}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", return_value=f):
            items, _ = chats.transcript("x", rich=True)
        return [json.loads(t) for w, t in items if w == "gdoc"]

    def test_updated(self):
        url = f"https://docs.google.com/document/d/{DOC_ID}/edit"
        (card,) = self.edit_transcript(f"Updated the Google Doc «Questions»: {url}\nSame doc, same link.\n"
                                       "What changed:\n+ new line\n− old line")
        self.assertEqual(card, {"title": "Questions", "url": url, "updated": True, "added": ["new line"],
                                "removed": ["old line"]})

    def test_a_read_shows_no_card(self):
        self.assertEqual(self.edit_transcript("The doc «Questions» as it is now", text=None), [])

    def test_not_changed(self):
        (card,) = self.edit_transcript("Not changed: the doc changed since you read it. Tell Rohit plainly.", is_error=True)
        self.assertEqual(card["error"], "Not changed: the doc changed since you read it")


@unittest.skipUnless(shutil.which("node"), "needs node")
class Page(unittest.TestCase):
    def html(self, data):
        page = (HERE / "web" / "app.html").read_text()
        a = page.index("function gdocHtml(text, a){")
        fn = page[a:page.index("\n}\n", a) + 3]
        b = page.index("function gdocChanges(t){")
        fn += page[b:page.index("\n}\n", b) + 3]
        js = ('const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
              'const md = x => esc(x); const answerer = () => "Claude"; const GDOC_ASK = {};\n' + fn +
              "\nprocess.stdout.write(gdocHtml(" + json.dumps(json.dumps(data)) + ', ""));\n')
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout

    def test_made_card_opens_the_doc(self):
        url = f"https://docs.google.com/document/d/{DOC_ID}/edit"
        out = self.html({"title": "Questions <b>", "url": url})
        self.assertIn("Claude made a Google Doc", out)
        self.assertIn("Questions &lt;b&gt;", out)
        self.assertIn(f'<a href="{url}" target="_blank" rel="noopener">▶ Open the doc', out)

    def test_not_made_card(self):
        out = self.html({"title": "Questions", "error": "Not made: no sign-in"})
        self.assertIn("Google Doc not made", out)
        self.assertIn("Not made: no sign-in", out)
        self.assertNotIn("<a ", out)

    def test_updated_card(self):
        url = f"https://docs.google.com/document/d/{DOC_ID}/edit"
        out = self.html({"title": "Questions", "url": url, "updated": True})
        self.assertIn("📝", out)
        self.assertIn("Claude updated the Google Doc", out)
        self.assertIn(f'<a href="{url}"', out)
        self.assertIn("Google Doc not changed", self.html({"updated": True, "error": "Not changed: x"}))
        self.assertNotIn("What changed", out)
        out = self.html({"title": "Q", "url": url, "updated": True, "added": ["new <q>"], "removed": ["old"]})
        self.assertIn("What changed · 1 added, 1 removed", out)
        self.assertIn('<div class="ga">+ new &lt;q&gt;</div>', out)
        self.assertIn('<div class="gr">− old</div>', out)

    def test_allow_card(self):
        url = f"https://docs.google.com/document/d/{DOC_ID}/edit"
        out = self.html({"ask": "abcdef0123", "title": "Packing", "url": url, "status": "asked"})
        self.assertIn("Claude wants to change your doc", out)
        self.assertIn('data-gdocask="abcdef0123" data-act="allow">Allow</button>', out)
        self.assertIn('data-act="decline">Not now</button>', out)
        out = self.html({"ask": "abcdef0123", "title": "Packing", "url": url, "status": "allowed"})
        self.assertIn("may change your doc in this chat", out)
        self.assertNotIn("data-gdocask", out)
        self.assertIn("stays as it is", self.html({"ask": "a", "title": "P", "url": url, "status": "declined"}))

    def test_docs_links_skip_the_side_panel(self):
        page = (HERE / "web" / "app.html").read_text()
        self.assertIn('"google.com"', page[page.index("const NOFRAME = ["):][:400])
        self.assertIn('if (who === "gdoc") return gdocHtml(text, a);', page)


if __name__ == "__main__":
    unittest.main()
