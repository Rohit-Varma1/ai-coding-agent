"""Preview links and recorders a chat leaves as launchd services go by themselves (Rohit, 2026-12-01: 31 draft previews
from Nov 8-20 still started at every login, "can we make sure somehow that they dont linger"). CASES.md, "Every run:
preview links don't linger". Run: .venv/bin/python -m unittest tests.test_previews -v   (from the claude-agent folder)"""

import inspect
import os
import plistlib
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import previews  # noqa: E402
import remote  # noqa: E402


class Sweep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.agents = Path(self.tmp.name) / "LaunchAgents"
        self.keep = Path(self.tmp.name) / "old"
        self.agents.mkdir()
        self.script = Path(self.tmp.name) / "serve.py"
        self.script.write_text("")
        self.calls = []

    def add(self, label, hours_old, args=None):
        f = self.agents / f"{label}.plist"
        with open(f, "wb") as fh:
            plistlib.dump({"Label": label, "ProgramArguments": args or ["/usr/bin/python3", "-m", "http.server", "8941"],
                           "RunAtLoad": True, "KeepAlive": True}, fh)
        t = time.time() - hours_old * 3600
        os.utime(f, (t, t))
        return f

    def run_sweep(self, hours=24):
        return previews.sweep(self.agents, self.keep, hours, run=lambda a, **k: self.calls.append(a))

    def test_an_old_preview_goes_and_never_starts_again(self):
        self.add("com.rohitvarma.ai-preview.unlock-round18", 30)
        done = self.run_sweep()
        self.assertEqual([d["label"] for d in done], ["com.rohitvarma.ai-preview.unlock-round18"])
        self.assertEqual(self.calls[0][:2], ["launchctl", "bootout"])
        self.assertTrue(self.calls[0][2].endswith("/com.rohitvarma.ai-preview.unlock-round18"))
        self.assertFalse(list(self.agents.glob("*.plist")))
        self.assertTrue((self.keep / "com.rohitvarma.ai-preview.unlock-round18.plist").exists())

    def test_a_fresh_one_stays_for_his_review(self):
        self.add("com.rohitvarma.ai-preview.today", 3)
        self.assertEqual(self.run_sweep(), [])
        self.assertEqual(self.calls, [])

    def test_older_names_and_recorders_too(self):
        self.add("com.rohit.keyboard-round22-preview", 30)
        self.add("com.rohitvarma.ai-capture.audiosteps", 1, ["/bin/bash", "/tmp/gone-for-sure/phone-capture.sh"])
        got = {d["label"]: d["why"] for d in self.run_sweep()}
        self.assertIn("com.rohit.keyboard-round22-preview", got)
        self.assertEqual(got["com.rohitvarma.ai-capture.audiosteps"], "its program is gone")  # (young, but dead)

    def test_his_own_services_are_never_touched(self):
        for label in ("com.rohitvarma.ai-server", "com.rohit.whatsmirror", "com.rohitvarma.ai-digest",
                      "com.rohitvarma.whatsmirror-tailscale", "com.rohitvarma.ai-cloud-themes",
                      "com.rohitvarma.emulator-watchdog", "com.apple.previewshellapp"):
            self.add(label, 500, ["/bin/bash", "/tmp/gone-for-sure/x.sh"])
        self.assertEqual(self.run_sweep(), [])
        self.assertEqual(len(list(self.agents.glob("*.plist"))), 7)

    def test_a_label_inside_the_file_decides(self):  # a plist named like a preview but labelled as something else
        f = self.add("com.rohitvarma.ai-preview.x", 30)
        with open(f, "wb") as fh:
            plistlib.dump({"Label": "com.rohitvarma.ai-server", "ProgramArguments": ["/bin/true"]}, fh)
        os.utime(f, (time.time() - 99 * 3600,) * 2)
        self.assertEqual(self.run_sweep(), [])

    def test_a_live_script_is_judged_by_age_only(self):
        self.add("com.rohitvarma.ai-preview.y", 2, ["/usr/bin/python3", str(self.script), "8930"])
        self.assertEqual(self.run_sweep(), [])


class Wiring(unittest.TestCase):
    def test_the_servers_minute_sweep_runs_it(self):
        src = inspect.getsource(remote.serve)
        self.assertIn("previews.sweep(hours=", src)
        self.assertIn('"preview_hours"', src)

    def test_the_chat_list_is_read_at_the_start(self):
        self.assertIn("ai.chat_views(fresh=True), ai.archived_views()", inspect.getsource(remote.serve))

    def test_chats_are_told(self):
        rule = agent.VERIFY_RULE.format(name="Rohit")
        self.assertIn("ai removes a com.rohitvarma.ai-preview.<name> service\nby itself a day after", rule)
        self.assertIn("stop it with stop_preview", rule)  # (ai hosts it since 2026-12-07: previewtool.py)
        self.assertIn("Never set one up under any other name", rule)


if __name__ == "__main__":
    unittest.main()
