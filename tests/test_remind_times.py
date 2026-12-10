"""More reminder times (2026-11-23, Rohit: "Give more options here for me to select day time etc.."): both Remind menus
offer quick picks for the usual moments and any day and time; the page sends the exact moment ("at", seconds) and the
server takes it if it is more than a minute ahead and under about a year away.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ai  # noqa: E402
import webapp  # noqa: E402

NODE = shutil.which("node")
NY = -300  # New York in November (his Mac's zone), minutes east of UTC


class TheServerTakesAPickedTime(unittest.TestCase):
    LINE = ("1h", "3h", "tonight", "tomorrow")

    def at(self, **body):
        return webapp.reminder_at(ai, body, self.LINE)

    def test_a_picked_moment(self):
        t = time.time() + 2 * 86400
        self.assertEqual(self.at(at=t), (t, ""))
        self.assertEqual(self.at(at=str(int(t))), (float(int(t)), ""))  # (as a number in a string, too)

    def test_the_moment_wins_over_its_name(self):
        t = time.time() + 7200
        self.assertEqual(self.at(at=t, when="1h"), (t, ""))  # the page's exact time, not the server's own hour from now

    def test_named_ones_as_before(self):
        now = time.time()
        at, why = self.at(when="1h")
        self.assertEqual(why, "")
        self.assertAlmostEqual(at, now + 3600, delta=5)
        at, why = self.at(when="", at="")  # nothing at all
        self.assertIsNone(at)
        self.assertEqual(why, "Choose 1h, 3h, tonight or tomorrow.")

    def test_a_name_the_route_does_not_take(self):
        self.assertEqual(webapp.reminder_at(ai, {"when": "1h"}, ("3h", "tonight", "tomorrow")),
                         (None, "Choose 3h, tonight or tomorrow."))  # the chat's own route never took 1h by name

    def test_times_it_refuses(self):
        now = time.time()
        self.assertEqual(self.at(at=now - 100), (None, "That time has passed: pick another."))
        self.assertEqual(self.at(at=now + 30), (None, "That's under a minute away: pick a later time."))
        self.assertEqual(self.at(at=now + 401 * 86400), (None, "That's more than a year away: pick a nearer day."))
        self.assertEqual(self.at(at="inf"), (None, "That's more than a year away: pick a nearer day."))
        for bad in ("soon", "NaN", [1], {"a": 1}, True, False):
            self.assertEqual(self.at(at=bad), (None, "That time didn't come through: pick it again."), bad)

    def test_a_year_ahead_is_fine(self):
        t = time.time() + 365 * 86400
        self.assertEqual(self.at(at=t), (t, ""))


class TheRoutes(unittest.TestCase):
    """Through webapp.post, as the page calls them; nothing saved (the saving calls are mocked)."""
    def setUp(self):
        self.view = {"chat": "c1", "kind": "ai", "folder": "/tmp"}
        self.saved = []
        for p in (mock.patch.object(ai, "find_view", return_value=self.view),
                  mock.patch.object(ai, "set_reminder", side_effect=lambda v, at: self.saved.append(("chat", at))),
                  mock.patch.object(ai, "add_line_reminder",
                                    side_effect=lambda c, t, at: self.saved.append(("line", at)) or {"id": "r1", "text": t, "at": at, "set": 0})):
            p.start()
            self.addCleanup(p.stop)

    def post(self, route, body):
        code, data, _ = webapp.post(ai, f"/api/chat/c1/{route}", body, None)
        return code, json.loads(data)

    def test_a_picked_day_after_his_clock_changes(self):
        # 15 Mar 2027 9:00 in New York is after the clocks go forward; today's offset (-300) alone said 8:00
        at = dt.datetime(2027, 3, 15, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=-4))).timestamp()
        for route, extra in (("remind", {}), ("remind-line", {"text": "check the Fold"})):
            code, d = self.post(route, {"at": at, "tz": NY, "zone": "America/New_York", **extra})
            self.assertEqual(code, 200, d)
            self.assertIn("Mon 15 Mar 9:00", d["msg"], route)
        self.assertEqual(self.saved, [("chat", at), ("line", at)])
        self.assertEqual(self.post("remind-line", {"at": at, "tz": NY, "zone": "America/New_York", "text": "x y"})[1]["reminder"]["words"],
                         "Mon 15 Mar 9:00")  # (the reminder's own words, as the list shows them, match the toast)

    def test_a_zone_it_does_not_know_falls_back_to_the_offset(self):
        at = time.time() + 2 * 86400
        for zone in ("Not/AZone", "../../etc/passwd", 7):
            code, d = self.post("remind", {"at": at, "tz": NY, "zone": zone})
            self.assertEqual(code, 200, (zone, d))

    def test_junk_time_zone_saves_nothing_and_does_not_crash(self):
        code, d = self.post("remind-line", {"at": time.time() + 7200, "tz": 1e300, "text": "x y"})
        self.assertEqual(code, 200, d)  # (an offset it can't use: the server's own zone)
        code, d = self.post("remind-line", {"at": time.time() - 5, "tz": NY, "text": "x y"})
        self.assertEqual(code, 400)
        self.assertEqual(len(self.saved), 1)

    def test_turn_off_and_the_old_names(self):
        self.assertEqual(self.post("remind", {"when": "off"})[0], 200)
        self.assertEqual(self.post("remind", {"when": "3h", "tz": NY})[0], 200)
        self.assertEqual(self.post("remind", {"when": "1h"}), (400, {"msg": "Choose 3h, tonight or tomorrow."}))
        self.assertEqual(self.post("remind-line", {"when": "1h", "text": "x y"})[0], 200)


class TheWordsForADay(unittest.TestCase):
    def words(self, days, hour=9):
        z = dt.timezone(dt.timedelta(minutes=NY))
        now = dt.datetime(2026, 11, 23, 19, 39, tzinfo=z)  # a Monday evening
        at = dt.datetime.combine(now.date() + dt.timedelta(days=days), dt.time(hour, 0), z)
        return ai.when_words(at.timestamp(), now.timestamp(), tz_minutes=NY)

    def test_within_the_week_and_beyond(self):
        self.assertEqual(self.words(0, 21), "today 21:00")
        self.assertEqual(self.words(1), "tomorrow 9:00")
        self.assertEqual(self.words(2), "Wed 9:00")
        self.assertEqual(self.words(6), "Sun 9:00")
        self.assertEqual(self.words(7), "Mon 30 Nov 9:00")  # a week on: "Mon" alone would read as this coming Monday
        self.assertEqual(self.words(40), "Sat 2 Jan 9:00")

    def test_tomorrow_across_his_clock_change_with_his_zone(self):
        now = dt.datetime(2027, 3, 13, 19, 0, tzinfo=dt.timezone(dt.timedelta(hours=-5))).timestamp()  # Sat, EST
        at = ai.reminder_time("tomorrow", now, tz_minutes=NY, zone="America/New_York")
        self.assertEqual(ai.when_words(at, now, zone="America/New_York"), "tomorrow 9:00")  # (EDT by then)


@unittest.skipUnless(NODE, "node isn't installed")
class TheQuickPicks(unittest.TestCase):
    """remQuick, the page's own code, on this Mac's clock set to New York."""
    page = (ROOT / "web" / "app.html").read_text()

    def picks(self, y, mo, d, h, mi):
        a = self.page.index("const REMD = ")
        code = self.page[a:self.page.index("// The menu: a title", a)]
        code += (f"\nconst now = new Date({y}, {mo - 1}, {d}, {h}, {mi});"
                 "console.log(JSON.stringify({now: +now, picks: remQuick(now).map(o => ({label: o.label, hint: o.hint.trim(), "
                 "when: o.when || '', at: +o.at, rel: o.rel || 0}))}));")
        out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, env={**os.environ, "TZ": "America/New_York"})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def rows(self, got):
        return [(p["label"], p["hint"], p["when"]) for p in got["picks"]]

    def test_his_monday_evening(self):  # the moment of his screenshot, 19:39
        self.assertEqual(self.rows(self.picks(2026, 11, 23, 19, 39)), [
            ("In 1 hour", "20:39", "1h"), ("In 3 hours", "22:39", "3h"),
            ("Tomorrow morning", "9:00", "tomorrow"), ("Tomorrow afternoon", "14:00", ""), ("Tomorrow evening", "19:00", ""),
            ("In 2 days", "Wed 9:00", ""), ("This weekend", "Sat 10:00", ""), ("Next week", "Mon 30 Nov 9:00", "")])

    def test_before_seven_tonight_is_offered(self):
        self.assertIn(("Tonight", "20:00", "tonight"), self.rows(self.picks(2026, 11, 23, 10, 0)))

    def test_two_picks_ten_minutes_apart_are_one(self):  # 18:55: "In 1 hour" is 19:55, so no "Tonight 20:00" as well
        labels = [r[0] for r in self.rows(self.picks(2026, 11, 23, 18, 55))]
        self.assertIn("In 1 hour", labels)
        self.assertNotIn("Tonight", labels)

    def test_friday_has_no_weekend_pick(self):  # Saturday is tomorrow already
        labels = [r[0] for r in self.rows(self.picks(2026, 11, 27, 12, 0))]
        self.assertNotIn("This weekend", labels)
        self.assertIn(("Next week", "Mon 9:00", ""), self.rows(self.picks(2026, 11, 27, 12, 0)))

    def test_the_same_moment_is_never_offered_twice(self):
        for day in (28, 29):  # Saturday: next Monday is in two days; Sunday: it is tomorrow morning
            got = self.picks(2026, 11, day, 15, 0)
            ats = [p["at"] for p in got["picks"]]
            self.assertEqual(len(ats), len(set(ats)), day)
            self.assertNotIn("Next week", [p["label"] for p in got["picks"]], day)

    def test_small_hours_mean_this_morning(self):  # as the server's "tomorrow": before 5, that same morning
        rows = self.rows(self.picks(2026, 11, 24, 2, 0))
        self.assertIn(("This morning", "9:00", "tomorrow"), rows)
        self.assertIn(("This afternoon", "14:00", ""), rows)
        self.assertIn(("Tonight", "20:00", "tonight"), rows)
        self.assertLess(rows.index(("This afternoon", "14:00", "")), rows.index(("Tonight", "20:00", "tonight")))
        self.assertNotIn("Tomorrow evening", [r[0] for r in rows])
        self.assertIn(("Wed morning", "9:00", ""), rows)  # (the medium review: it went from today to Thursday)
        self.assertIn(("In 2 days", "Thu 9:00", ""), rows)

    def test_the_hours_count_from_the_tap(self):  # a menu left open: "In 1 hour" is an hour from when he taps it
        rel = {p["label"]: p["rel"] for p in self.picks(2026, 11, 23, 14, 0)["picks"]}
        self.assertEqual((rel["In 1 hour"], rel["In 3 hours"], rel["Tomorrow morning"]), (3600e3, 3 * 3600e3, 0))
        self.assertIn("rat.dataset.remrel ? Date.now() + +rat.dataset.remrel", self.page)

    def test_late_at_night_the_hours_say_tomorrow(self):
        rows = self.rows(self.picks(2026, 11, 23, 23, 30))
        self.assertEqual(rows[0], ("In 1 hour", "Tomorrow 0:30", "1h"))
        self.assertEqual(rows[1], ("In 3 hours", "Tomorrow 2:30", "3h"))

    def test_every_pick_is_ahead_and_the_named_ones_match_the_server(self):
        for when in ((2026, 11, 23, 10, 0), (2026, 11, 23, 19, 39), (2026, 11, 24, 2, 0), (2026, 11, 29, 23, 59)):
            got = self.picks(*when)
            now = got["now"] / 1000
            for p in got["picks"]:
                self.assertGreater(p["at"] / 1000, now + 60, (when, p))
                if p["when"] in ("tonight", "tomorrow"):
                    self.assertEqual(p["at"] / 1000, ai.reminder_time(p["when"], now, tz_minutes=NY), (when, p))


class BothMenusAreOne(unittest.TestCase):
    page = (ROOT / "web" / "app.html").read_text()

    def test_one_builder_one_id(self):
        self.assertEqual(self.page.count('menu.id = "remmenu"'), 1)  # the pop-ups' Back and outside click know this id
        for f in ("function remindMenu(", "function lineRemindMenu("):
            a = self.page.index(f)
            self.assertIn("remMenu(", self.page[a:self.page.index("\n}\n", a)], f)
        self.assertIn("#remmenu", self.page[self.page.index("const POPS = {"):self.page.index("function syncPops(")])

    def test_remind_from_the_more_menu_opens_after_its_click(self):
        # the page's click handler closes a reminder menu the click didn't land in: opened in the same click, it closed.
        # Read as code, comments taken out: a comment put mid-line once switched Catch me up off (the medium review).
        a = self.page.index("function headMenu(")
        body = self.page[a:self.page.index("\n}\n", a)]
        code = "\n".join(line.split("  //")[0] for line in body.splitlines())
        for item in ('else if (k === "remind") setTimeout(() => remindMenu(btn));', 'else if (k === "catchup") catchUp(c);',
                     'else if (k === "rename") startRename();', 'else if (k === "move")'):
            self.assertIn(item, code, item)


if __name__ == "__main__":
    unittest.main()
