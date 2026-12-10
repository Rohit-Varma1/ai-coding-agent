"""The 17 problems two full reviews of ai found (2026-11-21), each checked by running the code."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
import blocks  # noqa: E402
import handsoff  # noqa: E402
import images  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class ProgressNotes(unittest.TestCase):  # 1
    def test_finished_answers_are_never_sent_back(self):
        for t in ("Here is the answer: the bug was in X. Nothing else to finish.",
                  "The tests take about four minutes to complete.", "Done. Pushed to main; CI is still running.",
                  "Installed. The GPU render is in progress on the emulator for the next round.",
                  "Done: everything is committed. I will come back to the widget tomorrow if you want.",
                  "Shipped 0.38.87; waiting for nothing else to finish."):
            self.assertFalse(agent.interim_answer(t), t)

    def test_real_waiting_notes_still_are(self):
        for t in ("Waiting for `lintDebug`, APK install, and final `Flux` GPU frame renders to finish.",
                  "Unit tests passed; waiting for lint and the frame check to finish.", "The build is still running.",
                  "Checking done.txt in 15 seconds.", "I'll check back once lint is done."):
            self.assertTrue(agent.interim_answer(t), t)


class HandsOff(unittest.TestCase):  # 2, 3
    def test_device_tests_and_hidden_presses_are_held(self):
        for c in ("./gradlew connectedAndroidTest", "adb -s X shell am instrument -w a/b",
                  "adb -s X shell input keycombination 1 2", 'adb -s X shell "sleep 1;input keyevent 4"'):
            self.assertTrue(handsoff.drives_screen(c), c)
        for c in ("adb -s X install -r a.apk", "adb -s X logcat -d", "adb -s X exec-out screencap -p"):
            self.assertFalse(handsoff.drives_screen(c), c)

    def test_his_touches_during_an_install_stay_his(self):
        with mock.patch.object(handsoff, "armed", return_value=True):
            handsoff.script_step("i1", "adb -s X install -r app.apk")
            handsoff.script_step("t1", "./gradlew connectedAndroidTest")
            handsoff.script_step("p1", "$HOME/Library/Android/sdk/platform-tools/adb -s X shell am start -n a/b")
        self.assertFalse(handsoff.window_wanted("i1"))  # an install: not the job's time on the phone
        self.assertTrue(handsoff.window_wanted("t1"))  # a device test may press unseen: the job's
        self.assertTrue(handsoff.window_wanted("p1"))  # adb by its full path: unseen by the stand-in

    def test_the_stand_in_sees_presses_without_a_space_before(self):
        src = (ROOT / "bin" / "adb").read_text()
        self.assertIn('*"input "*', src)
        self.assertIn('*"am instrument"*', src)


class Pictures(unittest.TestCase):  # 7
    def test_motion_photos_pass_and_cut_photos_dont(self):
        d = Path(tempfile.mkdtemp())
        (d / "motion.jpg").write_bytes(b"\xff\xd8" + b"x" * 99 + b"\xff\xd9" + b"\x00\x00\x00\x18ftypmp42" + b"v" * 300)
        (d / "cut.jpg").write_bytes(b"\xff\xd8thumb\xff\xd9" + b"main" * 50)
        self.assertEqual(images.broken(d / "motion.jpg"), "")
        self.assertIn("cut off", images.broken(d / "cut.jpg"))


class CostWarning(unittest.TestCase):  # 6
    def test_a_notification_answer_and_send_picks_are_never_stopped(self):
        src = (ROOT / "webapp.py").read_text()
        self.assertIn('send(ai, view, {"mode": "auto", "text": answer, "confirm_cost": True, "_tapped": True})', src)
        self.assertIn('send(ai, view, {"text": drafts.picks_message(board), "confirm_cost": True})', src)


class Facts(unittest.TestCase):  # 10
    def test_far_more_than_40_facts_reach_the_engines(self):
        import team
        facts = [{"fact": f"Rohit fact number {i} about his setup"} for i in range(184)]
        self.assertEqual(len(team.facts_block(facts)), 184)  # all of his 184 fit
        many = [{"fact": "x" * 200} for _ in range(500)]
        self.assertLess(sum(len(x) for x in team.facts_block(many)), team.FACTS_CHARS + 300)


class Lanes(unittest.TestCase):  # 11
    def test_a_job_still_starting_holds_its_lane(self):
        import ai
        self.assertTrue(ai.running({"status": "running", "pid": None, "started": time.time()}))
        self.assertFalse(ai.running({"status": "running", "pid": None, "started": time.time() - 120}))


class TeamFile(unittest.TestCase):  # 12
    def test_two_writers_at_once_lose_nothing(self):
        import team
        runs = Path(tempfile.mkdtemp())
        with mock.patch.object(team, "sessions_file", return_value=runs / "team-sessions.json"):
            ts = [threading.Thread(target=team.remember_partner, args=(runs, f"c{i}", "chatgpt", f"s{i}")) for i in range(40)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            data = json.loads((runs / "team-sessions.json").read_text())
        self.assertEqual(len(data), 40)


class Guard(unittest.TestCase):  # 17 (small)
    def test_his_devices_are_never_changed_this_way(self):
        for c in ("adb -s P shell am stop-app com.x", "adb -s P shell pm disable-user com.x",
                  "adb -s P shell settings put system accelerometer_rotation 1", "adb disconnect"):
            self.assertTrue(blocks.reason_blocked(c), c)
        for c in ("adb -s emulator-5554 shell settings put system accelerometer_rotation 1", "adb disconnect emulator-5554",
                  "adb -s P install -r a.apk"):
            self.assertFalse(blocks.reason_blocked(c), c)


class Reminders(unittest.TestCase):  # 16
    def test_tonight_is_his_evening_in_his_time_zone(self):
        import ai
        import datetime as dt
        now = dt.datetime(2026, 11, 21, 13, 0, tzinfo=dt.timezone.utc).timestamp()  # 08:00 in New York
        at = ai.reminder_time("tonight", now, tz_minutes=-300)
        self.assertEqual(dt.datetime.fromtimestamp(at, dt.timezone(dt.timedelta(hours=-5))).strftime("%H:%M"), "20:00")
        self.assertEqual(ai.when_words(at, now, tz_minutes=-300), "today 20:00")


class Small(unittest.TestCase):  # 14, 15, 17
    def test_the_finish_bar_route_takes_old_chat_ids(self):
        import re
        src = (ROOT / "webapp.py").read_text()
        pat = re.search(r're\.fullmatch\(r"(/api/bar/[^"]+)"', src).group(1)
        self.assertTrue(re.fullmatch(pat, "/api/bar/0033d41e-b85e-40cc-84d4-98946777aa66"))

    def test_the_chatgpt_default_follows_the_list_now(self):
        import ai
        import chats
        with mock.patch.object(chats, "gpt_default", return_value="gpt-9-astra"), mock.patch.dict(ai.CONFIG, {}, clear=False):
            ai.CONFIG.pop("chatgpt_model", None)
            self.assertEqual(ai.gpt_default(), "gpt-9-astra")

    def test_test_chats_leave_no_loose_ends(self):
        self.assertIn('not (record or {}).get("test") and not quiet():', (ROOT / "ai.py").read_text())


if __name__ == "__main__":
    unittest.main()
