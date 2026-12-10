"""A recap when he comes back to a chat (recap.py, 2026-11-24, gap G10). CASES.md, "Recap when he comes back to a chat".
Never writes ~/.config/claude-agent: every test has its own runs folder; Haiku is a stand-in.
Run: .venv/bin/python -m unittest tests.test_recap -v   (from the claude-agent folder)"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import recap  # noqa: E402
import webapp  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()
NOW = 1_800_000_000.0
CFG = {"recap": True, "recap_after_minutes": 20}
VIEW = {"chat": "c1", "kind": "ai", "ended": NOW - 600, "archived": False, "folder": "/tmp/p", "session": "s"}


class Looked(unittest.TestCase):  # R3
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        recap._MEM.clear()

    def tearDown(self):
        shutil.rmtree(self.runs, ignore_errors=True)

    def test_kept_on_disk_and_throttled(self):
        recap.note_looked(self.runs, "c1", NOW)
        self.assertEqual(json.loads((self.runs / "looked.json").read_text()), {"c1": NOW})
        recap.note_looked(self.runs, "c1", NOW + 30)  # a poll within the minute: not written
        self.assertEqual(recap.looked(self.runs, "c1"), NOW)
        recap.note_looked(self.runs, "c1", NOW + 61)
        self.assertEqual(recap.looked(self.runs, "c1"), NOW + 61)
        recap.note_looked(self.runs, "c1", NOW + 62, force=True)  # the page's ask: always
        self.assertEqual(recap.looked(self.runs, "c1"), NOW + 62)
        recap._MEM.clear()  # a server restart: the time is still there
        self.assertEqual(recap.looked(self.runs, "c1"), NOW + 62)

    def test_seen_time_stands_in(self):
        self.assertEqual(recap.last_looked(self.runs, {"id": "c1", "seen": NOW - 5000, "created": NOW - 9000}), NOW - 5000)
        self.assertEqual(recap.last_looked(self.runs, {"id": "c1", "created": NOW - 9000}), NOW - 9000)
        recap.seed(self.runs, "c1", NOW - 5000)  # copied at the open, before the open moves "seen" on
        recap.seed(self.runs, "c1", NOW)  # never over a time already kept
        self.assertEqual(recap.last_looked(self.runs, {"id": "c1", "seen": NOW}), NOW - 5000)


class Due(unittest.TestCase):
    def due(self, view=None, last=NOW - 3600, cfg=CFG, turns=3, running=False):
        return recap.due({**VIEW, **(view or {})}, last, NOW, cfg, turns, running)

    def test_due_after_a_run_he_didnt_see(self):  # R1
        got = self.due()
        self.assertEqual((round(got["away"]), got["ended"]), (3600, NOW - 600))
        self.assertEqual(recap.away_words(4800), "1 h 20 m")
        self.assertEqual([recap.away_words(s) for s in (60, 2700, 3 * 3600, 52 * 3600)], ["1 m", "45 m", "3 h", "2 d 4 h"])

    def test_not_shown_while_running(self):  # R4
        self.assertIsNone(self.due(running=True))

    def test_not_shown_when_he_looked_within_the_window(self):
        self.assertIsNone(self.due(last=NOW - 19 * 60, view={"ended": NOW - 60}))
        self.assertIsNotNone(self.due(last=NOW - 21 * 60, view={"ended": NOW - 60}))

    def test_not_shown_for_a_brand_new_chat(self):
        self.assertIsNone(self.due(turns=1))

    def test_not_shown_archived_app_or_off(self):
        self.assertIsNone(self.due(view={"archived": True}))
        self.assertIsNone(self.due(view={"kind": "app"}))
        self.assertIsNone(self.due(cfg={"recap": False, "recap_after_minutes": 20}))

    def test_not_shown_when_no_run_ended_since(self):
        self.assertIsNone(self.due(view={"ended": NOW - 7200}))  # ended before he last looked
        self.assertIsNone(self.due(view={"ended": None}))

    def test_the_minutes_setting(self):
        self.assertIsNone(self.due(last=NOW - 50 * 60, cfg={"recap": True, "recap_after_minutes": 60}))
        self.assertEqual(recap.minutes({"recap_after_minutes": 1}), 5.0)  # kept in 5-240
        self.assertEqual(recap.minutes({"recap_after_minutes": 999}), 240.0)


class Write(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.chat = {"id": "c1", "name": "Dock glass", "project": "GestureControl"}
        self.said = [("you", "make the dock bluer"), ("claude", "Done: build 474 is on your Pixel."),
                     ("you", "and rounder"), ("claude", "Rounder too; build 475 installed, waiting for your verdict.")]

    def tearDown(self):
        shutil.rmtree(self.runs, ignore_errors=True)

    def test_haiku_and_the_material(self):  # R6
        ask = mock.Mock(return_value="It made the dock rounder and put build 475 on your Pixel. Waiting on you: your verdict.")
        got = recap.write(self.runs, self.chat, self.said, "Rohit", 4800, NOW - 600, ask=ask, now=NOW,
                          ledger_note="Goal: bluer dock", device="475 at 21:47", loose=["Oppo dock 4 px low"], state="idle")
        prompt, system, model, budget, timeout = ask.call_args.args
        self.assertEqual(model, "claude-haiku-5-5")
        for bit in ("Goal: bluer dock", "475 at 21:47", "Oppo dock 4 px low", "[you] and rounder", "away from this chat for 1 h 20 m",
                    "last run ended 10 m ago"):
            self.assertIn(bit, prompt)
        self.assertIn("40 words at most", system)
        self.assertIn("1 h 20 m away", system)
        self.assertEqual(got, {"text": ask.return_value, "cached": False})

    def test_plain_words_on_the_card(self):  # (the real run's recap had `dock.css` in backticks)
        ask = mock.Mock(return_value="`dock.css` has the **blue** tint.")
        got = recap.write(self.runs, self.chat, self.said, "Rohit", 4800, NOW - 600, ask=ask, now=NOW)
        self.assertEqual(got["text"], "dock.css has the blue tint.")

    def test_cached_until_the_chat_changes(self):  # R7
        ask = mock.Mock(return_value="It did things. Waiting on you: nothing.")
        recap.write(self.runs, self.chat, self.said, "Rohit", 4800, NOW - 600, ask=ask, now=NOW, state="idle")
        again = recap.write(self.runs, self.chat, self.said, "Rohit", 5000, NOW - 600, ask=ask, now=NOW, state="idle")
        self.assertEqual((again["cached"], ask.call_count), (True, 1))
        recap.write(self.runs, self.chat, self.said + [("claude", "more")], "Rohit", 4800, NOW, ask=ask, now=NOW, state="idle")
        self.assertEqual(ask.call_count, 2)

    def test_a_failed_call_says_so(self):  # R10
        ai = fake_ai(self.runs)
        with mock.patch.object(recap, "write", side_effect=RuntimeError("not signed in")), extra():
            code, d = webapp.recap_for(ai, "c1", now=NOW)
        self.assertEqual((code, d["due"], d["text"]), (200, True, ""))
        self.assertIn("Couldn't write the recap: not signed in", d["msg"])
        self.assertIn("text", d)


def fake_ai(runs, view=None, state="done", rec=None):
    v = {**VIEW, **(view or {})}
    said = [("you", "make the dock bluer"), ("claude", "Done."), ("you", "and rounder"), ("claude", "Rounder too.")]
    return SimpleNamespace(
        RUNS=runs, NAME="Rohit", CONFIG=dict(CFG), PHONE="", find_view=lambda c: v if c == "c1" else None,
        job_name=lambda v: "Dock glass", state_of=lambda v: state,
        chats=SimpleNamespace(load=lambda r, c: rec if rec is not None else {"id": "c1", "seen": NOW - 3600, "created": NOW - 9000},
                              session_file=lambda s: None, transcript=lambda s, n: (said, 0)))


def extra():
    return mock.patch.object(webapp, "_catchup_extra", lambda ai, view: {"state": "idle"})


class Endpoint(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        recap._MEM.clear()

    def tearDown(self):
        shutil.rmtree(self.runs, ignore_errors=True)

    def test_seen_once_doesnt_come_back(self):  # R1, R5
        ai = fake_ai(self.runs)
        ask = mock.Mock(return_value="Rounder dock on your Pixel. Waiting on you: your verdict.")
        with mock.patch("lessons.ask", ask), extra():
            code, d = webapp.recap_for(ai, "c1", now=NOW)  # the open: answered at once, the card says it's writing
            self.assertEqual((code, d["due"], d["away_words"], d["text"], d["writing"], ask.call_count),
                             (200, True, "1 h", "", True, 0))
            code, w = webapp.recap_for(ai, "c1", {"write": True, "away": d["away"], "ended": d["ended"]}, now=NOW)
            self.assertEqual((code, w["due"], w["text"], ask.call_count), (200, True, ask.return_value, 1))
            code, d2 = webapp.recap_for(ai, "c1", now=NOW + 3 * 3600)  # the same turns, hours later: not again
        self.assertEqual(d2, {"due": False})
        self.assertEqual(recap.looked(self.runs, "c1"), NOW + 3 * 3600)

    def test_a_kept_recap_comes_with_the_first_answer(self):  # R7: a second open is instant and free
        ask = mock.Mock(return_value="Rounder dock on your Pixel. Waiting on you: your verdict.")
        with mock.patch("lessons.ask", ask), extra():
            d = webapp.recap_for(fake_ai(self.runs), "c1", now=NOW)[1]
            webapp.recap_for(fake_ai(self.runs), "c1", {"write": True, "away": d["away"], "ended": d["ended"]}, now=NOW)
            recap._MEM.clear()
            (self.runs / "looked.json").unlink()  # (as if he hadn't looked: the same turns, the kept sentence)
            d = webapp.recap_for(fake_ai(self.runs), "c1", now=NOW + 60)[1]
        self.assertEqual((d["text"], d["cached"], "writing" in d, ask.call_count), (ask.return_value, True, False, 1))

    def test_the_write_after_it_ran_again_is_dropped(self):  # R5: no stale sentence for a run he is now watching
        ask = mock.Mock(return_value="old news")
        with mock.patch("lessons.ask", ask), extra():
            code, w = webapp.recap_for(fake_ai(self.runs), "c1", {"write": True, "away": 3600, "ended": NOW - 9999}, now=NOW)
            self.assertEqual((code, w, ask.call_count), (200, {"due": False}, 0))
            self.assertEqual(webapp.recap_for(fake_ai(self.runs), "c1", {"write": True, "away": "x", "ended": 1}, now=NOW)[0], 400)

    def test_a_write_with_no_sentence_says_so(self):  # R10
        with mock.patch("lessons.ask", mock.Mock(return_value="")), extra():
            w = webapp.recap_for(fake_ai(self.runs), "c1", {"write": True, "away": 3600, "ended": NOW - 600}, now=NOW)[1]
        self.assertEqual((w["due"], w["text"]), (True, ""))
        self.assertIn("Catch me up", w["msg"])

    def test_not_due_still_marks_him_looking(self):
        ai = fake_ai(self.runs, state="running")
        with extra():
            self.assertEqual(webapp.recap_for(ai, "c1", now=NOW), (200, {"due": False}))
        self.assertEqual(recap.looked(self.runs, "c1"), NOW)

    def test_a_brand_new_chat_and_no_reading_when_not_due(self):  # R4: one message of his; the cheap checks first
        ai = fake_ai(self.runs)
        ai.chats.transcript = lambda s, n: ([("you", "make the dock bluer"), ("claude", "Done.")], 0)
        with extra():
            self.assertEqual(webapp.recap_for(ai, "c1", now=NOW), (200, {"due": False}))
        ai = fake_ai(self.runs, state="running")
        ai.chats.transcript = mock.Mock(side_effect=AssertionError("read the conversation for a running chat"))
        with extra():
            self.assertEqual(webapp.recap_for(ai, "c1", now=NOW), (200, {"due": False}))

    def test_a_gone_chat(self):
        self.assertEqual(webapp.recap_for(fake_ai(self.runs), "nope")[0], 404)

    def test_the_open_seeds_before_seen_moves(self):  # R3 (read in code: the order in the GET)
        src = (ROOT / "webapp.py").read_text()
        a = src.index('recap.seed(ai.RUNS, view["chat"], view.get("seen"))')
        self.assertLess(a, src.index('ai.mark_chat_seen(view["chat"])', a))
        self.assertIn('elif (query.get("look") or [""])[0] == "1":', src)


class Page(unittest.TestCase):
    def test_it_asks_on_open_and_on_coming_back(self):  # R2, R9
        a = PAGE.index("function openChat(id, first, pending){")
        body = PAGE[a:PAGE.index("\n}\n", a)]
        self.assertLess(body.index("recapCheck(id);"), body.index("poll(true)"))
        self.assertIn('document.addEventListener("visibilitychange", () => { if (!document.hidden && S.current && !S.fresh) recapCheck(S.current); });', PAGE)
        self.assertIn("post(`/api/chat/${encodeURIComponent(id)}/recap`, {})", PAGE)
        # R13: the card comes up at once saying it's writing, then the sentence from a second ask
        self.assertIn("post(`/api/chat/${encodeURIComponent(id)}/recap`, {write: true, away: d.away, ended: d.ended})", PAGE)
        self.assertIn('<p class="rct none rwrite">Writing a short recap…</p>', PAGE)
        self.assertIn("if (S.recap !== r) return;  // hidden, answered or another chat meanwhile", PAGE)
        self.assertIn("@media (prefers-reduced-motion: reduce){.awaycard .rct.rwrite{animation:none}}", PAGE)

    def test_polls_say_look_only_while_he_uses_it(self):  # R3
        self.assertIn('const look = !document.hidden && Date.now() - (S.inputAt || 0) < 300000 ? "&look=1" : "";', PAGE)

    def test_the_card_is_drawn_last_with_more_and_close(self):  # R1, R8
        self.assertIn("looseCardHtml(c) +\n    freshHtml(c) + recapHtml(c) +", PAGE)
        self.assertIn("While you were away · <b>${esc(r.away)}</b>", PAGE)
        # its own class: .recap is the question cards' summary line (.ask .recap), which a bare .recap rule restyled
        self.assertIn('<div class="awaycard" role="status">', PAGE)
        self.assertNotRegex(PAGE, re.compile(r"(^|\})\s*\.recap\b", re.M))  # no bare .recap rule (.ask .recap stays)
        self.assertIn('if (ev.target.closest("[data-recapmore]") && S.chat) catchUp(S.chat);', PAGE)
        self.assertIn("data-recapx", PAGE)
        self.assertIn("S.recap = null;  // (his reply: the recap card has done its job)", PAGE)


class Settings(unittest.TestCase):  # R11, F9
    def test_the_rows(self):
        import chats
        ai = SimpleNamespace(models=lambda: [], chats=SimpleNamespace(MODEL_NAMES={}, engine_of=chats.engine_of),
                             EFFORTS=("low", "high"), GPT_EFFORTS=("low",))
        rows = {r["key"]: r for r in webapp.settings_schema(ai)}
        self.assertEqual((rows["recap_after_minutes"]["min"], rows["recap_after_minutes"]["max"]), (5, 240))
        self.assertEqual(rows["fresh_hint_tokens"]["default"], 300000)
        self.assertEqual((rows["recap"]["group"], rows["fresh_hint_tokens"]["step"], rows["fresh_hint_tokens"]["min"]), ("Jobs", 50000, 0))


if __name__ == "__main__":
    unittest.main()
