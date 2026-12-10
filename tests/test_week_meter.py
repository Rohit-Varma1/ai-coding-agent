"""Rohit's list, 2026-11-14 ("we would do 2 and 3"): what ChatGPT as teammate uses of his ChatGPT week, shown on the
chat's chip, and three small fixes: an urgent message or pause ends an overload wait, the context figure after a
compaction, and a model switch on Recommended effort takes the new model's level. CASES.md, "Team: what the teammate
costs your ChatGPT week", "Claude's servers overloaded", "Context figure after a compaction", "Switching model mid-run".
Run: .venv/bin/python -m unittest tests.test_week_meter -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

LATER = int(time.time()) + 5 * 86400  # this week's reset


def week(before, after, resets=LATER, tokens=1000):
    w = {"tokens": tokens}
    if before is not None:
        w["before"] = {"pct": before, "resets": resets, "mins": 10080}
    if after is not None:
        w["after"] = {"pct": after, "resets": resets, "mins": 10080}
    return {"text": "ok", "week": w}


class Meter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_turns_share(self):
        self.assertEqual(team.week_share(week(45, 47)["week"]), 2)
        self.assertIsNone(team.week_share(week(45, None)["week"]))  # no reading after: not guessed
        w = week(45, 3)["week"]
        w["after"]["resets"] = LATER + 7 * 86400  # the week reset in between
        self.assertIsNone(team.week_share(w))

    def test_turns_add_up_per_chat(self):
        team.note_use(self.runs, "c1", week(45, 45))  # a small review: under a whole percent
        team.note_use(self.runs, "c1", week(45, 46))
        team.note_use(self.runs, "c1", week(46, 48, tokens=5000))
        team.note_use(self.runs, "c2", week(48, 49))
        got = team.chat_use(self.runs, "c1")
        self.assertEqual((got["pct"], got["turns"], got["tokens"], got["week"]), (3, 3, 7000, 48))
        self.assertEqual(team.chat_use(self.runs, "c2")["pct"], 1)

    def test_an_unmeasured_turn_is_counted_as_such(self):
        team.note_use(self.runs, "c1", week(45, None))
        got = team.chat_use(self.runs, "c1")
        self.assertEqual((got["pct"], got["turns"], got["unknown"]), (0, 1, 1))

    def test_a_new_week_starts_again(self):
        team.note_use(self.runs, "c1", week(40, 45))
        team.note_use(self.runs, "c1", week(1, 2, resets=LATER + 7 * 86400))
        self.assertEqual(team.chat_use(self.runs, "c1")["pct"], 1)

    def test_last_weeks_count_isnt_shown(self):
        team.note_use(self.runs, "c1", week(40, 45, resets=int(time.time()) - 60))
        self.assertIsNone(team.chat_use(self.runs, "c1"))

    def test_no_chat_no_count(self):
        team.note_use(self.runs, None, week(40, 45))
        self.assertFalse(team.usage_file(self.runs).exists())

    def test_only_a_claude_led_team_chat_shows_it(self):
        team.note_use(self.runs, "c1", week(40, 43))
        ai = SimpleNamespace(RUNS=self.runs, is_ask=lambda folder: folder == "/ask")
        self.assertEqual(webapp._mate_use(ai, {"chat": "c1", "team": True, "engine": "claude"})["pct"], 3)
        self.assertIsNone(webapp._mate_use(ai, {"chat": "c1", "team": False, "engine": "claude"}))
        # Ask both: ChatGPT answers every question, Team or not (2026-11-16)
        self.assertEqual(webapp._mate_use(ai, {"chat": "c1", "team": False, "engine": "claude", "folder": "/ask"})["pct"], 3)
        self.assertIsNone(webapp._mate_use(ai, {"chat": "c1", "team": True, "engine": "chatgpt"}))  # Claude's teammate
        # a chat whose workers include a ChatGPT model (workers.py, 2026-11-22): its share shows without Team
        import helpers
        helpers.pick(self.runs, "c1", 2, edit=True, workers=[{"model": "gpt-6.2-sol"}])
        got = webapp._mate_use(ai, {"chat": "c1", "team": False, "engine": "claude"})
        self.assertEqual((got["pct"], got["who"]), (3, "worker"))
        self.assertEqual(webapp._mate_use(ai, {"chat": "c1", "team": True, "engine": "claude"})["who"], "teammate and workers")
        self.assertIsNone(webapp._mate_use(ai, {"chat": "c2", "team": False, "engine": "claude"}))

    def test_every_teammate_call_is_metered(self):
        src = (ROOT / "ai.py").read_text() + (ROOT / "agent.py").read_text()
        calls = src.count("team.run_consult(") + src.count("team.consult_limited(") + src.count("await team.consult(")
        self.assertEqual(src.count("meter=("), calls)
        self.assertIn("await asyncio.to_thread(note_use, *meter, found)", (ROOT / "team.py").read_text())

    def test_the_page_has_the_chip(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn("meterChip(c, gpt)", page)
        self.assertIn('"#meterchip"', page)


class OverloadWait(unittest.TestCase):
    def jumps(self, *lines):
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d) / "x.inbox"
            inbox.write_text("".join(line + "\n" for line in lines))
            got = agent.jumps_wait(inbox)
            self.assertTrue(inbox.exists())  # only looked: post_mail takes them in
            return got

    def test_urgent_ends_the_wait(self):
        self.assertEqual(self.jumps(agent.URGENT + "stop, use the other file"), "urgent")
        self.assertEqual(self.jumps("!bump 3"), "urgent")

    def test_pause_ends_the_wait(self):
        self.assertEqual(self.jumps(agent.PAUSE), "pause")

    def test_a_normal_message_still_waits(self):
        self.assertEqual(self.jumps("also check the tablet"), "")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(agent.jumps_wait(Path(d) / "none.inbox"), "")

    def test_the_wait_loop_looks(self):
        src = (ROOT / "agent.py").read_text()
        at = src.index("Claude's servers are overloaded (API error 529): waiting")
        self.assertIn("jumped = await asyncio.to_thread(jumps_wait, inbox)", src[at:at + 1500])

    def test_chatgpt_paused_in_the_wait_waits_for_him(self):
        src = (ROOT / "codex_agent.py").read_text()
        self.assertIn("it was waiting out the server error: not trying again until your message", src)


class ContextAfterCompaction(unittest.TestCase):
    SEEN = {"total": {"totalTokens": 30726, "inputTokens": 30721, "cachedInputTokens": 12032, "outputTokens": 5},
            "last": {"totalTokens": 30116, "inputTokens": 0, "cachedInputTokens": 0, "outputTokens": 0},
            "modelContextWindow": 258400}  # Codex, 2026-11-14, mid-compaction

    def test_codex_reports_the_size_after(self):
        self.assertEqual(codex_agent.compacted_size(self.SEEN), 30116)

    def test_a_normal_report_isnt_one(self):
        self.assertIsNone(codex_agent.compacted_size({"last": {"totalTokens": 30726, "inputTokens": 30721, "outputTokens": 5}}))
        self.assertIsNone(codex_agent.compacted_size({}))

    def facts(self, *rows):
        f = {}
        for r in rows:
            chats._fact_line(json.dumps(r, separators=(",", ":")).encode(), f)
        return f

    def test_the_chat_record_reads_it(self):
        big = {"type": "assistant", "message": {"model": "gpt-6-astra", "usage": {"input_tokens": 200000}}}
        claude = {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 200000, "postTokens": 18439}}
        gpt = {"type": "system", "subtype": "compact_after", "postTokens": 30116}
        self.assertEqual(self.facts(big, claude)["tokens"], 18439)
        self.assertEqual(self.facts(big, gpt)["tokens"], 30116)
        guess = {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 200000, "estimated": True}}
        self.assertEqual(self.facts(big, guess)["tokens"], 200000)  # no size after yet: the last one stays


class RecommendedEffortSwitch(unittest.TestCase):
    def go(self, job_effort=None, body=None, engine="claude"):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            control = folder / "x.control"
            model = "claude-fable-5-1" if engine == "claude" else "gpt-6-astra"
            job = {"chat": "c1", "model": model, "effort": job_effort, "status": "running"}
            ai = SimpleNamespace(
                job_folder=lambda v: folder, read_job=lambda f: job, running=lambda j: True,
                log_file=lambda f: folder / "x.log", write_job=lambda f, j: None, ALL_EFFORTS=("low", "medium", "high", "xhigh", "max"),
                models=lambda: ["claude-fable-5-1", "claude-opus-5-5", "gpt-6-astra", "gpt-6.1-sol"], chats=chats)
            code, reply = webapp.live_switch(ai, {"chat": "c1", "live": True}, body)
            want = json.loads(control.read_text()) if control.exists() else {}
            return reply, want, job

    def test_recommended_takes_the_new_models_level(self):
        reply, want, job = self.go(body={"model": "claude-opus-5-5"})  # Fable 5.1 recommends high, Opus 5.5 medium
        self.assertEqual(want, {"model": "claude-opus-5-5", "effort": "medium"})
        self.assertIn("recommended medium effort", reply["msg"])
        self.assertIsNone(job["effort"])  # the chat is still on Recommended

    def test_chatgpt_too(self):
        _, want, job = self.go(body={"model": "gpt-6.1-sol"}, engine="chatgpt")  # Astra medium, Sol low
        self.assertEqual(want["effort"], "low")
        self.assertIsNone(job["effort"])

    def test_a_chosen_effort_stays(self):
        _, want, _ = self.go(job_effort="max", body={"model": "claude-opus-5-5"})
        self.assertNotIn("effort", want)

    def test_carrying_on_keeps_recommended(self):
        import ai as ai_mod
        got = {}
        orig = ai_mod.start, ai_mod.leftover_messages
        ai_mod.start = lambda folder, task, follow, opts, **kw: got.update(opts)
        ai_mod.leftover_messages = lambda folder: []
        try:
            ai_mod.carry_on_at_effort(Path("/tmp"), {"chat": "c1", "model": "claude-fable-5-1", "effort": None},
                                      {"model": "claude-opus-5-5", "effort": "medium"})
            self.assertIsNone(got["effort"])
            ai_mod.carry_on_at_effort(Path("/tmp"), {"chat": "c1", "model": "claude-fable-5-1", "effort": "max"},
                                      {"model": "claude-opus-5-5", "effort": "low"})
            self.assertEqual(got["effort"], "low")  # a chosen one, kept
        finally:
            ai_mod.start, ai_mod.leftover_messages = orig


if __name__ == "__main__":
    unittest.main()
