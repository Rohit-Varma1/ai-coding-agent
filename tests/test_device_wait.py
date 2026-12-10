"""A chat waiting for Rohit on a device is in his phone queue (2026-11-25). In the Quick Controls chat a job opened
Gesture Control's panels through its dump hooks (read as harmless "dumpsys"), then, told he was on the Oppo, polled the
screen's focus in a loop of its own for 20 minutes: nothing reached the queue, so no red glow and no notification.
Now his apps' hooks that open something are held like taps, a job waits with ai-device-wait (in the queue), and a
polling loop of its own is given back while he's on the device. The device is faked."""

import asyncio
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import handsoff  # noqa: E402
import phonequeue  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OPPO = "100.64.0.11:37847"
HOOK = "dumpsys activity service com.rohitvarma.gesturecontrol/.GestureOverlayService"
# the chat's own commands, as it ran them (2026-11-25)
ITS_LOOP = (f'D={OPPO}; n=0; for i in $(seq 1 240); do f=$(adb -s $D shell dumpsys window | grep -m1 mCurrentFocus); '
            f'w=$(adb -s $D shell dumpsys power | grep -m1 -o "mWakefulness=[A-Za-z]*"); case "$f$w" in *Launcher*Awake*) '
            'n=$((n+1));; *) n=0;; esac; [ $n -ge 2 ] && break; sleep 5; done; bash /tmp/panelsize/run3.sh')
ITS_SCRIPT_LINE = f'S="{HOOK}"; adb -s $D shell $S quick-apps 1270 >/dev/null'


class Hooks(unittest.TestCase):
    def test_a_hook_that_opens_something_drives_the_screen(self):
        for c in [f"adb -s {OPPO} shell {HOOK} quick-apps 1270", f"adb -s {OPPO} shell {HOOK} quick-controls 1390",
                  f"adb -s {OPPO} shell {HOOK} panel-size pixel", f"adb shell '{HOOK} quick-apps-close'",
                  ITS_SCRIPT_LINE]:  # (its verb behind a shell variable: counted, it may open anything)
            self.assertTrue(handsoff.drives_screen(c), c)

    def test_reads_and_ais_own_glow_dont(self):
        for c in [f"adb -s {OPPO} shell {HOOK} status", f"adb -s {OPPO} shell {HOOK} get-size",
                  f"adb -s {OPPO} shell {HOOK} --verbose status", f"adb -s {OPPO} shell {HOOK} dump-state",
                  f"adb -s {OPPO} shell {HOOK} -h",  # (the review: an option before the verb, dump-…)
                  f"adb -s {OPPO} shell {HOOK} phone-queue show 3 60 3200", f"adb -s {OPPO} shell dumpsys window",
                  f"adb -s {OPPO} shell dumpsys activity service com.android.systemui/.X open",  # not one of his apps
                  f"echo {HOOK} quick-apps"]:  # no adb
            self.assertFalse(handsoff.drives_screen(c), c)

    def test_the_notification_says_what_it_opens(self):
        self.assertEqual(phonequeue.describe(f"adb -s {OPPO} shell {HOOK} quick-apps 1270"), "open gesturecontrol's quick-apps")
        self.assertEqual(phonequeue.describe(ITS_SCRIPT_LINE), "open something in your app")

    def test_bin_adb_sends_his_apps_hooks_through_the_check(self):
        src = (handsoff.BIN / "adb").read_text()
        self.assertIn('*"dumpsys activity service com.rohitvarma."*)', src)

    def test_the_stand_in_holds_a_hook_while_he_is_on_it(self):
        sent = []
        with mock.patch.object(handsoff, "on", return_value=True):
            rc = handsoff.shim(["-s", OPPO, "shell", *HOOK.split(), "quick-apps", "1270"], runs=Path(tempfile.mkdtemp()),
                               run=lambda a: sent.append(a) or 0, touch=lambda s: time.time() - 2, wait_max=0.2, poll=0.05)
        self.assertEqual((rc, sent), (1, []))

    def test_the_stand_in_lets_a_read_hook_straight_through(self):
        d = Path(tempfile.mkdtemp())
        fake = d / "adb"
        fake.write_text("#!/bin/sh\necho real \"$@\"\n")
        fake.chmod(0o755)
        py = sys.executable
        env = {**os.environ, "AI_REAL_ADB": str(fake), "AI_HANDS_PY": py, "AI_HANDS_RUNS": str(d)}
        out = subprocess.run([str(handsoff.BIN / "adb"), "-s", "emulator-5554", "shell", *HOOK.split(), "status"],
                             capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.stdout.strip(), f"real -s emulator-5554 shell {HOOK} status")


class Polling(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_its_loop_is_a_wait_for_him(self):
        self.assertTrue(handsoff.polls_for_him(ITS_LOOP))

    def test_not_a_wait_for_him(self):
        for c in [f"adb -s {OPPO} shell dumpsys window | grep mCurrentFocus",  # one look
                  f"adb -s {OPPO} shell am start -n a/.B && sleep 2 && adb -s {OPPO} shell dumpsys window | grep mCurrentFocus  # check for launch",
                  # (the review: "for" in a comment isn't a loop)
                  f"for i in 1 2 3; do adb -s {OPPO} shell input tap 1 1; sleep 1; done",  # presses (held anyway)
                  f'until adb -s {OPPO} shell dumpsys power | grep -q mWakefulness=Awake; do sleep 2; done  # ai: not waiting for Rohit',
                  f"ai-device-wait -s {OPPO} && for i in 1 2; do adb -s {OPPO} shell dumpsys window | grep mCurrentFocus; sleep 1; done"]:
            self.assertFalse(handsoff.polls_for_him(c), c)

    def test_given_back_while_he_is_on_it(self):
        with mock.patch.object(handsoff, "name_of", lambda s: "your CPH2797"), mock.patch.object(handsoff, "on", return_value=True):
            why = asyncio.run(handsoff.gate(ITS_LOOP, [f"device:{OPPO}"], self.runs, touch=lambda s: time.time() - 3))
        self.assertIn("waits for Rohit by polling your CPH2797", why)
        self.assertIn(f"ai-device-wait -s {OPPO}", why)
        self.assertIn("# ai: not waiting for Rohit", why)

    def test_runs_when_he_is_not_on_it(self):
        with mock.patch.object(handsoff, "on", return_value=True):
            self.assertIsNone(asyncio.run(handsoff.gate(ITS_LOOP, [f"device:{OPPO}"], self.runs,
                                                        touch=lambda s: time.time() - 600)))

    def test_its_own_touch_isnt_his(self):
        now = time.time()
        handsoff.note_step(self.runs, OPPO, now - 6, now - 2)
        with mock.patch.object(handsoff, "on", return_value=True):
            self.assertIsNone(asyncio.run(handsoff.gate(ITS_LOOP, [f"device:{OPPO}"], self.runs, touch=lambda s: now - 3)))

    def test_emulators_and_hands_off_off(self):
        loop = ITS_LOOP.replace(OPPO, "emulator-5554")
        with mock.patch.object(handsoff, "on", return_value=True):
            self.assertIsNone(asyncio.run(handsoff.gate(loop, ["device:emulator-5554"], self.runs, touch=lambda s: time.time())))
        with mock.patch.object(handsoff, "on", return_value=False):
            self.assertIsNone(asyncio.run(handsoff.gate(ITS_LOOP, [f"device:{OPPO}"], self.runs, touch=lambda s: time.time())))

    def test_both_engines_ask_the_gate_for_a_polling_loop(self):
        for f, var in (("agent.py", "command"), ("codex_agent.py", "plain")):
            self.assertIn(f"(handsoff.drives_screen({var}) or handsoff.polls_for_him({var})) and handsoff.serials(want)",
                          (ROOT / f).read_text(), f)

    def test_the_busy_note_says_how_to_wait(self):
        with mock.patch.object(handsoff, "name_of", lambda s: "your phone"):
            why = handsoff.busy_note(OPPO, 4)
        self.assertIn(f"ai-device-wait -s {OPPO}", why)
        self.assertIn("Never write your own loop", why)


class DeviceWait(unittest.TestCase):
    """ai-device-wait: in his phone queue while it waits."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.said = []
        self.on = mock.patch.object(handsoff, "on", return_value=True)
        self.on.start()
        self.names = mock.patch.object(handsoff, "name_of", lambda s: "your CPH2797")
        self.names.start()

    def tearDown(self):
        self.on.stop()
        self.names.stop()

    def wait(self, args, touch, **kw):
        return handsoff.wait_cli(args, runs=self.runs, touch=touch, poll=0.01, out=self.said.append, **kw)

    def test_not_on_it_goes_at_once(self):
        self.assertEqual(self.wait(["-s", OPPO], lambda s: time.time() - 600), 0)
        self.assertIn("go ahead", self.said[-1])

    def test_waits_in_the_queue_until_he_stops(self):
        seen, calls = [], {"n": 0}
        real_add = phonequeue.waiting_add

        def add(runs, serial, what, since=None, who=None):
            seen.append((serial, what))
            return real_add(runs, serial, what, since, who={"key": "k", "chat": "c1", "name": "Quick Controls panel size",
                                                              "project": "GestureControl", "test": False})

        def touch(s):
            calls["n"] += 1
            return time.time() - 2 if calls["n"] < 4 else time.time() - handsoff.QUIET - 1
        with mock.patch.object(phonequeue, "waiting_add", add), mock.patch.object(phonequeue, "queue_on", lambda: True), \
                mock.patch.object(phonequeue, "real", lambda s: True):
            rc = self.wait(["-s", OPPO, "open", "Quick", "Apps"], touch)
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [(OPPO, "open Quick Apps")])  # in the queue, saying what it waits to do
        self.assertTrue(any("waiting for you to finish" in s for s in self.said))
        self.assertEqual((phonequeue.read(self.runs).get("waiting") or {}), {})  # out of the queue once it goes

    def test_still_busy_at_its_max(self):
        rc = self.wait(["-s", OPPO, "--max", "0.005"], lambda s: time.time() - 1)
        self.assertEqual(rc, 1)
        self.assertIn("still busy", self.said[-1])

    def test_his_go_ahead(self):
        with mock.patch.object(handsoff, "_his_call", lambda r, s: {"away": None, "go": time.time() + 60, "hold": 0.0}):
            self.assertEqual(self.wait(["-s", OPPO], lambda s: time.time() - 1), 0)
        self.assertIn("he said go ahead", self.said[-1])

    def test_away_is_refused_and_parked(self):
        parked = []
        with mock.patch.object(handsoff, "_his_call", lambda r, s: {"away": {"until": time.time() + 600}, "go": 0.0, "hold": 0.0}), \
                mock.patch.object(phonequeue, "park", lambda runs, who, serials: parked.append(serials)), \
                mock.patch.object(phonequeue, "away_note", lambda runs, a, s: "He's away with your CPH2797."):
            self.assertEqual(self.wait(["-s", OPPO], lambda s: time.time() - 1), 3)
        self.assertEqual(parked, [[OPPO]])
        self.assertIn("away", self.said[-1])

    def test_emulator_and_bad_arguments(self):
        self.assertEqual(self.wait(["-s", "emulator-5554"], lambda s: time.time()), 0)
        self.assertEqual(self.wait(["-s", OPPO, "--max", "soon"], lambda s: time.time()), 2)

    def test_no_device_named_or_known_is_not_a_go_ahead(self):
        with mock.patch.object(handsoff, "_serial_of", lambda argv: ""):
            self.assertEqual(self.wait([], lambda s: time.time()), 2)  # (the review: it used to say go ahead)
        self.assertIn("which device?", self.said[-1])

    def test_the_command_is_installed_and_runs_the_wait(self):
        sh = handsoff.BIN / "ai-device-wait"
        self.assertTrue(os.access(sh, os.X_OK))
        self.assertIn('handsoff.py" --wait "$@"', sh.read_text())
        self.assertIn('"$here/bin/ai-device-wait"', (ROOT / "install.sh").read_text())
        out = subprocess.run([str(sh)], capture_output=True, text=True, env={**os.environ, "AI_HANDS_PY": ""}, timeout=10)
        self.assertEqual(out.returncode, 0)  # outside a job: nothing to wait for
        self.assertIn("go ahead", out.stderr)


if __name__ == "__main__":
    unittest.main()
