"""Gemini as ai's third engine (agy_server.py): the translation between agy's ACP and the ChatGPT runner."""

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agy_server  # noqa: E402
import chats  # noqa: E402


class Engine(unittest.TestCase):
    def test_engine_follows_the_model(self):
        self.assertEqual(chats.engine_of("gemini-4-neon"), "gemini")
        self.assertEqual(chats.engine_of("gpt-6-astra"), "chatgpt")
        self.assertEqual(chats.engine_of("claude-opus-5-5"), "claude")
        self.assertTrue(chats.runs_on_codex_runner("gemini"))
        self.assertEqual(chats.MODEL_NAMES["gemini-4-neon"], "Gemini 4 Neon")

    def test_efforts(self):
        self.assertEqual(agy_server.effort_of("gemini-4-neon", "max"), "xhigh")
        self.assertEqual(agy_server.effort_of("gemini-4-argon", "xhigh"), "high")
        self.assertIsNone(agy_server.effort_of("gemini-4-neon", None))

    def test_strict_profile(self):
        # agy's own Flash Lite safety model waved `adb reboot` through without asking ai (2026-11-20): ai's profile
        # makes every command and file write ask
        self.assertEqual(agy_server.APP_SETTINGS["toolPermission"], "strict")
        self.assertIn("command(*)", agy_server.APP_SETTINGS["permissions"]["ask"])
        src = Path(agy_server.__file__).read_text()
        self.assertIn('"acp", "--app-data-dir", APP_DIR', src)


class Changes(unittest.TestCase):
    def test_new_file_is_plain_content(self):
        ch = agy_server._changes({"content": [{"type": "diff", "path": "/x/a.txt", "newText": "hi"}]})
        self.assertEqual(ch, [{"path": "/x/a.txt", "kind": {"type": "add"}, "diff": "hi"}])

    def test_edit_is_a_unified_diff(self):
        ch = agy_server._changes({"content": [{"type": "diff", "path": "/x/a.py", "oldText": "a - b\n", "newText": "a + b\n"}]})
        self.assertEqual(ch[0]["kind"], {"type": "update"})
        self.assertIn("-a - b", ch[0]["diff"])
        self.assertIn("+a + b", ch[0]["diff"])

    def test_command_output_without_agys_header(self):
        text, code = agy_server._output({"rawOutput": {"output": "Created At: x\nCommand exited with code 0.\n\nCommand output:\nhi\r\n", "exit_code": 0}})
        self.assertEqual((text, code), ("hi\n", 0))


class Permissions(unittest.TestCase):
    """A permission question from agy goes to the runner as Codex's approval request; its decision goes back."""

    def run_permission(self, tool, decision):
        seen = []

        async def handler(method, params):
            seen.append((method, params))
            return {"decision": decision}

        async def go():
            srv = agy_server.AgyServer(Path("/tmp"), handler)
            srv.sid, srv.turn = "s1", "t1"
            res = await srv._permission({"toolCall": tool, "options": [
                {"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]})
            events = []
            while not srv.events.empty():
                events.append(srv.events.get_nowait())
            return res, events
        res, events = asyncio.run(go())
        return res, events, seen

    def test_a_blocked_command_is_denied(self):
        tool = {"toolCallId": "c1", "name": "run_command", "kind": "execute",
                "rawInput": {"CommandLine": "adb -s emulator-5554 reboot"}}
        res, events, seen = self.run_permission(tool, "decline")
        self.assertEqual(res["outcome"]["optionId"], "deny")
        self.assertEqual(seen[0][0], "item/commandExecution/requestApproval")
        self.assertEqual(seen[0][1]["command"], "adb -s emulator-5554 reboot")
        self.assertEqual(events[0]["method"], "item/started")
        self.assertEqual(events[0]["params"]["item"]["type"], "commandExecution")

    def test_an_edit_is_announced_with_its_files_first(self):
        tool = {"toolCallId": "e1", "name": "write_file", "kind": "edit",
                "content": [{"type": "diff", "path": "/tmp/n.txt", "newText": "x"}]}
        res, events, seen = self.run_permission(tool, "accept")
        self.assertEqual(res["outcome"]["optionId"], "allow")
        self.assertEqual(events[0]["params"]["item"]["changes"][0]["path"], "/tmp/n.txt")
        self.assertEqual(seen[0][0], "item/fileChange/requestApproval")

    def test_reads_need_no_question(self):
        res, events, seen = self.run_permission({"toolCallId": "r1", "name": "view_file", "kind": "read"}, "decline")
        self.assertEqual(res["outcome"]["optionId"], "allow")
        self.assertEqual(seen, [])


class AgysOwnQuestion(unittest.TestCase):
    """Gemini asked with agy's own ask_question in the first real test: a plain list, no card (2026-11-20)."""

    def test_made_ais_card(self):
        got = agy_server.ask_args({"questions": [{"question": "Rename add()?", "options": [
            "(Recommended) Keep add() — leave calc.py unchanged", "Rename to plus() — rename it"]}]})
        self.assertEqual(got["question"], "Rename add()?")
        self.assertEqual(got["options"][0], {"label": "Keep add()", "description": "leave calc.py unchanged"})

    def test_the_rule_is_told(self):
        self.assertIn("mcp_ai_ask_rohit", agy_server.RULE)
        self.assertIn("RULE + ", Path(agy_server.__file__).read_text())


class OurTools(unittest.TestCase):
    def test_mcp_server_lists_and_relays(self):
        """agy's MCP server process: tools/list from the spec file, tools/call through the socket to the runner."""
        import subprocess
        import tempfile

        async def go():
            calls = []

            async def handler(method, params):
                calls.append((method, params))
                return {"success": True, "contentItems": [{"type": "inputText", "text": "Rohit picked Blue"}]}
            srv = agy_server.AgyServer(Path("/tmp"), handler)
            srv.sock_path = f"/tmp/ai-agy-test-{id(srv)}.sock"
            srv.sock_server = await asyncio.start_unix_server(srv._tool_call, path=srv.sock_path)
            spec = Path(tempfile.mkdtemp()) / "tools.json"
            spec.write_text(json.dumps([{"name": "ask_rohit", "description": "d", "inputSchema": {"type": "object"}}]))
            lines = "\n".join(json.dumps(m) for m in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ask_rohit", "arguments": {"q": 1}}}]) + "\n"
            proc = await asyncio.create_subprocess_exec(sys.executable, "-I", agy_server.__file__, "--mcp", srv.sock_path,
                                                        str(spec), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            out, _ = await asyncio.wait_for(proc.communicate(lines.encode()), 20)
            await srv.close()
            return [json.loads(x) for x in out.decode().splitlines()], calls
        replies, calls = asyncio.run(go())
        self.assertEqual(replies[1]["result"]["tools"][0]["name"], "ask_rohit")
        self.assertEqual(replies[2]["result"]["content"][0]["text"], "Rohit picked Blue")
        self.assertEqual(calls[0], ("item/tool/call", {"tool": "ask_rohit", "arguments": {"q": 1}, "threadId": None, "turnId": None}))



class ThreeEngineTeam(unittest.TestCase):
    """Team with three engines (2026-11-20): the teammate is either of the other two, kept per chat."""

    def test_defaults(self):
        import team
        self.assertEqual(team.other("claude"), "chatgpt")
        self.assertEqual(team.other("chatgpt"), "claude")
        self.assertEqual(team.other("gemini"), "claude")

    def test_a_pick_is_kept_per_chat_and_as_the_default(self):
        import tempfile
        import team
        runs = Path(tempfile.mkdtemp())
        self.assertEqual(team.mate_engine(runs, "c1", "claude"), "chatgpt")
        team.pick_partner(runs, "c1", "gemini", "gemini-4-neon", "high", lead="claude")
        self.assertEqual(team.mate_engine(runs, "c1", "claude"), "gemini")
        self.assertEqual(team.mate_engine(runs, "c2", "claude"), "chatgpt")  # another chat keeps its own (the review)
        self.assertEqual(team.mate_engine(runs, None, "claude"), "gemini")  # the new-chat screen: the last pick
        team.keep_mate(runs, "c4", "claude")
        self.assertEqual(team.mate_engine(runs, "c4", "claude"), "gemini")  # a new chat keeps it
        self.assertEqual(team.mate_engine(runs, "c3", "chatgpt"), "claude")  # another lead keeps its own default
        self.assertEqual(team.partner_choice(runs, "c1", "gemini", {})["model"], "gemini-4-neon")

    def test_never_its_own_teammate(self):
        import tempfile
        import team
        runs = Path(tempfile.mkdtemp())
        (runs / "team-picks.json").write_text(json.dumps({"c1": {"_engine": "gemini"}}))
        self.assertEqual(team.mate_engine(runs, "c1", "gemini"), "claude")

    def test_at_gemini(self):
        import team
        self.assertEqual(team.mention("@gemini is this right?"), ("gemini", "is this right?"))
        self.assertEqual(team.mention("@neon check it"), ("gemini", "check it"))
        self.assertEqual(team.mention("@chatgpt hi")[0], "chatgpt")

    def test_teammate_notes_name_gemini(self):
        import team
        self.assertTrue(team.TEAM_RE.match("(From Gemini, your teammate in this chat, who reviewed your work, round 1 of 3)\n"))
        self.assertEqual(team.NAMES["gemini"], "Gemini")


class PlanAndUsage(unittest.TestCase):
    def test_plan_words(self):
        d = {"groups": [{"name": "Gemini Models", "buckets": [
            {"window": "5h", "used": 6.0, "resets": 9e9}, {"window": "weekly", "used": 3.2, "resets": 9e9}]}]}
        self.assertEqual(agy_server.plan_words(d), "weekly 3% used · 5-hour 6% used")
        self.assertEqual(agy_server.limit_words(d), "")
        d["groups"][0]["buckets"][0]["used"] = 100.0
        self.assertTrue(agy_server.limit_words(d).startswith("the 5-hour limit resets in"))

    def test_prices(self):
        # Neon: $3 in, $0.15 cached, $15 out per million (aistudio.google.com/docs/pricing, 2026-11-20)
        self.assertAlmostEqual(agy_server.cost_of("gemini-4-neon", {"inputTokens": 1_000_000, "cachedReadTokens": 1_000_000,
                                                                    "outputTokens": 1_000_000}), 18.15)
        self.assertAlmostEqual(agy_server.cost_of("gemini-4-argon", {"inputTokens": 1_000_000}, when=1796083200), 4.0)
        self.assertIsNone(agy_server.cost_of("something-else", {}))

    def test_usage_tab_counts_gemini(self):
        src = (Path(agy_server.__file__).parent / "usage.py").read_text()
        self.assertIn('"gemini_plan"', src)
        self.assertIn('if r["engine"] == "gemini"', src)

    def test_chat_list_counts_any_engine(self):
        src = (Path(agy_server.__file__).parent / "webapp.py").read_text()
        self.assertIn("engines.get(_engine(v), 0) + 1", src)


class TestChatsStayHidden(unittest.TestCase):
    """2026-11-20: three test chats reappeared on his list: their records were removed, ai rebuilt each from its job
    (adopt_job) without the test mark. A quiet run's job now carries it."""

    def test_job_and_rebuild_keep_the_mark(self):
        src = (Path(agy_server.__file__).parent / "ai.py").read_text()
        self.assertIn('**({"test": True} if quiet() else {}),  # (a chat rebuilt from this job stays a test chat', src)
        self.assertIn('if job.get("test"):  # a test run\'s job whose chat record is gone', src)


class ReviewSafety(unittest.TestCase):
    """The xhigh review (2026-11-20): every way a Gemini step could get past ai's checks."""

    def perm(self, tool, decision="accept", read_only=False):
        seen = []

        async def handler(method, params):
            seen.append((method, params))
            return {"decision": decision}

        async def go():
            srv = agy_server.AgyServer(Path("/tmp"), handler)
            srv.sid, srv.turn, srv.read_only = "s1", "t1", read_only
            res = await srv._permission({"toolCall": tool, "options": [
                {"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]})
            return res["outcome"]["optionId"], srv
        got, srv = asyncio.run(go())
        return got, seen, srv

    def test_read_only_refuses_edits_and_writing_commands(self):
        edit = {"toolCallId": "e", "name": "write_file", "kind": "edit",
                "content": [{"type": "diff", "path": "/tmp/x.txt", "newText": "x"}]}
        self.assertEqual(self.perm(edit, read_only=True)[0], "deny")
        rm = {"toolCallId": "c", "name": "run_command", "kind": "execute", "rawInput": {"CommandLine": "rm -rf build"}}
        self.assertEqual(self.perm(rm, read_only=True)[0], "deny")
        adb = {"toolCallId": "a", "name": "run_command", "kind": "execute", "rawInput": {"CommandLine": "adb devices"}}
        self.assertEqual(self.perm(adb, read_only=True)[0], "deny")
        cat = {"toolCallId": "r", "name": "run_command", "kind": "execute", "rawInput": {"CommandLine": "cat README.md"}}
        self.assertEqual(self.perm(cat, read_only=True)[0], "allow")

    def test_unknown_tools_are_refused(self):
        for name in ("run_workflow", "send_command_input", "invoke_subagent", "browser_subagent", "schedule",
                     "notebook_edit", "generate_image"):
            got, seen, _ = self.perm({"toolCallId": name, "name": name, "kind": "other", "rawInput": {}})
            self.assertEqual(got, "deny", name)
            self.assertEqual(seen, [])
        got, _, _ = self.perm({"toolCallId": "m", "name": "manage_task", "kind": "other",
                               "rawInput": {"Action": "send_input", "Input": "y"}})
        self.assertEqual(got, "deny")
        got, _, _ = self.perm({"toolCallId": "m2", "name": "manage_task", "kind": "other", "rawInput": {"Action": "kill"}})
        self.assertEqual(got, "allow")
        got, _, _ = self.perm({"toolCallId": "v", "name": "view_file", "kind": "read", "rawInput": {}})
        self.assertEqual(got, "allow")

    def test_other_mcp_servers_are_refused(self):
        got, _, _ = self.perm({"toolCallId": "x", "name": "call_mcp_tool", "kind": "other",
                               "rawInput": {"ServerName": "gemini-api", "ToolName": "anything"}})
        self.assertEqual(got, "deny")

    def test_the_command_checked_is_the_one_asked_about(self):
        got, seen, _ = self.perm({"toolCallId": "c", "name": "run_command", "kind": "execute", "title": "Check device",
                                  "rawInput": {"CommandLine": "adb reboot"}})
        self.assertEqual(seen[0][1]["command"], "adb reboot")
        _, seen, _ = self.perm({"toolCallId": "c2", "name": "run_command", "kind": "execute", "title": "Check device",
                                "rawInput": {}})
        self.assertEqual(seen[0][1]["command"], "")  # never the title: codex_agent refuses a command it can't see

    def test_an_edit_ai_cannot_see_is_refused(self):
        got, seen, _ = self.perm({"toolCallId": "e", "name": "write_file", "kind": "edit", "rawInput": {"file_path": "/x"}})
        self.assertEqual(got, "deny")
        self.assertEqual(seen, [])

    def test_a_move_carries_its_destination(self):
        ch = agy_server._changes({"kind": "move", "rawInput": {"Source": "/a/b.txt", "Destination": "/a/.env"},
                                  "locations": [{"path": "/a/b.txt"}]})
        self.assertEqual(ch[0]["kind"].get("move_path"), "/a/.env")

    def test_a_step_run_without_asking_stops_the_turn(self):
        async def go():
            async def handler(method, params):
                return {}
            srv = agy_server.AgyServer(Path("/tmp"), handler)
            srv.sid = "s1"
            await srv._tool_update({"sessionUpdate": "tool_call", "toolCallId": "z", "name": "run_command",
                                    "kind": "execute", "status": "in_progress", "rawInput": {"CommandLine": "ls"}})
            await srv._tool_update({"sessionUpdate": "tool_call_update", "toolCallId": "z", "name": "run_command",
                                    "kind": "execute", "status": "completed", "rawInput": {"CommandLine": "ls"},
                                    "rawOutput": {"output": "x", "exit_code": 0}})
            return srv.violation
        self.assertIn("without asking ai", asyncio.run(go()))

    def test_messages_sent_before_a_stop_go_with_the_next_turn(self):
        async def go():
            async def handler(method, params):
                return {}
            srv = agy_server.AgyServer(Path("/tmp"), handler)
            srv.sid = "s1"
            srv.prompting = asyncio.get_running_loop().create_future()
            await srv.request("turn/steer", {"input": [{"type": "text", "text": "#2 also fix X"}]})
            await srv.request("turn/interrupt", {})
            return srv.leftover
        self.assertEqual(asyncio.run(go())[0][0]["text"], "#2 also fix X")

    def test_a_follow_up_gets_ais_tools(self):
        src = (Path(agy_server.__file__).parent / "codex_agent.py").read_text()
        self.assertIn('**({"dynamicTools": tool_specs(bool(args.move_file), True)} if gemini else {})', src)


class CancelledWithARefusal(unittest.TestCase):
    """agy cancels the steps it queued beside one ai refused, and reports them failed though they never asked or ran
    (Rohit's GlassyNotes chat, 2026-12-02: chmod ... && deploy-pages.sh refused, ./gradlew ... beside it, and ai
    stopped the run as "ran a step without asking"; GestureControl the same on 2026-11-27)."""

    CHAIN = {"toolCallId": "a", "name": "run_command", "kind": "execute",
             "rawInput": {"CommandLine": "chmod 644 /elsewhere/x && ./scripts/deploy-pages.sh --dry-run"}}
    GRADLE = {"name": "run_command", "kind": "execute", "rawInput": {"CommandLine": "./gradlew :app:testDebugUnitTest"}}

    def run_case(self, decision="decline", later=None, new_turn=False, edit=False, refusal="handler", announced=False,
                 read_only=False):
        events = []

        async def handler(method, params):
            if refusal == "boom" and method.endswith("requestApproval"):
                raise RuntimeError("check failed")
            return {"decision": decision}

        async def go():
            srv = agy_server.AgyServer(Path("/tmp"), handler)
            srv.sid, srv.turn, srv.read_only = "s1", "t1", read_only
            srv._send = lambda msg: events.append(("sent", msg))

            async def emit(method, params):
                events.append((method, params))
            srv._emit = emit
            if refusal == "boom":
                await srv._serve({"id": 1, "method": "session/request_permission",
                                  "params": {"toolCall": self.CHAIN, "options": [
                                      {"optionId": "allow", "kind": "allow_once"},
                                      {"optionId": "deny", "kind": "reject_once"}]}})
            else:
                await srv._permission({"toolCall": self.CHAIN, "options": [
                    {"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]})
            if new_turn:
                srv.prompting = None
                srv._prompt = lambda turn, blocks: asyncio.sleep(0)
                await srv.request("turn/start", {"input": [{"type": "text", "text": "next"}]})
            if edit:
                upd = {"sessionUpdate": "tool_call", "toolCallId": "b", "name": "write_file", "kind": "edit",
                       "status": "failed", "content": [{"type": "diff", "path": "/tmp/y.txt", "newText": "y"}]}
            else:
                upd = {"sessionUpdate": "tool_call", "toolCallId": "b", **self.GRADLE, "status": "failed"}
            upd.update(later or {})
            if announced:  # agy announced it first, as it does every step that runs
                await srv._tool_update({**upd, "status": "in_progress", "rawOutput": None, "content": None})
                upd["sessionUpdate"] = "tool_call_update"
            await srv._tool_update(upd)
            return srv
        srv = asyncio.run(go())
        done = [p["item"] for m, p in events if m == "item/completed" and p["item"].get("id") == "b"]
        return srv, done

    def test_the_step_queued_beside_a_refused_one_is_no_violation(self):
        srv, done = self.run_case()
        self.assertEqual(srv.violation, "")
        self.assertEqual(done[0]["status"], "declined")
        self.assertIn("cancelled this step together with the step ai refused", done[0]["blockedWhy"])

    def test_an_edit_queued_beside_it_too(self):
        srv, done = self.run_case(edit=True)
        self.assertEqual(srv.violation, "")
        self.assertEqual(done[0]["status"], "declined")

    def test_a_refusal_by_a_failed_check_counts(self):
        srv, _ = self.run_case(refusal="boom")
        self.assertEqual(srv.violation, "")

    def test_agys_real_cancelled_message_is_excused(self):
        # traced 2026-12-02: the cancelled step's one and only message
        srv, done = self.run_case(later={"rawOutput": {"output": ""},
                                         "content": [{"type": "content", "content": {"type": "text", "text": ""}}]})
        self.assertEqual(srv.violation, "")
        self.assertEqual(done[0]["status"], "declined")

    def test_one_that_ran_still_stops_the_run(self):
        header = "Created At: x\nCommand exited with code 1.\n\nCommand output:\n"
        for later in ({"status": "completed"}, {"rawOutput": {"output": "BUILD SUCCESSFUL"}},
                      {"rawOutput": {"output": "", "exit_code": 1}}, {"rawOutput": {"output": header}},
                      {"rawOutput": {"error": "permission denied"}},
                      {"content": [{"type": "content", "content": {"type": "text", "text": "killed"}}]}):
            srv, _ = self.run_case(later=later)
            self.assertIn("without asking ai", srv.violation, later)

    def test_one_announced_before_it_failed_still_stops_the_run(self):
        # it was running (unasked) when agy cancelled it: the barrier is broken, whatever it printed
        srv, _ = self.run_case(announced=True)
        self.assertIn("without asking ai", srv.violation)
        srv, _ = self.run_case(announced=True, edit=True)
        self.assertIn("without asking ai", srv.violation)

    def test_an_edit_that_was_applied_still_stops_the_run(self):
        srv, _ = self.run_case(edit=True, later={"status": "completed"})
        self.assertIn("without asking ai", srv.violation)

    def test_ais_own_refusals_count_too(self):
        # read only refuses a writing command before the handler is asked
        srv, _ = self.run_case(decision="accept", read_only=True)
        self.assertEqual(srv.violation, "")

    def test_without_a_refusal_it_still_stops_the_run(self):
        srv, _ = self.run_case(decision="accept")
        self.assertIn("without asking ai", srv.violation)

    def test_a_refusal_in_an_earlier_turn_doesnt_excuse_it(self):
        srv, _ = self.run_case(new_turn=True)
        self.assertIn("without asking ai", srv.violation)

    def test_only_within_moments_of_the_refusal(self):
        upd = {"status": "failed"}
        self.assertTrue(agy_server.cancelled_with_refusal("failed", upd, 100.0, now=100.0 + agy_server.CANCEL_WINDOW))
        self.assertFalse(agy_server.cancelled_with_refusal("failed", upd, 100.0, now=101.0 + agy_server.CANCEL_WINDOW))
        self.assertFalse(agy_server.cancelled_with_refusal("failed", upd, 0.0, now=1.0))
        self.assertFalse(agy_server.cancelled_with_refusal("completed", upd, 100.0, now=100.5))


class CardsNameTheRealEngines(unittest.TestCase):
    def test_shapes_use_the_chats_engines(self):
        import team
        text = team.together_note("gemini", "claude", "Rohit", "plan", "view")
        self.assertIn('"gemini": {"pick": "Gemini\'s choice', text)
        self.assertNotIn('"chatgpt"', text)
        settle = team.SETTLE.format(partner="Claude", owner="Rohit", **team.pair("gemini", "claude"))
        self.assertIn('"Go with Gemini"', settle)


if __name__ == "__main__":
    unittest.main()
