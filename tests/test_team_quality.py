"""Team mode judges the result, not only the steps (2026-11-10, after a day of keyboard drafts both engines said fell
short of Lantern still reaching Rohit, and reviews spent on wording and notes files):
- a review says first whether the result gives him what he asked for ("Result: falls short"), and that blocks;
- the teammate gets the notes Claude keeps on his feedback, and the words of the card the lead ended on;
- a turn that only edited the lead's own notes or stopped a server isn't reviewed.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import team  # noqa: E402

SHORT = ("CHANGES NEEDED\nIN SHORT: Result: falls short: still a dark keyboard with a stripe · Work: draft builds · "
         "Report: accurate\n- [must fix · every time · read in code · result] renders/a.png: no light from the keys; "
         "try a warm glow from inside each key")


class ReviewJudgesTheResult(unittest.TestCase):
    def test_the_review_asks_for_the_result_first(self):
        ask = team.REVIEW_ASK
        self.assertIn("judge the result itself", ask)
        self.assertIn("the look is the work", ask)
        self.assertNotIn("leave out pure style preferences", ask)
        self.assertIn("about: result", ask)
        self.assertIn("motion (an animation, a transition, an unlock) shown only as still pictures", ask)

    def test_falling_short_is_its_own_label_and_blocks(self):
        self.assertEqual(team.review_label(SHORT), "result")
        self.assertTrue(team.result_short(SHORT))
        self.assertEqual([(p["about"], p["blocks"]) for p in team.review_points(SHORT)], [("result", True)])
        self.assertEqual(team.review_label("APPROVED\nIN SHORT: Result: meets your ask · Work: fine"), "approved")

    def test_the_lead_is_told_not_to_show_it(self):
        note = team.review_note("chatgpt", SHORT, 1, 3)
        self.assertIn("Still show him the result", note)
        self.assertIn("he decides, not you two", note)
        self.assertNotIn("Still show him", team.review_note("chatgpt", "CHANGES NEEDED\n- [must fix · every time · "
                                                            "reproduced · code] a.kt:1: x", 1, 3))

    def test_the_report_alone_never_says_falls_short(self):
        r = ("CHANGES NEEDED\nIN SHORT: Result: meets your ask · Report: one number wrong\n"
             "- [must fix · every time · read in code · report] reply: the number is an estimate")
        self.assertEqual(team.review_label(r), "approved")  # a report point is FYI now (2026-11-28): never sent back

    def test_teammate_judges_with_its_own_eye(self):
        rules = team.TEAMMATE_RULES.format(me="ChatGPT", lead="Claude", owner="Rohit")
        self.assertIn("second designer and critic", rules)
        self.assertIn("opinion is not evidence", rules)
        self.assertIn("agreeing with it is not a review", team.ASK_TEAMMATE)

    def test_the_lead_asks_without_its_opinion_and_shows_him_everything(self):
        import agent
        rule = agent.TEAM_RULE.format(partner="ChatGPT", name="Rohit")
        self.assertIn("without your opinion in the", rule)
        self.assertIn("show Rohit every result you made", rule)
        self.assertIn("never hold a result back", rule)

    def test_a_plan_choice_against_his_feedback_is_not_even(self):
        self.assertIn("is not an even choice", team.JOINT_SHAPE)


class TheTeammateKnowsHisFeedback(unittest.TestCase):
    def test_notes_reach_the_briefing_and_the_own_plan(self):
        with tempfile.TemporaryDirectory() as home:
            proj = Path(home) / "Proj"
            proj.mkdir()
            with mock.patch.object(Path, "home", return_value=Path(home)):
                d = team.notes_dir(proj)
                d.mkdir(parents=True)
                (d / "MEMORY.md").write_text("- [Round 16](r16.md) — 'same same blue purple'\n")
                brief = team.briefing("Make a keyboard", "Here it is", [], proj, None)
                plan = team.TOGETHER_ASK.format(owner="Rohit", lead="Claude", task="x", notes=team.notes_part(proj))
        self.assertIn("same same blue purple", brief)
        self.assertIn(str(d), brief)
        self.assertIn("same same blue purple", plan)

    def test_no_notes_no_part(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.object(Path, "home", return_value=Path(home)):
            self.assertEqual(team.notes_part(Path(home) / "Nothing"), "")

    def test_the_cards_words_reach_the_reviewer(self):
        out = team.briefing("x", "Pick an option on the card.", None, Path("/tmp"), None,
                            asked={"question": "One more sheet?", "options": ["One more sheet", "Stop here"],
                                   "details": ["Six renders", ""], "why": "Built in the app they'd look the same."})
        self.assertIn("What the card says: Built in the app they'd look the same.", out)
        self.assertIn("One more sheet (Six renders) / Stop here", out)


class WhatIsWorthAReview(unittest.TestCase):
    def worth(self, work):
        with mock.patch.object(ai.undo, "changed_since", return_value=False):
            return ai.worth_review(Path("/Users/r/Proj"), {"snapshot": "abc"}, {"work": work})

    def test_only_the_leads_notes_or_a_server_stop(self):
        notes = str(Path.home() / ".claude/projects/-Users-r-Proj/memory/MEMORY.md")
        self.assertFalse(self.worth([{"tool": "Edit", "exact": notes}]))
        self.assertFalse(self.worth([{"tool": "Bash", "exact": "pkill -f serve.py; launchctl unload x.plist"}]))
        self.assertFalse(self.worth([{"tool": "Write", "exact": "/private/tmp/scratch/a.png"}]))

    def test_real_work_still_is(self):
        self.assertTrue(self.worth([{"tool": "Edit", "exact": "/Users/r/Proj/app/A.kt"}]))
        self.assertTrue(self.worth([{"tool": "Bash", "exact": "pkill -f serve.py && ./gradlew assembleDebug"}]))
        self.assertTrue(self.worth([{"tool": "Bash", "exact": "adb install -r app.apk"}]))


if __name__ == "__main__":
    unittest.main()


class CasesFirst(unittest.TestCase):
    """2026-11-10: the cases come from his request and CASES.md, both engines list them, and the review fails a case
    that wasn't tested and isn't reported as not checked."""

    def test_the_take_lists_its_own_cases(self):
        p = team.TAKE_ASK.format(owner="Rohit", lead="Claude", task="x", history="", notes="")
        self.assertIn("The cases it must be checked against", p)
        self.assertIn("CASES.md", p)

    def test_the_review_checks_coverage(self):
        self.assertIn("Coverage:", team.REVIEW_ASK)
        self.assertIn("check the risky ones yourself", team.REVIEW_ASK)
        self.assertIn("has a case table, or CASES.md was updated, is not yours to review", team.REVIEW_ASK)  # (2026-11-28)

    def test_both_leads_get_the_rule(self):
        import agent
        import codex_agent
        self.assertIn("before you build or change anything, write down the cases".lower(),
                      agent.VERIFY_RULE.format(name="Rohit").lower())
        import inspect
        self.assertIn("VERIFY_RULE", inspect.getsource(codex_agent))
        self.assertIn("VERIFY_RULE.format(name=owner)", inspect.getsource(agent.run))


class CasesEnforced(unittest.TestCase):
    """ai checks the case table and CASES.md itself (agent.cases_gap): a real run skipped both with the rule given."""
    TABLE = "| Case | How checked | Result |\n|---|---|---|\n| empty list | real run | 0 open, 0 done |"

    def gap(self, work, text, with_cases=False):
        import agent
        with tempfile.TemporaryDirectory() as d:
            if with_cases:
                (Path(d) / "CASES.md").write_text("x")
            edits = [{"tool": "Edit", "exact": f"{d}/todo.py"}] if work == "edit" else \
                [{"tool": "Edit", "exact": "/tmp/scratch.py"}, {"tool": "Read", "exact": f"{d}/todo.py"}] if work == "scratch" \
                else [{"tool": "Bash", "exact": "$ python3 todo.py count"}]
            return agent.cases_gap(Path(d), edits, text)

    def test_nothing_edited_nothing_asked(self):
        self.assertEqual(self.gap("bash", "no table"), "")
        self.assertEqual(self.gap("scratch", "no table"), "")

    def test_edited_without_table_or_cases(self):
        self.assertEqual(self.gap("edit", "done"), "your answer has no case table and the project has no CASES.md")

    def test_edited_with_both(self):
        self.assertEqual(self.gap("edit", "Done.\n" + self.TABLE, with_cases=True), "")

    def test_only_cases_missing(self):
        self.assertEqual(self.gap("edit", self.TABLE), "the project has no CASES.md")

    def test_the_notes(self):
        import agent
        self.assertIn("call ask_rohit again", agent.cases_note("x", True))
        self.assertNotIn("ask_rohit", agent.cases_note("x", False))
        self.assertIn("not checked", agent.cases_note("x", False))

    def test_both_runners_enforce_it(self):
        import inspect
        import agent
        import codex_agent
        self.assertEqual(inspect.getsource(agent.run).count("cases_gap, folder, work") +
                         inspect.getsource(agent.run).count("cases_gap(folder, work"), 2)  # card, and the end
        self.assertEqual(inspect.getsource(codex_agent.run).count("agent.cases_gap,"), 2)

    def test_a_script_edit_counts(self):
        # 2026-11-10, real run: Claude changed todo.py with a python script in the shell; no edit step was seen
        import agent
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            run = lambda *a: subprocess.run(["git", "-C", d, *a], capture_output=True, check=True)
            run("init", "-q")
            (Path(d) / "todo.py").write_text("a = 1\n")
            run("add", "-A")
            run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
            (Path(d) / "todo.py").write_text("a = 1\nb = 2\n")  # uncommitted before the run starts
            mark = agent.project_mark(Path(d))
            bash = [{"tool": "Bash", "exact": "$ python3 - <<EOF ..."}]
            self.assertEqual(agent.cases_gap(Path(d), bash, "done", mark), "")  # nothing changed yet
            (Path(d) / "todo.py").write_text("a = 1\nb = 3\n")
            self.assertIn("no case table", agent.cases_gap(Path(d), bash, "done", mark))
            (Path(d) / "new.py").write_text("x")
            self.assertNotEqual(agent.project_mark(Path(d)), mark)
            self.assertIsNone(agent.project_mark(Path(d) / "nope"))


class PreviewLinks(unittest.TestCase):
    """A preview that dies with its job is already gone when Rohit gets the link (2026-11-12)."""

    def test_both_leads_require_independent_reachable_preview_hosts(self):
        import inspect
        import agent
        import codex_agent
        rule = agent.VERIFY_RULE.format(name="Rohit")
        # since 2026-12-07 ai hosts it (previewtool.py): ChatGPT's sandbox refused launchctl, so its previews never started
        for requirement in ("start_preview tool", "outside your session and any sandbox",
                            "Never write a launchd plist or run launchctl for a preview", "after the\ntool returns",
                            "from the target device", "not a browser UI", "until his review", "stop it with stop_preview"):
            self.assertIn(requirement, rule)
        self.assertIn("agent.VERIFY_RULE.format(name=owner)", inspect.getsource(codex_agent.instructions))
        self.assertIn("VERIFY_RULE.format(name=owner)", inspect.getsource(agent.run))


class OutlivesTheTurn(unittest.TestCase):
    """2026-11-16: a 25-minute recorder for his 5 checks was stopped when the chat handed him the card."""

    def test_both_leads_are_told(self):
        import inspect
        import agent
        import codex_agent
        rule = agent.VERIFY_RULE.format(name="Rohit")
        for requirement in ("must keep running after you hand over", "asking him a question card ends it too",
                            "ends by itself", "start_new_session=True", "Not `nohup … &`", "not `launchctl submit`",
                            "writing fresh output", "kill it if you need it to stop early"):
            self.assertIn(requirement, rule)
        self.assertIn("agent.VERIFY_RULE.format(name=owner)", inspect.getsource(codex_agent.instructions))
        self.assertIn("VERIFY_RULE.format(name=owner)", inspect.getsource(agent.run))


class NoEarlyLook(unittest.TestCase):
    """The early look is gone (2026-11-25, Rohit: "tell me when its 100% done... dont 80% me"; it came in 2026-11-11):
    no lead is told to stop at a rough version, no card offers or keeps the mark, nothing skips the case table for it
    and no review goes easy on one."""
    CARD = {"question": "Carry on with this look?", "options": [{"label": "Carry on", "description": "finish it"},
                                                               {"label": "Change it…", "description": "say how"}]}

    def test_both_leads_are_told_no_early_looks(self):
        import agent
        self.assertIn("No early looks", agent.VERIFY_RULE)
        self.assertNotIn("early_look true", agent.VERIFY_RULE)
        self.assertNotIn("alongside what he uses", agent.VERIFY_RULE)

    def test_no_card_offers_or_keeps_it(self):
        import inspect
        import agent
        import chats
        import codex_agent
        self.assertNotIn("early_look", chats.ask_card({**self.CARD, "early_look": True}))
        self.assertNotIn('"early_look": {"type"', inspect.getsource(agent.ask_server))
        ask = next(t for t in codex_agent.tool_specs(False) if t["name"] == codex_agent.ASK_TOOL)
        self.assertNotIn("early_look", ask["inputSchema"]["properties"])

    def test_nothing_skips_the_table_for_it(self):
        import inspect
        import agent
        import codex_agent
        self.assertFalse(hasattr(agent, "early_look"))
        self.assertNotIn("early_look", inspect.getsource(agent.run))
        self.assertNotIn("early_look", inspect.getsource(codex_agent.run))

    def test_no_review_goes_easy_on_one(self):
        asked = {"question": "Carry on with this look?", "options": ["Carry on", "Change it…"], "early_look": True}
        b = team.briefing("Make the unlock animation", "Early look: frames attached.", [], Path("/tmp"), None,
                          asked=asked)
        self.assertNotIn("EARLY LOOK", b)

