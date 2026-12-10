"""The Pricey warning's estimate (Rohit, 2026-11-22: it said "last message cost $12.90, and this one will likely cost
about the same", and the next two cost $0.40 and $0.25): rereading the chat's memory now, plus a typical message."""
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chats  # noqa: E402
import webapp  # noqa: E402

FABLE = "claude-fable-5-2"


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def transcript(turns, start):
    """turns: [(his text, [(cache_write, cache_read, output), ...])] -> JSONL lines; one minute apart."""
    lines, t, n = [], start, 0
    for text, steps in turns:
        lines.append({"type": "user", "timestamp": stamp(t), "message": {"role": "user", "content": text}})
        for w, r, o in steps:
            t += 60
            n += 1
            lines.append({"type": "assistant", "timestamp": stamp(t), "message": {
                "id": f"m{n}", "model": FABLE, "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": 0, "cache_creation_input_tokens": w, "cache_read_input_tokens": r,
                          "output_tokens": o}}})
            lines.append({"type": "user", "timestamp": stamp(t), "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "x", "content": "done"}]}})
        t += 60
    return "\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n", t  # compact, as Claude Code writes


class Estimate(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "s.jsonl"
        chats._TURNS.clear()
        chats._TTL.clear()
        chats._FACTS.pop("s", None)
        self.p = mock.patch.object(chats, "session_file", lambda sid: self.file if sid == "s" else None)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def write(self, turns, start=None):
        text, end = transcript(turns, start or time.time() - 3600)
        self.file.write_text(text)
        return end

    def test_cold_cache_adds_rereading_the_whole_memory(self):
        # three cheap messages and one long run of builds that rewrote the cache four times ($12.90-like)
        end = self.write([("fix it", [(300_000, 0, 1000)] + [(1000, 300_000, 1000)] * 3),
                          ("big one", [(1000, 300_000, 2000)] + [(270_000, 10_000, 2000)] * 4 + [(1000, 300_000, 2000)]),
                          ("tested", [(1000, 300_000, 500)] * 2), ("release", [(1000, 300_000, 500)])])
        warm = chats.next_estimate("s", now=end + 60)
        cold = chats.next_estimate("s", now=end + 900)
        self.assertFalse(warm["cold"])
        self.assertTrue(cold["cold"])
        self.assertAlmostEqual(cold["reread"], 301_000 * 10 / 1e6, places=2)  # the whole memory at the write price
        self.assertAlmostEqual(warm["reread"], 301_000 * 0.20 / 1e6, places=2)
        self.assertEqual(cold["n"], 4)
        self.assertGreater(cold["high"], 10)  # the long run is named, not used
        self.assertLess(cold["typical"], 1.0)  # the median of the work, not the spike
        self.assertLess(cold["dollars"], cold["high"] / 2)

    def test_the_first_reread_of_a_past_message_isnt_counted_twice(self):
        end = self.write([("a", [(300_000, 0, 0)]), ("b", [(300_000, 0, 0)])])
        est = chats.next_estimate("s", now=end + 900)
        self.assertAlmostEqual(est["typical"], 0.0, places=3)  # each was all rereading: no work left over
        self.assertAlmostEqual(est["dollars"], est["reread"], places=3)

    def test_a_conversation_on_the_hour_cache_isnt_cold_after_5_minutes(self):
        # the review (2026-11-22): some of his conversations write Claude's 1-hour cache
        text, end = transcript([("a", [(300_000, 0, 0)]), ("b", [(1000, 300_000, 0)])], time.time() - 3600)
        lines = []
        for line in text.splitlines():
            d = json.loads(line)
            u = (d.get("message") or {}).get("usage")
            if u:
                u["cache_creation"] = {"ephemeral_1h_input_tokens": u["cache_creation_input_tokens"], "ephemeral_5m_input_tokens": 0}
            lines.append(json.dumps(d, separators=(",", ":")))
        self.file.write_text("\n".join(lines) + "\n")
        warm = chats.next_estimate("s", now=end + 1200)  # 20 minutes: still in the hour cache
        self.assertFalse(warm["cold"])
        self.assertEqual(warm["ttl"], 3600)
        cold = chats.next_estimate("s", now=end + 4000)
        self.assertTrue(cold["cold"])
        self.assertAlmostEqual(cold["reread"], 301_000 * 16 / 1e6, places=2)  # the 1-hour write price

    def test_no_conversation_no_estimate(self):
        self.assertIsNone(chats.next_estimate("other"))


class Warning(unittest.TestCase):
    def fake_ai(self, est):
        return SimpleNamespace(chats=SimpleNamespace(next_estimate=lambda sid, model=None: est), money=lambda v: f"${v:.2f}")

    def test_a_claude_chat_warns_with_the_breakdown(self):
        est = {"dollars": 3.92, "reread": 3.41, "typical": 0.51, "tokens": 341_097, "cold": True, "low": 0.11,
               "high": 12.82, "n": 10}
        got = webapp.pricey(self.fake_ai(est), {"kind": "ai", "engine": "claude", "session": "s", "cost": 12.9}, False)
        self.assertIn("likely about $3.92", got["msg"])
        self.assertIn("$3.41 to reread its 341k-token memory", got["msg"])
        self.assertIn("cache has expired", got["msg"])
        self.assertIn("$0.11 to $12.82", got["msg"])
        self.assertEqual(got["confirm"]["dollars"], 3.92)

    def test_a_cheap_next_message_doesnt_warn_even_after_a_pricey_one(self):
        est = {"dollars": 0.67, "reread": 0.07, "typical": 0.6, "tokens": 341_097, "cold": False, "low": 0.1,
               "high": 12.82, "n": 10}
        self.assertIsNone(webapp.pricey(self.fake_ai(est), {"kind": "ai", "engine": "claude", "session": "s",
                                                             "cost": 12.9}, False))

    def test_chatgpt_keeps_the_last_cost(self):
        got = webapp.pricey(self.fake_ai(None), {"kind": "ai", "engine": "chatgpt", "session": "s", "cost": 20.0}, True)
        self.assertIn("last message cost $20.00", got["msg"])
        self.assertIsNone(webapp.pricey(self.fake_ai(None), {"kind": "ai", "engine": "chatgpt", "cost": 2.0}, True))

    def test_the_cost_chip_says_the_same(self):
        est = {"dollars": 3.92, "reread": 3.41, "typical": 0.51, "tokens": 341_097, "cold": True}
        s = webapp.spend_of({"cost": 12.9}, {}, False, False, est)
        self.assertEqual((s["next"], s["last"], s["next_tokens"], s["warn"]), (3.92, 12.9, 341_097, True))
        self.assertFalse(webapp.spend_of({"cost": 12.9}, {}, False, False,
                                         {**est, "dollars": 0.5})["warn"])  # a cheap next one: no amber chip



class FreshChat(unittest.TestCase):
    """The warning's New chat (Rohit, 2026-11-22: "send this to new chat… with same model… show estimates")."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "s.jsonl"
        chats._TURNS.clear()
        chats._TTL.clear()
        chats._FACTS.pop("s", None)
        self.p = mock.patch.object(chats, "session_file", lambda sid: self.file if sid == "s" else None)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_a_new_chat_is_estimated_from_how_this_one_began(self):
        # began at 40k tokens; now 300k: each step's reread in a new chat is about 42k/300k of what it is here
        text, end = transcript([("start", [(40_000, 0, 500)]), ("work", [(1000, 300_000, 2000)] * 10),
                                ("more", [(1000, 300_000, 2000)] * 10)], time.time() - 3600)
        self.file.write_text(text)
        est = chats.next_estimate("s", now=end + 900)
        self.assertEqual(est["fresh"]["tokens"], 40_000 + chats.FRESH_HANDOVER)
        self.assertLess(est["fresh"]["dollars"], est["dollars"] / 2)
        self.assertGreater(est["fresh"]["dollars"], 42_000 * 10 / 1e6)  # at least its own first read

    def test_the_warning_offers_it_with_both_figures_and_points_a_release_to_ship(self):
        est = {"dollars": 3.92, "reread": 3.41, "typical": 0.51, "tokens": 341_097, "cold": True, "low": 0.11,
               "high": 12.82, "n": 10, "fresh": {"dollars": 0.8, "tokens": 46_764}}
        fake = SimpleNamespace(chats=SimpleNamespace(next_estimate=lambda sid, model=None: est), money=lambda v: f"${v:.2f}")
        view = {"kind": "ai", "engine": "claude", "session": "s"}
        got = webapp.pricey(fake, view, False, "fix the misfire")
        self.assertEqual((got["confirm"]["dollars"], got["confirm"]["fresh"]), (3.92, 0.8))
        self.assertIn("In a new chat (same model, with a handover from this one): about $0.80", got["msg"])
        self.assertNotIn("Ship", got["msg"])
        self.assertIn("🚀 Ship", webapp.pricey(fake, view, False, "looks good, release it")["msg"])

    def test_new_chat_keeps_the_model_billing_and_team_and_hands_over(self):
        started = {}
        proj = Path(tempfile.mkdtemp())
        fake = SimpleNamespace(
            models=lambda: ["claude-fable-5-2"], DEFAULTS={"model": "claude-sonnet-5-5", "effort": "medium", "budget": 25,
                                                            "mode": "x"},
            BILLINGS=("plan", "credits"), RUNS=Path(tempfile.mkdtemp()), _VIEWS={}, job_name=lambda v: "Native misfire",
            start=lambda folder, task, follow, opts, **kw: started.update(task=task, opts=opts, **kw) or {"chat": "new1"},
            chats=SimpleNamespace(update=lambda *a, **k: started.update(marked=k), load=lambda *a: {},
                                  next_estimate=lambda *a, **k: {"tokens": 341_097}))
        view = {"kind": "ai", "engine": "claude", "chat": "old1", "folder": str(proj), "model": "claude-fable-5-2",
                "effort": "high", "billing": "credits", "team": True, "session": "s", "summary": "Built vc 617; Home fixed."}
        with mock.patch("ledger.load", lambda chat, runs=None: {"goal": "Native recents opened instead of ours",
                                                                 "said": [{"text": "its worse now"}], "files": ["A.kt"]}):
            code, reply = webapp.fresh_chat(fake, view, "check the 3 occurrences", {})
        self.assertEqual((code, reply["go"]), (200, "new1"))
        self.assertEqual((started["opts"]["model"], started["opts"]["effort"], started["billing"], started["team"]),
                         ("claude-fable-5-2", "high", "credits", True))
        self.assertTrue(started["task"].startswith("check the 3 occurrences"))  # his words first, the handover after
        for bit in ("«Native misfire»", "341k tokens", "Native recents opened instead of ours", "its worse now", "A.kt",
                    "Built vc 617", "ask_earlier_chat", "not from Rohit"):
            self.assertIn(bit, started["task"], bit)
        self.assertEqual(started["marked"], {"continued_from": "old1"})

    def test_the_handover_shows_as_ais_note_and_never_nests(self):
        note = "fix it\n\n" + webapp.FRESH_NOTE.format(name="Misfire", k=341, notes="x")
        m = chats.FRESH_RE.search(note)
        self.assertEqual((m.group(1), note[:m.start()].rstrip()), ("Misfire", "fix it"))
        fake = SimpleNamespace(job_name=lambda v: "B", chats=SimpleNamespace(next_estimate=lambda *a, **k: None))
        with mock.patch("ledger.load", lambda chat, runs=None: {"goal": note}):
            again = webapp.fresh_note(fake, {"chat": "c", "kind": "ai"})
        self.assertEqual(again.count("you're a fresh chat"), 1)
        self.assertIn("fix it", again)

    def test_the_handover_never_reattaches_old_pictures(self):
        fake = SimpleNamespace(job_name=lambda v: "B", chats=SimpleNamespace(next_estimate=lambda *a, **k: None))
        with mock.patch("ledger.load", lambda chat, runs=None: {"goal": "look [picture: /x/shot1.png] here",
                                                                 "said": [{"text": "and [picture: /x/shot2.png]"}]}):
            note = webapp.fresh_note(fake, {"chat": "c", "kind": "ai"})
        self.assertNotIn("[picture:", note)
        self.assertIn("(a picture he sent then)", note)

    def test_new_chat_keeps_the_teammate_and_fast_mode(self):
        src = (ROOT / "webapp.py").read_text()
        body = src[src.index("def fresh_chat("):src.index("\ndef ", src.index("def fresh_chat(") + 10)]
        self.assertIn("team.copy_mate(ai.RUNS, view[\"chat\"], started[\"chat\"])", body)
        self.assertIn('{"speed": old["speed"]}', body)
        import team
        runs = Path(tempfile.mkdtemp())
        with mock.patch.object(team, "picks_file", lambda r: r / "picks.json"):
            (runs / "picks.json").write_text(json.dumps({"old": {"_engine": "gemini"}}))
            team.copy_mate(runs, "old", "new")
            self.assertEqual(json.loads((runs / "picks.json").read_text())["new"], {"_engine": "gemini"})

    def test_ais_own_notes_arent_his_messages(self):
        lines, t = [], time.time() - 600
        for text, w in (("fix it", 1000), ("(From ai: you changed the project; give the case table)", 1000), ("thanks", 1000)):
            lines.append({"type": "user", "timestamp": stamp(t), "message": {"role": "user", "content": text}})
            t += 10
            lines.append({"type": "assistant", "timestamp": stamp(t), "message": {"id": f"m{t}", "model": FABLE,
                          "usage": {"input_tokens": 0, "cache_creation_input_tokens": w, "cache_read_input_tokens": 0, "output_tokens": 0}}})
            t += 10
        self.file.write_text("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n")
        self.assertEqual(len(chats.turn_costs("s")), 2)  # his two messages; ai's note is part of the first

    def test_a_failed_send_puts_his_text_back(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn("boxBack(entry.chat, keep || text, pictures)", page)  # (keep was "" when the box held the warned text)
        self.assertNotIn("keep ?? text", page)

    def test_the_page_sends_it_as_new_chat(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn('id="cost-new"', page)
        self.assertIn('send("auto", true, true)', page)
        self.assertIn("new_chat: true", page)
        web = (ROOT / "webapp.py").read_text()
        self.assertIn('if body.get("new_chat") and view.get("kind") == "ai":', web)


if __name__ == "__main__":
    unittest.main()
