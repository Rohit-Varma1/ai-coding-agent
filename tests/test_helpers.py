"""Helper agents in a Claude chat (helpers.py, 2026-11-11): the lead hands pieces of a job to helpers that work at the
same time. Rohit picks how many at once (0 off), their model and effort; the lead decides when to use them."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import chats  # noqa: E402
import helpers  # noqa: E402
import webapp  # noqa: E402

PAGE = (HERE / "web" / "app.html").read_text()


class TheChoice(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_off_by_default(self):
        self.assertEqual(helpers.choice(self.runs, "c1", {"helpers": 0}),
                         {"n": 0, "model": "", "effort": "", "edit": False, "workers": [], "picked": ""})

    def test_chat_pick_then_last_then_settings(self):
        helpers.pick(self.runs, "c1", 3, "claude-haiku-5-5", "")
        self.assertEqual(helpers.choice(self.runs, "c1", {})["n"], 3)
        self.assertEqual(helpers.choice(self.runs, "c2", {})["picked"], "")  # no pick of its own: the setting
        helpers.pick(self.runs, "c2", 0)
        self.assertEqual(helpers.choice(self.runs, "c1", {})["n"], 3)  # each chat keeps its own
        self.assertEqual(helpers.choice(self.runs, "c2", {})["n"], 0)

    def test_clamped(self):
        self.assertEqual(helpers.pick(self.runs, "c1", 9)["n"], helpers.MAX)
        self.assertEqual(helpers.pick(self.runs, "c1", -2)["n"], 0)


class TheGate(unittest.TestCase):
    def call(self, gate, inp=None):
        return asyncio.run(gate.before({"tool_input": inp or {"description": "x", "prompt": "y", "model": "opus",
                                                              "subagent_type": "general-purpose"}}, "t", None))

    def test_holds_the_limit(self):
        g = helpers.Gate(2)
        self.assertEqual(self.call(g)["hookSpecificOutput"]["permissionDecision"], "allow")
        self.assertEqual(self.call(g)["hookSpecificOutput"]["permissionDecision"], "allow")
        third = self.call(g)["hookSpecificOutput"]
        self.assertEqual(third["permissionDecision"], "deny")
        self.assertIn("2 helpers are already working", third["permissionDecisionReason"])
        asyncio.run(g.after({}, "t", None))  # one reported back: the next may start
        self.assertEqual(self.call(g)["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_every_helper_is_ais_kind_in_the_foreground(self):
        ask = self.call(helpers.Gate(1))["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(ask["subagent_type"], helpers.NAME)
        self.assertIs(ask["run_in_background"], False)  # else the lead ended its turn before the reports came
        self.assertNotIn("model", ask)  # its model is the one he picked

    def test_helpers_never_edit(self):
        self.assertEqual(helpers.tools_for(True), ["Read", "Glob", "Grep", "Bash"])
        self.assertEqual(helpers.tools_for(False), ["Read", "Glob", "Grep"])
        self.assertIn("nothing that writes, moves or deletes a file", helpers.HELPER_PROMPT)

    def test_model_and_effort(self):
        self.assertEqual(helpers.model_for("", "claude-opus-5-5"), "claude-opus-5-5")
        self.assertEqual(helpers.model_for("claude-haiku-5-5", "claude-opus-5-5"), "claude-haiku-5-5")
        self.assertEqual(helpers.effort_for("", "claude-opus-5-5"), "medium")  # its recommended level
        self.assertEqual(helpers.effort_for("high", "claude-opus-5-5"), "high")


def row(kind, content, **extra):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, **extra})


class TheGuard(unittest.TestCase):
    """A helper only reads: builds, the phone and changes are the lead's (2026-11-11), enforced, not only asked."""

    def run_guard(self, tool, inp, agent="a1"):
        g = helpers.Gate(3)
        data = {"tool_name": tool, "tool_input": inp, **({"agent_id": agent, "agent_type": "helper"} if agent else {})}
        return asyncio.run(g.guard(data, "t1", None))

    def refused(self, got):
        return (got.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"

    def test_reading_and_searching_run(self):
        for tool, inp in (("Read", {"file_path": "a.kt"}), ("Grep", {"pattern": "x"}), ("Glob", {"pattern": "*.kt"}),
                          ("Bash", {"command": "rg -n fade app/src | head -40"}),
                          ("Bash", {"command": "git log --oneline -5 && sed -n 1,80p a.kt"})):
            self.assertEqual(self.run_guard(tool, inp), {}, (tool, inp))

    def test_builds_phone_scripts_and_changes_are_refused(self):
        for tool, inp in (("Bash", {"command": "./gradlew testDebugUnitTest"}),
                          ("Bash", {"command": "adb -s 100.64.0.10:5555 shell am force-stop com.x"}),
                          ("Bash", {"command": "adb shell dumpsys battery"}),
                          ("Bash", {"command": "python3 fix.py"}), ("Bash", {"command": "echo x > a.kt"}),
                          ("Bash", {"command": "rm -rf build"}), ("Edit", {"file_path": "a.kt"}),
                          ("Write", {"file_path": "a.kt"}), ("Agent", {"prompt": "more helpers"})):
            got = self.run_guard(tool, inp)
            self.assertTrue(self.refused(got), (tool, inp))
            self.assertIn("lead", got["hookSpecificOutput"]["permissionDecisionReason"])

    def test_the_leads_own_steps_are_left_alone(self):
        self.assertEqual(self.run_guard("Bash", {"command": "./gradlew assembleDebug"}, agent=None), {})
        self.assertEqual(self.run_guard("Edit", {"file_path": "a.kt"}, agent=None), {})

    def test_helpers_are_told_the_same(self):
        self.assertIn("no builds", helpers.HELPER_PROMPT.replace("No builds", "no builds"))
        self.assertIn("no builds, tests, phone or edits", helpers.note(2, "claude-haiku-5-5", True))

    def test_the_job_wires_the_guard(self):
        src = (HERE / "agent.py").read_text()
        self.assertIn("hooks=[helper_gate.guard]", src)


class TheHonestyRecord(unittest.TestCase):
    def test_report_and_steps(self):
        got = helpers.record("Found it at a.kt:12", ["Read a.kt", "Ran rg -n fade", "  (refused or failed: Not run)"])
        self.assertIn("Found it at a.kt:12", got)
        self.assertIn("Read a.kt; Ran rg -n fade; ", got)
        self.assertIn("refused or failed", got)

    def test_no_steps_and_long_lists(self):
        self.assertIn("own steps: none", helpers.record("r", []))
        self.assertIn("… and 10 more", helpers.record("r", [f"s{i}" for i in range(50)]))

    def test_the_check_sees_the_steps_of_a_long_report(self):
        import honesty
        rec = helpers.record("x" * 2300, ["Read src/sizes.py", "Ran rg -n KEY"])
        text = honesty.work_log_text([{"step": 1, "what": "Agent", "tool": "Agent", "result": rec}])
        self.assertIn("Read src/sizes.py; Ran rg -n KEY", text)
        short = honesty.work_log_text([{"step": 1, "what": "Bash", "tool": "Bash", "result": "y" * 900}])
        self.assertLess(len(short), 500)  # other steps keep the old length

    def test_the_job_keeps_it(self):
        src = (HERE / "agent.py").read_text()
        self.assertIn("helpers_record(", src)
        self.assertIn("helper_steps.setdefault(message.parent_tool_use_id", src)


class TheStoppedCard(unittest.TestCase):
    """Stop while helpers work (real run 2026-11-11): the card says stopped, not "didn't finish" with Claude Code's
    interrupt words as its report."""

    def card(self):
        return ("helper", json.dumps({"n": 1, "what": "Letter counts", "state": "working", "now": "Ran grep"}))

    def test_stopped(self):
        for said in ("The user doesn't want to proceed with this tool use. The tool use was rejected.",
                     "[Request interrupted by user for tool use]"):
            got = json.loads(chats.helper_done(self.card(), {"content": said, "is_error": True}, {})[1])
            self.assertEqual(got["state"], "stopped")
            self.assertEqual(got["report"], "")
            self.assertNotIn("now", got)

    def test_a_real_failure_still_fails(self):
        got = json.loads(chats.helper_done(self.card(), {"content": "API Error: overloaded", "is_error": True}, {})[1])
        self.assertEqual(got["state"], "failed")

    def test_the_page_draws_it(self):
        page = (HERE / "web" / "app.html").read_text()
        self.assertIn('t.state === "stopped" ? `<span class="hstate">■ stopped', page)
        # a card's first line keeps an underscore inside a name (row_height, not rowheight)
        self.assertIn('replace(/(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])/g, "")', page)


class TheCards(unittest.TestCase):
    def items(self, rows):
        f = Path(tempfile.mkdtemp()) / "s1.jsonl"
        f.write_text("\n".join(rows) + "\n")
        return self.cards(f), f

    def cards(self, f):
        with mock.patch.object(chats, "session_file", return_value=f):
            got, _ = chats.transcript("s1", 50, live={}, rich=True)
        return [json.loads(t) for w, t in got if w == "helper"]

    USE = row("assistant", [{"type": "tool_use", "id": "a1", "name": "Agent",
                             "input": {"description": "Count tests", "prompt": "Count the tests"}}])
    USE2 = row("assistant", [{"type": "tool_use", "id": "a2", "name": "Agent",
                              "input": {"description": "Find the card", "prompt": "Find it"}}])
    DONE = row("user", [{"type": "tool_result", "tool_use_id": "a1", "content": [{"type": "text", "text":
               "[Subagent hand-back] blah The report follows:\n  24 test files.\nagentId: x1\n<usage>tool_uses: 4</usage>"}]}],
               toolUseResult={"status": "completed", "resolvedModel": "claude-haiku-5-5", "totalDurationMs": 8012,
                              "totalTokens": 14393, "totalToolUseCount": 4,
                              "content": [{"type": "text", "text": "24 test files."}]})

    def test_done_and_working(self):
        cards, _ = self.items([row("user", "check things"), self.USE, self.USE2, self.DONE])
        self.assertEqual([(c["n"], c["what"], c["state"]) for c in cards],
                         [(1, "Count tests", "done"), (2, "Find the card", "working")])
        self.assertEqual((cards[0]["report"], cards[0]["model"], cards[0]["steps"], cards[0]["ms"]),
                         ("24 test files.", "claude-haiku-5-5", 4, 8012))

    def test_report_without_metadata_loses_the_frame(self):
        done = json.loads(self.DONE)
        done.pop("toolUseResult")
        cards, _ = self.items([row("user", "go"), self.USE, json.dumps(done)])
        self.assertEqual(cards[0]["report"], "24 test files.")

    def test_numbers_start_again_with_his_next_message(self):
        cards, _ = self.items([row("user", "one"), self.USE, self.DONE, row("user", "two"), self.USE2])
        self.assertEqual([c["n"] for c in cards], [1, 1])

    def test_working_helper_shows_its_progress(self):
        cards, f = self.items([row("user", "go"), self.USE])
        sub = f.with_suffix("") / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-x1.meta.json").write_text(json.dumps({"toolUseId": "a1"}))
        (sub / "agent-x1.jsonl").write_text(row("assistant", [{"type": "tool_use", "name": "Bash",
                                                              "input": {"command": "ls tests"}}],
                                                ) .replace('"role": "assistant"', '"role": "assistant", "model": "claude-haiku-5-5"') + "\n")
        card = self.cards(f)[0]
        self.assertEqual((card["steps"], card["now"], card["model"]), (1, "ls tests", "claude-haiku-5-5"))


class ThePickerAndServer(unittest.TestCase):
    def ai(self):
        ai = mock.Mock()
        ai.RUNS = Path(tempfile.mkdtemp())
        ai.models.return_value = ["claude-opus-5-5", "claude-haiku-5-5", "gpt-6-astra"]
        ai.chats = chats
        ai.efforts_for.return_value = ("low", "medium", "high")
        ai.settings.load.return_value = {}
        ai._VIEWS = {}
        return ai

    def test_saves_a_new_chats_choice(self):
        ai = self.ai()
        code, reply = webapp.set_helpers(ai, None, {"n": 3, "model": "claude-haiku-5-5", "effort": ""})
        self.assertEqual(code, 200)
        self.assertEqual(reply["helpers"]["n"], 3)
        self.assertIn("Up to 3 helpers at once, on Haiku 5.5", reply["msg"])

    def test_turned_down(self):
        ai = self.ai()
        self.assertEqual(webapp.set_helpers(ai, None, {"n": 9})[0], 400)
        self.assertEqual(webapp.set_helpers(ai, None, {"n": 2, "model": "gpt-6-astra"})[0], 400)  # Claude's models only
        ai.find_view.return_value = {"kind": "ai", "engine": "chatgpt"}
        self.assertEqual(webapp.set_helpers(ai, "c1", {"n": 2})[0], 200)  # a ChatGPT lead has workers too (2026-11-22)
        ai.find_view.return_value = {"kind": "app"}
        self.assertEqual(webapp.set_helpers(ai, "c1", {"n": 2})[0], 404)  # a Claude app chat isn't ai's

    def test_page_has_the_chip_and_card(self):
        self.assertIn("function helpersChip(c, gpt)", PAGE)
        self.assertIn('if (!(S.fresh || (c && c.kind === "ai"))) return "";', PAGE)  # ai's own chats, any engine
        self.assertIn('if (who === "helper") return helperHtml(text, a);', PAGE)


class TheJob(unittest.TestCase):
    def test_agent_turns_them_on_only_when_picked(self):
        src = (HERE / "agent.py").read_text()
        self.assertIn('if getattr(args, "helpers", 0) and not getattr(args, "background", False):', src)
        self.assertIn('"CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1"', src)
        # a helper's words and steps never become the lead's answer or steps
        self.assertIn('isinstance(message, (AssistantMessage, UserMessage)) and getattr(message, "parent_tool_use_id", None)', src)

    def test_ai_passes_the_chats_choice(self):
        src = (HERE / "ai.py").read_text()
        self.assertIn('hp = helpers.choice(RUNS, job.get("chat"), settings.load())', src)
        self.assertIn('cmd += ["--helpers", str(hp["n"])', src)


if __name__ == "__main__":
    unittest.main()
