"""All his devices in one list (devices.py) and the stand-in adb's per-press hands-off check (handsoff.shim), 2026-11-20."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import devices  # noqa: E402
import handsoff  # noqa: E402

PIXEL = "100.64.0.10:5555"
ADB_L = f"List of devices attached\n{PIXEL}      device product:grizzly model:Pixel_11_Pro device:grizzly transport_id:19\n"


class List(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def probe(self, serial):
        return ("watch" if serial.endswith(":5556") else "phone", "HW-" + serial[-4:])

    def test_the_phone_ledger_is_not_touched(self):
        led = {PIXEL: {"chat": "c", "command": "adb install x.apk", "at": 1.0}}
        (self.runs / "devices.json").write_text(json.dumps(led))
        devices.refresh(self.runs, PIXEL, attached=devices.connected(ADB_L), probe=self.probe)
        self.assertEqual(json.loads((self.runs / "devices.json").read_text()), led)

    def test_seeded_from_the_ledger_without_junk(self):
        led = {PIXEL: {"at": 1.0, "command": "x"}, "100.64.0.11:42733": {"at": 2.0, "command": "x"},
               "$D": {"at": 3.0, "command": "x"}, "FAKE": {"at": 4.0, "command": "x"}}
        (self.runs / "devices.json").write_text(json.dumps(led))
        got = devices.refresh(self.runs, PIXEL, attached=devices.connected(ADB_L), probe=self.probe)
        self.assertEqual([d["serial"] for d in got], [PIXEL, "100.64.0.11:42733"])
        self.assertEqual(got[1]["name"], "Oppo")
        self.assertTrue(got[0]["online"] and got[0]["default"])
        self.assertEqual(got[0]["name"], "Pixel 11 Pro")

    def test_a_device_back_on_a_new_port_is_the_same_entry(self):
        devices.refresh(self.runs, "", attached=devices.connected("x\n10.0.0.5:4000 device model:Oppo_X\n"),
                        probe=lambda s: ("phone", "SAME"))
        devices.rename(self.runs, "10.0.0.5:4000", "My Oppo")
        got = devices.refresh(self.runs, "", attached=devices.connected("x\n10.0.0.5:4111 device model:Oppo_X\n"),
                              probe=lambda s: ("phone", "SAME"))
        self.assertEqual([(d["serial"], d["name"]) for d in got], [("10.0.0.5:4111", "My Oppo")])

    def test_the_job_note_lists_offline_ones_too(self):
        devices.refresh(self.runs, PIXEL, attached=devices.connected(ADB_L), probe=self.probe)
        devices.refresh(self.runs, PIXEL, attached=devices.connected("x\n100.64.0.10:5556 device model:sol\n"),
                        probe=self.probe, now=time.time() - 7200)
        note = devices.job_note(self.runs, PIXEL, listed=devices.refresh(self.runs, PIXEL,
                                                                         attached=devices.connected(ADB_L), probe=self.probe))
        self.assertIn(f"adb -s {PIXEL}, online", note)
        self.assertIn("watch, adb -s 100.64.0.10:5556, offline, last seen 2 h ago", note)

    def test_one_device_online_two_ways_is_not_swapped_or_probed_again(self):
        # 2026-11-21 review: each refresh moved the entry to the other serial and probed the device twice
        relay, own = "100.64.0.10:5556", "adb-WATCH._adb-tls-connect._tcp"
        att = {relay: {"state": "device", "model": "sol"}, own: {"state": "device", "model": "sol"}}
        calls = []
        probe = lambda s: calls.append(s) or ("watch", "HW-WATCH")
        devices.refresh(self.runs, PIXEL, attached=att, probe=probe)
        first = len(calls)
        got = devices.refresh(self.runs, PIXEL, attached=att, probe=probe)
        self.assertEqual(len(calls), first)  # nobody asked again
        self.assertEqual(sorted(d["serial"] for d in got), sorted([relay, own]))

    def test_a_named_device_back_on_a_new_port_keeps_its_name(self):
        led = {"100.64.0.11:42733": {"at": 2.0, "command": "x"}}
        (self.runs / "devices.json").write_text(json.dumps(led))
        devices.refresh(self.runs, PIXEL, attached={}, probe=self.probe)
        devices.rename(self.runs, "100.64.0.11:42733", "Oppo")
        att = {"100.64.0.11:37095": {"state": "device", "model": "CPH2797"}}
        got = devices.refresh(self.runs, PIXEL, attached=att, probe=self.probe)
        self.assertEqual([(d["serial"], d["name"]) for d in got], [("100.64.0.11:37095", "Oppo")])

    def test_the_watch_relay_never_takes_the_phones_name(self):
        devices.refresh(self.runs, PIXEL, attached={PIXEL: {"state": "device", "model": "Pixel"}},
                        probe=lambda s: ("phone", ""))  # the phone with no hardware serial known
        devices.rename(self.runs, PIXEL, "Pixel")
        got = devices.refresh(self.runs, PIXEL, attached={"100.64.0.10:5556": {"state": "device", "model": "sol"}},
                              probe=self.probe)
        self.assertEqual({d["serial"]: d["name"] for d in got}["100.64.0.10:5556"], "sol")

    def test_rename_unknown_device(self):
        self.assertFalse(devices.rename(self.runs, "nope", "x"))


class Shim(unittest.TestCase):
    """bin/adb sends each press through handsoff.shim: a script's presses are checked one by one."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.sent = []
        self.run = lambda args: self.sent.append(args) or 0
        self.on = mock.patch.object(handsoff, "on", return_value=True)
        self.on.start()

    def tearDown(self):
        self.on.stop()

    def test_nobody_on_it_sends_and_notes_the_press(self):
        rc = handsoff.shim(["-s", PIXEL, "shell", "input", "keyevent", "4"], runs=self.runs, run=self.run,
                           touch=lambda s: time.time() - 600)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(handsoff.windows(self.runs, PIXEL)), 1)  # its own press: never read as his

    def test_he_keeps_using_it_the_press_is_not_sent(self):
        rc = handsoff.shim(["-s", PIXEL, "shell", "input", "keyevent", "3"], runs=self.runs, run=self.run,
                           touch=lambda s: time.time() - 2, wait_max=0.2, poll=0.05)
        self.assertEqual(rc, 1)
        self.assertEqual(self.sent, [])

    def test_he_stops_and_the_press_goes(self):
        touched = time.time() - 2
        calls = {"n": 0}

        def touch(s):
            calls["n"] += 1
            return touched if calls["n"] == 1 else time.time() - handsoff.QUIET - 1
        rc = handsoff.shim(["-s", PIXEL, "shell", "input", "tap", "5", "5"], runs=self.runs, run=self.run, touch=touch,
                           poll=0.01)
        self.assertEqual((rc, len(self.sent)), (0, 1))

    def test_the_jobs_own_press_doesnt_hold_the_next(self):
        handsoff.shim(["-s", PIXEL, "shell", "input", "keyevent", "4"], runs=self.runs, run=self.run,
                      touch=lambda s: time.time() - 600)
        (self.runs / "hands-free.json").unlink()  # no cached answer: the touch is read again
        last = handsoff.windows(self.runs, PIXEL)[-1][1]
        rc = handsoff.shim(["-s", PIXEL, "shell", "input", "keyevent", "4"], runs=self.runs, run=self.run,
                           touch=lambda s: last - 0.5, wait_max=0.2, poll=0.05)
        self.assertEqual(rc, 0)

    def test_emulator_flags_are_not_his_phone(self):
        self.assertEqual(handsoff._serial_of(["-e", "shell", "input", "tap", "1", "1"]), "")
        self.assertEqual(handsoff._serial_of(["-t", "3", "shell", "input", "tap", "1", "1"]), "")

    def test_a_scripts_whole_step_counts_as_the_jobs(self):
        # 2026-11-21 review: presses through an absolute adb path never reach bin/adb
        handsoff.script_step("s1", "./scripts/wear-test.sh")
        self.assertTrue(handsoff.window_wanted("s1"))

    def test_screenshots_and_emulators_are_never_checked(self):
        never = mock.Mock(side_effect=AssertionError("checked"))
        handsoff.shim(["-s", PIXEL, "exec-out", "screencap", "-p"], runs=self.runs, run=self.run, touch=never)
        handsoff.shim(["-s", "emulator-5554", "shell", "input", "tap", "1", "1"], runs=self.runs, run=self.run, touch=never)
        self.assertEqual(len(self.sent), 2)

    def test_a_script_step_isnt_marked_as_the_jobs_time(self):
        with mock.patch.dict(os.environ, {"AI_REAL_ADB": "/x/adb", "PATH": f"{handsoff.BIN}:/usr/bin"}):
            handsoff.script_step("s1", "python3 shots.py")
            handsoff.script_step("s2", "adb -s X shell input keyevent 4")
        # 2026-11-21 review: a script may press unseen, so its whole time is the job's; a plain press goes through the
        # stand-in, which notes each press, so his touches meanwhile stay his
        self.assertTrue(handsoff.window_wanted("s1"))
        self.assertFalse(handsoff.window_wanted("s2"))

    def test_bin_adb_passes_other_commands_straight_through(self):
        d = Path(tempfile.mkdtemp())
        fake = d / "adb"
        fake.write_text("#!/bin/sh\necho real \"$@\"\n")
        fake.chmod(0o755)
        env = {**os.environ, "AI_REAL_ADB": str(fake), "AI_HANDS_PY": ""}
        out = subprocess.run([str(handsoff.BIN / "adb"), "devices", "-l"], capture_output=True, text=True, env=env).stdout
        self.assertEqual(out.strip(), "real devices -l")

    def test_arm_puts_the_stand_in_first(self):
        with mock.patch.dict(os.environ, {"PATH": os.environ["PATH"]}):
            if handsoff.arm(self.runs):
                self.assertEqual(os.environ["PATH"].split(":")[0], str(handsoff.BIN))
                self.assertNotEqual(Path(os.environ["AI_REAL_ADB"]).parent, handsoff.BIN)


if __name__ == "__main__":
    unittest.main()
