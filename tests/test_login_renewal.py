"""The Claude login expired with no Claude chat running on the Mac, and the usage card fell back to the estimate: no
Fable bar, no resets (Rohit, 2026-11-14: "local not showing it all of a sudden... is this a bug"). ai now has Claude
Code renew it. Run: .venv/bin/python -m unittest discover -s tests -v"""
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import plan

NOW = 1794696800.0
ANSWER = {"limits": [{"kind": "seven_day", "group": "weekly", "percent": 37, "is_active": True,
                      "resets_at": "2026-11-17T10:00:00+00:00"},
                     {"kind": "seven_day_overage_included", "group": "weekly", "percent": 5, "is_active": True,
                      "resets_at": "2026-11-17T10:00:00+00:00", "scope": {"model": {"display_name": "Fable"}}}]}


class Renewal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("FILE", "SHARED", "SHARED_LOCK", "READINGS", "RENEW_DIR", "RENEW_LOG"):
            p = mock.patch.object(plan, name, Path(self.tmp.name) / name)
            p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(plan._REAL, {"next": 0.0, "slow_until": 0.0, "early_for": None, "asking": False,
                "good": None, "good_at": 0.0, "good_resets": None, "why": None, "keychain_rest_until": 0.0, "at": 0.0}, clear=True)
        p.start(); self.addCleanup(p.stop)
        for target, value in (("_usage_agent", "test"), ("shutil", mock.Mock(which=lambda name: "/bin/claude"))):
            p = mock.patch.object(plan, target, **({"return_value": value} if target == "_usage_agent" else {"new": value}))
            p.start(); self.addCleanup(p.stop)

    def ask(self, logins, run=None, now=NOW):
        """One ask: `logins` is what _login answers each time it is called; `run` what running Claude Code does."""
        run = run or mock.Mock(return_value=subprocess.CompletedProcess([], 0, "ok", ""))
        with mock.patch.object(plan.time, "time", return_value=now), \
                mock.patch.object(plan, "_login", side_effect=logins) as login, \
                mock.patch.object(plan.subprocess, "run", run), \
                mock.patch.object(plan.urllib.request, "urlopen",
                                  side_effect=lambda *a, **k: io.BytesIO(json.dumps(ANSWER).encode())) as url:
            plan._ask()
        return run, url, login

    def test_expired_login_is_renewed_and_fable_is_back(self):
        run, url, _ = self.ask([(None, plan.EXPIRED), ("fresh", None)])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(url.call_args.args[0].get_header("Authorization"), "Bearer fresh")
        self.assertEqual([r["name"] for r in plan._REAL["good"]], ["Week", "Week · Fable"])
        self.assertIsNone(plan._REAL["why"])
        with mock.patch.object(plan.time, "time", return_value=NOW + 5):
            shown = plan.usage(wait=0)
        self.assertEqual((shown["source"], [r["name"] for r in shown["rows"]]), ("claude", ["Week", "Week · Fable"]))

    def test_the_question_is_tiny_saved_nowhere_and_on_the_plan(self):
        with mock.patch.dict(plan.os.environ, {"ANTHROPIC_API_KEY": "sk-paid", "ANTHROPIC_AUTH_TOKEN": "x"}):
            run, _, _ = self.ask([(None, plan.EXPIRED), ("fresh", None)])
        cmd, kw = run.call_args.args[0], run.call_args.kwargs
        for part in ("-p", "haiku", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"):
            self.assertIn(part, cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertNotIn("ANTHROPIC_API_KEY", kw["env"])  # never his paid API key
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", kw["env"])
        self.assertEqual((kw["cwd"], kw["timeout"], kw["stdin"]), (plan.RENEW_DIR, plan.RENEW_TIMEOUT, subprocess.DEVNULL))
        self.assertIn("Claude Code ran", plan.RENEW_LOG.read_text())
        self.assertIn("the login is good again", plan.RENEW_LOG.read_text())

    def test_a_good_login_runs_nothing(self):
        run, url, _ = self.ask([("good", None)])
        self.assertEqual((run.call_count, url.call_count), (0, 1))

    def test_no_login_or_a_locked_keychain_runs_nothing(self):
        for why in ("no Claude login found on this Mac", "the keychain didn't give ai the Claude login (locked?); trying again later",
                    "couldn't read the Claude login"):
            with self.subTest(why=why):
                run, url, _ = self.ask([(None, why)])
                self.assertEqual((run.call_count, url.call_count), (0, 0))
                self.assertEqual(plan._REAL["why"], why)

    def test_a_failed_renewal_waits_fifteen_minutes(self):
        failed = mock.Mock(return_value=subprocess.CompletedProcess([], 1, "", "Not logged in"))
        run, url, _ = self.ask([(None, plan.EXPIRED)], failed)
        self.assertEqual((run.call_count, url.call_count, plan._REAL["why"], plan._REAL["asking"]), (1, 0, plan.EXPIRED, False))
        self.assertIn("Not logged in", plan.RENEW_LOG.read_text())
        run, _, _ = self.ask([(None, plan.EXPIRED)], now=NOW + 60)  # the next ask, a minute later
        self.assertEqual(run.call_count, 0)
        run, _, _ = self.ask([(None, plan.EXPIRED)], now=NOW + plan.RENEW_EVERY - 1)
        self.assertEqual(run.call_count, 0)
        run, _, _ = self.ask([(None, plan.EXPIRED), ("fresh", None)], now=NOW + plan.RENEW_EVERY + 1)
        self.assertEqual((run.call_count, plan._REAL["why"]), (1, None))

    def test_failures_in_a_row_wait_longer(self):  # (review, 2026-11-14: every 15 minutes for ever before)
        at, gaps = NOW, []
        for _ in range(6):
            failed = mock.Mock(return_value=subprocess.CompletedProcess([], 1, "", "Not logged in"))
            run, _, _ = self.ask([(None, plan.EXPIRED)], failed, now=at)
            self.assertEqual(run.call_count, 1)
            gaps.append(round((plan._REAL["renew_next"] - at) / 60))
            at = plan._REAL["renew_next"] + 1
        self.assertEqual(gaps, [15, 30, 60, 120, 240, 360])
        self.ask([(None, plan.EXPIRED), ("fresh", None)], now=at)  # it works again: back to 15 minutes
        self.assertEqual(plan._REAL["renew_fails"], 0)

    def test_claude_code_hangs_missing_or_wont_start(self):
        for effect, word in ((subprocess.TimeoutExpired("claude", 45), "didn't answer"), (FileNotFoundError(), "couldn't run")):
            with self.subTest(effect=effect):
                plan._REAL["renew_next"] = 0.0
                plan.SHARED.unlink(missing_ok=True)
                run, url, _ = self.ask([(None, plan.EXPIRED)], mock.Mock(side_effect=effect))
                self.assertEqual((url.call_count, plan._REAL["asking"], plan._REAL["why"]), (0, False, plan.EXPIRED))
                self.assertIn(word, plan.RENEW_LOG.read_text())
        plan._REAL["renew_next"] = 0.0
        plan.SHARED.unlink(missing_ok=True)
        with mock.patch.object(plan.shutil, "which", lambda name: None):
            run, url, _ = self.ask([(None, plan.EXPIRED)])
        self.assertEqual((run.call_count, url.call_count), (0, 0))

    def test_another_ai_process_just_tried(self):
        plan._write_shared({"renew_next": NOW + 600})
        run, url, _ = self.ask([(None, plan.EXPIRED)])
        self.assertEqual((run.call_count, url.call_count), (0, 0))

    def test_this_try_is_told_to_the_other_processes(self):
        self.ask([(None, plan.EXPIRED), ("fresh", None)])
        self.assertEqual(plan._read_shared()["renew_next"], NOW + plan.RENEW_EVERY)

    def test_renewed_but_the_login_still_reads_expired(self):
        run, url, login = self.ask([(None, plan.EXPIRED), (None, plan.EXPIRED)])
        self.assertEqual((run.call_count, login.call_count, url.call_count, plan._REAL["why"]), (1, 2, 0, plan.EXPIRED))
        self.assertIn("the login still can't be used", plan.RENEW_LOG.read_text())  # "ran" alone proves nothing


class TheFirstLookAfterHours(unittest.TestCase):
    """ChatGPT's review, 2026-11-14: with numbers from hours ago in the cache, the page's first request got the
    estimate (Week alone) while the renewal ran, and Fable only came back on the next poll."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("FILE", "SHARED", "SHARED_LOCK", "READINGS", "RENEW_DIR", "RENEW_LOG"):
            p = mock.patch.object(plan, name, Path(self.tmp.name) / name)
            p.start(); self.addCleanup(p.stop)
        # resets two days from whenever this runs: the real clock is used here (threads wait on it), and a fixed
        # date would fail once it had passed
        soon = plan.datetime.datetime.fromtimestamp(plan.time.time() + 2 * 86400, plan.datetime.timezone.utc).isoformat()
        self.answer = {"limits": [dict(x, resets_at=soon) for x in ANSWER["limits"]]}
        old = plan.limits(self.answer)
        p = mock.patch.dict(plan._REAL, {"next": 0.0, "slow_until": 0.0, "early_for": None, "asking": False,
                "good": old, "good_at": plan.time.time() - 3 * 3600, "good_started": plan.time.time() - 3 * 3600,
                "good_resets": None, "why": None, "keychain_rest_until": 0.0, "at": 0.0}, clear=True)
        p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(plan, "_usage_agent", return_value="test")
        p.start(); self.addCleanup(p.stop)

    def look(self, renewal_takes, wait=3.0):
        def run(*a, **k):
            plan.time.sleep(renewal_takes)
            return subprocess.CompletedProcess([], 0, "ok", "")
        with mock.patch.object(plan, "_login", side_effect=[(None, plan.EXPIRED), ("fresh", None)]), \
                mock.patch.object(plan.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(plan.subprocess, "run", side_effect=run), \
                mock.patch.object(plan.urllib.request, "urlopen",
                                  side_effect=lambda *a, **k: io.BytesIO(json.dumps(self.answer).encode())):
            first = plan.usage(wait=wait)
            with plan._REAL_LOCK:
                plan._ASKED.wait_for(lambda: not plan._REAL["asking"], timeout=5)
            return first, plan.usage(wait=0)

    def test_the_first_look_waits_for_the_renewal_and_shows_fable(self):
        first, _ = self.look(renewal_takes=0.3)
        self.assertEqual((first["source"], [r["name"] for r in first["rows"]]), ("claude", ["Week", "Week · Fable"]))

    def test_a_renewal_slower_than_the_wait_shows_the_estimate_once_then_fable(self):
        first, second = self.look(renewal_takes=0.6, wait=0.2)
        self.assertEqual(first["source"], "estimate")
        self.assertNotIn("Week · Fable", [r["name"] for r in first["rows"]])
        self.assertEqual((second["source"], [r["name"] for r in second["rows"]]), ("claude", ["Week", "Week · Fable"]))


class TheLogin(unittest.TestCase):
    def read(self, expires_ms):
        raw = json.dumps({"claudeAiOauth": {"accessToken": "tok", "expiresAt": expires_ms}})
        with mock.patch.object(plan.time, "time", return_value=NOW), mock.patch.dict(plan._REAL, {"keychain_rest_until": 0.0}), \
                mock.patch.object(plan.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, raw, "")):
            return plan._login()

    def test_expired_is_the_one_reason_that_renews(self):
        self.assertEqual(self.read((NOW - 1) * 1000), (None, plan.EXPIRED))
        self.assertEqual(self.read((NOW + 20) * 1000), (None, plan.EXPIRED))  # about to: Anthropic would refuse it mid-ask
        self.assertEqual(self.read((NOW + 3600) * 1000), ("tok", None))


if __name__ == "__main__":
    unittest.main()
