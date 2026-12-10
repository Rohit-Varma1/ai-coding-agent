"""The watchdog that shuts down idle emulators and iPhone simulators (idlewatch.py, 2026-12-02). CASES.md: "Idle
emulators and simulators"."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import idlewatch  # noqa: E402

UDID = "4E4342EA-9A79-4439-9073-F69EB404ACAD"
T = 1_800_000_000.0


def proc(pid, name, args="", ppid=1, cpu=0.0):
    return {"pid": pid, "ppid": ppid, "cpu": cpu, "name": name, "args": args or name}


AI_JOB = proc(50242, "Python", "/opt/homebrew/.../Python -I -u agent.py /x 'Rohit's devices: adb -s emulator-5600, online'")
SIM = [proc(61667, "launchd_sim", f"launchd_sim /Users/r/Library/Developer/CoreSimulator/Devices/{UDID}/data/var/run/x"),
       proc(61700, "SpringBoard", ppid=61667, cpu=1.0)]


class Check(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp()) / "idle.json"
        self.stopped = []
        self.said = []

    def run_at(self, minutes, procs, emus=(), sims=(), load=lambda s: 0.05, slept=False):
        """A check at this minute, after launchd's checks every 5 minutes since the last one (none when it slept)."""
        got = []
        last = getattr(self, "last", None)
        steps = [] if slept or last is None else [m for m in range(int(last) + 5, int(minutes), 5) if m > last]
        for m in steps + [minutes]:
            got += idlewatch.check(now=T + m * 60, procs=list(procs), emus=list(emus), sims=list(sims), load=load,
                                   state_file=self.state, stop=self.stopped.append, say=self.said.append)
        self.last = minutes
        return got

    def test_a_chat_whose_prompt_names_the_emulator_never_keeps_it_alive(self):
        # the old watchdog's pgrep -f matched this ai job and shut nothing down after 2026-11-29
        self.run_at(0, [AI_JOB], emus=["emulator-5600"])
        self.assertEqual(self.run_at(29, [AI_JOB], emus=["emulator-5600"]), [])
        self.assertEqual(self.run_at(30, [AI_JOB], emus=["emulator-5600"]), ["emulator-5600"])
        self.assertEqual(self.stopped, ["emulator-5600"])
        self.assertTrue(any("shut down (idle 30 min" in s for s in self.said))

    def test_an_adb_command_on_it_or_its_own_load_keeps_it(self):
        adb = proc(9, "adb", "adb -s emulator-5600 shell am instrument -w x")
        self.run_at(0, [AI_JOB], emus=["emulator-5600"])
        self.run_at(20, [AI_JOB, adb], emus=["emulator-5600"])  # in use: the idle clock starts again
        self.assertEqual(self.run_at(45, [AI_JOB], emus=["emulator-5600"]), [])
        self.run_at(46, [AI_JOB], emus=["emulator-5600"], load=lambda s: 1.8)  # tests running inside it
        self.assertEqual(self.run_at(70, [AI_JOB], emus=["emulator-5600"]), [])
        self.assertEqual(self.run_at(100, [AI_JOB], emus=["emulator-5600"]), ["emulator-5600"])

    def test_no_answer_decides_nothing(self):
        self.run_at(0, [], emus=["emulator-5554"], load=lambda s: None)  # booting
        self.assertEqual(self.run_at(60, [], emus=["emulator-5554"], load=lambda s: None), [])
        self.assertEqual({k: v for k, v in json.loads(self.state.read_text()).items() if k != "_checked"}, {})

    def test_an_idle_simulator_is_shut_down(self):
        self.run_at(0, SIM, sims=[UDID])
        self.assertEqual(self.run_at(30, SIM, sims=[UDID]), [f"sim:{UDID}"])

    def test_a_simulator_in_use_is_kept(self):
        xcode = proc(61510, "xcodebuild", "xcodebuild -project A.xcodeproj -scheme A test")
        app = proc(70, "Simulator", "/Applications/Xcode.app/Contents/Developer/Applications/Simulator.app/x")
        busy = SIM + [proc(61800, "AegirPoster", ppid=61667, cpu=98.0)]  # just booted
        for extra in ([xcode], [app]):
            self.run_at(0, SIM + extra, sims=[UDID])
            self.assertEqual(self.run_at(60, SIM + extra, sims=[UDID]), [])
        self.run_at(0, busy, sims=[UDID])
        self.assertEqual(self.run_at(60, busy, sims=[UDID]), [])
        self.assertEqual(self.stopped, [])

    def test_a_leftover_logcat_or_log_stream_keeps_nothing_alive(self):
        logcat = proc(9, "adb", "/Users/r/Library/Android/sdk/platform-tools/adb -s emulator-5600 logcat -v time")
        stream = proc(10, "simctl", f"simctl spawn {UDID} log stream --level debug")
        self.run_at(0, [logcat], emus=["emulator-5600"])
        self.assertEqual(self.run_at(30, [logcat], emus=["emulator-5600"]), ["emulator-5600"])
        self.run_at(31, SIM + [stream], sims=[UDID])
        self.assertEqual(self.run_at(61, SIM + [stream], sims=[UDID]), [f"sim:{UDID}"])
        adb = proc(11, "adb", "/Users/r/Library/Android/sdk/platform-tools/adb -s emulator-5554 shell am instrument -w x")
        self.run_at(62, [adb], emus=["emulator-5554"])  # a full-path adb running a test: in use
        self.assertEqual(self.run_at(100, [adb], emus=["emulator-5554"]), [])

    def test_time_asleep_is_not_idle_time(self):
        self.run_at(0, [], emus=["emulator-5600"])  # seen idle once, then the lid closed for hours
        self.assertEqual(self.run_at(300, [], emus=["emulator-5600"], slept=True), [])  # the first check after waking
        self.assertEqual(self.run_at(325, [], emus=["emulator-5600"]), [])
        self.assertEqual(self.run_at(330, [], emus=["emulator-5600"]), ["emulator-5600"])  # 30 min of checks after

    def test_gone_ones_are_forgotten_and_dry_run_stops_nothing(self):
        self.run_at(0, [], emus=["emulator-5600"])
        self.run_at(10, [], emus=[])
        self.assertEqual({k: v for k, v in json.loads(self.state.read_text()).items() if k != "_checked"}, {})
        with mock.patch.object(idlewatch, "DRY_RUN", True):
            self.run_at(20, [], emus=["emulator-5600"])
            self.assertEqual(self.run_at(60, [], emus=["emulator-5600"]), [])
        self.assertTrue(any("[dry run]" in s for s in self.said))

    def test_the_paused_mac_and_other_systems_do_nothing(self):
        with mock.patch.object(idlewatch, "check") as check, mock.patch.object(idlewatch.sys, "platform", "linux"):
            self.assertEqual(idlewatch.main(), 0)
            check.assert_not_called()
        pause = Path(tempfile.mkdtemp()) / "pause"
        pause.write_text("")
        with mock.patch.object(idlewatch, "check") as check, mock.patch.object(idlewatch, "PAUSE", pause), \
                mock.patch.object(idlewatch.sys, "platform", "darwin"):
            idlewatch.main()
            check.assert_not_called()

    def test_reads_the_real_process_table(self):
        procs = idlewatch.processes()
        me = next(p for p in procs if p["pid"] == os.getpid())
        self.assertIn("test", me["args"] + me["name"].lower() + "python")
        self.assertTrue(all({"pid", "ppid", "cpu", "name", "args"} <= set(p) for p in procs))


class Installed(unittest.TestCase):
    def test_install_sh_copies_and_schedules_it(self):
        text = (HERE / "install.sh").read_text()
        self.assertIn(" idlewatch.py;", text)
        self.assertIn('"$dest/idlewatch.py"', text)
        self.assertIn("com.rohitvarma.emulator-watchdog", text)
        self.assertEqual(subprocess.run(["bash", "-n", str(HERE / "install.sh")]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
