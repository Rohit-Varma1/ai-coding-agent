"""Plan-reset alarms through his Alarmy app (alarmy.py, 2026-11-20)."""

import datetime
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import alarmy  # noqa: E402

PLAN = {"resets": {"count": 4, "groups": [{"name": "Fable", "count": 2, "expires": 1804579140.0},
                                          {"name": "Weekly", "count": 2, "expires": 1796940000.0},
                                          {"name": "Empty", "count": 0, "expires": 1796940000.0}]}}
GPT = {"resets": {"count": 1, "expires": 1797114859, "title": "Full reset"}}


class Files(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.p = [mock.patch.object(alarmy, "AUTH_FILE", d / "alarmy.json"),
                  mock.patch.object(alarmy, "PAIR_FILE", d / "pair.json"),
                  mock.patch.object(alarmy, "MADE_FILE", d / "made.json")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()


class Pairing(Files):
    def body(self, code):
        return {"code": code, "uid": "u1", "refreshToken": "r1", "apiKey": "k", "projectId": "example-firebase-project"}

    def test_a_good_code_keeps_the_sign_in_owner_only(self):
        code = alarmy.new_pair_code()
        with mock.patch.object(alarmy, "_id_token", return_value="id"):
            status, _ = alarmy.pair(self.body(code))
        self.assertEqual(status, 200)
        self.assertTrue(alarmy.connected())
        self.assertEqual(alarmy.AUTH_FILE.stat().st_mode & 0o777, 0o600)
        self.assertFalse(alarmy.PAIR_FILE.exists())  # one-time

    def test_a_wrong_or_old_code_is_refused(self):
        code = alarmy.new_pair_code()
        self.assertEqual(alarmy.pair(self.body("nope"))[0], 403)
        alarmy.PAIR_FILE.write_text(json.dumps({"code": code, "at": time.time() - 3600}))
        self.assertEqual(alarmy.pair(self.body(code))[0], 403)
        self.assertFalse(alarmy.connected())

    def test_the_link_names_the_remote_page_and_ais_address(self):
        url = alarmy.connect_url("https://my-mac.example-tailnet.ts.net:8443")
        self.assertTrue(url.startswith("https://alarmy-remote.pages.dev/?ai="))
        self.assertIn("to=https%3A%2F%2Fmy-mac.example-tailnet.ts.net%3A8443", url)


class Resets(Files):
    def test_each_reset_that_can_run_out(self):
        got = alarmy.resets(PLAN, GPT)
        self.assertEqual([r["name"] for r in got], ["Claude Fable reset", "Claude weekly reset", "ChatGPT free reset"])

    def test_ring_time_is_ten_two_days_before(self):
        exp = datetime.datetime(2026, 12, 10, 17, 0).timestamp()
        at = datetime.datetime.fromtimestamp(alarmy.ring_time(exp, now=exp - 10 * 86400))
        self.assertEqual((at.month, at.day, at.hour, at.minute), (12, 8, 10, 0))

    def test_late_it_rings_soon_and_too_late_none(self):
        exp = time.time() + 86400
        # outside his quiet hours (the test failed when run at night, 2026-11-22: quiet hours moved it to the morning)
        with mock.patch.object(alarmy, "quiet_until", return_value=None):
            self.assertAlmostEqual(alarmy.ring_time(exp), time.time() + 600, delta=5)
        morning = time.time() + 6 * 3600
        with mock.patch.object(alarmy, "quiet_until", return_value=morning):  # inside them: when they end
            self.assertEqual(alarmy.ring_time(exp), morning)
        self.assertIsNone(alarmy.ring_time(time.time() + 1800))

    def test_one_alarm_per_reset_and_expiry(self):
        sent = []

        def send(when, title):
            sent.append(title)
            return {"status": "done", "message": "Set it. id:a1"}
        alarmy._write_auth({"uid": "u1", "refreshToken": "r", "apiKey": "k", "projectId": "p"})
        with mock.patch("settings.load", return_value={"reset_alarms": True}):
            alarmy.reset_pass(PLAN, GPT, send=send, now=1790000000)
            alarmy.reset_pass(PLAN, GPT, send=send, now=1790000000)
            self.assertEqual(len(sent), 3)
            moved = {"resets": {"count": 1, "expires": 1797200000, "title": "Full reset"}}  # used: a new expiry
            alarmy.reset_pass(PLAN, moved, send=send, now=1790000000)
        self.assertEqual(len(sent), 4)
        self.assertIn("ChatGPT free reset", sent[-1])

    def test_off_or_not_connected_sets_nothing(self):
        send = mock.Mock()
        self.assertEqual(alarmy.reset_pass(PLAN, GPT, send=send), [])
        alarmy._write_auth({"uid": "u1", "refreshToken": "r", "apiKey": "k", "projectId": "p"})
        with mock.patch("settings.load", return_value={"reset_alarms": False}):
            self.assertEqual(alarmy.reset_pass(PLAN, GPT, send=send), [])
        send.assert_not_called()


class Command(Files):
    def test_cloudflare_gets_a_browser_like_agent(self):
        # the relay refused Python's own user agent ("error code: 1010") on the first real wake (2026-11-20)
        seen = {}

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"{}"
        with mock.patch("urllib.request.urlopen", side_effect=lambda req, timeout=0: seen.update(h=dict(req.header_items())) or R()):
            alarmy._post("https://x/api/wake", b"", {"authorization": "Bearer t"})
        self.assertIn("Mozilla", seen["h"].get("User-agent", ""))

    def test_the_create_command_has_alarmys_shape(self):
        alarmy._write_auth({"uid": "u1", "refreshToken": "r", "apiKey": "k", "projectId": "example-firebase-project"})
        posts = []

        def fake_post(url, data, headers, timeout=20):
            posts.append((url, json.loads(data) if data else None))
            return {}
        with mock.patch.object(alarmy, "_id_token", return_value="id"), \
                mock.patch.object(alarmy, "_post", side_effect=fake_post):
            got = alarmy.create_alarm(1796824800, "Use your Claude weekly reset", wait=0)
        self.assertEqual(got["status"], "pending")
        commit = posts[0][1]["writes"][0]
        f = commit["update"]["fields"]
        self.assertEqual(f["action"], {"stringValue": "create"})
        self.assertEqual(f["scheduledAt"], {"integerValue": str(1796824800 * 1000)})
        self.assertEqual(sorted(f), sorted(["schemaVersion", "action", "alarmId", "occurrenceId", "scheduledAt",
                                            "revision", "expectedUpdatedAt", "expectedEffectiveAt", "minutes", "title",
                                            "status"]))
        self.assertEqual(commit["updateTransforms"][0]["fieldPath"], "createdAt")
        self.assertIn("/users/u1/remoteCommands/ai_", commit["update"]["name"])
        self.assertTrue(posts[1][0].endswith("/api/wake"))



class StaleAlarms(Files):
    """A reset used before its alarm rings: the alarm is deleted, only on clear evidence (2026-11-20)."""

    def setUp(self):
        super().setUp()
        alarmy._write_auth({"uid": "u1", "refreshToken": "r", "apiKey": "k", "projectId": "p"})
        self.removed = []
        self.n = 0

    def send(self, when, title):
        self.n += 1
        return {"status": "done", "message": f"Set “{title}”. id:00000000-0000-4000-8000-{self.n:012d}"}

    def remove(self, aid, when, title):
        self.removed.append(title)
        return {"status": "done", "message": f"Deleted “{title}” permanently."}

    def run_pass(self, plan, gpt):
        with mock.patch("settings.load", return_value={"reset_alarms": True}):
            return alarmy.reset_pass(plan, gpt, send=self.send, remove=self.remove, now=1790000000)

    def test_a_used_weekly_reset_swaps_its_alarm(self):
        self.run_pass(PLAN, GPT)
        used = {"resets": {"count": 3, "groups": [{"name": "Fable", "count": 2, "expires": 1804579140.0},
                                                  {"name": "Weekly", "count": 1, "expires": 1797500000.0}]}}
        self.run_pass(used, GPT)
        self.assertEqual(len(self.removed), 1)
        self.assertIn("Claude weekly reset", self.removed[0])
        self.assertEqual(alarmy._made()["claude:Weekly:1796940000"]["status"], "removed")
        self.assertIn("claude:Weekly:1797500000", alarmy._made())  # the next one has its own alarm

    def test_the_last_chatgpt_reset_used(self):
        self.run_pass(PLAN, GPT)
        self.run_pass(PLAN, {"signed_in": True, "rows": [{"name": "Week"}], "resets": {"count": 0, "expires": []}})
        self.assertEqual(len(self.removed), 1)
        self.assertIn("ChatGPT", self.removed[0])

    def test_resets_not_said_never_delete_his_alarm(self):
        # 2026-11-21 review: Codex not saying (None) was read as "used" and his alarm was deleted
        self.run_pass(PLAN, GPT)
        self.run_pass(PLAN, {"signed_in": True, "rows": [{"name": "Week"}], "resets": None})
        self.assertEqual(self.removed, [])

    def test_an_old_chatgpt_reading_never_rings(self):
        alarmy._write_auth({"uid": "u1", "refreshToken": "r", "apiKey": "k", "projectId": "p"})
        now = datetime.datetime(2026, 11, 20, 15, 0).timestamp()
        old = {"signed_in": True, "as_of": now - 3 * 86400, "rows": [{"name": "Week", "pct": 98.0, "resets": now + 86400}]}
        sent = []
        with mock.patch("settings.load", return_value={"limit_alarms": True}):
            alarmy.limit_pass({}, old, send=lambda w, t: sent.append(t) or {"status": "done"}, now=now)
        self.assertEqual(sent, [])

    def test_a_late_reset_alarm_waits_out_his_quiet_hours(self):
        tue_2am = datetime.datetime(2026, 11, 24, 2, 0).timestamp()
        at = alarmy.ring_time(tue_2am + 86400, now=tue_2am)  # due tomorrow night, asked at 02:00: 07:00, not 02:10
        self.assertEqual(datetime.datetime.fromtimestamp(at).strftime("%H:%M"), "07:00")

    def test_a_failed_read_deletes_nothing(self):
        self.run_pass(PLAN, GPT)
        self.run_pass({}, {})  # the plan couldn't be read
        self.run_pass({"resets": None}, {"signed_in": None})
        self.assertEqual(self.removed, [])

    def test_an_alarm_already_rung_is_left(self):
        self.run_pass(PLAN, GPT)
        made = alarmy._made()
        for v in made.values():
            v["when"] = 1789999000  # before "now"
        alarmy.MADE_FILE.write_text(json.dumps(made))
        self.run_pass({"resets": {"count": 0, "groups": []}}, {"signed_in": True, "rows": [1], "resets": None})
        self.assertEqual(self.removed, [])



class Limits(Files):
    """A weekly limit at 97% used: one alarm, once a week, never at night (2026-11-20)."""

    def setUp(self):
        super().setUp()
        alarmy._write_auth({"uid": "u1", "refreshToken": "r", "apiKey": "k", "projectId": "p"})
        self.sent = []
        self.now = datetime.datetime(2026, 11, 20, 15, 0).timestamp()
        self.plan = {"source": "claude", "as_of": self.now - 60,
                     "rows": [{"name": "5-hour", "pct": 99.0, "resets": self.now + 3600},
                              {"name": "Week", "pct": 68.0, "resets": self.now + 4 * 86400},
                              {"name": "Week \u00b7 Fable", "pct": 97.0, "resets": self.now + 4 * 86400}]}
        self.gpt = {"signed_in": True, "as_of": self.now - 60, "rows": [{"name": "Week", "pct": 98.0, "resets": self.now + 86400}]}

    def send(self, when, title):
        self.sent.append((when, title))
        return {"status": "done", "message": "Set it. id:f2673c68-1128-4fd5-b14e-da0a5f000001"}

    def run_pass(self, plan=None, gpt=None, now=None):
        with mock.patch("settings.load", return_value={"limit_alarms": True}):
            return alarmy.limit_pass(plan or self.plan, gpt or self.gpt, send=self.send, now=now or self.now)

    def test_fable_and_chatgpt_at_97_ring_once_a_week(self):
        self.run_pass()
        self.run_pass()
        self.assertEqual(sorted(t.split(" 9")[0] for _w, t in self.sent), ["ChatGPT week", "Claude Fable"])
        self.assertTrue(all(abs(w - (self.now + 120)) < 1 for w, _t in self.sent))

    def test_a_used_reset_takes_back_the_alarm_and_it_can_ring_again(self):
        # 2026-11-21: Fable's 98% alarm for 08:00 stayed after he used a reset at 07:53
        self.run_pass()
        removed = []
        low = {**self.plan, "rows": [{"name": "Week \u00b7 Fable", "pct": 1.0, "resets": self.now + 4 * 86400}]}
        with mock.patch("settings.load", return_value={"limit_alarms": True}):
            did = alarmy.limit_pass(low, {"signed_in": None, "rows": []}, send=self.send, now=self.now + 60,
                                    remove=lambda aid, when, title: removed.append(aid) or {"status": "done", "message": "Deleted"})
        self.assertEqual(removed, ["f2673c68-1128-4fd5-b14e-da0a5f000001"])
        self.assertTrue(did and did[0]["removed"])
        self.sent.clear()
        self.run_pass(plan={**self.plan, "as_of": self.now + 3 * 3600 - 60}, gpt={"signed_in": None, "rows": []},
                      now=self.now + 3 * 3600)  # back up to 97%, a fresh reading
        self.assertEqual([t.split(" 9")[0] for _w, t in self.sent], ["Claude Fable"])

    def test_a_used_reset_after_it_rang_only_rearms(self):
        self.run_pass()
        removed = []
        low = {**self.plan, "as_of": self.now + 3540, "rows": [{"name": "Week \u00b7 Fable", "pct": 1.0, "resets": self.now + 4 * 86400}]}
        with mock.patch("settings.load", return_value={"limit_alarms": True}):
            alarmy.limit_pass(low, {"signed_in": None, "rows": []}, send=self.send, now=self.now + 3600,
                              remove=lambda *a: removed.append(a) or {"status": "done"})
        self.assertEqual(removed, [])  # it had rung: nothing to delete on his phone
        made = alarmy._made()
        self.assertEqual([v["status"] for k, v in made.items() if "Fable" in k], ["removed"])

    def test_five_hour_limits_and_an_old_or_estimated_reading_dont_ring(self):
        self.run_pass(plan={**self.plan, "as_of": self.now - 7200}, gpt={"signed_in": None, "rows": []})
        self.run_pass(plan={**self.plan, "source": "estimate"}, gpt={"signed_in": None, "rows": []})
        self.assertEqual(self.sent, [])

    def test_at_night_it_waits_for_his_quiet_hours_to_end(self):
        night = datetime.datetime(2026, 11, 21, 0, 30).timestamp()  # Saturday 00:30
        self.run_pass(plan={**self.plan, "as_of": night - 60}, gpt={"signed_in": None, "rows": []}, now=night)
        at = datetime.datetime.fromtimestamp(self.sent[0][0])
        self.assertEqual((at.day, at.hour, at.minute), (21, 8, 0))

    def test_quiet_hours_by_day(self):
        # The default quiet hours: Monday to Thursday nights 23:30 to 7:00; Friday, Saturday, Sunday nights midnight to 8:00
        d = datetime.datetime
        for when, want in [(d(2026, 11, 16, 23, 20), None), (d(2026, 11, 16, 23, 40), (17, 7)),
                           (d(2026, 11, 17, 3, 0), (17, 7)), (d(2026, 11, 17, 7, 5), None),
                           (d(2026, 11, 19, 23, 45), (20, 7)), (d(2026, 11, 20, 6, 30), (20, 7)),
                           (d(2026, 11, 20, 23, 45), None), (d(2026, 11, 21, 0, 10), (21, 8)),
                           (d(2026, 11, 22, 7, 59), (22, 8)), (d(2026, 11, 22, 23, 50), None),
                           (d(2026, 11, 23, 7, 30), (23, 8)), (d(2026, 11, 23, 8, 1), None)]:
            got = alarmy.quiet_until(when.timestamp())
            got = None if got is None else (d.fromtimestamp(got).day, d.fromtimestamp(got).hour)
            self.assertEqual(got, want, when)

    def test_off_in_settings(self):
        with mock.patch("settings.load", return_value={"limit_alarms": False}):
            self.assertEqual(alarmy.limit_pass(self.plan, self.gpt, send=self.send, now=self.now), [])

    def test_the_title_fits_alarmys_label(self):
        r = {"name": "Claude Fable", "pct": 97.4, "resets": self.now + 86400}
        self.assertLessEqual(len(alarmy.limit_title(r)), 80)
        self.assertIn("3% left", alarmy.limit_title(r))

if __name__ == "__main__":
    unittest.main()
