"""Checkpoint reviews and warnings that must be answered (2026-11-10, Rohit's Home animations chat: hours of builds on
his phone in one run were never reviewed, and a teammate's warning about a late start was built over).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import team  # noqa: E402

REVIEW = ("CHANGES NEEDED\nIN SHORT: Result: starts late · Work: builds · Report: fine\n"
          "- [must fix · every time · reproduced · result] UnlockStage.kt:116: waits for the lock screen; start at once\n"
          "CHECKED\nRead in full: UnlockStage.kt\nOnly searched or skimmed: nothing\nRan: nothing\nNot looked at: nothing")
BUILD = [{"tool": "Edit", "exact": "/p/app/UnlockStage.kt"}, {"tool": "Bash", "exact": "adb install -r app.apk"}]


class TheNote(unittest.TestCase):
    def test_a_checkpoint_is_its_review_card(self):
        note = team.checkpoint_note("chatgpt", REVIEW, 2)
        self.assertIn("don't install or change what's on his phone until he answers", note)
        got = chats._team_items(note, Path("/x"))
        self.assertEqual(len(got), 1)
        card = json.loads(got[0][1])
        self.assertEqual((card["kind"], card["checkpoint"], card["label"]), ("review", 2, "result"))
        self.assertIn("UnlockStage.kt:116", card["text"])
        self.assertIn("Read in full", card["checked"])

    def test_it_reaches_the_lead_as_the_teammate_not_as_him(self):
        note = team.checkpoint_note("chatgpt", REVIEW, 1)
        self.assertEqual(agent.split_team([note]), ([note], []))

    def test_prompts(self):
        self.assertIn("He is testing it now", team.CHECKPOINT_ASK)
        self.assertIn("A shortcut is not verification", team.REVIEW_ASK)
        self.assertIn("deal with each one before you build on it", team.ASKED_TAIL)
        rule = agent.TEAM_RULE.format(partner="ChatGPT", name="Rohit")
        self.assertIn("deal with it before you build on it", rule)
        self.assertIn("reviews it at once while he tests", rule)


class WhatCounts(unittest.TestCase):
    def test_changes_something(self):
        self.assertTrue(agent.changes_something(BUILD[0]))
        self.assertTrue(agent.changes_something(BUILD[1]))
        self.assertFalse(agent.changes_something({"tool": "Read", "exact": "/p/a.kt"}))
        self.assertFalse(agent.changes_something({"tool": "Bash", "exact": "git status"}))
        self.assertFalse(agent.changes_something({"tool": "Edit", "exact": str(Path.home() / ".claude/projects/x/memory/a.md")}))


class Starter(unittest.TestCase):
    def run_cards(self, steps_then_cards, finish=True):
        started = []

        async def fake_review(*a):
            started.append(a[6])  # its checkpoint number
            await asyncio.sleep(0 if finish else 10)
            return "note"

        async def go():
            work = []
            with mock.patch.object(agent, "checkpoint_review", fake_review):
                on_ask = agent.checkpoint_starter(SimpleNamespace(team="chatgpt"), Path("/p"), "Rohit", mock.Mock(),
                                                  lambda: work, Path("/x.inbox"))
                for steps in steps_then_cards:
                    work += steps
                    on_ask({"question": "Try it?"})
                    await asyncio.sleep(0.01)
        asyncio.run(go())
        return started

    def test_each_card_with_new_work_gets_one(self):
        self.assertEqual(self.run_cards([BUILD, [], BUILD[:1]]), [1, 2])  # the middle card had nothing new

    def test_a_choice_with_no_work_gets_none(self):
        self.assertEqual(self.run_cards([[{"tool": "Read", "exact": "/p/a.kt"}]]), [])

    def test_it_waits_and_dies_with_a_run_that_ends(self):
        async def go():
            with mock.patch.object(agent, "CHECKPOINT_DELAY", 5), mock.patch.object(team, "consult") as consult:
                task = asyncio.get_running_loop().create_task(agent.checkpoint_review(
                    SimpleNamespace(team="chatgpt", task="x"), Path("/p"), "Rohit", mock.Mock(), BUILD, {}, 1, Path("/x")))
                await asyncio.sleep(0.05)
                task.cancel()  # the run ended with the card
                with self.assertRaises(asyncio.CancelledError):
                    await task
                consult.assert_not_called()
        asyncio.run(go())

    def test_one_at_a_time(self):
        self.assertEqual(self.run_cards([BUILD, BUILD], finish=False), [1])


class TheReview(unittest.TestCase):
    def test_it_goes_into_the_inbox_and_back_out_whole(self):
        async def fake_consult(*a, **k):
            return {"text": REVIEW, "session": "s1"}
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "run.inbox"
            with mock.patch.object(team, "consult", fake_consult), mock.patch.object(agent, "CHECKPOINT_DELAY", 0), \
                    mock.patch.object(team, "partner_choice", return_value={"model": "gpt-6-astra", "effort": "high"}), \
                    mock.patch.object(team, "partner_session", return_value=None), \
                    mock.patch.object(team, "remember_partner"), mock.patch.object(team, "notes_part", return_value=""):
                note = asyncio.run(agent.checkpoint_review(SimpleNamespace(team="chatgpt", task="Make unlock animations",
                                                                           team_chat="c1"), Path(d), "Rohit", mock.Mock(),
                                                           BUILD, {"question": "Try it?", "options": ["Good", "Off"]}, 1, inbox))
            got = agent.take_messages(inbox)
        self.assertTrue(note)
        self.assertEqual(len(got), 1)
        self.assertEqual(agent.split_team(got)[0], got)
        card = json.loads(chats._team_items(got[0], Path("/x"))[0][1])
        self.assertEqual((card["kind"], card["checkpoint"]), ("review", 1))


if __name__ == "__main__":
    unittest.main()


class HisWordsReachIt(unittest.TestCase):
    def test_a_comment_after_its_feedback_is_in_the_next_look(self):
        seen = {}

        async def fake_consult(engine, folder, prompt, *a, **k):
            seen["prompt"] = prompt
            return {"text": REVIEW, "session": "s1"}
        said = [("you", "Make the unlock animations"), ("partner", "{}"), ("you", "keep strength low, it looks ugly")]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(team, "consult", fake_consult), mock.patch.object(agent, "CHECKPOINT_DELAY", 0), \
                mock.patch.object(team, "partner_choice", return_value={"model": "gpt-6-astra", "effort": "high"}), \
                mock.patch.object(team, "partner_session", return_value=None), mock.patch.object(team, "remember_partner"), \
                mock.patch.object(team, "notes_part", return_value=""), \
                mock.patch.object(chats, "transcript", return_value=(said, 0)):
            asyncio.run(agent.checkpoint_review(SimpleNamespace(team="chatgpt", task="x", team_chat="c1"), Path(d), "Rohit",
                                                mock.Mock(), BUILD, {"question": "Try it?"}, 1, Path(d) / "i", lambda: "sess"))
        self.assertIn("Rohit: keep strength low, it looks ugly", seen["prompt"])

    def test_no_session_yet_is_no_history_not_a_crash(self):
        self.assertEqual(agent.chat_so_far(lambda: None), [])
        self.assertEqual(agent.chat_so_far(None), [])

        def boom():
            raise NameError("this_session")
        self.assertEqual(agent.chat_so_far(boom), [])

    def test_every_review_round_reads_the_chat(self):
        import inspect
        import ai
        src = inspect.getsource(ai.teammate_turn)
        self.assertIn("if session:  # every round", src)
        self.assertNotIn('round_no == 1):', src)


class ChatGPTLeads(unittest.TestCase):
    """Checkpoints and the must-answer warning when ChatGPT leads (2026-11-12): before, only a Claude lead had them."""

    def test_the_review_is_asked_as_chatgpts_and_claude_answers_it(self):
        seen = {}

        async def fake_consult(engine, folder, prompt, model, effort, session, say, owner, lead, **k):
            seen.update(engine=engine, prompt=prompt, lead=lead)
            return {"text": REVIEW, "session": "s1"}
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "run.inbox"
            with mock.patch.object(team, "consult", fake_consult), mock.patch.object(agent, "CHECKPOINT_DELAY", 0), \
                    mock.patch.object(team, "partner_choice", return_value={"model": "claude-fable-5-2", "effort": ""}), \
                    mock.patch.object(team, "partner_session", return_value=None), \
                    mock.patch.object(team, "remember_partner"), mock.patch.object(team, "notes_part", return_value=""):
                note = asyncio.run(agent.checkpoint_review(SimpleNamespace(team="claude", task="Make unlock animations",
                                                                           team_chat="c1"), Path(d), "Rohit", mock.Mock(),
                                                           BUILD, {"question": "Try it?", "options": ["Good", "Off"]}, 1,
                                                           inbox, None, "chatgpt"))
            got = agent.take_messages(inbox)
        self.assertEqual((seen["engine"], seen["lead"]), ("claude", "chatgpt"))
        self.assertIn("ChatGPT is still working", seen["prompt"])
        self.assertTrue(note.startswith("(From Claude, your teammate"))
        self.assertEqual(agent.split_team(got)[0], got)  # the ChatGPT runner takes it as the teammate's (split_team)

    def test_the_starter_passes_the_lead_on(self):
        leads = []

        async def fake_review(*a):
            leads.append(a[9])
            return "note"

        async def go():
            with mock.patch.object(agent, "checkpoint_review", fake_review):
                on_ask = agent.checkpoint_starter(SimpleNamespace(team="claude"), Path("/p"), "Rohit", mock.Mock(),
                                                  lambda: BUILD, Path("/x.inbox"), lambda: "t1", lead="chatgpt")
                on_ask({"question": "Try it?"})
                await asyncio.sleep(0.01)
        asyncio.run(go())
        self.assertEqual(leads, ["chatgpt"])

    def test_the_chatgpt_runner_is_wired(self):
        import inspect
        import codex_agent
        src = inspect.getsource(codex_agent.run)
        self.assertIn('agent.checkpoint_starter(args, folder, owner, out, lambda: work, inbox, lambda: st.get("thread"),', src)
        self.assertIn('lead="gemini" if gemini else "chatgpt") if args.team else None)', src)
        self.assertIn("checkpoint_on_ask(dict(asked))", src)  # each card it shows
        self.assertIn('return reply(found["text"] + team_mod.ASKED_TAIL)', src)  # the must-answer warning
        self.assertIn('agent.chat_so_far, lambda: st["thread"]', src)  # his words in ask_teammate's briefing


class EndOfRun(unittest.TestCase):
    def test_stop_drops_a_checkpoint_not_yet_sent(self):
        state = {}

        async def go():
            with mock.patch.object(agent, "CHECKPOINT_DELAY", 5), mock.patch.object(team, "consult") as consult:
                on_ask = agent.checkpoint_starter(SimpleNamespace(team="claude", task="x"), Path("/p"), "Rohit", mock.Mock(),
                                                  lambda: BUILD, Path("/x.inbox"), None, lead="chatgpt")
                on_ask({"question": "Try it?"})
                await asyncio.sleep(0.05)
                on_ask.stop()
                await asyncio.sleep(0.05)
                state["consulted"] = consult.called
                on_ask.stop()  # twice, or with nothing running: harmless
        asyncio.run(go())
        self.assertFalse(state["consulted"])

    def test_both_runners_stop_it_when_the_last_turn_ends(self):
        import inspect
        import codex_agent
        self.assertIn("checkpoint_on_ask.stop()", inspect.getsource(agent.run))
        self.assertIn("checkpoint_on_ask.stop()", inspect.getsource(codex_agent.run))
