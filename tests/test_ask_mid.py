"""His "@chatgpt ..." sent while the lead works goes to the teammate, and its answer comes back (ai.ask_mid_start,
ai.ask_mid). 2026-11-17, his unlock animation chat: "@chatgpt are you ... What in here meets the idea" went into
Claude's inbox and Claude answered it ("why is @ChatGPT not replying to my message?").
Run: .venv/bin/python -m unittest tests.test_ask_mid -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import ai  # noqa: E402
import chats  # noqa: E402
import team  # noqa: E402

FOLDER = Path("/tmp/aitest-askmid")
JOB = {"status": "running", "pid": 1, "started": 100.0, "engine": "claude", "model": "claude-opus-5-5",
       "chat": "c1", "team": True}


class Start(unittest.TestCase):
    """Which mid-run messages start the teammate's answer."""

    def started(self, message, job=JOB):
        with mock.patch.object(ai.subprocess, "Popen") as popen, \
                mock.patch.object(ai, "log_file", return_value=Path(tempfile.mkdtemp()) / "x.log"):
            hit = ai.ask_mid_start(FOLDER, dict(job), message)
        return hit, popen.call_args[0][0] if popen.called else None

    def test_at_chatgpt_while_claude_leads(self):
        hit, cmd = self.started("@chatgpt are you sure? What in here meets the idea")
        self.assertTrue(hit)
        self.assertEqual(cmd[3:8], ["_askmid", str(FOLDER), "1", "chatgpt", "100.0"])
        self.assertEqual(cmd[8], "are you sure? What in here meets the idea")

    def test_at_claude_while_chatgpt_leads(self):
        hit, cmd = self.started("@claude what do you think?", {**JOB, "engine": "chatgpt", "model": "gpt-6.1"})
        self.assertTrue(hit)
        self.assertEqual(cmd[6], "claude")

    def test_its_own_name_is_just_a_message(self):
        self.assertEqual(self.started("@claude keep going"), (False, None))

    def test_no_mention_no_question(self):
        self.assertEqual(self.started("make it brighter"), (False, None))
        self.assertEqual(self.started("@chatgpt"), (False, None))

    def test_ais_own_notes_are_not_his(self):
        self.assertEqual(self.started("(From ai: Rohit asked ChatGPT, your teammate in this chat: “@chatgpt x”)"),
                         (False, None))

    def test_say_starts_it(self):
        runs = Path(tempfile.mkdtemp())
        with mock.patch.object(ai, "RUNS", runs), mock.patch.object(ai, "read_job", return_value=dict(JOB)), \
                mock.patch.object(ai, "running", return_value=True), \
                mock.patch.object(ai, "inbox_file", return_value=runs / "x.inbox"), \
                mock.patch.object(ai, "ask_mid_start") as start:
            ai.say(FOLDER, "@chatgpt is this visible?", quiet=True)
        start.assert_called_once()
        self.assertIn("@chatgpt is this visible?", (runs / "x.inbox").read_text())  # the lead still gets it


class Answer(unittest.TestCase):
    """What ask_mid does with the teammate's answer."""

    def go(self, answer="It's too faint: make the ribbons 3x brighter.", job_after=None, read_by_lead=True,
           running_after=True, handed=None):
        runs = Path(tempfile.mkdtemp())
        inbox = runs / "aitestaskmid.inbox"
        state = {"job": dict(JOB), "starts": []}

        def turn(folder, job, who, lead, kind, question):
            self.assertEqual((who, lead, kind), ("chatgpt", "claude", "ask"))
            state["job"] = job_after or state["job"]
            return None if answer is None else {"text": answer}

        def sleep(_):
            if read_by_lead and inbox.exists():
                inbox.write_text("")  # the lead's agent took it in between its steps
            if not running_after:
                state["job"] = {**state["job"], "status": "done"}

        with ExitStack() as s:
            s.enter_context(mock.patch.object(ai, "RUNS", runs))
            s.enter_context(mock.patch.object(ai, "read_job", side_effect=lambda f: dict(state["job"])))
            s.enter_context(mock.patch.object(ai, "running", side_effect=lambda j: j.get("status") == "running"))
            s.enter_context(mock.patch.object(ai, "inbox_file", return_value=inbox))
            s.enter_context(mock.patch.object(ai, "run_key", return_value="aitestaskmid"))
            s.enter_context(mock.patch.object(ai, "teammate_turn", side_effect=turn))
            s.enter_context(mock.patch.object(ai.time, "sleep", side_effect=sleep))
            s.enter_context(mock.patch.object(ai.chats, "load", return_value={"handed": handed} if handed else {}))
            s.enter_context(mock.patch.object(ai, "start", side_effect=lambda *a, **k: state["starts"].append((a, k))))
            sent = []
            real_open = open

            def spy_open(path, mode="r", *a, **k):
                f = real_open(path, mode, *a, **k)
                if str(path) == str(inbox) and "a" in mode:
                    w = f.write
                    f.write = lambda text: (sent.append(text), w(text))[1]
                return f
            s.enter_context(mock.patch("builtins.open", side_effect=spy_open))
            how = ai.ask_mid(FOLDER, "chatgpt", "100.0", "are you sure? What in here meets the idea")
        hand = runs / "aitestaskmid.handover"
        return {"how": how, "sent": sent, "starts": state["starts"],
                "handover": json.loads(hand.read_text()) if hand.exists() else None}

    def test_the_answer_reaches_the_lead_as_the_teammates_note(self):
        r = self.go()
        self.assertEqual(r["how"], "sent")
        self.assertEqual(len(r["sent"]), 1)
        note = r["sent"][0].strip().replace("\x1f", "\n")
        self.assertTrue(agent.TEAM_NOTE.match(note))  # not numbered as his message
        self.assertIn("make the ribbons 3x brighter", note)
        self.assertIn(team.ASKED_MID, note)
        self.assertIsNone(r["handover"])

    def test_the_chat_shows_only_the_answer_card(self):
        note = team.asked_note("Rohit", "chatgpt", "is it visible?", "No, too faint.", mid=True)
        items = chats._team_items(note, Path("/tmp"))
        self.assertEqual([k for k, _ in items], ["partner"])  # his message is in the chat already
        self.assertEqual(json.loads(items[0][1])["text"], "No, too faint.")
        start = chats._team_items(team.asked_note("Rohit", "chatgpt", "is it visible?", "No."), Path("/tmp"))
        self.assertEqual([k for k, _ in start], ["you", "partner"])  # (a turn's start: as before)

    def test_a_take_over_answer_hands_over(self):
        r = self.go(answer="TAKE OVER\nI'll redo it with bright ribbons.")
        self.assertEqual(r["handover"]["note"], "are you sure? What in here meets the idea")
        self.assertTrue(r["sent"][0].startswith("!urgent "))
        self.assertIn("Call hand_over now", r["sent"][0])
        self.assertNotIn("TAKE OVER", r["sent"][0])

    def test_run_ended_before_the_lead_read_it_carries_the_chat_on(self):
        r = self.go(read_by_lead=False, running_after=False)
        self.assertEqual(r["how"], "carried on")
        (args, kw), = r["starts"]
        self.assertIn("make the ribbons 3x brighter", args[1])
        self.assertEqual((kw["chat"], kw["team"]), ("c1", True))

    def test_run_ended_while_it_answered(self):
        r = self.go(job_after={**JOB, "status": "done"})
        self.assertEqual((r["how"], r["sent"]), ("carried on", []))
        self.assertEqual(len(r["starts"]), 1)

    def test_no_carry_on_after_a_takeover_started(self):
        r = self.go(job_after={**JOB, "status": "done"}, handed={"chat": "c2"})
        self.assertEqual((r["how"], r["starts"]), ("left", []))

    def test_stopped_while_it_answered(self):
        r = self.go(answer=None)
        self.assertEqual((r["how"], r["sent"], r["starts"]), ("stopped", [], []))

    def test_a_job_gone_before_it_began(self):
        with mock.patch.object(ai, "read_job", return_value={**JOB, "started": 999.0}), \
                mock.patch.object(ai, "running", return_value=True), \
                mock.patch.object(ai, "teammate_turn") as turn:
            self.assertEqual(ai.ask_mid(FOLDER, "chatgpt", "100.0", "x"), "gone")
        turn.assert_not_called()


class LeadRules(unittest.TestCase):
    def test_the_lead_is_told_not_to_answer_for_its_teammate(self):
        for rule in (agent.TEAM_RULE, agent.HANDOVER_ALONE_RULE):
            text = rule.format(partner="ChatGPT", name="Rohit")
            self.assertIn("Don't answer it for ChatGPT", text)


if __name__ == "__main__":
    unittest.main()
