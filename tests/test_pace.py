"""When each usage limit runs out (CASES.md, "The usage card: when each limit runs out").
2026-11-15: after a reset was used mid-window (Week 82% -> 37%, Fable 96% -> 5%), the pace mixed readings from before
the reset with after it (Week came out at 0.1%/h against a real ~1%/h), and the strip's "Claude runs out tomorrow
morning" was Fable's limit without saying so.
Run: .venv/bin/python -m unittest tests.test_pace -v   (from the claude-agent folder)"""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import plan  # noqa: E402

H = 3600
WEEK = 7 * 24 * H
RESETS = 1_800_000_000.0
START = RESETS - WEEK


def history(name, points, resets=RESETS):
    """[(hours into the window, %)] as plan.readings() gives them."""
    return [(START + h * H, [{"name": name, "pct": p, "resets": resets}]) for h, p in points]


def at(hours):
    return START + hours * H


class NoReset(unittest.TestCase):
    def test_steady_use_as_before(self):
        # 1%/h all week: 100 hours in, 100%... use 0.5%/h: at 100 h, 50%; reaches 84% at reset
        pts = [(h, h * 0.5) for h in range(0, 101, 2)]
        p = plan.pace({"name": "Week", "pct": 50.0, "resets": RESETS}, at(100), history("Week", pts))
        self.assertEqual((p["state"], p["at_reset"], p["per_hour"]), ("ok", 84, 0.5))

    def test_a_wobble_isnt_a_reset(self):
        pts = [(0, 0), (40, 20), (41, 19), (42, 20), (60, 30), (80, 40)]
        p = plan.pace({"name": "Week", "pct": 50.0, "resets": RESETS}, at(100), history("Week", pts))
        self.assertEqual(p["per_hour"], 0.5)  # the point that came back after the dip isn't counted twice

    def test_under_a_day_of_readings_uses_the_average(self):
        p = plan.pace({"name": "Week", "pct": 50.0, "resets": RESETS}, at(100), history("Week", [(90, 45)]))
        self.assertEqual((p["basis"], p["per_hour"]), ("week", 0.5))


class AResetUsed(unittest.TestCase):
    def test_his_saturday(self):
        # his readings, shape of 2026-11-14/15: 71% climbing, a reset at 82%, then 37% climbing to 77% with 32 h left
        pts = [(88, 71), (90, 72), (92, 74), (102, 75), (108, 79), (111, 82), (114, 37), (120, 41), (126, 46), (130, 50),
               (125 + 12, 51), (125 + 18, 64), (125 + 22, 71), (136, 77)]
        pts = sorted(pts)
        row = {"name": "Week", "pct": 77.0, "resets": RESETS}
        p = plan.pace(row, at(136), history("Week", pts))
        self.assertEqual(p["state"], "out")  # about 1%/h with 23 points and 32 hours left
        self.assertGreater(p["per_hour"], 0.8)
        # before the fix: the reading 48 h back (71%) was taken as the start, so 6 points in 48 h
        self.assertGreater(plan._recent_rate(row, at(136), history("Week", pts)) * H, 0.8)

    def test_the_fall_is_not_negative_use(self):
        pts = [(80, 60), (100, 70), (101, 10), (124, 30)]
        row = {"name": "Week", "pct": 30.0, "resets": RESETS}
        # used: 10 points (60->70) + 20 points (10->30) over the 44 h since the reading a day or more back
        self.assertAlmostEqual(plan._recent_rate(row, at(124), history("Week", pts)) * H, 30 / 44, places=3)

    def test_the_window_counts_what_the_reset_took(self):
        pts = [(10, 5), (100, 70), (101, 10), (124, 30)]
        row = {"name": "Week", "pct": 30.0, "resets": RESETS}
        self.assertEqual(plan._window_used(row, at(124), history("Week", pts), WEEK), 5 + 65 + 20)

    def test_two_resets(self):
        pts = [(10, 5), (50, 60), (51, 0), (90, 50), (91, 10), (124, 30)]
        row = {"name": "Week", "pct": 30.0, "resets": RESETS}
        self.assertEqual(plan._window_used(row, at(124), history("Week", pts), WEEK), 5 + 55 + 50 + 20)

    def test_a_new_window_doesnt_count(self):
        old = history("Week", [(80, 90), (100, 99)], resets=RESETS - WEEK)  # last week's window
        new = history("Week", [(110, 5), (124, 20)])
        row = {"name": "Week", "pct": 20.0, "resets": RESETS}
        self.assertEqual(plan._window_used(row, at(124), old + new, WEEK), 20.0)
        self.assertIsNone(plan._recent_rate(row, at(124), old + new))  # under a day of this window's readings


NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node isn't installed")
class TheStrip(unittest.TestCase):
    """The strip's line, from the page's own code (worst + said)."""
    page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()

    def line(self, rows):
        a = self.page.index("  const rank = {out: 2, close: 1, ok: 0}")
        b = self.page.index("  const parts = [said(", a)
        code = self.words() + self.page[a:b] + f"\nconst r = worst({json.dumps(rows)}); console.log(JSON.stringify(said('Claude', r)));"
        out = subprocess.run([NODE, "-e", code], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def words(self):
        a = self.page.index("const whenWords = t =>")
        return self.page[a:self.page.index("\n", self.page.index("const paceWhen = p =>"))] + "\n"

    def test_words_on_this_devices_clock_match_the_servers(self):
        # the same moments, worded by the page (this device's clock) and by plan.when_words (the server's), both here
        import time
        now = time.time()
        times = [now + h * 1800 for h in range(1, 400)]
        out = subprocess.run([NODE, "-e", self.words() + f"console.log(JSON.stringify({json.dumps(times)}.map(whenWords)))"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [plan.when_words(t, now) for t in times])

    def test_the_page_words_it_not_the_server(self):
        # ai cloud's box is on UTC: its "this afternoon" was his Sunday night; the page rewords from runs_out
        rows = [{"name": "Week · Fable", "pct": 76, "pace": {"state": "out", "runs_out": 0, "when": "on Saturday afternoon"}}]
        import time
        rows[0]["pace"]["runs_out"] = time.time() + 30 * 60
        said = self.line(rows)[1]
        self.assertNotIn("Saturday", said)

    def test_names_fable_and_picks_the_sooner(self):
        import time
        soon, later = time.time() + 20 * H, time.time() + 26 * H
        rows = [{"name": "Week", "pct": 77, "pace": {"state": "out", "runs_out": later, "when": "x"}},
                {"name": "Week · Fable", "pct": 76, "pace": {"state": "out", "runs_out": soon, "when": "x"}}]
        self.assertEqual(self.line(rows)[1], "Claude Fable runs out " + plan.when_words(soon, time.time()).replace("on ", "", 1))

    def test_the_week_is_plain_claude(self):
        import time
        t = time.time() + 20 * H
        rows = [{"name": "Week", "pct": 77, "pace": {"state": "out", "runs_out": t, "when": "x"}},
                {"name": "Week · Fable", "pct": 40, "pace": {"state": "ok", "at_reset": 60}}]
        self.assertEqual(self.line(rows)[1], "Claude runs out " + plan.when_words(t, time.time()).replace("on ", "", 1))

    def test_close_names_its_limit(self):
        rows = [{"name": "Week", "pct": 50, "pace": {"state": "ok", "at_reset": 70}},
                {"name": "Week · Fable", "pct": 80, "pace": {"state": "close", "at_reset": 95}}]
        self.assertEqual(self.line(rows)[1], "Claude Fable close (~95% by reset)")


if __name__ == "__main__":
    unittest.main()
