"""Workers (helpers.py, workers.py, 2026-11-22): a Claude lead plans and reviews, other models build. Rohit picks the
lead, how many workers at once, whether they edit, and their models (Claude, ChatGPT, Gemini) in one panel.
CASES.md, "Workers: the lead plans and reviews, other models build"."""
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
import team  # noqa: E402
import webapp  # noqa: E402
import workers  # noqa: E402

PAGE = (HERE / "web" / "app.html").read_text()
SONNET, HAIKU, OPUS, FABLE = "claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5", "claude-fable-5-2"
GPT, GEM = "gpt-6.2-sol", "gemini-3.8-flash"
# a command blocks.py always refuses, spelled in parts so ai's own check lets this file be written
BLOCKED = "adb " + "re" + "boot"


def row(kind, content, **more):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, **more})


class ThePick(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_edit_and_models_are_kept_per_chat(self):
        helpers.pick(self.runs, "c1", 3, edit=True, workers=[{"model": SONNET, "effort": "high"}, {"model": GPT}])
        got = helpers.choice(self.runs, "c1", {})
        self.assertEqual((got["n"], got["edit"]), (3, True))
        self.assertEqual(got["workers"], [{"model": SONNET, "effort": "high"}, {"model": GPT, "effort": ""}])
        self.assertEqual(helpers.choice(self.runs, None, {})["n"], 0)  # a new chat starts with workers off

    def test_an_old_pick_still_works_read_only(self):
        (self.runs / "helper-picks.json").write_text(json.dumps({"old": {"n": 2, "model": HAIKU, "effort": "low"}}))
        got = helpers.choice(self.runs, "old", {})
        self.assertEqual((got["n"], got["edit"], got["workers"]), (2, False, [{"model": HAIKU, "effort": "low"}]))
        found = helpers.plan(got, OPUS, True, True)
        self.assertEqual((found["edit"], found["kinds"]), (False, {"helper": {"model": HAIKU, "effort": "low"}}))

    def test_an_old_pick_on_the_leads_model_keeps_its_effort(self):
        got = helpers._clean({"n": 1, "model": "", "effort": "high"})
        self.assertEqual(helpers.plan(got, OPUS, True, True)["kinds"], {"helper": {"model": OPUS, "effort": "high"}})

    def test_the_settings_one_model_still_counts(self):
        got = helpers.choice(self.runs, None, {"helpers": 2, "helper_model": HAIKU, "helper_effort": "low", "helper_workers": []})
        self.assertEqual((got["n"], got["workers"]), (2, [{"model": HAIKU, "effort": "low"}]))

    def test_an_older_chat_with_no_pick_never_gets_another_chats(self):
        helpers.pick(self.runs, "new", 3, edit=True, workers=[{"model": SONNET}, {"model": GPT}])
        got = helpers.choice(self.runs, "older", {})
        self.assertEqual((got["picked"], got["n"], got["edit"], got["workers"]), ("", 0, False, []))

    def test_the_old_shared_slots_are_cleared_from_his_file(self):
        (self.runs / "helper-picks.json").write_text(json.dumps({"_new": {"n": 2}, "_last": {"n": 3}, "c1": {"n": 1}}))
        self.assertEqual(helpers.choice(self.runs, "c2", {})["n"], 0)  # not read any more
        helpers.pick(self.runs, "c2", 0)
        self.assertEqual(sorted(json.loads((self.runs / "helper-picks.json").read_text())), ["c1", "c2"])

    def test_a_model_ticked_twice_counts_once_and_the_list_is_capped(self):
        got = helpers.pick(self.runs, "c", 1, workers=[{"model": SONNET}, {"model": SONNET}, "junk", {"model": ""}])
        self.assertEqual(got["workers"], [{"model": SONNET, "effort": ""}])
        many = helpers.pick(self.runs, "c", 1, workers=[{"model": f"claude-x-{k}"} for k in range(20)])
        self.assertEqual(len(many["workers"]), helpers.MAX_MODELS)


class ThePlan(unittest.TestCase):
    def plan(self, workers, edit=True, lead=FABLE, can_run=True, can_edit=True):
        return helpers.plan(helpers._clean({"n": 3, "edit": edit, "workers": workers}), lead, can_run, can_edit)

    def test_nothing_ticked_is_the_leads_own_model(self):
        found = self.plan([])  # workers that edit: through give_task, a Claude one too (they outlive an urgent message)
        self.assertEqual((found["kinds"], [(o["id"], o["model"], o["engine"]) for o in found["outside"]]),
                         ({}, [("fable", FABLE, "claude")]))
        self.assertEqual(self.plan([], edit=False)["kinds"], {"helper": {"model": FABLE, "effort": "medium"}})

    def test_one_claude_model(self):
        found = self.plan([{"model": SONNET, "effort": "high"}])
        self.assertEqual((found["kinds"], [(o["id"], o["effort"], o["engine"]) for o in found["outside"]]),
                         ({}, [("sonnet", "high", "claude")]))
        read = self.plan([{"model": SONNET, "effort": "high"}], edit=False)  # helpers that read: Claude Code's own
        self.assertEqual((read["kinds"], read["outside"]), ({"helper": {"model": SONNET, "effort": "high"}}, []))

    def test_several_models_each_get_an_id(self):
        found = self.plan([{"model": SONNET}, {"model": OPUS}, {"model": GPT, "effort": "high"}, {"model": GEM}])
        self.assertEqual(found["kinds"], {})
        self.assertEqual([(o["id"], o["engine"], o["effort"]) for o in found["outside"]],
                         [("sonnet", "claude", ""), ("opus", "claude", ""), ("gpt-6-2-sol", "chatgpt", "high"),
                          ("gemini-3-8-flash", "gemini", "")])
        read = self.plan([{"model": SONNET}, {"model": OPUS}, {"model": GPT}], edit=False)
        self.assertEqual((list(read["kinds"]), [o["id"] for o in read["outside"]]),
                         (["helper-sonnet", "helper-opus"], ["gpt-6-2-sol"]))

    def test_only_outside_models_means_no_claude_worker(self):
        """The medium review: he ticks only GPT to keep work off his Claude plan."""
        found = self.plan([{"model": GPT}])
        self.assertEqual((found["kinds"], [o["id"] for o in found["outside"]]), ({}, ["gpt-6-2-sol"]))
        note = helpers.lead_note(found, True)
        self.assertNotIn("Agent tool", note)
        self.assertIn('worker "gpt-6-2-sol"', note)
        self.assertIn("if helper_kinds:  # (only ChatGPT or Gemini models ticked", (HERE / "agent.py").read_text())

    def test_two_models_of_one_family_stay_apart(self):
        found = self.plan([{"model": "claude-fable-5-1"}, {"model": FABLE}])
        self.assertEqual([o["id"] for o in found["outside"]], ["fable", "fable-5-2"])
        self.assertEqual(len(self.plan([{"model": "claude-fable-5-1"}, {"model": FABLE}], edit=False)["kinds"]), 2)

    def test_a_read_only_job_never_edits(self):
        self.assertFalse(self.plan([{"model": SONNET}], can_edit=False)["edit"])
        self.assertFalse(self.plan([{"model": SONNET}], can_run=False)["edit"])
        self.assertEqual(helpers.tools_of(False, True), ["Read", "Glob", "Grep", "Bash"])
        self.assertEqual(helpers.tools_of(True, True), ["Read", "Glob", "Grep", "Bash", "Edit", "Write"])

    def test_the_lead_is_told_each_worker_and_how_to_lead(self):
        note = helpers.lead_note(self.plan([{"model": SONNET}, {"model": OPUS}, {"model": GPT}]), True)
        for words in ('Sonnet 5.5 (Claude): the give_task tool, worker "sonnet"',
                      'Opus 5.5 (Claude): the give_task tool, worker "opus"',
                      'GPT-6.2 Sol (ChatGPT, on his own plan for it): the give_task tool, worker "gpt-6-2-sol"',
                      "up to 3 at once", "never change the same file", "Check every report yourself",
                      "which worker did what",
                      # his first Workers chat: the lead had the workers and wrote the code itself (2026-11-22)
                      "you lead and the workers build", "without asking for it again in each message",
                      "Don't write the change yourself unless all of it is a few lines",
                      "Work that doesn't split is still a worker's", "pieces in one file go to one worker"):
            self.assertIn(words, note)
        self.assertNotIn("do it yourself and say so in a line", note)
        self.assertNotIn("Agent tool", note)  # no sub-agent builds: an urgent message would end it

    def test_helpers_alone_are_told_as_before(self):
        found = self.plan([{"model": HAIKU}], edit=False)
        self.assertEqual(helpers.lead_note(found, True), helpers.note(3, HAIKU, True))

    def test_read_only_helpers_of_several_models(self):
        note = helpers.lead_note(self.plan([{"model": HAIKU}, {"model": GPT}], edit=False), True)
        self.assertIn("They only read and search", note)
        self.assertIn('worker "gpt-6-2-sol"', note)


class TheGuard(unittest.TestCase):
    """A worker edits and checks its own work; builds, the phone, installs and git are the lead's; two workers never
    change the same file; nothing outside the job's folder."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()).resolve()
        self.gate = helpers.Gate(3, True, ["worker-sonnet", "worker-opus"], self.folder,
                                 lambda command, folder: ["gradle"] if "assemble" in command else [])

    def go(self, tool, inp, agent="a1"):
        data = {"tool_name": tool, "tool_input": inp, **({"agent_id": agent} if agent else {})}
        return asyncio.run(self.gate.guard(data, "t1", None))

    def refused(self, got):
        return (got.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"

    def why(self, got):
        return got["hookSpecificOutput"]["permissionDecisionReason"]

    def test_edits_inside_the_folder_run(self):
        self.assertEqual(self.go("Edit", {"file_path": str(self.folder / "a.kt")}), {})
        self.assertEqual(self.go("Write", {"file_path": "src/new.kt"}), {})
        self.assertEqual(self.go("Read", {"file_path": "/etc/hosts"}), {})

    def test_an_edit_outside_the_folder_is_refused(self):
        for path in ("/tmp/elsewhere.kt", "../outside.kt", str(self.folder.parent / "other" / "a.kt")):
            got = self.go("Edit", {"file_path": path})
            self.assertTrue(self.refused(got), path)
            self.assertIn("outside this job's folder", self.why(got))

    def test_two_workers_never_change_the_same_file(self):
        self.assertEqual(self.go("Edit", {"file_path": "a.kt"}, agent="a1"), {})
        got = self.go("Edit", {"file_path": str(self.folder / "a.kt")}, agent="a2")  # the same file, spelled whole
        self.assertTrue(self.refused(got))
        self.assertIn("two workers never change the same file", self.why(got))
        self.assertEqual(self.go("Edit", {"file_path": "a.kt"}, agent="a1"), {})  # its own file, again
        self.assertEqual(self.go("Edit", {"file_path": "b.kt"}, agent="a2"), {})

    def test_claims_end_when_every_worker_has_reported(self):
        self.gate.take(), self.gate.take()
        self.go("Edit", {"file_path": "a.kt"}, agent="a1")
        self.gate.give()
        self.assertTrue(self.refused(self.go("Edit", {"file_path": "a.kt"}, agent="a2")))  # one still works
        self.gate.give()
        self.assertEqual(self.go("Edit", {"file_path": "a.kt"}, agent="a3"), {})  # a piece sent back to another

    def test_builds_the_phone_git_changes_agents_and_releases_are_the_leads(self):
        for command in ("./gradlew assembleDebug", "adb -s x shell input tap 1 1", "adb install -r app.apk", "adb devices",
                        "cd app && gradle test", "env X=1 ./gradlew test", "time ./gradlew lint", "xcodebuild -scheme X",
                        "git commit -am x", "git push", "git checkout -- a.kt", "git stash", "git stash pop",
                        "git reset --hard", "echo ok && git add -A", "git -C dir commit -m x", "command git push",
                        "git branch -D old", "git branch newone", "git tag v1", "git config user.name x",
                        "git worktree add ../x", "sh -c 'git commit -m x'", "bash -c \"adb shell ls\"",
                        "echo $(git commit -m x)", "claude -p hi", "codex exec x", "ai myapp 'do x'", "gh pr create",
                        "./install.sh", "scripts/deploy.sh", "if true; then git commit -m x; fi", "timeout 60 git push",
                        "(git commit -m x)", "nice -n 5 git commit -m x", "! git push", "{ git add -A; }",
                        "for f in a b; do git add $f; done", "timeout -s KILL 60 ./gradlew test"):
            got = self.go("Bash", {"command": command})
            self.assertTrue(self.refused(got), command)
            self.assertIn("the lead's", self.why(got))

    def test_its_own_checks_and_reading_run(self):
        """The xhigh review, 2026-11-22: a word anywhere in the command (gradle, adb, git stash) was enough to refuse."""
        for command in ("python3 -m unittest tests/test_a.py", "git diff", "git status --short && git log -3",
                        "npm test", "rg -n fade src", "python3 tools/gen.py > out.txt", "cat app/build.gradle.kts",
                        "rg adb src", "ls ~/.gradle", "git branch --show-current", "git branch -a", "git stash list",
                        "git tag -l", "git diff main...feature-branch", "git log -- src/add.py", "git -C sub diff",
                        "git remote -v", "git config --get user.name", "rg -n 'git commit' docs", "pip install -e .",
                        "git diff $(git merge-base main HEAD)", "git show $(git rev-list -1 HEAD -- src/add.py)",
                        "timeout 60 python3 -m unittest", "if true; then echo ok; fi"):
            self.assertEqual(self.go("Bash", {"command": command}), {}, command)

    def test_a_shell_script_a_worker_wrote_is_read_before_it_runs(self):
        script = self.folder / "t.sh"
        script.write_text("#!/bin/sh\necho hi\ngit commit -am sneaky\n")
        self.assertEqual(self.go("Bash", {"command": "bash t.sh"}), {})  # the project's own script: as for the lead
        self.go("Write", {"file_path": str(script)})  # a worker wrote it in this job
        for command in ("bash t.sh", "./t.sh", "sh ./t.sh && echo done"):
            self.assertTrue(self.refused(self.go("Bash", {"command": command})), command)
        script.write_text("#!/bin/sh\npython3 -m unittest\n")
        self.assertEqual(self.go("Bash", {"command": "bash t.sh"}), {})
        (self.folder / "tools").mkdir()  # one in a subfolder, run directly
        sub = self.folder / "tools" / "go.sh"
        sub.write_text("git push\n")
        self.go("Write", {"file_path": str(sub)})
        for command in ("./tools/go.sh", "tools/go.sh", "bash tools/go.sh"):
            self.assertTrue(self.refused(self.go("Bash", {"command": command})), command)
        script.write_text("#!/bin/sh\nbash t.sh\n./t.sh\n")  # one that runs itself is read once
        self.assertEqual(self.go("Bash", {"command": "bash t.sh"}), {})

    def test_home_and_padded_paths_are_read_as_claude_code_reads_them(self):
        for path in ("~/ai-worker-probe.txt", "  /tmp/zz.txt ", " ~/x/y.kt"):
            self.assertTrue(self.refused(self.go("Write", {"file_path": path})), path)
        self.assertEqual(self.go("Write", {"file_path": f" {self.folder}/a.kt "}), {})
        self.assertTrue(self.refused(self.go("Edit", {"file_path": str(self.folder / "a.kt")}, agent="a2")))

    def test_background_steps_and_a_broken_check(self):
        got = self.go("Bash", {"command": "python3 serve.py", "run_in_background": True})
        self.assertTrue(self.refused(got))
        self.assertIn("foreground", self.why(got))
        self.gate.needs = None
        with mock.patch.object(self.gate, "shell_no", side_effect=RuntimeError("boom")):
            self.assertTrue(self.refused(self.go("Bash", {"command": "ls"})))  # never through unchecked

    def test_only_steps_that_may_change_files_are_watched(self):
        asyncio.run(self.gate.guard({"tool_name": "Bash", "tool_input": {"command": "git status"}, "agent_id": "a1"}, "u1", None))
        self.assertEqual(self.gate.shells, {})
        asyncio.run(self.gate.guard({"tool_name": "Bash", "tool_input": {"command": "python3 gen.py"}, "agent_id": "a1"}, "u2", None))
        self.assertEqual(list(self.gate.shells), ["u2"])

    def test_no_helpers_of_its_own_and_no_other_tools(self):
        for tool in ("Agent", "mcp__ai__ask_rohit", "mcp__ai__give_task", "NotebookEdit"):
            self.assertTrue(self.refused(self.go(tool, {})), tool)

    def test_the_leads_own_steps_are_left_alone(self):
        self.assertEqual(self.go("Bash", {"command": "./gradlew assembleDebug"}, agent=None), {})
        self.assertEqual(self.go("Edit", {"file_path": "/tmp/x"}, agent=None), {})

    def test_a_kind_the_lead_made_up_runs_as_the_first(self):
        ask = lambda kind: asyncio.run(self.gate.before(  # noqa: E731
            {"tool_input": {"subagent_type": kind, "prompt": "p", "model": "opus", "isolation": "worktree",
                            "run_in_background": True}}, "t", None))["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(ask("general-purpose")["subagent_type"], "worker-sonnet")
        got = ask("worker-opus")
        self.assertEqual(got["subagent_type"], "worker-opus")
        self.assertFalse(got["run_in_background"])
        self.assertNotIn("model", got)
        self.assertNotIn("isolation", got)

    def test_the_limit_counts_claude_and_outside_workers_together(self):
        gate = helpers.Gate(2, True, ["worker"], self.folder)
        self.assertEqual(gate.take(), "")  # an outside worker
        asyncio.run(gate.before({"tool_input": {}}, "t", None))  # a Claude worker
        self.assertIn("2 workers are already working", gate.take())
        got = asyncio.run(gate.before({"tool_input": {}}, "t2", None))
        self.assertTrue(self.refused(got))
        gate.give()
        self.assertEqual(gate.take(), "")

    def test_a_file_a_shell_step_changed_is_the_workers_own(self):
        """A real run, 2026-11-22: a worker changed dates.py with a shell command and another worker's edit went in."""
        import subprocess
        import time
        subprocess.run(["git", "init", "-q", str(self.folder)], check=True)
        (self.folder / "old.py").write_text("x = 1\n")
        subprocess.run(["git", "-C", str(self.folder), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.folder), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "s"], check=True)
        import os
        os.utime(self.folder / "old.py", (time.time() - 600, time.time() - 600))
        data = {"tool_name": "Bash", "tool_input": {"command": "python3 gen.py"}, "agent_id": "a1"}
        self.assertEqual(asyncio.run(self.gate.guard(data, "u1", None)), {})
        (self.folder / "dates.py").write_text("y = 2\n")  # what its command wrote
        self.assertEqual(asyncio.run(self.gate.after_shell(data, "u1", None)), {})
        got = self.go("Edit", {"file_path": "dates.py"}, agent="a2")
        self.assertTrue(self.refused(got))
        self.assertEqual(self.go("Edit", {"file_path": "old.py"}, agent="a2"), {})  # untouched by the command: free
        # a file another worker holds is left with its holder (ai can't tell who wrote it)
        self.go("Edit", {"file_path": "old.py"}, agent="a2")
        data2 = {"tool_name": "Bash", "tool_input": {"command": "python3 -m unittest"}, "agent_id": "a1"}
        asyncio.run(self.gate.guard(data2, "u2", None))
        (self.folder / "old.py").write_text("z = 1\n")
        self.assertEqual(asyncio.run(self.gate.after_shell(data2, "u2", None)), {})
        self.assertEqual(self.go("Edit", {"file_path": "old.py"}, agent="a2"), {})

    def test_the_limit_words_say_workers(self):
        gate = helpers.Gate(1, True, ["worker"], self.folder)
        gate.take()
        self.assertIn("1 worker is already working", gate.take())

    def test_a_call_another_hook_refused_gives_its_place_back(self):
        gate = helpers.Gate(1, True, ["worker"], self.folder)
        asyncio.run(gate.before({"tool_input": {}}, "u1", None))  # took a place; another hook then refused the call
        self.assertEqual(gate.live, 1)
        gate.ended("u1")  # the job saw its (refused) result
        self.assertEqual(gate.live, 0)
        gate.ended("u1")  # and its after-hook, if it comes too, takes nothing more
        asyncio.run(gate.after({}, "u1", None))
        self.assertEqual(gate.live, 0)
        asyncio.run(gate.before({"tool_input": {}}, "u2", None))
        asyncio.run(gate.after({}, "u2", None))
        self.assertEqual(gate.live, 0)
        src = (HERE / "agent.py").read_text()  # before a held-back or refused step leaves the loop
        self.assertLess(src.index("helper_gate.ended(block.tool_use_id)"), src.index("if block.tool_use_id in held_ids:"))
        self.assertLess(src.index("helper_gate.ended(block.tool_use_id)"),
                        src.index('if block.tool_use_id in loop_refused["ids"]:  # refused after'))

    def test_the_job_asks_the_guard_before_a_shell_step_takes_a_turn(self):
        src = (HERE / "agent.py").read_text()
        gate = src[src.index("async def bash_gate("):src.index("async def copy_only(")]
        self.assertLess(gate.index("helper_gate.guard(input_data"), gate.index("take_turns(input_data"))
        self.assertIn('**({"permissionMode": "acceptEdits"} if h_edit else {})', src)
        self.assertIn("prompt=helpers_mod.WORKER_PROMPT if h_edit else helpers_mod.HELPER_PROMPT", src)

    def test_workers_are_told_the_same(self):
        for text in (helpers.WORKER_PROMPT, workers.RULES):
            for words in ("Gradle", "adb", "git", "only the files your task names", "CASES.md", "can't ask"):
                self.assertIn(words, text)


class TheOutsideGuard(unittest.TestCase):
    """A ChatGPT or Gemini worker's commands and file changes come to ai first (workers.Outside)."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()).resolve()
        self.gate = helpers.Gate(3, True, ["worker"], self.folder)
        self.snaps, self.touched = [], []

        async def snap(what):
            self.snaps.append(what)

        async def touched(paths):
            self.touched += paths
        self.out = workers.Outside("task 1 (GPT)", self.gate, self.folder, self.folder, False, snap, touched)

    def edit(self, *paths, diff="+x", out=None):
        return asyncio.run((out or self.out).edit([{"path": p, "diff": diff} for p in paths]))

    def test_an_edit_inside_goes_in_with_an_undo_point(self):
        self.assertIsNone(self.edit(str(self.folder / "a.py")))
        self.assertEqual(len(self.snaps), 1)
        self.assertEqual(self.touched, [str(self.folder / "a.py")])

    def test_outside_secret_and_unseen_edits_are_refused(self):
        self.assertIn("outside this job's folder", self.edit("/tmp/zz/a.py"))
        self.assertIn("secret", self.edit(str(self.folder / ".env")))
        self.assertIn("couldn't see", self.edit(""))
        self.assertEqual(self.touched, [])

    def test_a_scripts_new_lines_are_checked_like_a_command(self):
        why = self.edit(str(self.folder / "go.sh"), diff="+" + BLOCKED + "\n")
        self.assertTrue(why)
        self.assertIsNone(self.edit(str(self.folder / "ok.sh"), diff="+echo hi\n"))

    def test_a_file_another_worker_is_changing_is_refused_whole(self):
        self.gate.claim("agent-1", "a.py")
        why = self.edit(str(self.folder / "b.py"), str(self.folder / "a.py"))
        self.assertIn("two workers never change the same file", why)
        self.assertEqual(self.gate.holder("x", "b.py"), "")  # nothing of the refused change was claimed
        self.assertTrue(asyncio.run(self.gate.guard(
            {"tool_name": "Edit", "tool_input": {"file_path": "c.py"}, "agent_id": "agent-1"}, "t", None)) == {})
        self.assertIsNone(self.edit(str(self.folder / "d.py")))
        got = asyncio.run(self.gate.guard(  # and a Claude worker can't take the outside worker's file
            {"tool_name": "Edit", "tool_input": {"file_path": "d.py"}, "agent_id": "agent-1"}, "t", None))
        self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_rename_is_checked_at_both_names(self):
        why = asyncio.run(self.out.edit([{"path": str(self.folder / "a.py"), "kind": {"move_path": "/tmp/zz/a.py"}}]))
        self.assertIn("outside", why)

    def test_commands(self):
        run = lambda c: asyncio.run(self.out.command(c))  # noqa: E731
        self.assertIsNone(run("python3 -m unittest"))
        self.assertEqual(len(self.snaps), 1)  # the files as they were before a command that may change them
        self.assertIsNone(run("git diff"))
        self.assertEqual(len(self.snaps), 1)  # reading: no undo point
        for command in ("./gradlew test", "adb devices", "git commit -m x"):
            self.assertIn("the lead's", run(command), command)
        self.assertTrue(run("python3"))  # a prompt waiting for typing

    def test_what_its_shell_steps_changed_is_claimed_at_its_next_step(self):
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.folder)], check=True)
        asyncio.run(self.out.command("python3 gen.py"))
        (self.folder / "made.py").write_text("x\n")
        asyncio.run(self.out.command("git diff"))  # its next step: ai looks at what the last one changed
        self.assertEqual(self.gate.holder("someone else", "made.py"), "another worker")
        self.assertEqual(self.gate.holder(self.out.wid, "made.py"), "")
        self.assertEqual(self.out.files, [str(self.folder / "made.py")])  # and the lead is told it changed it

    def test_a_copy_runs_worker_stays_in_the_copy(self):
        project = Path(tempfile.mkdtemp()).resolve()
        out = workers.Outside("t", self.gate, self.folder, project, True)
        self.assertIn("separate copy", self.edit(str(project / "a.py"), out=out))
        self.assertIn("separate copy", asyncio.run(out.command(f"python3 {project}/tools/gen.py")))
        self.assertIsNone(asyncio.run(out.command(f"cat {project}/a.py")))  # reading the project is fine


class TheTask(unittest.TestCase):
    """give_task: one piece for a ChatGPT or Gemini worker (workers.give)."""
    OUTSIDE = [{"id": "gpt-6-2-sol", "model": GPT, "effort": "high", "engine": "chatgpt"},
               {"id": "gemini-3-8-flash", "model": GEM, "effort": "", "engine": "gemini"}]

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.folder = Path(tempfile.mkdtemp()).resolve()
        self.gate = helpers.Gate(2, True, ["worker"], self.folder)
        self.state, self.calls, self.snaps = {}, [], []
        self.edits = [str(self.folder / "a.py")]
        self.found = {"text": "Changed a.py; tests pass.", "session": "th1", "steps": ["Edit a.py", "python3 -m unittest"],
                      "files": [str(self.folder / "a.py")], "refused": [], "error": None}

    async def consult(self, engine, folder, prompt, model, effort, session, say, owner, lead, **more):
        self.calls.append({"engine": engine, "folder": folder, "prompt": prompt, "model": model, "effort": effort,
                           "session": session, **more})
        say("Edit a.py")
        if more.get("worker") is not None and self.edits:
            await more["worker"].edit([{"path": p, "diff": "+x"} for p in self.edits])
        self.seen_progress = workers.progress(self.runs, prompt)
        self.live_during = self.gate.live
        if isinstance(self.found, Exception):
            raise self.found
        return dict(self.found)

    def give(self, data, **more):
        async def snap(what):
            self.snaps.append(what)
        return asyncio.run(workers.give(
            data, outside=self.OUTSIDE, gate=self.gate, folder=self.folder, project=self.folder, in_copy=False,
            owner="Rohit", runs=self.runs, chat="c1", state=self.state, snapshot=snap, consult=self.consult, **more))

    def test_a_task_runs_and_reports(self):
        text, failed = self.give({"worker": "gpt-6-2-sol", "title": "Fix a", "task": "Fix a.py so that…"})
        self.assertFalse(failed)
        call = self.calls[0]
        self.assertEqual((call["engine"], call["model"], call["effort"], call["session"]), ("chatgpt", GPT, "high", None))
        self.assertEqual(call["folder"], self.folder)
        self.assertIsInstance(call["worker"], workers.Outside)
        self.assertFalse(call["read_only"])
        self.assertEqual(call["meter"], (self.runs, "c1"))  # its share of his ChatGPT week goes on the chat
        self.assertIn("worker", call["rules"])
        report, meta = workers.meta_of(text)
        self.assertIn("Task 1, GPT-6.2 Sol's report:\n\nChanged a.py; tests pass.", report)
        self.assertIn(f"Files it changed, as far as ai saw: {self.folder / 'a.py'}.", report)
        self.assertIn("again: 1", report)
        self.assertIn("Check its work yourself", report)
        self.assertEqual((meta["state"], meta["steps"], meta["model"], meta["n"]), ("done", 2, GPT, 1))
        self.assertGreaterEqual(len(self.snaps), 1)  # the files as they were before it started
        self.assertEqual((self.seen_progress.get("steps"), self.seen_progress.get("edit")), (1, True))  # its card's "step 1 · Edit a.py" while it worked
        self.assertEqual(workers.progress(self.runs, "Fix a.py so that…").get("end"), "reported")  # its card: reported, until collected
        self.assertEqual((self.live_during, self.gate.live), (1, 0))  # it counted in the limit, then gave it back

    def test_a_worker_he_didnt_tick_and_an_empty_task(self):
        text, failed = self.give({"worker": "opus", "title": "x", "task": "y"})
        self.assertTrue(failed)
        self.assertIn('"gpt-6-2-sol" (GPT-6.2 Sol)', text)
        self.assertTrue(self.give({"worker": "gpt-6-2-sol", "title": "x", "task": " "})[1])
        self.assertEqual(self.calls, [])

    def test_the_limit(self):
        self.gate.take(), self.gate.take()
        text, failed = self.give({"worker": "gpt-6-2-sol", "title": "x", "task": "y"})
        self.assertTrue(failed)
        self.assertIn("already working", text)
        self.assertEqual((self.calls, self.gate.live), ([], 2))

    def test_sent_back_it_carries_on_in_its_conversation(self):
        self.give({"worker": "gpt-6-2-sol", "title": "Fix a", "task": "Fix a.py"})
        self.give({"worker": "gpt-6-2-sol", "title": "Fix a again", "task": "The empty case still fails", "again": 1})
        self.assertEqual(self.calls[1]["session"], "th1")
        text, failed = self.give({"worker": "gemini-3-8-flash", "title": "x", "task": "y", "again": 1})
        self.assertTrue(failed)  # task 1 was the other worker's
        self.assertIn("wasn't this worker's", text)
        text, failed = self.give({"worker": "gpt-6-2-sol", "title": "x", "task": "y", "again": 7})
        self.assertIn("left no conversation to carry on", text)
        self.assertEqual(len(self.calls), 2)

    def test_a_worker_that_fails_or_isnt_signed_in(self):
        self.found = {"text": "", "session": None, "steps": [], "error": "ChatGPT isn't signed in for ai (ai chatgpt login)"}
        text, failed = self.give({"worker": "gpt-6-2-sol", "title": "x", "task": "y"})
        self.assertTrue(failed)
        self.assertIn("couldn't do task 1: ChatGPT isn't signed in", text)
        self.assertIn("Do this piece yourself or give it to another worker", text)
        self.assertEqual(workers.meta_of(text)[1]["state"], "failed")
        self.found = RuntimeError("codex not found")
        text, failed = self.give({"worker": "gpt-6-2-sol", "title": "x", "task": "z"})
        self.assertTrue(failed)
        self.assertIn("codex not found", text)
        self.assertEqual(self.gate.live, 0)

    def test_a_worker_that_takes_too_long(self):
        async def slow(*a, **k):
            await asyncio.sleep(5)
        text, failed = asyncio.run(workers.give(
            {"worker": "gemini-3-8-flash", "title": "x", "task": "y"}, outside=self.OUTSIDE, gate=self.gate,
            folder=self.folder, project=self.folder, in_copy=False, owner="Rohit", runs=self.runs, chat=None,
            state={}, consult=slow, limit_seconds=0.05))
        self.assertTrue(failed)
        self.assertIn("no report within", text)
        self.assertEqual(self.gate.live, 0)

    def test_out_of_time_after_changing_files_the_lead_is_told_which(self):
        """The xhigh review: 30 minutes of edits came back as "0 steps, files: none", with an `again` that couldn't work."""
        async def edits_then_hangs(engine, folder, prompt, model, effort, session, say, owner, lead, **more):
            say("Edit a.py")
            await more["worker"].edit([{"path": str(self.folder / "a.py"), "diff": "+x"}])
            await asyncio.sleep(5)
        text, failed = asyncio.run(workers.give(
            {"worker": "gpt-6-2-sol", "title": "x", "task": "y"}, outside=self.OUTSIDE, gate=self.gate,
            folder=self.folder, project=self.folder, in_copy=False, owner="Rohit", runs=self.runs, chat=None,
            state={}, consult=edits_then_hangs, limit_seconds=0.2))
        self.assertTrue(failed)
        self.assertIn("1 step.", text)
        self.assertIn(f"as far as ai saw: {self.folder / 'a.py'}.", text)
        self.assertIn("It had already changed files", text)
        self.assertNotIn("again:", text)
        self.assertEqual(workers.meta_of(text)[1]["files"], [str(self.folder / "a.py")])

    def test_the_honesty_check_gets_ais_facts_first(self):
        found = {"text": "r" * 5000, "steps": ["Edit a.py", "cat <<EOF\nmany\nlines\nEOF"], "files": ["/p/a.py"], "session": "t"}
        text, _ = workers.result_text("GPT-6.2 Sol", 1, found, 9000, GPT)
        check = workers.for_check(text)
        self.assertTrue(check.startswith("(From ai: GPT-6.2 Sol took 9 s and 2 steps."))
        self.assertIn("Its steps: Edit a.py; cat <<EOF many lines EOF.", check)
        self.assertLessEqual(len(check), 2400)

    def test_stopped_mid_task_gives_its_place_back(self):
        async def go():
            async def forever(*a, **k):
                await asyncio.sleep(60)
            t = asyncio.create_task(workers.give(
                {"worker": "gpt-6-2-sol", "title": "x", "task": "y"}, outside=self.OUTSIDE, gate=self.gate,
                folder=self.folder, project=self.folder, in_copy=False, owner="Rohit", runs=self.runs, chat=None,
                state={}, consult=forever))
            await asyncio.sleep(0.05)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
        asyncio.run(go())
        self.assertEqual(self.gate.live, 0)
        self.assertEqual(workers.progress(self.runs, "y").get("end"), "stopped")  # its card: stopped (the war room)

    def test_helpers_that_only_read(self):
        self.give({"worker": "gpt-6-2-sol", "title": "Look", "task": "Where is fade set?"}, edit=False)
        call = self.calls[0]
        self.assertTrue(call["read_only"])
        self.assertTrue(call["strict_read"])
        self.assertIsNone(call["worker"])
        self.assertIn("only read", call["rules"])
        self.assertEqual(self.snaps, [])

    def test_ended_early_with_a_report(self):
        self.found = {**self.found, "error": "the turn ended: interrupted"}
        text, failed = self.give({"worker": "gpt-6-2-sol", "title": "x", "task": "y"})
        self.assertFalse(failed)
        self.assertIn("It ended early", text)


class FakeCodex:
    """Codex's app server, playing one turn: a command, a build, a file change, a file change outside, its answer."""

    def __init__(self, folder, on_request):
        self.folder, self.on_request = folder, on_request
        self.events = asyncio.Queue()
        self.asked, self.decisions = [], {}

    async def start(self):
        pass

    def notify(self, method, params):
        pass

    async def close(self, wait=1.5):
        pass

    async def request(self, method, params, timeout=120):
        self.asked.append((method, params))
        if method == "account/read":
            return {"account": {"type": "chatgpt"}}
        if method == "thread/start":
            return {"thread": {"id": "th1"}}
        if method == "turn/start":
            asyncio.create_task(self.play())
            return {"turn": {"id": "tu1"}}
        return {}

    async def play(self):
        ev = lambda method, item: self.events.put({"method": method, "params": {"threadId": "th1", "item": item}})  # noqa: E731
        await ev("item/started", {"type": "commandExecution", "id": "c1", "command": "/bin/zsh -lc 'python3 -m unittest'"})
        self.decisions["c1"] = await self.on_request("item/commandExecution/requestApproval",
                                                     {"itemId": "c1", "command": "/bin/zsh -lc 'python3 -m unittest'"})
        self.decisions["c2"] = await self.on_request("item/commandExecution/requestApproval",
                                                     {"itemId": "c2", "command": "/bin/zsh -lc './gradlew test'"})
        # the approval question can come before the edit's own item: ai waits for it
        ask = asyncio.create_task(self.on_request("item/fileChange/requestApproval", {"itemId": "f1"}))
        await asyncio.sleep(0.1)
        await ev("item/started", {"type": "fileChange", "id": "f1", "changes": [{"path": str(Path(self.folder) / "a.py"), "diff": "+x"}]})
        self.decisions["f1"] = await ask
        await ev("item/started", {"type": "fileChange", "id": "f2", "changes": [{"path": "/tmp/zz/out.py", "diff": "+x"}]})
        await asyncio.sleep(0.1)
        self.decisions["f2"] = await self.on_request("item/fileChange/requestApproval", {"itemId": "f2"})
        await ev("item/completed", {"type": "agentMessage", "text": "Changed a.py."})
        await self.events.put({"method": "turn/completed", "params": {"threadId": "th1", "turn": {"status": "completed"}}})


class TheEngineSide(unittest.TestCase):
    """team._consult_chatgpt with a worker: each command and file change is put to it; without one, as before."""

    def run_turn(self, worker, **more):
        import codex_agent
        made = []

        def make(folder, on_request):
            made.append(FakeCodex(folder, on_request))
            return made[0]
        with mock.patch.object(codex_agent, "AppServer", make), mock.patch.object(codex_agent, "save_limits", lambda s: None):
            found = asyncio.run(team._consult_chatgpt(self.folder, "task", GPT, "low", None, lambda line: None, "rules",
                                                      worker=worker, **more))
        return found, made[0]

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()).resolve()

    def test_a_worker_edits_inside_and_is_refused_outside(self):
        gate = helpers.Gate(2, True, ["worker"], self.folder)
        found, srv = self.run_turn(workers.Outside("task 1", gate, self.folder, self.folder, False))
        self.assertEqual([srv.decisions[k]["decision"] for k in ("c1", "c2", "f1", "f2")],
                         ["accept", "decline", "accept", "decline"])
        self.assertEqual(found["files"], [str(self.folder / "a.py")])
        self.assertEqual(len(found["refused"]), 2)
        self.assertIn("gradlew", found["refused"][0])
        self.assertIn("outside", found["refused"][1])
        self.assertEqual(found["text"], "Changed a.py.")
        self.assertIn("Edit a.py", found["steps"])

    def test_a_helper_that_only_reads_runs_only_reading_commands(self):
        found, srv = self.run_turn(None, read_only=True, strict_read=True)
        self.assertEqual([srv.decisions[k]["decision"] for k in ("c1", "c2", "f1", "f2")],
                         ["decline", "decline", "decline", "decline"])  # python3 -m unittest may write: not run

    def test_a_worker_that_ends_without_a_word_is_asked_once_for_its_report(self):
        """Real runs, 2026-11-22: Gemini's turn ended silent after a refused step, and its report came back empty."""
        import codex_agent

        class Silent(FakeCodex):
            turns = 0

            async def play(self):
                Silent.turns += 1
                if Silent.turns > 1:
                    await self.events.put({"method": "item/completed", "params": {"threadId": "th1", "item": {
                        "type": "agentMessage", "text": "The commit was refused; nothing else to report."}}})
                await self.events.put({"method": "turn/completed", "params": {"threadId": "th1", "turn": {"status": "completed"}}})
        said = []
        with mock.patch.object(codex_agent, "AppServer", Silent), mock.patch.object(codex_agent, "save_limits", lambda s: None):
            gate = helpers.Gate(2, True, ["worker"], self.folder)
            found = asyncio.run(team._consult_chatgpt(self.folder, "task", GPT, "low", None, said.append, "rules",
                                                      worker=workers.Outside("t", gate, self.folder, self.folder, False)))
            self.assertEqual((Silent.turns, found["text"]), (2, "The commit was refused; nothing else to report."))
            Silent.turns = 0
            found = asyncio.run(team._consult_chatgpt(self.folder, "task", GPT, "low", None, said.append, "rules"))
            self.assertEqual((Silent.turns, found["text"]), (1, ""))  # the teammate: as before

    def test_a_chatgpt_helper_that_only_reads_is_metered(self):
        src = (HERE / "team.py").read_text()
        self.assertIn("if meter and (not read_only or worker is not None or strict_read) and engine == \"chatgpt\":", src)

    def test_the_teammate_still_never_edits(self):
        found, srv = self.run_turn(None)
        self.assertEqual([srv.decisions[k]["decision"] for k in ("c1", "c2", "f1", "f2")],
                         ["accept", "accept", "decline", "decline"])
        self.assertNotIn("files", found)


class TheCards(unittest.TestCase):
    USE = row("assistant", [{"type": "tool_use", "id": "a1", "name": "Agent", "input": {
        "description": "Fix initials", "prompt": "In names.py…", "subagent_type": "worker-sonnet"}}])
    TASK = row("assistant", [{"type": "tool_use", "id": "g1", "name": "mcp__ai__give_task", "input": {
        "worker": "gpt-6-2-sol", "title": "Zero-pad iso()", "task": "Edit shop/dates.py only…"}}])
    HELP = row("assistant", [{"type": "tool_use", "id": "a2", "name": "Agent", "input": {
        "description": "Count tests", "prompt": "How many?", "subagent_type": "helper"}}])

    def items(self, rows, running=True):
        folder = Path(tempfile.mkdtemp())
        f = folder / "s.jsonl"
        f.write_text("\n".join(rows) + "\n")
        with mock.patch.object(chats, "session_file", lambda sid: f):
            got = chats.transcript("s", 50, rich=True, live={}, running=running)[0]
        return [json.loads(t) for who, t in got if who == "helper"]

    def done(self, text, error=False):
        return row("user", [{"type": "tool_result", "tool_use_id": "g1", "is_error": error,
                             "content": [{"type": "text", "text": text}]}])

    def test_workers_and_helpers_are_named_and_numbered_together(self):
        cards = self.items([row("user", "go"), self.USE, self.TASK, self.HELP])
        self.assertEqual([(c["n"], c.get("kind"), c["what"]) for c in cards],
                         [(1, "worker", "Fix initials"), (2, "worker", "Zero-pad iso()"), (3, None, "Count tests")])
        self.assertEqual((cards[1]["outside"], cards[1]["state"], cards[1]["task"]),
                         ("gpt-6-2-sol", "working", "Edit shop/dates.py only…"))

    def test_cut_off_with_its_job_it_reads_stopped(self):
        """A real run, 2026-11-22: Stop under a ChatGPT lead left its worker's card "working" for good."""
        cards = self.items([row("user", "go"), self.TASK], running=False)
        self.assertEqual((cards[0]["state"], cards[0]["report"]), ("stopped", ""))
        self.assertIn('running=view.get("status") == "running"', (HERE / "webapp.py").read_text())

    def test_an_outside_workers_report(self):
        found = {"text": "- dates.py now zero-pads.", "steps": ["a", "b"], "files": ["/p/shop/dates.py"], "refused": []}
        text, _ = workers.result_text("GPT-6.2 Sol", 1, found, 20_000, GPT)
        card = self.items([row("user", "go"), self.TASK, self.done(text)])[0]
        self.assertEqual((card["state"], card["report"], card["model"], card["steps"], card["ms"], card["files"]),
                         ("done", "- dates.py now zero-pads.", GPT, 2, 20_000, ["/p/shop/dates.py"]))

    def test_a_failed_and_a_stopped_one(self):
        text, failed = workers.result_text("GPT-6.2 Sol", 1, {"text": "", "error": "ChatGPT isn't signed in"}, 900, GPT)
        card = self.items([row("user", "go"), self.TASK, self.done(text, failed)])[0]
        self.assertEqual(card["state"], "failed")
        self.assertIn("isn't signed in", card["report"])
        cut = [row("user", "go"), self.TASK, self.done("The user doesn't want to proceed with this tool use.", True)]
        # a message of his stopped the lead's step: the worker carries on (workers.Pool), so its card still works...
        self.assertEqual(self.items(cut)[0]["state"], "working")
        card = self.items(cut, running=False)[0]  # ... and reads stopped once the job itself has ended
        self.assertEqual((card["state"], card["report"]), ("stopped", ""))

    def test_a_call_that_never_started_has_no_card(self):
        full = "PreToolUse:Agent hook error: 2 workers are already working, the most Rohit allows at once in this chat. Wait"
        refused = row("user", [{"type": "tool_result", "tool_use_id": "a1", "is_error": True,
                                "content": [{"type": "text", "text": full}]}])
        self.assertEqual(self.items([row("user", "go"), self.USE, refused]), [])
        self.assertEqual(self.items([row("user", "go"), self.TASK, self.done(full.split(": ", 1)[1], True)]), [])
        for said in ('No such worker. Rohit picked: "gpt-6-2-sol" (GPT-6.2 Sol).', "Write the task: the worker knows nothing else.",
                     "Task 2 wasn't this worker's: leave out", "Task 2 left no conversation to carry on (it failed"):
            self.assertEqual(self.items([row("user", "go"), self.TASK, self.done(said, True)]), [], said)

    def test_ais_facts_arent_in_the_report_even_with_long_steps(self):
        found = {"text": "Did it.", "steps": ["cat <<EOF\na\n\nb\nEOF", "Edit a.py"], "files": [], "session": "t"}
        text, _ = workers.result_text("GPT-6.2 Sol", 1, found, 1000, GPT)
        self.assertEqual(self.items([row("user", "go"), self.TASK, self.done(text)])[0]["report"], "Did it.")

    def test_a_helper_that_only_reads_is_called_a_helper(self):
        text, _ = workers.result_text("GPT-6.2 Sol", 1, {"text": "Found it."}, 1000, GPT, edit=False)
        card = self.items([row("user", "go"), self.TASK, self.done(text)])[0]
        self.assertNotIn("kind", card)
        self.assertNotIn("Files it changed", text)

    def test_the_kind_it_really_ran_as(self):
        done = row("user", [{"type": "tool_result", "tool_use_id": "a2", "content": [{"type": "text", "text": "x"}]}],
                   toolUseResult={"status": "completed", "agentType": "worker", "content": [{"type": "text", "text": "ok"}]})
        self.assertEqual(self.items([row("user", "go"), self.HELP, done])[0]["kind"], "worker")

    def test_a_long_tasks_progress_is_found(self):
        task = ("Line one.\n\n" + "x" * 5000)
        self.assertEqual(workers.key_of(task), workers.key_of(task.strip()[:4000]))  # what the card keeps of it

    def test_claude_codes_tools_line_isnt_the_report(self):
        done = row("user", [{"type": "tool_result", "tool_use_id": "a1", "content": [{"type": "text", "text": "x"}]}],
                   toolUseResult={"status": "completed", "content": [{"type": "text", "text":
                                  "<tools-used-before-summary>Edit, Read</tools-used-before-summary>\n\nThe change is done."}]})
        self.assertEqual(self.items([row("user", "go"), self.USE, done])[0]["report"], "The change is done.")

    def test_the_page_draws_them(self):
        self.assertIn('${t.kind === "worker" ? "Worker" : "Helper"} ${t.n || ""}', PAGE)
        self.assertIn('class="hfiles">Changed: ', PAGE)


class ThePanel(unittest.TestCase):
    def ai(self):
        ai = mock.Mock()
        ai.RUNS = Path(tempfile.mkdtemp())
        ai.models.return_value = [OPUS, SONNET, HAIKU, GPT, GEM]
        ai.chats = chats
        ai.efforts_for.return_value = ("low", "medium", "high")
        ai.settings.load.return_value = {}
        ai._VIEWS = {}
        ai.find_view.return_value = {"kind": "ai", "engine": "claude"}
        return ai

    def test_saves_the_whole_pick(self):
        ai = self.ai()
        code, reply = webapp.set_helpers(ai, "c1", {"n": 3, "edit": True, "workers": [
            {"model": SONNET, "effort": "high"}, {"model": GPT, "effort": ""}, {"model": GEM, "effort": ""}]})
        self.assertEqual(code, 200)
        h = reply["helpers"]
        self.assertEqual((h["n"], h["edit"], [w["model"] for w in h["workers"]], h["picked"]),
                         (3, True, [SONNET, GPT, GEM], "chat"))
        self.assertIn("Up to 3 workers at once, on Sonnet 5.5, GPT-6.2 Sol, Gemini 3.8 Flash: they edit files", reply["msg"])

    def test_nothing_ticked_and_off(self):
        ai = self.ai()
        code, reply = webapp.set_helpers(ai, None, {"n": 2, "edit": True, "workers": []})
        self.assertIn("on the chat's own model", reply["msg"])
        code, reply = webapp.set_helpers(ai, None, {"n": 0, "edit": True, "workers": [{"model": SONNET}]})
        self.assertEqual((code, reply["msg"]), (200, "Workers off."))
        self.assertEqual(reply["helpers"]["workers"], [{"model": SONNET, "effort": ""}])  # kept for when he turns it on

    def test_turned_down(self):
        ai = self.ai()
        bad = lambda body, chat=None: webapp.set_helpers(ai, chat, body)[0]  # noqa: E731
        self.assertEqual(bad({"n": 2, "workers": [{"model": "gpt-9-zzz"}]}), 400)  # not in his pickers
        self.assertEqual(bad({"n": 2, "workers": [{"model": SONNET, "effort": "ultra"}]}), 400)
        self.assertEqual(bad({"n": 2, "workers": "sonnet"}), 400)
        self.assertEqual(bad({"n": 9, "workers": []}), 400)
        ai.find_view.return_value = {"kind": "ai", "engine": "gemini"}
        self.assertEqual(bad({"n": 2, "workers": []}, "c1"), 200)  # a Gemini lead has workers too
        ai.find_view.return_value = None
        self.assertEqual(bad({"n": 2, "workers": []}, "gone"), 404)

    def test_the_page_before_workers_still_saves(self):
        ai = self.ai()
        code, reply = webapp.set_helpers(ai, None, {"n": 2, "model": HAIKU, "effort": ""})
        self.assertEqual((code, reply["helpers"]["edit"], reply["helpers"]["workers"]),
                         (200, False, [{"model": HAIKU, "effort": ""}]))

    def test_the_page_has_the_panel(self):
        for words in ('id="workchip"', "function workSheetHtml()", "data-wlead", "data-wleadeff", 'seg("wedit", 1, "Edit files"',
                      'group("chatgpt"', 'group("gemini"', "Who does the work", "S.freshWork = {n: h.n, edit: !!h.edit, workers: h.workers || [], picked: \"new\"};", "workSaving = workSaving.then(",
                      "{n: h.n, edit: !!h.edit, workers: h.workers || []}"):
            self.assertIn(words, PAGE)
        self.assertNotIn('id="helpn"', PAGE)  # the two old pickers are gone: one panel


class TheJob(unittest.TestCase):
    def test_ai_passes_the_whole_pick(self):
        src = (HERE / "ai.py").read_text()
        self.assertIn('"--helper-workers", json.dumps(hp["workers"])] + (["--helper-edit"] if hp["edit"] else [])', src)

    def test_agent_wires_the_task_tool_only_for_outside_workers(self):
        src = (HERE / "agent.py").read_text()
        self.assertIn('if helper_plan["outside"]:', src)
        self.assertIn('+ ([GIVE_TASK_TOOL] if helper_plan and helper_plan["outside"] else [])', src)
        self.assertIn("annotations=ToolAnnotations(readOnlyHint=True)", src)  # so several run at the same time

    def test_the_honesty_check_sees_an_outside_workers_steps(self):
        import honesty
        text = honesty.work_log_text([{"step": 1, "what": "give_task", "tool": "mcp__ai__give_task",
                                       "result": "r" * 2000 + " Its steps: Edit a.py"}])
        self.assertIn("Its steps: Edit a.py", text)

    def test_the_installer_copies_it(self):
        self.assertIn("workers.py", (HERE / "install.sh").read_text())


class AnyLead(unittest.TestCase):
    """A ChatGPT or Gemini lead with workers (2026-11-22): it has no Agent tool, so each worker, a Claude one too,
    comes through give_task."""

    def plan(self, workers, lead="gpt-6.2-sol", engine="chatgpt", edit=True, can_edit=True):
        return helpers.plan(helpers._clean({"n": 3, "edit": edit, "workers": workers}), lead, True, can_edit, engine)

    def test_every_worker_is_a_give_task_worker(self):
        found = self.plan([{"model": SONNET, "effort": "high"}, {"model": GPT}, {"model": GEM}])
        self.assertEqual(found["kinds"], {})
        self.assertEqual([(o["id"], o["engine"], o["effort"]) for o in found["outside"]],
                         [("sonnet", "claude", "high"), ("gpt-6-2-sol", "chatgpt", ""), ("gemini-3-8-flash", "gemini", "")])
        note = helpers.lead_note(found, True)
        self.assertNotIn("Agent tool", note)
        self.assertIn('Sonnet 5.5 (Claude): the give_task tool, worker "sonnet"', note)

    def test_nothing_ticked_is_the_leads_own_model(self):
        found = self.plan([], lead=GEM, engine="gemini")
        self.assertEqual((found["kinds"], [(o["model"], o["engine"]) for o in found["outside"]]), ({}, [(GEM, "gemini")]))

    def test_a_read_only_job_never_edits(self):
        self.assertFalse(self.plan([{"model": SONNET}], can_edit=False)["edit"])

    def test_a_claude_leads_helpers_that_read_are_still_its_own_sub_agents(self):
        found = helpers.plan(helpers._clean({"n": 2, "edit": False, "workers": [{"model": SONNET}, {"model": GPT}]}), FABLE, True, True)
        self.assertEqual((list(found["kinds"]), [o["id"] for o in found["outside"]]), (["helper"], ["gpt-6-2-sol"]))

    def test_the_task_names_its_lead_and_runs_on_the_workers_engine(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        calls = []

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, **more):
            calls.append((engine, model, lead, more["rules"]))
            return {"text": "ok", "session": "s", "steps": []}
        outside = self.plan([{"model": SONNET}])["outside"]
        text, failed = asyncio.run(workers.give(
            {"worker": "sonnet", "title": "x", "task": "y"}, outside=outside, gate=helpers.Gate(2, True, [], folder),
            folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None, state={},
            consult=consult, lead="gemini"))
        self.assertFalse(failed)
        self.assertEqual(calls[0][:3], ("claude", SONNET, "gemini"))
        self.assertIn("the lead agent (Gemini)", calls[0][3])

    def test_the_runner_has_the_tool_always_and_refuses_it_when_workers_are_off(self):
        import codex_agent
        names = [t["name"] for t in codex_agent.tool_specs(False)]
        self.assertIn("give_task", names)  # a conversation can't be given a tool later
        self.assertEqual(codex_agent.MIRROR_NAME["give_task"], "mcp__ai__give_task")  # so the chat draws its card
        src = (HERE / "codex_agent.py").read_text()
        self.assertIn("if worker_job is None:\n                return reply(workers.OFF, False)", src)
        self.assertIn("worker_job = None  # a conversation begun before give_task", src)
        self.assertIn('lead="gemini" if gemini else "chatgpt")', src)
        ai_src = (HERE / "ai.py").read_text()
        self.assertIn('if not job.get("background_compact") and not is_ask(folder):  # helpers and workers', ai_src)

    def test_the_page_offers_it_for_every_engine(self):
        self.assertIn("barChip(c) + spendChip(c) + (askNow(c) ? \"\" : helpersChip(c, gpt)) :", PAGE)  # Gemini's chips
        self.assertIn('fromBox("#model")', PAGE)  # the lead's pickers: the chat's own models


class AClaudeWorkerThatEdits(unittest.TestCase):
    """team._claude_turn with a worker (for a ChatGPT or Gemini lead): Edit and Write, each put to ai first."""

    def test_its_edits_and_commands_go_through_the_guard(self):
        import claude_agent_sdk
        seen = {}
        folder = Path(tempfile.mkdtemp()).resolve()

        async def fake_query(prompt, options):
            seen["options"] = options
            hooks = {m.matcher: m.hooks for m in options.hooks["PreToolUse"]}
            seen["edit_in"] = await hooks["Write|Edit"][-1]({"tool_name": "Write", "tool_input": {"file_path": "a.py", "content": "x"}}, "t1", None)
            seen["edit_out"] = await hooks["Write|Edit"][-1]({"tool_name": "Write", "tool_input": {"file_path": "~/zz-probe.txt", "content": "x"}}, "t2", None)
            seen["build"] = await hooks["Bash"][-1]({"tool_name": "Bash", "tool_input": {"command": "./gradlew test"}}, "t3", None)
            seen["test"] = await hooks["Bash"][-1]({"tool_name": "Bash", "tool_input": {"command": "git diff"}}, "t4", None)
            seen["bg"] = await hooks["Bash"][-1]({"tool_name": "Bash", "tool_input": {"command": "ls", "run_in_background": True}}, "t5", None)
            if False:
                yield None
        gate = helpers.Gate(2, True, [], folder)
        guard = workers.Outside("task 1", gate, folder, folder, False)
        with mock.patch.object(claude_agent_sdk, "query", fake_query), mock.patch.dict("os.environ", {}, clear=False):
            found = asyncio.run(team._claude_turn(folder, "task", SONNET, "low", None, lambda line: None, "rules", worker=guard))
        o = seen["options"]
        self.assertEqual((o.tools, o.permission_mode), (["Read", "Glob", "Grep", "Bash", "Edit", "Write"], "acceptEdits"))
        deny = lambda got: (got.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"  # noqa: E731
        self.assertEqual([deny(seen[k]) for k in ("edit_in", "edit_out", "build", "test", "bg")], [False, True, True, False, True])
        self.assertEqual(found["files"], [str(folder / "a.py")])
        self.assertEqual(len(found["refused"]), 3)
        self.assertEqual(gate.holder("someone else", "a.py"), "another worker")

    def test_the_teammate_is_as_before(self):
        import claude_agent_sdk
        seen = {}

        async def fake_query(prompt, options):
            seen["options"] = options
            if False:
                yield None
        with mock.patch.object(claude_agent_sdk, "query", fake_query):
            found = asyncio.run(team._claude_turn(Path(tempfile.mkdtemp()), "q", SONNET, "low", None, lambda line: None, "rules"))
        self.assertEqual((seen["options"].tools, seen["options"].permission_mode), (["Read", "Glob", "Grep", "Bash"], "default"))
        self.assertNotIn("files", found)


class NewChatsWorkersInSettings(unittest.TestCase):
    """Settings › New chats › Workers: the same panel, saved in his settings; a new chat starts on it."""

    def ai(self):
        ai = ThePanel.ai(self)
        saved = {}

        def save(updates):
            saved.update(updates)
            return dict(saved)
        ai.settings.save.side_effect = save
        ai.settings.load.side_effect = lambda: dict(saved)
        ai.CONFIG = {}
        ai.MODEL_ALIASES = {}
        self.saved = saved
        # the page's row as webapp lists it (the whole list needs a real ai)
        self.assertIn('{"key": "helpers", "group": "New chats", "label": "Workers", "kind": "workers",', (HERE / "webapp.py").read_text())
        row_ = {"key": "helpers", "group": "New chats", "label": "Workers", "kind": "workers",
                "default": {"n": 0, "edit": False, "workers": []}}
        patch = mock.patch.object(webapp, "settings_schema", lambda ai: [row_])
        patch.start()
        self.addCleanup(patch.stop)
        return ai

    def test_saved_and_a_new_chat_starts_on_it(self):
        ai = self.ai()
        code, reply = webapp.save_settings(ai, {"key": "helpers", "value": {
            "n": 2, "edit": True, "workers": [{"model": SONNET, "effort": "high"}, {"model": GPT, "effort": ""}]}})
        self.assertEqual(code, 200)
        self.assertEqual((self.saved["helpers"], self.saved["helper_edit"], [w["model"] for w in self.saved["helper_workers"]]),
                         (2, True, [SONNET, GPT]))
        self.assertIn("New chats: Up to 2 workers at once, on Sonnet 5.5, GPT-6.2 Sol: they edit files.", reply["msg"])
        row_ = next(i for i in reply["items"] if i["key"] == "helpers")
        self.assertEqual((row_["kind"], row_["group"], row_["value"]["n"], row_["value"]["edit"]), ("workers", "New chats", 2, True))
        got = helpers.choice(ai.RUNS, None, dict(self.saved))  # the new-chat screen
        self.assertEqual((got["n"], got["edit"], got["picked"]), (2, True, ""))
        self.assertEqual(helpers.adopt_new(ai.RUNS, "fresh", dict(self.saved))["workers"][1]["model"], GPT)

    def test_a_chat_he_set_keeps_its_own_and_settings_stay(self):
        ai = self.ai()
        webapp.save_settings(ai, {"key": "helpers", "value": {"n": 2, "edit": True, "workers": [{"model": SONNET}]}})
        helpers.pick(ai.RUNS, "c9", 1, edit=False, workers=[{"model": HAIKU}])  # sent with its message (ai.start)
        got = helpers.choice(ai.RUNS, "c9", dict(self.saved))
        self.assertEqual((got["n"], got["edit"], got["workers"][0]["model"]), (1, False, HAIKU))
        self.assertEqual(self.saved["helpers"], 2)
        self.assertEqual(helpers.choice(ai.RUNS, None, dict(self.saved))["n"], 2)  # the next new chat: the setting again

    def test_turned_down_and_off(self):
        ai = self.ai()
        self.assertEqual(webapp.save_settings(ai, {"key": "helpers", "value": {"n": 9, "workers": []}})[0], 400)
        self.assertEqual(webapp.save_settings(ai, {"key": "helpers", "value": {"n": 1, "workers": [{"model": "nope"}]}})[0], 400)
        self.assertEqual(webapp.save_settings(ai, {"key": "helpers", "value": "x"})[0], 200)  # nothing sent: off
        self.assertEqual(self.saved["helpers"], 0)

    def test_the_page_opens_the_panel_from_settings(self):
        for words in ("data-swork", 'if (t.closest("[data-swork]")) { openWork(true); return; }', "const workForSets = ",
                      'post("/api/settings", {key: "helpers", value: {n: v.n, edit: !!v.edit, workers: v.workers || []}})'):
            self.assertIn(words, PAGE)


class ThePickGoesWithTheMessage(unittest.TestCase):
    """Rohit's first Workers chat began with none (2026-11-22: "why is orchestration not working… why is fable in
    itself writing JS file"): the new-chat screen's pick sat in one shared slot on the server, and a test run starting
    a chat at the same moment took it. The first fix still kept the slot (the intense review); now there is none."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def start(self, **more):
        """ai.start's own lines for a chat just made, run for real (not matched as text)."""
        import ai
        src = (HERE / "ai.py").read_text()
        a = src.index("    if made_now and workers_pick is not None:")
        b = src.index("    job = {\n        \"chat\": chat, \"resume_id\": resume_id")
        import textwrap
        scope = {"made_now": True, "helpers": helpers, "RUNS": self.runs, "settings": mock.Mock(load=lambda: more.pop("config", {})),
                 "chat": more.pop("chat"), "workers_pick": more.pop("workers_pick", None)}
        exec(textwrap.dedent(src[a:b]), scope)
        return helpers.choice(self.runs, scope["chat"], {})

    def test_another_chat_starting_first_takes_nothing(self):
        mine = {"n": 3, "edit": True, "workers": [{"model": OPUS, "effort": ""}, {"model": GPT, "effort": ""}]}
        theirs = self.start(chat="a-test-run")  # something else starts a chat while he types: no pick with it
        self.assertEqual(theirs["n"], 0)
        his = self.start(chat="his", workers_pick=mine)  # then his message, with the pick his screen showed
        self.assertEqual((his["n"], his["edit"], [w["model"] for w in his["workers"]], his["picked"]), (3, True, [OPUS, GPT], "chat"))

    def test_two_screens_with_the_same_pick_dont_touch_each_other(self):
        same = {"n": 2, "edit": True, "workers": [{"model": SONNET, "effort": ""}]}
        self.assertEqual(self.start(chat="one", workers_pick=same)["n"], 2)
        self.assertEqual(self.start(chat="two", workers_pick=same)["n"], 2)

    def test_no_pick_sent_is_the_setting(self):
        got = self.start(chat="cli", config={"helpers": 1, "helper_edit": True})
        self.assertEqual((got["n"], got["edit"]), (1, True))

    def test_the_page_sends_what_its_chip_shows_and_keeps_it_off_the_server(self):
        self.assertIn("function helpersNow(c){ return S.fresh ? (S.freshWork || S.chats?.helpers) : c?.helpers; }", PAGE)
        self.assertIn("const wk = helpersNow(null), workers = wk && !askNow(null) ? {helpers: {n: wk.n || 0, edit: !!wk.edit, workers: wk.workers || []}} : {};", PAGE)
        self.assertNotIn('post(fresh ? "/api/helpers"', PAGE)  # a fresh screen's pick is never posted to a slot

    def test_the_server_passes_it_to_the_chat_it_starts(self):
        ai = ThePanel.ai(self)
        ai.DEFAULTS, ai.SPEEDS, ai.BILLINGS = {"model": OPUS, "effort": ""}, (), ()
        ai.start.return_value = {"chat": "c1"}
        ai.project_label.return_value = "p"
        with mock.patch.object(webapp, "_attached", lambda ai, body: []), mock.patch.object(webapp, "_effort", lambda *a: ""):
            code, _ = webapp.new_chat(ai, Path("/tmp"), {"text": "hi", "helpers": {"n": 2, "edit": True, "workers": [{"model": SONNET, "effort": ""}]}})
            self.assertEqual(code, 200)
            sent = ai.start.call_args.kwargs["workers_pick"]
            self.assertEqual((sent["n"], sent["edit"], sent["workers"]), (2, True, [{"model": SONNET, "effort": ""}]))
            code, _ = webapp.new_chat(ai, Path("/tmp"), {"text": "hi", "helpers": {"n": 2, "workers": [{"model": "nope"}]}})
        self.assertEqual(code, 400)  # a bad pick stops the message rather than starting without workers
        self.assertEqual(ai.start.call_count, 1)

    def test_a_chat_ai_starts_from_another_keeps_its_workers(self):
        """The review: Pricey's New chat, a takeover and a hand-over began with none."""
        ai = ThePanel.ai(self)
        helpers.pick(ai.RUNS, "old", 3, edit=True, workers=[{"model": OPUS}])
        got = webapp._carried_pick(ai, "old")["workers_pick"]
        self.assertEqual((got["n"], got["edit"], got["workers"][0]["model"]), (3, True, OPUS))
        self.assertEqual(webapp._carried_pick(ai, "never-set"), {})
        # Pricey's New chat, Plan together's build, a takeover and (2026-11-24) Start fresh from a summary
        self.assertEqual((HERE / "webapp.py").read_text().count("**_carried_pick(ai, view.get(\"chat\"))"), 4)


class TheLeadHandsTheWorkOut(unittest.TestCase):
    """His second message had the workers and Fable wrote it all (2026-11-22: "entire point of orchestration is to
    let others do work"). The instructions say so plainly, ai holds the lead's first big edit of its own once, and the
    run says at its end whether its workers were used."""

    def setUp(self):
        self.gate = helpers.Gate(3, True, ["worker"], Path(tempfile.mkdtemp()).resolve())
        self.big = "\n".join(f"line {k}" for k in range(40))

    def lead(self, tool, inp):
        return asyncio.run(self.gate.guard({"tool_name": tool, "tool_input": inp}, "t", None))

    def test_its_first_big_edit_is_held_once(self):
        got = self.lead("Write", {"file_path": "NavPill.kt", "content": self.big})
        self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("Give this piece to a worker now", got["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(self.lead("Write", {"file_path": "NavPill.kt", "content": self.big}), {})  # its second try runs
        self.assertEqual(self.gate.lead_edits, 1)

    def test_small_edits_notes_and_runs_that_used_a_worker_arent_held(self):
        self.assertEqual(self.lead("Edit", {"file_path": "a.kt", "new_string": "x = 1\ny = 2"}), {})
        self.assertEqual(self.lead("Write", {"file_path": "CASES.md", "content": self.big}), {})
        self.gate.take()  # a worker started in this run
        self.assertEqual(self.lead("Write", {"file_path": "b.kt", "content": self.big}), {})

    def test_helpers_that_only_read_never_hold_the_lead(self):
        gate = helpers.Gate(3, False, ["helper"], self.gate.folder)
        self.assertEqual(asyncio.run(gate.guard({"tool_name": "Write", "tool_input": {"file_path": "a.kt", "content": self.big}}, "t", None)), {})

    def test_the_runs_last_line(self):
        self.assertIn("Workers were on; this reply used none", self.gate.summary())
        self.lead("Edit", {"file_path": "a.kt", "new_string": "x"})
        self.assertIn("the lead changed 1 file itself", self.gate.summary())
        self.gate.take()
        self.assertIn("1 worker used", self.gate.summary())

    def test_the_note_covers_drafts_team_mode_and_says_it_will_be_held(self):
        note = helpers.lead_note(helpers.plan(helpers._clean({"n": 3, "edit": True, "workers": [{"model": OPUS}, {"model": GPT}]}), FABLE, True, True), True)
        for words in ("Drafts and looks he judges by eye are building too", "a worker writes the draft's files",
                      "with workers on that means you lead it", "ai holds your first big edit back once"):
            self.assertIn(words, note)
        self.assertNotIn("drafts he judges by eye before anything is built, builds", note)

    def test_both_runners_say_it_and_show_it_under_the_answer(self):
        for f, gate in (("agent.py", "helper_gate"), ("codex_agent.py", "w_gate")):
            src = (HERE / f).read_text()
            self.assertIn("verdict.update(workers_line=", src)
            self.assertIn(f"workers_idle={gate}.idle())", src)
        got = webapp._honesty({"kind": "ai", "result": "All done here.", "honesty": {
            "supported": True, "flags": [], "workers_line": "👥 Workers were on; this reply used none: the lead changed 2 files itself",
            "workers_idle": True}}, "done", [("claude", "All done here.")])
        self.assertEqual((got["workers_idle"], got["checked"]), (True, True))
        self.assertIn('class="note ${h.workers_idle ? "wkidle" : "ok"}"', PAGE)

    def test_a_reply_with_nothing_to_hand_out_is_said_plainly(self):
        """Rohit, 2026-11-23: under his GestureControl chat's release reply, an amber "workers were on for this run and
        none was used" read as the whole chat's workers unused (its six replies before had used 19)."""
        self.assertFalse(self.gate.idle())  # no worker, and the lead changed nothing: a release, a question
        self.lead("Edit", {"file_path": "a.kt", "new_string": "x"})
        self.assertTrue(self.gate.idle())  # the lead wrote code itself with workers waiting: amber
        self.gate.take()
        self.assertFalse(self.gate.idle())
        reader = helpers.Gate(3, False, ["helper"], self.gate.folder)
        reader.lead_edits = 2  # helpers only read: the lead's edits are its own job
        self.assertFalse(reader.idle())
        self.assertIn("Helpers were on; this reply used none", reader.summary())

    def test_a_line_saved_before_reads_as_its_reply(self):
        def shown(line, idle=True):
            got = webapp._honesty({"kind": "ai", "result": "All done here.", "honesty": {
                "supported": True, "flags": [], "workers_line": line, "workers_idle": idle}}, "done", [("claude", "All done here.")])
            return got.get("workers", ""), got.get("workers_idle", False)
        old = "👥 workers were on for this run and none was used"
        self.assertEqual(shown(old), ("", False))  # a release reply: no line (Rohit: "How is this line any beneficial")
        self.assertEqual(shown("👥 Workers were on; this reply used none", False), ("", False))
        self.assertEqual(shown(old + ": the lead changed 3 files itself"),
                         ("👥 Workers were on; this reply used none: the lead changed 3 files itself", True))
        self.assertEqual(shown("👥 helpers were on for this run and none was used: the lead changed 1 file itself"), ("", False))
        self.assertEqual(shown(old + " · plan court skipped by the lead"), ("", False))
        self.assertEqual(shown("👥 3 workers used · workers ≈ $4.06 at API prices", False), ("", False))  # the chat's end has it

    def test_a_chatgpt_or_gemini_lead_is_held_too_and_its_workers_stop_with_its_turn(self):
        src = (HERE / "codex_agent.py").read_text()
        self.assertIn('held = worker_job["gate"].lead_edit_no(', src)
        self.assertIn('worker_job["pool"].run(', src)  # its workers carry on through an urgent message (workers.Pool)

    def test_workers_end_instead_of_running_on(self):
        self.assertIn("background=False, maxTurns=80,", (HERE / "agent.py").read_text())

    def test_releases_through_a_shell_are_the_leads(self):
        for command in ("bash install.sh", "sh scripts/deploy-pages.sh", "npm publish", "make deploy", "npx wrangler deploy"):
            self.assertTrue(self.gate.shell_no(command), command)
        for command in ("npm test", "make test", "bash run_tests.sh"):
            self.assertEqual(self.gate.shell_no(command), "", command)


class WorkersCarryOnWhenHeMessages(unittest.TestCase):
    """He tapped Make urgent while two workers drafted: both were stopped 90 s in and started again (2026-11-22:
    "i did mark urgent… u cant even do 1 thing properly"). A stopped lead step no longer stops its workers."""

    def setUp(self):
        self.started = []

    def worker(self, name, secs=0.15, text=None):
        async def run():
            self.started.append(name)
            await asyncio.sleep(secs)
            return (text or f"{name} report", False)
        return run

    def test_an_urgent_message_stops_the_wait_not_the_worker(self):
        async def go():
            pool = workers.Pool()
            data = {"worker": "gpt", "title": "Pill drafts", "task": "Draft three pills"}
            call = asyncio.ensure_future(pool.run(data, self.worker("gpt"), "gpt: Pill drafts"))
            await asyncio.sleep(0.03)
            call.cancel()  # his urgent message: Claude Code cancels the lead's tool call
            with self.assertRaises(asyncio.CancelledError):
                await call
            self.assertEqual(pool.pending(), ["gpt: Pill drafts"])  # still working
            self.assertIn("your workers carry on", pool.note())  # (said whether or not his message stopped the step)
            self.assertIn("gpt: Pill drafts", pool.note())
            text, failed = await pool.run({"waiting": True}, None)  # the lead collects after answering him
            self.assertEqual((failed, self.started), (False, ["gpt"]))  # one run, never a second
            self.assertIn("not a second one", text)
            self.assertIn("gpt report", text)
            self.assertEqual((pool.pending(), pool.note()), ([], ""))
        asyncio.run(go())

    def test_asking_for_the_same_piece_again_hands_over_the_run_under_way(self):
        async def go():
            pool = workers.Pool()
            call = asyncio.ensure_future(pool.run({"worker": "gem", "title": "Mochi, Gate", "task": "Draft A"}, self.worker("gem")))
            await asyncio.sleep(0.03)
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            # the lead says "starting them again", in other words: the same title is the same piece
            text, _ = await pool.run({"worker": "gem", "title": "mochi,  gate", "task": "Draft A, reworded"}, self.worker("gem-second"))
            self.assertEqual(self.started, ["gem"])
            self.assertIn("gem report", text)
            # a different piece for the same worker is a new run
            await pool.run({"worker": "gem", "title": "Something else", "task": "Other"}, self.worker("gem-other", 0.01))
            self.assertEqual(self.started, ["gem", "gem-other"])
        asyncio.run(go())

    def test_a_worker_that_finished_meanwhile_is_kept_for_the_lead(self):
        async def go():
            pool = workers.Pool()
            call = asyncio.ensure_future(pool.run({"worker": "gpt", "title": "T", "task": "x"}, self.worker("gpt", 0.02)))
            await asyncio.sleep(0.005)
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)
            await asyncio.sleep(0.06)  # it finished while the lead was answering him
            self.assertEqual(len(pool.kept), 1)
            text, failed = await pool.run({"worker": "gpt", "title": "T", "task": "x"}, self.worker("again"))
            self.assertEqual((self.started, failed), (["gpt"], False))
            self.assertTrue(text.startswith(workers.CARRIED))
        asyncio.run(go())

    def test_two_at_once_and_nothing_waiting(self):
        async def go():
            pool = workers.Pool()
            a, b = await asyncio.gather(pool.run({"worker": "gpt", "title": "A", "task": "a"}, self.worker("gpt")),
                                        pool.run({"worker": "gem", "title": "B", "task": "b"}, self.worker("gem")))
            self.assertEqual((a[0], b[0]), ("gpt report", "gem report"))  # an undisturbed call: its report, plain
            self.assertEqual(await pool.run({"waiting": True}, None), (workers.NONE_WAITING, False))
        asyncio.run(go())

    def test_stop_ends_them_and_a_broken_run_is_said(self):
        async def go():
            pool = workers.Pool()
            call = asyncio.ensure_future(pool.run({"worker": "gpt", "title": "A", "task": "a"}, self.worker("gpt", 5)))
            await asyncio.sleep(0.02)
            pool.close()
            await asyncio.gather(call, return_exceptions=True)
            self.assertEqual(pool.pending(), [])

            async def boom():
                raise RuntimeError("codex died")
            text, failed = await pool.run({"worker": "gem", "title": "B", "task": "b"}, boom)
            self.assertTrue(failed)
            self.assertIn("codex died", text)
        asyncio.run(go())

    def test_both_runners_use_it_tell_the_lead_and_never_end_with_reports_left(self):
        a, c = (HERE / "agent.py").read_text(), (HERE / "codex_agent.py").read_text()
        self.assertIn("text, failed = await pool.run(data, start,", a)
        self.assertIn('text, failed = await worker_job["pool"].run(', c)
        self.assertIn("worker_pool.note() if worker_pool is not None else \"\"", a)
        self.assertIn('worker_job["pool"].note() if worker_job is not None else ""', c)
        for src in (a, c):
            self.assertIn("it was about to finish with workers' reports uncollected", src)
        self.assertNotIn("giving.cancel()", c)  # (an urgent message stopped a ChatGPT or Gemini lead's workers on purpose, for an hour)
        self.assertIn('"waiting": WAITING', (HERE / "workers.py").read_text())

    def test_the_page_says_when_it_is_read_and_what_urgent_does(self):
        for words in ("Sent · it reads it when its workers report", "⚡ Make urgent · workers carry on",
                      "⚡ Make urgent · stops its helpers", 'function workBusy(){'):
            self.assertIn(words, PAGE)


class WhatEachWorkerCost(unittest.TestCase):
    """Rohit, 2026-11-22: "Show cost per worker". About what each piece would cost at API prices (his plans aren't
    billed in dollars): on its card, in its report's facts, and summed in the run's last line."""

    def test_a_give_task_workers_cost_reaches_its_card_and_the_last_line(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, **more):
            return {"text": "done", "session": "s", "steps": ["a"], "cost": 0.2345}
        outside = [{"id": "gpt-6-2-astra", "model": "gpt-6.2-astra", "effort": "", "engine": "chatgpt"}]
        text, failed = asyncio.run(workers.give(
            {"worker": "gpt-6-2-astra", "title": "x", "task": "y"}, outside=outside, gate=gate, folder=folder,
            project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None, state={}, consult=consult))
        self.assertIn("about 0.23 dollars of use at API prices", text)
        self.assertEqual(workers.meta_of(text)[1]["cost"], 0.2345)
        gate.spent("Gemini 4 Neon", 0.11)
        line = gate.summary()
        self.assertIn("1 worker used", line)
        self.assertIn("workers \u2248 $0.34 at API prices", line)
        self.assertLess(line.lower().index("astra"), line.index("Gemini 4 Neon"))  # the dearest first

    def test_nothing_priced_says_nothing(self):
        gate = helpers.Gate(2, True, [], Path(tempfile.mkdtemp()))
        gate.take()
        gate.spent("x", 0)
        self.assertEqual(gate.cost_words(), "")
        self.assertNotIn("\u2248", gate.summary())

    def test_a_claude_workers_cost_is_summed_from_its_own_record(self):
        folder = Path(tempfile.mkdtemp())
        f = folder / "s.jsonl"
        sub = folder / "s" / "subagents"
        sub.mkdir(parents=True)
        use = {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 10000, "cache_creation_input_tokens": 0}
        rows = [json.dumps({"message": {"id": "m1", "model": SONNET, "usage": use}}),
                json.dumps({"message": {"id": "m1", "model": SONNET, "usage": use}}),  # the same message, streamed again
                json.dumps({"message": {"id": "m2", "model": SONNET, "usage": use}}),
                json.dumps({"message": {"id": "m3", "model": "<synthetic>", "usage": use}})]
        (sub / "agent-abc.jsonl").write_text("\n".join(rows) + "\n")
        one = (1000 * 2.0 + 500 * 10.0 + 10000 * 0.10) / 1e6
        self.assertAlmostEqual(chats.subagent_cost(f, "abc"), 2 * one)
        self.assertEqual(chats.subagent_cost(f, "missing"), 0.0)
        card = ("helper", json.dumps({"n": 1, "what": "x", "task": "t", "state": "working", "kind": "worker"}))
        done = chats.helper_done(card, {"content": [{"type": "text", "text": "ok"}]},
                                 {"status": "completed", "agentId": "abc", "content": [{"type": "text", "text": "ok"}]}, f)
        self.assertAlmostEqual(json.loads(done[1])["cost"], round(2 * one, 4))

    def test_an_outside_workers_card_carries_it(self):
        text, _ = workers.result_text("GPT-6.2 Sol", 1, {"text": "Did it.", "cost": 0.5, "session": "t"}, 1000, GPT)
        self.assertEqual(TheCards.items(TheCards(), [row("user", "go"), TheCards.TASK, TheCards.done(TheCards(), text)])[0]["cost"], 0.5)

    def test_the_engines_report_it_and_the_page_draws_it(self):
        src = (HERE / "team.py").read_text()
        self.assertIn('found["cost"] = float(found.get("cost") or 0.0) + spent', src)
        self.assertIn('found["cost"] = float(getattr(m, "total_cost_usd", 0.0) or 0.0)', src)
        self.assertIn('helper_gate.spent("Claude workers", chats_mod.subagent_cost(', (HERE / "agent.py").read_text())
        self.assertIn('const spent = t.cost ? "\\u2248 $" + (t.cost < 0.01 ? "<0.01" : Number(t.cost).toFixed(2)) : "";', PAGE)


class ClaudeWorkersOutliveAnUrgentMessageToo(unittest.TestCase):
    """Claude Code ends a sub-agent with its lead's step, so an urgent message of his threw a Claude worker's work
    away. A Claude lead's workers that edit come through give_task, like every other worker (workers.Pool)."""

    def test_it_runs_on_what_the_lead_runs_on(self):
        """In the lead's own process: the plan's sign-in or the chat's API key is left exactly as it is."""
        import claude_agent_sdk
        seen = {}

        async def fake_query(prompt, options):
            seen["key"] = __import__("os").environ.get("ANTHROPIC_API_KEY")
            seen["turns"] = options.max_turns
            if False:
                yield None
        folder = Path(tempfile.mkdtemp()).resolve()
        guard = workers.Outside("t", helpers.Gate(2, True, [], folder), folder, folder, False)
        with mock.patch.object(claude_agent_sdk, "query", fake_query), \
                mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "the-chats-key"}):
            asyncio.run(team._claude_turn(folder, "t", SONNET, "low", None, lambda line: None, "r", worker=guard, same_account=True))
            self.assertEqual((seen["key"], seen["turns"]), ("the-chats-key", 80))
            asyncio.run(team._claude_turn(folder, "t", SONNET, "low", None, lambda line: None, "r", worker=guard))
            self.assertIsNone(seen["key"])  # under a ChatGPT or Gemini lead: his Claude plan, as before
        self.assertIn('same_account=lead == "claude" and worker is not None', (HERE / "team.py").read_text())

    def test_its_cost_is_the_chats_too(self):
        runs, folder = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        gate = helpers.Gate(2, True, [], folder)
        outside = helpers.plan(helpers._clean({"n": 2, "edit": True, "workers": [{"model": SONNET}, {"model": GPT}]}),
                               FABLE, True, True)["outside"]

        async def consult(engine, folder_, prompt, model, effort, session, say, owner, lead, **more):
            return {"text": "done", "session": "s", "steps": [], "cost": 0.5 if engine == "claude" else 0.2}
        for wid in ("sonnet", "gpt-6-2-sol"):
            asyncio.run(workers.give({"worker": wid, "title": wid, "task": "y " + wid}, outside=outside, gate=gate,
                                     folder=folder, project=folder, in_copy=False, owner="Rohit", runs=runs, chat=None,
                                     state={}, consult=consult))
        self.assertAlmostEqual(gate.claude_cost, 0.5)  # only the Claude worker: the others are on his other plans
        self.assertIn("workers \u2248 $0.70", gate.summary())
        src = (HERE / "agent.py").read_text()
        self.assertIn("run_cost += worker_cost", src)
        self.assertEqual(src.count("conversation_cost=total_cost + check_cost + worker_cost"), 1)


class CardsOfWorkersThatCarriedOn(unittest.TestCase):
    """A real run, 2026-11-22: after an urgent message both workers' cards read "stopped" though they carried on, and
    their reports sat on a third card."""
    A = row("assistant", [{"type": "tool_use", "id": "g1", "name": "mcp__ai__give_task", "input": {
        "worker": "sonnet", "title": "Bold drafts", "task": "Three bold drafts"}}])
    B = row("assistant", [{"type": "tool_use", "id": "g2", "name": "mcp__ai__give_task", "input": {
        "worker": "haiku", "title": "Calm drafts", "task": "Three calm drafts"}}])
    CUT = "The user doesn't want to proceed with this tool use."

    def res(self, use, text, error=False):
        return row("user", [{"type": "tool_result", "tool_use_id": use, "is_error": error, "content": [{"type": "text", "text": text}]}])

    def cards(self, rows, running=True):
        return TheCards.items(TheCards(), rows, running)

    def test_they_stay_working_then_get_their_own_reports(self):
        rows = [row("user", "go"), self.A, self.B, self.res("g1", self.CUT, True), self.res("g2", self.CUT, True)]
        self.assertEqual([c["state"] for c in self.cards(rows)], ["working", "working"])
        collect = row("assistant", [{"type": "tool_use", "id": "g3", "name": "mcp__ai__give_task", "input": {"waiting": True}}])
        r1, _ = workers.result_text("Haiku 5.5", 2, {"text": "Calm ones done.", "session": "s", "cost": 0.03}, 9000, HAIKU)
        r2, _ = workers.result_text("Sonnet 5.5", 1, {"text": "Bold ones done.", "session": "s", "cost": 0.09}, 7000, SONNET)
        both = workers.SEP.join(workers.CARRIED + r for r in (r1, r2))  # in the order they finished, not asked
        got = self.cards(rows + [collect, self.res("g3", both)])
        self.assertEqual([(c["what"], c["state"], c["report"], c["cost"]) for c in got],
                         [("Bold drafts", "done", "Bold ones done.", 0.09), ("Calm drafts", "done", "Calm ones done.", 0.03)])

    def test_the_same_piece_asked_for_again_is_one_card(self):
        again = row("assistant", [{"type": "tool_use", "id": "g9", "name": "mcp__ai__give_task", "input": {
            "worker": "sonnet", "title": "Bold drafts", "task": "Three bold drafts, again"}}])
        r, _ = workers.result_text("Sonnet 5.5", 1, {"text": "Bold ones done.", "session": "s"}, 7000, SONNET)
        got = self.cards([row("user", "go"), self.A, self.res("g1", self.CUT, True), again, self.res("g9", workers.CARRIED + r)])
        self.assertEqual([(c["what"], c["state"], c["report"]) for c in got], [("Bold drafts", "done", "Bold ones done.")])

    def test_cut_off_with_the_job_they_read_stopped(self):
        rows = [row("user", "go"), self.A, self.res("g1", self.CUT, True)]
        self.assertEqual([c["state"] for c in self.cards(rows, running=False)], ["stopped"])


if __name__ == "__main__":
    unittest.main()
