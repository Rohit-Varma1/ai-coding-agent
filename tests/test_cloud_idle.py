"""ai cloud switching itself off, and telling him while it stays on (cloud/ai-idle-stop, cloudbox.ping_message,
remote.note_person). 2026-11-17: a tab left open overnight kept the box on 17 hours, $6 of his $20 month, and he
asked to be told whenever the box keeps running. CASES.md "ai cloud".
Run: .venv/bin/python -m unittest tests.test_cloud_idle -v"""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cloudbox  # noqa: E402
import remote  # noqa: E402

SCRIPT = ROOT / "cloud" / "ai-idle-stop"


class IdleStop(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = self.tmp / "state"
        self.page = self.tmp / "page-active"
        self.calls = self.tmp / "calls.txt"
        for name in ("ping", "halt"):
            f = self.tmp / name
            f.write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.calls}"\n')
            f.chmod(0o755)
        self.uptime = self.tmp / "uptime"
        self.uptime.write_text("600.00 1000.00\n")

    def run_once(self, job=False, ssh=False):
        env = dict(os.environ, AI_IDLE_STATE=str(self.state), AI_CLOUD_PING=str(self.tmp / "ping"),
                   AI_SHUTDOWN=str(self.tmp / "halt"), AI_PAGE_ACTIVE=str(self.page),
                   AI_UPTIME_FILE=str(self.uptime), AI_PGREP="true" if job else "false",
                   AI_WHO="echo rohit" if ssh else "true", AI_LIMIT_WAKE=str(self.tmp / "limit-wake"))
        r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def age(self, path: Path, minutes: float):
        t = time.time() - minutes * 60
        os.utime(path, (t, t))

    def idle_for(self, minutes):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "last-busy").touch()
        self.age(self.state / "last-busy", minutes)

    def test_an_open_tab_nobody_touches_lets_it_switch_off(self):
        self.page.touch()
        self.age(self.page, 10)  # the page's last touched request was 10 minutes ago; it still polls, unmarked
        self.idle_for(31)
        calls = self.run_once()
        self.assertTrue(any(c.startswith("halt -h now") for c in calls), calls)
        self.assertTrue(any(c.startswith("ping idle") for c in calls), calls)

    def test_someone_using_the_page_keeps_it_on(self):
        self.page.touch()
        self.age(self.page, 1)
        self.idle_for(31)
        self.assertEqual(self.run_once(), [])
        self.assertLess(time.time() - (self.state / "last-busy").stat().st_mtime, 5)

    def test_a_job_or_an_ssh_login_keeps_it_on(self):
        self.idle_for(40)
        self.assertEqual(self.run_once(job=True), [])
        self.idle_for(40)
        self.assertEqual(self.run_once(ssh=True), [])

    def test_a_chat_due_to_carry_on_soon_keeps_it_on(self):
        # a plan limit's reset within its idle minutes (limitwait.note_next_wake): it stays on so the chat carries on
        # then (the medium review 2026-11-24: it switched off with a wait pending)
        (self.tmp / "limit-wake").write_text(f"{int(time.time()) + 20 * 60}\n")
        self.idle_for(31)
        self.assertEqual(self.run_once(), [])

    def test_a_reset_hours_away_doesnt_keep_it_on(self):
        (self.tmp / "limit-wake").write_text(f"{int(time.time()) + 3 * 3600}\n")  # (days on for a weekly wait: no)
        self.idle_for(31)
        self.assertTrue(any(c.startswith("halt -h now") for c in self.run_once()))

    def test_a_long_overdue_wake_doesnt_keep_it_on(self):
        (self.tmp / "limit-wake").write_text(f"{int(time.time()) - 3600}\n")
        self.idle_for(31)
        self.assertTrue(any(c.startswith("halt -h now") for c in self.run_once()))

    def test_not_yet_idle_long_enough(self):
        self.idle_for(10)
        self.assertEqual(self.run_once(), [])

    def test_tells_him_every_two_hours_once(self):
        self.uptime.write_text("7300.5 1\n")
        calls = self.run_once(job=True)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("ping still 2 a job or build"), calls)
        self.assertEqual(len(self.run_once(job=True)), 1)  # not again at the next run
        self.uptime.write_text("14450 1\n")
        calls = self.run_once()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1].startswith("ping still 4 nothing"), calls)

    def test_counts_the_months_time_on_but_not_a_stop(self):
        self.state.mkdir(parents=True)
        month = self.state / time.strftime("month-%Y-%m")
        month.write_text("600\n")
        (self.state / "last-run").write_text(str(int(time.time()) - 120))
        self.run_once(job=True)
        self.assertAlmostEqual(int(month.read_text()), 720, delta=3)
        (self.state / "last-run").write_text(str(int(time.time()) - 86400))  # it was off for a day
        self.run_once(job=True)
        self.assertAlmostEqual(int(month.read_text()), 1020, delta=3)


class Pings(unittest.TestCase):
    def test_still_on_says_how_long_why_and_the_month(self):
        m = cloudbox.ping_message(["still", "4", "a job or build", "372", "0.36"])
        self.assertIn("4 h", m["title"])
        self.assertIn("a job or build", m["message"])
        self.assertIn("6.2 h", m["message"])
        self.assertIn("$2.23", m["message"])
        self.assertTrue(m["_link"])

    def test_switched_off_and_started(self):
        self.assertIn("31 minutes", cloudbox.ping_message(["idle", "31", "400", "0.36"])["message"])
        self.assertIn("every 2 hours", cloudbox.ping_message(["started"])["message"])


class PageInUse(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(remote, "PAGE_ACTIVE", self.tmp / "page-active")
        self.p.start()
        remote._page_noted[0] = 0.0

    def tearDown(self):
        self.p.stop()

    def test_a_poll_from_an_untouched_page_does_not_count(self):
        remote.note_person({}, posted=False)
        self.assertFalse((self.tmp / "page-active").exists())

    def test_a_touched_page_or_anything_sent_counts(self):
        remote.note_person({"X-Ai-Active": "1"}, posted=False)
        self.assertTrue((self.tmp / "page-active").exists())
        (self.tmp / "page-active").unlink()
        remote._page_noted[0] = 0.0
        remote.note_person({}, posted=True)
        self.assertTrue((self.tmp / "page-active").exists())

    def test_the_page_marks_its_requests_only_when_touched_and_on_screen(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn('"X-Ai-Active": "1"', page)
        self.assertIn('document.visibilityState === "visible" && Date.now() - lastTouch < 5 * 60 * 1000', page)
        self.assertIn("withActive(opt)", page)


class BoxScripts(unittest.TestCase):
    """The box's scripts are copies outside the repo; ai puts the newer ones in place when it starts there."""

    def test_newer_scripts_installed_on_the_box_only(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bin_dir, state = d / "bin", d / "state"
            bin_dir.mkdir()
            self.assertEqual(cloudbox.install_box_scripts(ROOT, bin_dir, state, sudo=()), [])  # not the box
            (bin_dir / "ai-idle-stop").write_text("old")
            (bin_dir / "ai-sync").write_bytes((ROOT / "cloud" / "ai-sync").read_bytes())  # up to date already
            done = cloudbox.install_box_scripts(ROOT, bin_dir, state, sudo=())
            self.assertEqual(sorted(done), ["ai-cloud-ping", "ai-idle-stop"])
            self.assertEqual((bin_dir / "ai-idle-stop").read_bytes(), (ROOT / "cloud" / "ai-idle-stop").read_bytes())
            self.assertTrue(os.access(bin_dir / "ai-idle-stop", os.X_OK))
            self.assertEqual(cloudbox.install_box_scripts(ROOT, bin_dir, state, sudo=()), [])  # nothing new

    def test_novembers_earlier_hours_seeded_once(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            (d / "bin" / "ai-idle-stop").write_text("x")
            month = time.strftime("%Y-%m")
            with mock.patch.dict(cloudbox.HOURS_BEFORE_COUNTING, {month: 95040}):
                cloudbox.install_box_scripts(ROOT, d / "bin", d / "state", sudo=())
                self.assertEqual((d / "state" / f"month-{month}").read_text().strip(), "95040")
                (d / "state" / f"month-{month}").write_text("99999\n")
                cloudbox.install_box_scripts(ROOT, d / "bin", d / "state", sudo=())
                self.assertEqual((d / "state" / f"month-{month}").read_text().strip(), "99999")  # never reset


if __name__ == "__main__":
    unittest.main()
