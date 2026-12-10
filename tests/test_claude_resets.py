"""Claude's unused reset balance: real response shape from Rohit's account, 2026-11-12."""
import copy
import io
import json
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import plan

NOW = 1794488400.0

def grant(key, clears, count=1, **extra):
    return {"id": key, "resets_left": count, "clears": clears, "paused": False,
            "starts_at": "2026-11-09T18:00:00+00:00", "ends_at": "2027-03-09T07:59:00+00:00",
            "type": "full", "gives_back_weekly": True, **extra}

GRANTS = [grant("weekly", ["seven_day", "seven_day_overage_included"], type="weekly",
                ends_at="2026-12-10T22:00:00+00:00", gives_back_weekly=False)] + [
    grant(f"fable-{i}", ["seven_day_overage_included"]) for i in range(3)]
ANSWER = {"limits": [{"kind": "seven_day", "group": "weekly", "percent": 40, "is_active": True,
                      "resets_at": "2026-11-17T10:00:00+00:00"}],
          "cedar_ember": {"eligible": True, "grants": GRANTS}}

class Balance(unittest.TestCase):
    def balance(self, grants, now=NOW):
        return plan.reset_balance(plan.reset_grants({"cedar_ember": {"eligible": True, "grants": grants}}), now)

    def test_four_resets_three_fable_one_weekly(self):
        self.assertEqual(self.balance(GRANTS), {"count": 4, "groups": [
            {"name": "Fable", "count": 3, "expires": 1804579140.0},
            {"name": "Weekly", "count": 1, "expires": 1796940000.0}]})

    def test_spent_paused_and_future_not_counted(self):
        grants = [dict(GRANTS[0], resets_left=0), dict(GRANTS[1], paused=True),
                  dict(GRANTS[2], starts_at="2027-01-01T00:00:00Z"), GRANTS[3]]
        self.assertEqual(self.balance(grants)["count"], 1)

    def test_owned_even_if_not_usable_until_a_limit(self):
        self.assertEqual(self.balance([dict(GRANTS[0], usable_now=False, use_requires_limit=True)])["count"], 1)

    def test_expiry_between_reads_is_exact_not_rounded(self):
        saved = plan.reset_grants(ANSWER)
        self.assertEqual(plan.reset_balance(saved, 1796940000 - 0.1)["count"], 4)
        self.assertEqual(plan.reset_balance(saved, 1796940000)["count"], 3)
        self.assertEqual(plan.reset_balance(saved, 1804579140)["count"], 0)

    def test_unknown_and_malformed_not_zero(self):
        for block in (None, {}, [], {"eligible": False, "ineligible_reason": "surface", "grants": []},
                      {"eligible": True, "grants": None}):
            with self.subTest(block=block):
                self.assertIsNone(plan.reset_grants({"cedar_ember": block}))
        for change in ({"resets_left": True}, {"resets_left": "3"}, {"resets_left": -1},
                       {"ends_at": "bad date"}, {"clears": None}, {"id": None}):
            with self.subTest(change=change):
                self.assertIsNone(self.balance([dict(GRANTS[0], **change)]))
        self.assertEqual(self.balance([]), {"count": 0, "groups": []})

    def test_other_kinds_no_expiry_and_duplicate_grants(self):
        one = grant("session", ["five_hour"], 2, type="session", ends_at=None)
        self.assertEqual(self.balance([one, one]), {"count": 2, "groups": [
            {"name": "Session", "count": 2, "expires": None}]})
        self.assertEqual(self.balance([grant("unknown", ["future_limit"], type="new")])["groups"][0]["name"], "Other")

    def test_earliest_expiry_within_kind(self):
        a = dict(GRANTS[1], ends_at="2026-12-10T22:00:00Z")
        self.assertEqual(self.balance([a, GRANTS[2]])["groups"][0]["expires"], 1796940000)

class SharedRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("FILE", "SHARED", "SHARED_LOCK", "READINGS"):
            p = mock.patch.object(plan, name, Path(self.tmp.name) / name)
            p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(plan._REAL, {"next": 0.0, "slow_until": 0.0, "early_for": None, "asking": False,
                "good": None, "good_at": 0.0, "good_resets": None, "why": None, "keychain_rest_until": 0.0, "at": 0.0}, clear=True)
        p.start(); self.addCleanup(p.stop)
        for target, value in (("_login", ("test-only", None)), ("_usage_agent", "claude-cli/2.1.310 (external, cli, client-app/ai)")):
            p = mock.patch.object(plan, target, return_value=value)
            p.start(); self.addCleanup(p.stop)

    def ask(self, answer=ANSWER, now=NOW, error=None):
        with mock.patch.object(plan.time, "time", return_value=now), mock.patch.object(
                plan.urllib.request, "urlopen", side_effect=error, return_value=io.BytesIO(json.dumps(answer).encode())) as url:
            plan._ask()
            return url

    def test_get_only_and_same_request_reads_limits_and_balance(self):
        url = self.ask()
        req = url.call_args.args[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(req.full_url, plan.USAGE_URL + "?cedar_ember=1")
        self.assertIn("client-app/ai", req.get_header("User-agent"))
        self.assertEqual(url.call_count, 1)
        self.assertEqual(plan._REAL["good"][0]["pct"], 40)
        self.assertEqual(plan.reset_balance(plan._REAL["good_resets"], NOW)["count"], 4)

    def test_new_process_reads_saved_balance_and_does_not_repoll(self):
        self.ask()
        plan._REAL.update(good=None, good_at=0, good_resets=None, at=0, next=0)
        with mock.patch.object(plan.time, "time", return_value=NOW+1), mock.patch.object(plan.threading, "Thread") as thread:
            real = plan.real(wait=0)
        thread.assert_not_called()
        self.assertEqual(plan.reset_balance(real["good_resets"], NOW)["count"], 4)

    def test_spending_and_missing_balance_replace_previous_read(self):
        self.ask()
        new = copy.deepcopy(ANSWER)
        new["cedar_ember"]["grants"][0]["resets_left"] = 0
        self.ask(new, NOW+120)
        self.assertEqual(plan.reset_balance(plan._REAL["good_resets"], NOW+120)["count"], 3)
        self.ask({"limits": ANSWER["limits"]}, NOW+240)
        self.assertIsNone(plan._REAL["good_resets"])
        self.assertEqual(plan._REAL["good"][0]["pct"], 40)

    def test_failed_read_keeps_balance_stale_and_rate_limit_wait_is_shared(self):
        self.ask()
        self.ask(now=NOW+120, error=urllib.error.HTTPError(plan.USAGE_URL, 429, "slow", {}, None))
        with mock.patch.object(plan.time, "time", return_value=NOW+121):
            got = plan.usage(wait=0)
        self.assertEqual(got["resets"]["count"], 4)
        self.assertEqual(got["as_of"], NOW)
        self.assertIn("slow down", got["why"])
        self.assertEqual(plan._read_shared()["slow_until"], NOW+120+plan.SLOW_DOWN_AFTER)

    def test_stale_balance_is_not_shown_after_thirty_minutes(self):
        self.ask()
        plan._REAL["next"] = NOW+10000
        fake = {"five": {"pct": None, "resets": None, "cost": 0}, "week": {"pct": None, "resets": None, "cost": 0},
                "calibrated": False, "week_reset": None}
        with mock.patch.object(plan.time, "time", return_value=NOW+1801), mock.patch.object(plan, "estimate", return_value=fake):
            got = plan.usage(wait=0)
        self.assertEqual(got["source"], "estimate")
        self.assertNotIn("resets", got)

    def test_old_shared_file_does_not_keep_older_resets(self):
        self.ask()
        plan._pull({"at": NOW+1, "good_at": NOW+1, "good": [], "why": None})
        self.assertIsNone(plan._REAL["good_resets"])

class ClientVersion(unittest.TestCase):
    def test_installed_version_and_ai_identity(self):
        with mock.patch.object(plan.shutil, "which", return_value="/local/claude"), mock.patch.object(
                plan.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "3.4.5 (Claude Code)\n")) as run:
            self.assertEqual(plan._usage_agent(), "claude-cli/3.4.5 (external, cli, client-app/ai)")
            self.assertEqual(run.call_args.args[0], ["/local/claude", "--version"])

    def test_missing_or_hung_cli_does_not_break_usage(self):
        with mock.patch.object(plan.shutil, "which", return_value=None):
            self.assertEqual(plan._usage_agent(), "ai (claude-agent)")
        with mock.patch.object(plan.shutil, "which", return_value="/local/claude"), mock.patch.object(
                plan.subprocess, "run", side_effect=subprocess.TimeoutExpired("claude", 2)):
            self.assertEqual(plan._usage_agent(), "ai (claude-agent)")

if __name__ == "__main__":
    unittest.main()
