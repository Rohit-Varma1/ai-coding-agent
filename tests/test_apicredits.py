"""The Claude API credit meter (2026-11-21: the menu bar said "$110.80 of $200 used this cycle, refreshes 24 Nov"
while the Claude Console said "$1.71 of $200 limit, resets Dec 1", $284.57 credits left)."""
import datetime
import json
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import ai
import apicredits

NOV21 = datetime.datetime(2026, 11, 21, 20, 0, tzinfo=datetime.timezone.utc).timestamp()


class Page(list):
    def __init__(self, rows, refreshed=None):
        super().__init__(rows)
        self.data_refreshed_at = refreshed


class FakeOrg:
    def __init__(self, amounts_by_start, limit_cents="20000", limit_error=None):
        self.amounts, self.limit, self.limit_error, self.asked = amounts_by_start, limit_cents, limit_error, []
        org = self

        class Cost:
            def list(self, starting_at, **k):
                org.asked.append(starting_at)
                return Page([NS(cost=NS(amount=a)) for a in org.amounts.get(starting_at, [])],
                            datetime.datetime(2026, 11, 21, 18, tzinfo=datetime.timezone.utc))

        class Limits:
            def list(self, **k):
                if org.limit_error:
                    raise org.limit_error
                return [NS(amount=org.limit, period="monthly", is_enabled=True)]

        self.beta = NS(organization=NS(analytics=NS(cost=Cost()), spend_limits=Limits()))


class Month(unittest.TestCase):
    def test_month_starts_on_the_first_utc(self):
        self.assertEqual(apicredits.month_start(NOV21).isoformat(), "2026-11-01T00:00:00+00:00")
        self.assertEqual(apicredits.next_reset(NOV21), datetime.date(2026, 12, 1))
        dec31 = datetime.datetime(2026, 12, 31, 23, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(apicredits.next_reset(dec31), datetime.date(2027, 1, 1))


class Fetch(unittest.TestCase):
    def test_sums_cents_to_dollars_and_reads_the_limit(self):
        org = FakeOrg({"2026-11-01T00:00:00Z": ["100.5", "70.5"]})
        got = apicredits.fetch("k", now=NOV21, client=org)
        self.assertEqual((got["spent"], got["limit"], got["month"]), (1.71, 200.0, "2026-11"))
        self.assertTrue(got["refreshed"].startswith("2026-11-21T18:00"))

    def test_no_limit_permission_still_gives_the_spend(self):
        org = FakeOrg({"2026-11-01T00:00:00Z": ["171"]}, limit_error=PermissionError("preview"))
        got = apicredits.fetch("k", now=NOV21, client=org)
        self.assertEqual((got["spent"], got["limit"]), (1.71, None))

    def test_spend_since_the_balance_was_read(self):
        since = datetime.datetime(2026, 11, 20, 9, 30, tzinfo=datetime.timezone.utc).timestamp()
        org = FakeOrg({"2026-11-01T00:00:00Z": ["171"], "2026-11-20T09:00:00Z": ["50"]})
        got = apicredits.fetch("k", since=since, now=NOV21, client=org)
        self.assertEqual((got["since"], got["since_from"], got["since_asked"]), (0.5, since, since))


class Cache(unittest.TestCase):
    def setUp(self):
        self.conf, self.runs = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())

    def test_no_key_no_figures_and_no_asking(self):
        self.assertIsNone(apicredits.current(self.conf, self.runs))
        self.assertIsNone(apicredits.refresh(self.conf, self.runs))

    def test_refresh_keeps_it_and_last_month_is_ignored(self):
        apicredits.key_file(self.conf).write_text("sk-ant-admin-test\n")
        start = apicredits.month_start().isoformat().replace("+00:00", "Z")
        got = apicredits.refresh(self.conf, self.runs, client=FakeOrg({start: ["171"]}))
        self.assertEqual(got["spent"], 1.71)
        self.assertEqual(apicredits.read_cache(self.runs)["spent"], 1.71)
        old = dict(got, month="2026-10")
        apicredits.cache_file(self.runs).write_text(json.dumps(old))
        self.assertIsNone(apicredits.read_cache(self.runs))  # October's figure: the limit reset since

    def test_failure_keeps_the_last_figures_and_says_why(self):
        apicredits.key_file(self.conf).write_text("k")
        start = apicredits.month_start().isoformat().replace("+00:00", "Z")
        apicredits.refresh(self.conf, self.runs, client=FakeOrg({start: ["171"]}))

        class Broken:
            beta = NS(organization=NS(analytics=NS(cost=NS(list=lambda **k: (_ for _ in ()).throw(OSError("offline"))))))
        got = apicredits.refresh(self.conf, self.runs, client=Broken())
        self.assertEqual(got["spent"], 1.71)
        self.assertIn("offline", got["error"])

    def test_fresh_figure_is_not_asked_again(self):
        apicredits.key_file(self.conf).write_text("k")
        apicredits.cache_file(self.runs).write_text(json.dumps(
            {"month": apicredits.month_start().strftime("%Y-%m"), "at": time.time(), "spent": 2.0, "since_asked": None}))
        with mock.patch.object(apicredits.threading, "Thread") as thread:
            self.assertEqual(apicredits.current(self.conf, self.runs)["spent"], 2.0)
        thread.assert_not_called()
        apicredits.cache_file(self.runs).write_text(json.dumps(
            {"month": apicredits.month_start().strftime("%Y-%m"), "at": time.time() - 7200, "spent": 2.0}))
        with mock.patch.object(apicredits.threading, "Thread") as thread:
            apicredits.current(self.conf, self.runs)
        thread.assert_called_once()  # over an hour old: asked again in the background, the caller doesn't wait


class Balance(unittest.TestCase):
    def test_exact_with_anthropic_else_about_from_ais_jobs(self):
        conf = {"credits_balance": 284.57, "credits_balance_at": 1000.0}
        self.assertEqual(apicredits.balance_left(conf, {"since_from": 1000.0, "since": 4.57}, lambda at: 9),
                         {"left": 280.0, "exact": True, "at": 1000.0, "balance": 284.57})
        self.assertEqual(apicredits.balance_left(conf, None, lambda at: 0.57)["left"], 284.0)
        self.assertFalse(apicredits.balance_left(conf, None, lambda at: 0.57)["exact"])
        self.assertIsNone(apicredits.balance_left({}, None, lambda at: 0))


class Meter(unittest.TestCase):
    """The exact case Rohit reported: $110 of October credit jobs and $0.64 in November."""

    def setUp(self):
        self.runs, self.state = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        oct24 = datetime.datetime(2026, 10, 24, 12).timestamp()
        nov19 = datetime.datetime(2026, 11, 19, 12).timestamp()
        lines = [{"when": oct24, "cost": 110.16, "billing": "credits"}, {"when": nov19, "cost": 0.64, "billing": "credits"},
                 {"when": nov19, "cost": 50.0, "billing": "plan"}]
        (self.runs / "history.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
        self.st = ExitStack()
        self.st.enter_context(mock.patch.object(ai, "RUNS", self.runs))
        self.st.enter_context(mock.patch.object(ai, "HISTORY", self.runs / "history.jsonl"))
        self.st.enter_context(mock.patch.object(ai, "STATE", self.state))
        conf = {"credits": 200, "credits_reset_day": 24, "credits_balance": 284.57, "credits_balance_at": nov19 - 60}
        self.st.enter_context(mock.patch.object(ai, "CONFIG", conf))
        self.st.enter_context(mock.patch.object(apicredits, "_config", lambda _ai: conf))  # never his real settings
        now = datetime.datetime(2026, 11, 21, 20).timestamp()
        self.st.enter_context(mock.patch.object(apicredits.time, "time", lambda: now))
        self.st.enter_context(mock.patch.object(ai, "burn_rate", lambda: None))

    def tearDown(self):
        self.st.close()

    def test_without_admin_key_counts_this_month_only(self):
        import re
        st = ai.credit_status()
        self.assertEqual((st["used"], st["exact"], st["reset"]), (0.64, False, "2026-12-01"))
        line = re.sub(r"\[/?[^\]]*\]", "", ai.meter_line())
        self.assertIn("$0.64 of $200 used this month by ai's jobs", line)
        self.assertIn("resets 1 Dec", line)
        self.assertIn("≈$283.93 credits left", line)  # $284.57 read a minute before the $0.64 job
        self.assertNotIn("110", line)

    def test_with_anthropics_figure(self):
        import re
        apicredits.key_file(self.state).write_text("k")
        apicredits.cache_file(self.runs).write_text(json.dumps(
            {"month": "2026-11", "at": apicredits.time.time(), "spent": 1.71, "limit": 200.0,
             "since_asked": ai.CONFIG["credits_balance_at"], "since_from": ai.CONFIG["credits_balance_at"], "since": 0.0}))
        st = ai.credit_status()
        self.assertEqual((st["used"], st["exact"], st["ai_used"], st["balance"]["left"]), (1.71, True, 0.64, 284.57))
        line = re.sub(r"\[/?[^\]]*\]", "", ai.meter_line())
        self.assertIn("$1.71 of $200 used this month ·", line)
        self.assertIn("· $284.57 credits left", line)

    def test_the_running_server_s_old_ai_is_enough(self):
        """The phone server keeps the ai.py it started with (since 15 Nov) and reloads usage.py and remote.py: the
        first version called ai.credit_status from usage.py and the Usage page failed 31 times until fixed. The
        meters need only what an old ai has."""
        import re
        import usage
        old = NS(STATE=self.state, RUNS=self.runs, CONFIG={"credits": 200, "credits_reset_day": 24},
                 spent_since=ai.spent_since, money=ai.money, burn_rate=lambda: None)
        line = re.sub(r"\[/?[^\]]*\]", "", apicredits.meter_text(old))
        self.assertIn("$0.64 of $200 used this month by ai's jobs", line)
        with mock.patch.object(usage, "jobs", lambda runs, since: []), \
                mock.patch.object(usage, "openai_spend", lambda runs, since: 0.0), \
                mock.patch.object(usage, "_gemini_limits", lambda: []):
            old.chats = NS(all_records=lambda runs: [])
            got = usage.payload(old, "week")["credits_cycle"]
        self.assertEqual((got["used"], got["budget"], got["reset"]), (0.64, 200.0, "2026-12-01"))

    def test_console_wallet_on_usage_page_after_failed_refresh(self):
        import usage
        wallet = {"console": True, "exact": True, "left": 0, "grant": "$0 of $200 left", "at": 1000}
        with mock.patch("consolecredits.current", return_value={"wallet": wallet, "failed": True}), \
                mock.patch.object(usage, "jobs", return_value=[]), mock.patch.object(usage, "_gemini_limits", return_value=[]), \
                mock.patch.object(usage, "openai_spend", return_value=0), mock.patch.object(ai.chats, "all_records", return_value=[]):
            self.assertEqual(apicredits.status(ai)["balance"], wallet)
            with mock.patch.object(ai, "arranged_chats", return_value=[]):
                meter = ai.menu_snapshot()["meter"]
            self.assertIn("API balance: $0.00 · Subscription: $0 of $200 left", meter)
            cycle = usage.payload(ai, "week")["credits_cycle"]
            self.assertEqual(cycle["balance"], wallet)
            self.assertTrue(cycle["console_failed"])

    def test_small_calls_on_the_key_count_too(self):
        """Chat names, the digest and lessons on the API key (2026-11-21: Anthropic $1.71, ai's jobs $0.64)."""
        apicredits.note(0.25, "chat name", self.runs)
        apicredits.note(None, "digest", self.runs)  # no cost reported: nothing written
        apicredits.note(True, "digest", self.runs)
        self.assertEqual(round(ai.credit_status()["used"], 2), 0.89)
        self.assertEqual(ai.credit_status()["balance"]["left"], round(284.57 - 0.64 - 0.25, 2))

    def test_a_test_never_writes_his_records(self):
        with mock.patch.object(apicredits.Path, "home", lambda: self.state):
            apicredits.note(0.5, "chat name")  # no folder named, under unittest: skipped
        self.assertFalse((self.state / ".config").exists())

    def test_strip_data_and_saving_the_consoles_number(self):
        import webapp
        with mock.patch("plan.usage", lambda: {"rows": []}), mock.patch.object(webapp, "chatgpt_status", lambda: {}), \
                mock.patch.object(webapp, "gemini_status", lambda: {}), mock.patch("plan_resets.pending", lambda: []):
            code, body, _ = webapp.get(ai, "/api/plan", {})
        self.assertEqual((code, json.loads(body)["api"]["used"]), (200, 0.64))
        saved = {}

        def save(u):
            saved.update(u)
            return dict(ai.CONFIG, **u)
        conf = dict(ai.CONFIG)
        with mock.patch("settings.save", save), mock.patch.object(apicredits, "_config", lambda _ai: {**conf, **saved}):
            st = apicredits.set_balance(ai, "$290.10")
            self.assertEqual((saved["credits_balance"], st["balance"]["left"]), (290.1, 290.1))
            self.assertRaises(ValueError, apicredits.set_balance, ai, "lots")
            self.assertRaises(ValueError, apicredits.set_balance, ai, "-5")


if __name__ == "__main__":
    unittest.main()
