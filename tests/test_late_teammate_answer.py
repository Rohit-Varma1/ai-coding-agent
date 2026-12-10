"""A question to the teammate whose step an urgent message stopped (Rohit, 2026-11-14, GestureControl with ChatGPT
leading: the card said "Claude's answer: No answer.", Claude's verdict came two steps later where neither he nor ChatGPT
saw it, and ChatGPT asked for the same review again). Now the card says it was stopped, the late answer takes the card's
place, and it reaches ChatGPT as a note. CASES.md, "Team: the teammate's answer after an urgent message".
Run: .venv/bin/python -m unittest tests.test_late_teammate_answer -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chats  # noqa: E402
import codex_agent  # noqa: E402
import team  # noqa: E402

Q = "Review current local diff before installation, especially capture gate/retries and bitmap lifetime."
VERDICT = "**Verdict: no crash or bitmap-lifetime bug found, but one real regression to fix before installing.**"


class Card(unittest.TestCase):
    def cards(self, write):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(codex_agent, "MIRRORS", Path(d)), \
                    mock.patch.object(codex_agent, "mirror_file", lambda t: Path(d) / f"{t}.jsonl"):
                m = codex_agent.Mirror("t1", Path(d), "gpt-6-astra")
                write(m)
            with mock.patch.object(chats, "session_file", return_value=Path(d) / "t1.jsonl"):
                got = chats.transcript("t1", 50, live={}, rich=True)[0]
        return got, [json.loads(t) for w, t in got if w == "partner"]

    def test_stopped_then_answered(self):
        def write(m):
            m.user("look at the unlock bug")
            m.tool("exec-1", "mcp__ai__ask_teammate", {"question": Q})
            m.result("exec-1", team.ASK_CUT.format(name="Claude"), True)
            m.user("(From ai: Rohit marked his message #1 urgent: ...)")
            m.text("Got it, pulling that sequence from the logs.")
            m.result("exec-1", VERDICT)  # codex_agent.late_answer
            m.user(team.LATE_ASK.format(name="Claude", owner="Rohit", question=Q, answer=VERDICT))
        got, cards = self.cards(write)
        self.assertEqual(len(cards), 1)  # one card, in its own place
        self.assertEqual((cards[0]["text"], cards[0]["error"], cards[0].get("late")), (VERDICT, False, True))
        said = [t for w, t in got if w == "you"]
        self.assertFalse(any("answer to the question you asked it" in t for t in said))  # ai's note isn't his

    def test_stopped_and_never_answered_says_so(self):
        def write(m):
            m.tool("exec-1", "mcp__ai__ask_teammate", {"question": Q})
            m.result("exec-1", team.ASK_CUT.format(name="Claude"), True)
        _, cards = self.cards(write)
        self.assertTrue(cards[0]["error"])
        self.assertIn("Stopped before Claude answered: you marked a message urgent", cards[0]["text"])

    def test_a_normal_answer_is_unchanged(self):
        def write(m):
            m.tool("exec-1", "mcp__ai__ask_teammate", {"question": Q})
            m.result("exec-1", VERDICT)
        _, cards = self.cards(write)
        self.assertEqual((cards[0]["text"], cards[0]["error"], cards[0].get("late")), (VERDICT, False, None))


class ClaudeLeading(unittest.TestCase):
    """With Claude leading, an urgent message cancels the teammate's answer outright and Claude asks again (real run
    2026-11-14); the cancelled card showed Claude Code's "The user doesn't want to proceed with this tool use"."""

    def test_the_cancelled_card_says_what_happened(self):
        rows = [{"type": "assistant", "timestamp": "2026-11-14T23:50:00Z", "message": {"role": "assistant", "model": "claude-sonnet-5-5",
                 "content": [{"type": "tool_use", "id": "t1", "name": "mcp__ai__ask_teammate", "input": {"question": Q}}]}},
                {"type": "user", "timestamp": "2026-11-14T23:50:09Z", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                     "content": "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it was a file edit...)"}]}}]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(r) + "\n" for r in rows))
            with mock.patch.object(chats, "session_file", return_value=f):
                got = chats.transcript("s", 50, live={}, rich=True)[0]
        card = [json.loads(t) for w, t in got if w == "partner"][0]
        self.assertEqual((card["text"], card["error"]),
                         ("Stopped before ChatGPT answered: you marked a message urgent or stopped it.", True))


class NoteToTheLead(unittest.TestCase):
    def test_ais_note_isnt_on_the_card(self):  # (shown on every asked card from 2026-11-10 to 2026-11-14)
        self.assertEqual(chats.ASKED_TAIL_RE.sub("", VERDICT + team.ASKED_TAIL), VERDICT)
        self.assertEqual(chats.ASKED_TAIL_RE.sub("", VERDICT), VERDICT)


class PausedTeamNotes(unittest.TestCase):
    """A teammate's take or review that reaches the inbox during a pause doesn't end it (real run 2026-11-14: Claude's
    take started ChatGPT working again while paused); it goes back into the inbox when his message comes."""

    def test_put_back_round_trips(self):
        import agent
        take = team.take_note("claude", "It has 4 lines.\nSecond line.", "Rohit")
        held = [take]
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "x.inbox"
            agent.put_back(inbox, held)
            self.assertEqual(held, [])
            self.assertEqual(agent.split_team(agent.take_messages(inbox)), ([take.strip()], []))

    def test_both_engines_hold_them(self):
        for f, flag in (("agent.py", "if paused and team_notes:"), ("codex_agent.py", 'if st["paused"] and team_notes:')):
            src = (ROOT / f).read_text()
            self.assertIn(flag, src, f)
            self.assertIn("held_team.extend(team_notes)", src, f)
            self.assertIn("put_back(inbox, held_team)", src, f)


class Runner(unittest.TestCase):
    SRC = (ROOT / "codex_agent.py").read_text()

    def test_the_call_knows_its_turn(self):
        self.assertIn('our_tool(params.get("tool") or "", params.get("arguments") or {}, params.get("turnId"))', self.SRC)

    def test_a_cut_answer_goes_to_the_card_and_chatgpt(self):
        at = self.SRC.index("step = cut_step(question)")
        self.assertIn("await late_answer(step, pname, question, found[\"text\"])", self.SRC[at:at + 700])
        body = self.SRC[self.SRC.index("async def late_answer("):]
        body = body[:body.index("\n    async def our_tool(")]
        self.assertIn("mirror.result(step, text)", body)
        self.assertIn("if await steer(note):\n            return", body)

    def test_paused_it_waits_for_his_message(self):  # review, 2026-11-14: it started a turn of work while paused
        body = self.SRC[self.SRC.index("async def late_answer("):]
        body = body[:body.index("\n    async def our_tool(")]
        self.assertIn('if st["paused"]:', body)
        self.assertIn('st.setdefault("held_notes", []).append(note)', body)
        self.assertIn('for note in st.pop("held_notes", []):', self.SRC)
        self.assertIn("team_mod.ASK_CUT_PAUSE if st[\"paused\"]", self.SRC)

    def test_only_a_stopped_step_and_the_oldest_first(self):  # never by turn; a repeated question: the first card
        body = self.SRC[self.SRC.index("def cut_step("):]
        body = body[:body.index("\n    async def late_answer(")]
        self.assertIn("for iid in list(work_by_id):", body)  # oldest first
        self.assertIn('info.get("cut") and not info.get("late_done")', body)
        self.assertNotRegex(body.split('"""')[2], r"\bturn\b")

    def test_the_end_waits_for_the_answer(self):  # review, 2026-11-14: the job ended and the answer was lost
        at = self.SRC.index("await asyncio.sleep(1.5)  # a message sent just as it finished")
        self.assertIn('if st.get("cut_asks") and not queued_turns:', self.SRC[at:at + 400])
        self.assertIn("time.time() - waited < LATE_WAIT", self.SRC[at:at + 1200])

    def test_the_empty_failure_says_what_happened(self):
        self.assertIn("else team_mod.ASK_CUT_PLAIN).format(name=pname)", self.SRC)

    def test_the_page_labels_it(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn('${t.late ? " · it came after that step was stopped" : ""}', page)


if __name__ == "__main__":
    unittest.main()
