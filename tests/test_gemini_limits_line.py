"""The usage card's Gemini limits as Antigravity's own page words them (CASES.md, "The usage card: Gemini's two limits,
as Antigravity shows them").
Rohit, 2026-11-23, beside Antigravity's "Weekly Limit Remaining 75%, will fully refresh in 6 days, 19 hours" and "Five
Hour Limit Remaining 1%, in 17 minutes": "our time is it right..its confusing.. lets show both time". ai's strip said
"Gemini runs out Mon 9:50 PM": its guess at when the 5-hour limit would reach 100%, minutes before its 9:52 PM refresh.
The page's own code is run in node, on his clock (America/New_York) and at the moment of his screenshot.
Run: .venv/bin/python -m unittest tests.test_gemini_limits_line -v   (from the claude-agent folder)"""

import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import zoneinfo
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import webapp  # noqa: E402

NODE = shutil.which("node")
TZ = zoneinfo.ZoneInfo("America/New_York")
PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
WEEK_RESETS = 1796075537.0  # agy's reset_time for the week, 2026-11-30 16:52:17 EST (his screenshot's reading)
FIVE_RESETS = 1795488737.0  # and the 5-hour's, 2026-11-23 21:52:17 EST


def at(hms, day=23):
    h, m, s = map(int, hms.split(":"))
    return datetime.datetime(2026, 11, day, h, m, s, tzinfo=TZ).timestamp()


def rows(read, week=24.9, five=99.0, week_resets=WEEK_RESETS, five_resets=FIVE_RESETS):
    """The rows webapp.gemini_status sends for a reading agy gave at `read`, made by its own _gpt_rows."""
    snap = {"primary": {"usedPercent": week, "windowDurationMins": 10080, "resetsAt": week_resets},
            "secondary": {"usedPercent": five, "windowDurationMins": 300, "resetsAt": five_resets}}
    with mock.patch.object(webapp.time, "time", lambda: read + 3600):  # the pace must come from the reading, not the clock
        return webapp._gpt_rows(snap, read)


def code(name):
    """One top-level function or const of the page, as written there."""
    a = PAGE.index(name)
    b = PAGE.index("\n}", a) + 2 if PAGE[a:].startswith("function") else PAGE.index("\n", a)
    return PAGE[a:b] + "\n"


@unittest.skipUnless(NODE, "node isn't installed")
class ThePage(unittest.TestCase):
    def run_js(self, now, expr):
        # the clock stands still at `now`: a ticking one turned an exact "in 3 h" into "in 2 h 59 min" while node ran
        # (flaky on main 2026-11-23, 2 of 12 runs)
        fake = ("const D = Date, T = %r; class F extends D { constructor(...a) { a.length ? super(...a) : super(T) } "
                "static now() { return T } } globalThis.Date = F;\n" % (now * 1000))
        esc = 'const esc = s => String(s ?? "").replace(/[&<>"\']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",\'"\':"&quot;","\'":"&#39;"}[c]));\n'
        stubs = "const clock = t => 'CLOCK'; const row = r => '';\n"  # gemPlanHtml's helpers from elsewhere in the page
        src = fake + esc + stubs + "".join(code(n) for n in ("const GEM_GAP", "function gemIn", "function gemAt", "const gemRefreshed",
                                                             "function gemLimits", "const gemShown", "function gemStripHtml",
                                                             "function gemPlanHtml"))
        out = subprocess.run([NODE, "-e", src + f"console.log(JSON.stringify({expr}))"], capture_output=True, text=True,
                             env={**os.environ, "TZ": "America/New_York", "LC_ALL": "en_US.UTF-8", "LANG": "en_US.UTF-8"})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.replace("\\u202f", " ").replace("\u202f", " "))  # some ICU builds put U+202F before PM

    def strip(self, now, rs, as_of=None):
        html = self.run_js(now, f"gemStripHtml({json.dumps(rs)}, {json.dumps(as_of)})")
        import re
        import html as h
        return [h.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ") for s in re.findall(r'<span class="(?:ok|close|out)">.*?</span>', html)]

    def card(self, now, rs, as_of=None):
        html = self.run_js(now, f"gemPlanHtml({{signed_in: true, rows: {json.dumps(rs)}, as_of: {json.dumps(as_of)}}}, row)")
        import re
        import html as h
        return [h.unescape(re.sub(r"<[^>]+>", "", s)) for s in re.findall(r'<div class="pace [a-z]+"[^>]*><i></i><span>(.*?)</span></div>', html)]

    def test_his_screenshot_both_times_as_antigravity_says_them(self):
        # 21:35, when Antigravity said "75% … 6 days, 19 hours" and "1% … 17 minutes"
        now, read = at("21:35:00"), at("21:34:00")
        self.assertEqual(self.strip(now, rows(read), read), ["Week 75% left · refreshes in 6 days 19 h",
                                                             "5h 1% left · refreshes in 17 min (9:52 PM)"])
        self.assertEqual(self.card(now, rows(read), read), [
            "Week: 75% left. Refreshes in 6 days 19 h, on Mon, Nov 30, 4:52 PM.",
            "5-hour: 1% left. Refreshes in 17 min, at 9:52 PM. Cutting it close: it may run out before then."])

    def test_the_card_gives_each_refresh_its_date(self):
        now = at("21:35:00")
        lim = self.run_js(now, f"gemLimits({json.dumps(rows(now))})")
        self.assertEqual([x["name"] for x in lim], ["Week", "5-hour"])
        self.assertEqual(lim[0]["at"], "Mon, Nov 30, 4:52 PM")  # not "Mon 04:52 PM", which read as today, a Monday
        self.assertEqual(lim[1]["at"], "9:52 PM")
        self.assertEqual(lim[1]["state"], "close")  # its guess (9:37 PM) is within 30 minutes of the refresh: no time said
        self.assertNotIn("runs_out", lim[1])

    def test_whole_units_left_as_antigravity_counts_them(self):
        now = at("12:00:00")
        got = self.run_js(now, "[17.9*60, 30, 3*3600, 3*3600+59, 26*3600, 6*86400+19*3600+59*60, 86400].map(gemIn)")
        self.assertEqual(got, ["in 17 min", "in 1 min", "in 3 h", "in 3 h", "in 1 day 2 h", "in 6 days 19 h", "in 1 day"])

    def test_today_tomorrow_and_a_date(self):
        now = at("21:35:00")
        got = self.run_js(now, f"[{FIVE_RESETS}, {at('02:52:17', 24)}, {WEEK_RESETS}].map(gemAt)")
        self.assertEqual(got, ["9:52 PM", "tomorrow 2:52 AM", "Mon, Nov 30, 4:52 PM"])

    def test_at_its_limit(self):
        now = at("21:35:00")
        self.assertEqual(self.strip(now, rows(now, five=100.0))[1], "5h at its limit · refreshes in 17 min (9:52 PM)")

    def test_a_run_out_well_before_the_refresh_is_said_with_both(self):
        now = at("18:52:17")  # 2 h into the window, 60% gone: out at 8:12 PM, 1 h 40 min before the 9:52 PM refresh
        self.assertEqual(self.strip(now, rows(now, five=60.0), now)[1], "5h 40% left · runs out ~8:12 PM · refreshes in 3 h (9:52 PM)")
        self.assertEqual(self.card(now, rows(now, five=60.0), now)[1],
                         "5-hour: 40% left. Refreshes in 3 h, at 9:52 PM. At this pace it runs out around 8:12 PM, 1 h 40 min before that.")

    def test_the_guess_holds_still_between_readings(self):
        # the xhigh review: worked out at each poll, the same reading's guess crept later and flipped red/amber
        read = at("18:52:17")
        for now in (at("18:55:00"), at("19:30:00")):
            self.assertIn("runs out ~8:12 PM", self.strip(now, rows(read, five=60.0), read)[1])
        self.assertIn("likely out since ~8:12 PM", self.strip(at("20:30:00"), rows(read, five=60.0), read)[1])
        self.assertIn("it ran out around 8:12 PM.", self.card(at("20:30:00"), rows(read, five=60.0), read)[1])

    def test_refreshed_since_the_reading(self):
        now, read = at("21:55:00"), at("21:50:00")
        rs = rows(read)
        self.assertEqual(self.strip(now, rs, read)[1], "5h refreshed at 9:52 PM · new numbers soon")
        shown = self.run_js(now, f"gemShown({json.dumps(rs)}, {read}).map(r => r.pct)")
        self.assertEqual(shown, [24.9, None])  # the old window's 99% isn't shown as if it were now
        # ten minutes on with nothing new from agy: said so, not "soon" for ever (the xhigh review)
        self.assertEqual(self.strip(at("22:05:00"), rs, read)[1], "5h refreshed at 9:52 PM · no new numbers since")
        self.assertIn("Antigravity hasn't given new numbers since", self.card(at("22:05:00"), rs, read)[1])

    def test_a_reading_after_the_refresh_that_still_gives_it(self):
        # agy behind: a reading taken after the refresh still giving it. Not "new numbers soon" for ever (the medium
        # review), and not the old window's 1% as if it were now (the xhigh review's second look)
        now, read = at("21:54:00"), at("21:53:00")
        self.assertEqual(self.strip(now, rows(read), read)[1], "5h refreshed at 9:52 PM · no new numbers since")
        self.assertEqual(self.run_js(now, f"gemShown({json.dumps(rows(read))}, {read}).map(r => r.pct)"), [24.9, None])

    def test_a_full_window_says_only_whats_left(self):
        # agy after the refresh: remaining 1, reset_time five hours on (02:52 AM): nothing to refresh
        now = at("21:58:00")
        self.assertEqual(self.strip(now, rows(now, five=0.0, five_resets=at("02:52:17", 24)), now)[1], "5h 100% left")
        self.assertEqual(self.strip(now, rows(now, five=0.4, five_resets=at("02:52:17", 24)), now)[1],
                         "5h >99% left · refreshes in 4 h 54 min (tomorrow 2:52 AM)")  # its bar says "<1%" used
        self.assertIn("Refreshes in 4 h 54 min, tomorrow 2:52 AM.",
                      self.card(now, rows(now, five=0.4, five_resets=at("02:52:17", 24)), now)[1])

    def test_week_first_whatever_the_order(self):
        now = at("21:35:00")
        self.assertEqual(self.strip(now, rows(now)[::-1])[0], "Week 75% left · refreshes in 6 days 19 h")

    def test_the_old_unnamed_run_out_is_gone_from_the_strip(self):
        a = PAGE.index("function planStripHtml")
        body = PAGE[a:PAGE.index("\n}", a)]
        self.assertNotIn('said("Gemini"', body)
        self.assertIn("gemStripHtml(mRows, M.as_of)", body)


class TheServer(unittest.TestCase):
    """A limit that refreshed since agy's reading: ai asks agy again within the minute, not up to five."""

    def setUp(self):
        saved = webapp._GEM_FAST["t"]
        self.addCleanup(webapp._GEM_FAST.__setitem__, "t", saved)
        webapp._GEM_FAST["t"] = 0.0

    def status(self, reading, now):
        calls = []

        def usage_now(max_age=300):
            calls.append(max_age)
            return reading
        import agy_server
        with mock.patch.object(agy_server, "usage_now", usage_now), mock.patch.object(webapp.time, "time", lambda: now), \
                mock.patch.object(agy_server, "AGY", Path(__file__)):
            got = webapp.gemini_status()
        return got, calls

    def reading(self, at_):
        return {"at": at_, "groups": [{"name": "Gemini Models", "buckets": [
            {"window": "weekly", "used": 24.9, "resets": WEEK_RESETS}, {"window": "5h", "used": 99.0, "resets": FIVE_RESETS}]}]}

    def test_asks_again_soon_after_a_refresh(self):
        got, calls = self.status(self.reading(at("21:50:34")), at("21:52:30"))
        self.assertEqual(calls, [300, 60])
        self.assertEqual([r["name"] for r in got["rows"]], ["Week", "5-hour"])

    def test_at_most_once_a_minute_while_agy_doesnt_answer(self):
        reading = self.reading(at("21:50:34"))
        self.assertEqual(self.status(reading, at("21:52:30"))[1], [300, 60])
        self.assertEqual(self.status(reading, at("21:53:00"))[1], [300])
        self.assertEqual(self.status(reading, at("21:53:31"))[1], [300, 60])

    def test_the_pace_is_the_readings(self):
        got, _ = self.status(self.reading(at("21:34:00")), at("21:51:00"))
        five = got["rows"][1]["pace"]
        self.assertEqual(round(five["runs_out"]), round(at("16:52:17") + (at("21:34:00") - at("16:52:17")) * 100 / 99))

    def test_a_reading_under_a_minute_old_waits_without_holding_the_next_try(self):
        reading = self.reading(at("21:52:00"))  # asked 17 s before the refresh
        self.assertEqual(self.status(reading, at("21:52:30"))[1], [300])
        self.assertEqual(self.status(reading, at("21:53:00"))[1], [300, 60])

    def test_no_hurry_before_the_refresh_or_after_a_new_reading(self):
        self.assertEqual(self.status(self.reading(at("21:50:34")), at("21:51:00"))[1], [300])
        self.assertEqual(self.status(self.reading(at("21:53:00")), at("21:54:00"))[1], [300])


class TheReading(unittest.TestCase):
    """agy_server.usage: the reading's time is when agy was asked, so a run that ends after a refresh counts as before it."""

    def test_stamped_when_asked(self):
        import tempfile
        import agy_server
        answer = {"command": {"data": {"groups": [{"name": "Gemini Models", "description": "x: Gemini 4 Neon", "buckets": [
            {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.7449, "reset_time": "2026-11-24T02:52:17Z"}]}]}}}
        clock = [at("21:52:00")]

        def run(*a, **k):
            clock[0] += 20  # agy takes 20 s, finishing after a 21:52:17 refresh
            return mock.Mock(stdout=json.dumps(answer))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(agy_server, "USAGE_FILE", Path(tmp) / "u.json"), \
                mock.patch.object(agy_server.time, "time", lambda: clock[0]), mock.patch("subprocess.run", run):
            d = agy_server.usage(0)
        self.assertEqual(d["at"], at("21:52:00"))
        self.assertEqual(d["groups"][0]["buckets"][0]["used"], 25.51)  # 74.49% left shows 74%, as Antigravity would


if __name__ == "__main__":
    unittest.main()
