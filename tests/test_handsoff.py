"""Hands off (handsoff.py): a job leaves a device alone while Rohit uses it. The device is faked."""

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import handsoff  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PIXEL = "100.64.0.10:5555"


class Commands(unittest.TestCase):
    def test_what_drives_the_screen(self):
        for c in [f"adb -s {PIXEL} shell input tap 100 200", f"adb -s {PIXEL} shell input keyevent KEYCODE_BACK",
                  f"adb -s {PIXEL} shell 'input swipe 1 2 3 4 300'", f"adb -s {PIXEL} shell am start -n a/.B",
                  f"adb -s {PIXEL} shell am broadcast -a com.x.DEBUG_SURFACE --es op set-watchface",
                  f"adb -s {PIXEL} shell cmd statusbar expand-notifications", "adb shell input text hello"]:
            self.assertTrue(handsoff.drives_screen(c), c)

    def test_what_doesnt(self):
        for c in [f"adb -s {PIXEL} exec-out screencap -p > s.png", f"adb -s {PIXEL} logcat -d",
                  f"adb -s {PIXEL} install -r app.apk", f"adb -s {PIXEL} shell dumpsys window", "echo input tap",
                  "./gradlew assembleDebug"]:
            self.assertFalse(handsoff.drives_screen(c), c)

    def test_real_devices_only(self):
        self.assertEqual(handsoff.serials([f"device:{PIXEL}", "device:emulator-5554", "gradle:/x"]), [PIXEL])


class Whose(unittest.TestCase):
    def test_a_touch_inside_a_job_step_is_ours(self):
        now = time.time()
        steps = [(now - 20, now - 10)]
        self.assertFalse(handsoff.his_touch(now - 15, steps))
        self.assertFalse(handsoff.his_touch(now - 8, steps))  # within the slack after it ended
        self.assertTrue(handsoff.his_touch(now - 3, steps))
        self.assertTrue(handsoff.his_touch(now - 30, steps))
        self.assertFalse(handsoff.his_touch(None, steps))


class Waiting(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def run_wait(self, touches, **kw):
        it = iter(touches)
        last = [None]

        def touch(serial):
            try:
                last[0] = next(it)()
            except StopIteration:
                pass
            return last[0]
        said = []
        got = asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, waiting=said.append, touch=touch, poll=0.01, **kw))
        return got, said

    def test_not_touched_lately_is_free(self):
        got, said = self.run_wait([lambda: time.time() - 300])
        self.assertEqual(got["state"], "free")
        self.assertEqual(said, [])

    def test_his_recent_touch_waits_then_goes_when_he_stops(self):
        got, said = self.run_wait([lambda: time.time() - 2, lambda: time.time() - 20], quiet=15)
        self.assertEqual(got["state"], "waited")
        self.assertTrue(said and "waiting for you to finish" in said[0])

    def test_he_keeps_using_it(self):
        got, _ = self.run_wait([lambda: time.time() - 1] * 1000, wait_max=0.2)
        self.assertEqual(got["state"], "busy")

    def test_its_own_touch_doesnt_count(self):
        now = time.time()
        handsoff.note_step(self.runs, PIXEL, now - 5, now - 1)
        got, _ = self.run_wait([lambda: now - 2])
        self.assertEqual(got["state"], "free")

    def test_another_devices_steps_dont_count(self):
        now = time.time()
        handsoff.note_step(self.runs, "other:5555", now - 5, now - 1)
        got, _ = self.run_wait([lambda: now - 2], wait_max=0.05)
        self.assertEqual(got["state"], "busy")

    def test_no_answer_from_the_device_never_holds(self):
        got, _ = self.run_wait([lambda: None])
        self.assertEqual(got["state"], "free")

    def test_a_broken_check_never_holds(self):
        def boom():
            raise RuntimeError("adb gone")
        got, _ = self.run_wait([boom])
        self.assertEqual(got["state"], "free")


class Gate(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_busy_tells_the_job(self):
        with mock.patch.object(handsoff, "name_of", lambda s: "your phone"):
            why = asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 1 2", [f"device:{PIXEL}"], self.runs,
                                            touch=lambda s: time.time() - 1, wait_max=0.05, poll=0.01))
        self.assertIn("is using your phone right now", why)
        # (2026-11-29: no longer "ask him with a question card": a card asking him to leave the phone was the very thing
        # he had to tap; the chat waits on the device's wants list and ai carries it on when he's done)
        self.assertNotIn("ask him with a question card", why)
        self.assertIn("wants list", why)
        self.assertIn("Never ask Rohit with a question card to leave the device", why)
        self.assertIn("correct that now with answer_rohit", why)

    def test_screenshots_and_emulators_skip_the_check(self):
        called = []
        t = lambda s: called.append(s) or time.time()
        self.assertIsNone(asyncio.run(handsoff.gate(f"adb -s {PIXEL} exec-out screencap -p", [f"device:{PIXEL}"],
                                                    self.runs, touch=t)))
        self.assertIsNone(asyncio.run(handsoff.gate("adb -s emulator-5554 shell input tap 1 2",
                                                    ["device:emulator-5554"], self.runs, touch=t)))
        self.assertEqual(called, [])

    def test_setting_off(self):
        with mock.patch.object(handsoff, "on", lambda: False):
            self.assertIsNone(asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 1 2", [f"device:{PIXEL}"],
                                                        self.runs, touch=lambda s: time.time())))


class Steps(unittest.TestCase):
    def test_peers_notes_each_device_step(self):
        import peers
        runs = Path(tempfile.mkdtemp())
        self.assertIsNone(peers.try_take([f"device:{PIXEL}"], "me", "Chat", "P", "s1", runs))
        time.sleep(0.05)
        peers.step_done("me", "s1", runs)
        w = handsoff.windows(runs, PIXEL)
        self.assertEqual(len(w), 1)
        self.assertLess(w[0][0], w[0][1])

    def test_a_serial_in_a_shell_variable(self):
        """2026-11-18: `D=<pixel>; adb -s $D shell input keyevent 0` was read as the device "$D", so neither the
        hands-off check nor the one-chat-at-a-time turn reached the phone."""
        import peers
        self.assertEqual(peers.needs(f"D={PIXEL}; adb -s $D shell input keyevent 0", Path("/tmp")), [f"device:{PIXEL}"])
        self.assertEqual(peers.needs('W=1.2.3.4:5556 && adb -s "${W}" shell input tap 1 2', Path("/tmp")),
                         ["device:1.2.3.4:5556"])
        self.assertEqual(peers.needs("adb -s $NOPE shell input tap 1 2", Path("/tmp")),
                         ["device:" + peers.default_serial()])

    def test_both_engines_check_after_their_turn(self):
        for f in ("agent.py", "codex_agent.py"):
            src = (ROOT / f).read_text()
            self.assertIn("handsoff.gate(", src, f)
        self.assertIn("handsoff.py", (ROOT / "install.sh").read_text())


if __name__ == "__main__":
    unittest.main()
