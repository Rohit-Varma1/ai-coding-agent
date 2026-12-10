"""Debug builds left on Rohit's devices (debug_builds.py, agent.debug_builds_note, 2026-12-03).

His rule: every task ends with his devices on release builds, compiled; a debug build kept for a long test is recorded
with an end time, and a daily reminder lists every debug build still on a device. No test here touches a real device:
adb is replaced (debug_builds.run_adb) or the fake device file stands in (DEBUG_BUILDS_FAKE).
"""

import inspect
import json
import os
import shlex
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import debug_builds as db  # noqa: E402
import agent  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402

DUMP = """Packages:
  Package [com.rohitvarma.clipboard] (1a2b):
    versionName=0.5.43-dev
    pkgFlags=[ DEBUGGABLE HAS_CODE ALLOW_CLEAR_USER_DATA ALLOW_BACKUP ]
  Package [com.rohitvarma.snappy.face12] (3c4d):
    versionName=1.0-dev
    pkgFlags=[ DEBUGGABLE ALLOW_CLEAR_USER_DATA ]
  Package [com.rohitvarma.alarmy] (5e6f):
    versionName=0.2.110-dev
    pkgFlags=[ HAS_CODE ALLOW_CLEAR_USER_DATA ALLOW_BACKUP ]
  Package [com.rohitvarma.clipboard.test] (7a8b):
    versionName=null
    pkgFlags=[ DEBUGGABLE HAS_CODE ]
  Package [com.android.shell] (9c0d):
    versionName=17
    pkgFlags=[ SYSTEM DEBUGGABLE HAS_CODE ]
Hidden system packages:
  Package [com.rohitvarma.alarmy] (aaaa):
    versionName=0.0.1
    pkgFlags=[ SYSTEM DEBUGGABLE HAS_CODE ]
"""

DEXOPT = """Dexopt state:
  [com.rohitvarma.alarmy]
    path: /data/app/x/base.apk
      arm64: [status=verify] [reason=install] [primary-abi]
  [com.rohitvarma.gesturecontrol]
    path: /data/app/y/base.apk
      arm64: [status=speed] [reason=install] [primary-abi]
"""

PIXEL = {"id": "100.64.0.10:5555", "ids": ["100.64.0.10:5555"], "hw": "0000ZPIXEL0001", "label": "Pixel 11 Pro",
         "model": "Pixel 11 Pro", "kind": "phone"}
WATCH = {"id": "100.64.0.10:5556", "ids": ["100.64.0.10:5556", "adb-00000WATCH0001-guCEX7._adb-tls-connect._tcp"],
         "hw": "00000WATCH0001", "label": "Pixel Watch 3", "model": "Pixel Watch 3", "kind": "watch"}


class Home(unittest.TestCase):
    """Each test gets its own state folder; never ~/.config/debug-builds, never ai's real device list."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"DEBUG_BUILDS_HOME": str(self.home / "state")})
        self.env.start()
        os.environ.pop("DEBUG_BUILDS_FAKE", None)
        os.environ.pop("AI_REAL_ADB", None)
        self.runs = mock.patch.object(db, "ai_runs", lambda: self.home / "airuns")
        self.runs.start()
        # never a real device: adb answers nothing unless a test gives its own (or the fake device file stands in)
        self.adb = mock.patch.object(db, "run_adb", lambda args, timeout=15.0: (False, ""))
        self.adb.start()
        self.addCleanup(self.adb.stop)
        db.set_deadline(None)

    def tearDown(self):
        self.runs.stop()
        self.env.stop()
        self.tmp.cleanup()

    def fake(self, scans, devs=(PIXEL, WATCH)):
        f = self.home / "fake.json"
        f.write_text(json.dumps({"devices": list(devs), "scans": scans}))
        os.environ["DEBUG_BUILDS_FAKE"] = str(f)
        self.addCleanup(os.environ.pop, "DEBUG_BUILDS_FAKE", None)
        return f

    def device_list(self, data):
        (self.home / "airuns").mkdir(parents=True, exist_ok=True)
        (self.home / "airuns" / "device-list.json").write_text(json.dumps(data))


class Parsing(Home):
    def test_debuggable_with_code_is_a_debug_build_faces_and_system_apps_are_not(self):
        pk = db.parse_packages(DUMP)
        self.assertTrue(pk["com.rohitvarma.clipboard"]["debuggable"] and pk["com.rohitvarma.clipboard"]["code"])
        self.assertFalse(pk["com.rohitvarma.snappy.face12"]["code"])  # Watch Face Format: no code, ignored
        self.assertFalse(pk["com.rohitvarma.alarmy"]["debuggable"])  # the installed copy, not the hidden system one
        self.assertEqual(pk["com.rohitvarma.alarmy"]["version"], "0.2.110-dev")
        self.assertEqual(pk["com.rohitvarma.clipboard.test"]["version"], "-")
        self.assertTrue(pk["com.android.shell"]["system"])

    def test_dexopt_status_per_package(self):
        self.assertEqual(db.parse_dexopt(DEXOPT), {"com.rohitvarma.alarmy": "verify",
                                                   "com.rohitvarma.gesturecontrol": "speed"})

    def test_devices_online_only_and_no_emulators(self):
        text = ("List of devices attached\n100.64.0.10:5555\tdevice product:grizzly\nemulator-5584\tdevice\n"
                "100.64.0.12:5555\toffline\nR5GL\tunauthorized\n")
        self.assertEqual(db.parse_devices(text), ["100.64.0.10:5555"])

    def test_the_watch_listed_twice_is_one_device_and_the_relay_id_wins(self):
        mdns = "adb-00000WATCH0001-guCEX7._adb-tls-connect._tcp"

        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, f"List of devices attached\n{mdns}\tdevice\n100.64.0.10:5556\tdevice\n"
            return True, "00000WATCH0001\nPixel Watch 3\n\n\nsol\nnosdcard,watch\n"
        self.device_list({mdns: {"hw": "00000WATCH0001", "name": "Pixel Watch 3 (via the phone's relay)",
                                 "model": "Pixel Watch 3", "kind": "watch", "addr": "100.64.0.10:5556"}})
        with mock.patch.object(db, "run_adb", fake_adb):
            devs = db.devices()
        self.assertEqual([d["id"] for d in devs], ["100.64.0.10:5556"])
        self.assertEqual(sorted(devs[0]["ids"]), sorted(["100.64.0.10:5556", mdns]))
        self.assertEqual((devs[0]["label"], devs[0]["kind"]), ("Pixel Watch 3", "watch"))  # not "(via the relay)"

    def test_an_emulator_by_another_name_is_left_out(self):
        for props in ("EMU1\nsdk_gphone\n1\n\nranchu\n", "EMU1\nsdk_gphone\n\n1\nranchu\n", "EMU1\nsdk\n\n\nranchu\n"):
            def fake_adb(args, timeout=15.0, props=props):
                if args == ["devices"]:
                    return True, "List of devices attached\n192.168.1.9:5585\tdevice\n"
                return True, props
            with mock.patch.object(db, "run_adb", fake_adb):
                self.assertEqual(db.devices(), [], props)
        self.assertTrue(db.is_emulator_id("emulator-5554"))
        self.assertFalse(db.is_emulator_id("127.0.0.1:5999"))  # often the watch through adb forward

    def test_the_watch_through_a_local_forward_is_checked(self):
        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, "List of devices attached\n127.0.0.1:5999\tdevice\n127.0.0.1:5585\tdevice\n"
            if args[1] == "127.0.0.1:5999":
                return True, "00000WATCH0001\nPixel Watch 3\n\n\nsol\nnosdcard,watch\n"
            return True, "EMULATOR9\nsdk_gphone\n\n1\nranchu\n"
        with mock.patch.object(db, "run_adb", fake_adb):
            devs = db.devices()
        self.assertEqual([(d["id"], d["kind"]) for d in devs], [("127.0.0.1:5999", "watch")])
        self.assertIn("127.0.0.1:5585", db.EMULATOR_IDS)

    def test_an_empty_serial_is_still_scanned(self):
        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, "List of devices attached\n100.1.2.3:5555\tdevice\n"
            return True, "\nSome Tablet\n\n\nqcom\ntablet\n"
        with mock.patch.object(db, "run_adb", fake_adb):
            devs = db.devices()
        self.assertEqual((devs[0]["hw"], devs[0]["kind"], devs[0].get("unreachable")), ("100.1.2.3:5555", "tablet", None))

    def test_a_listed_device_that_doesnt_answer_is_named_not_checked(self):
        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, "List of devices attached\n100.64.0.10:5555\tdevice\n100.64.0.10:5556\tdevice\n"
            if args[1] == "100.64.0.10:5556":
                return False, ""  # the watch relay hangs: getprop times out
            if "getprop" in args[-1]:
                return True, "0000ZPIXEL0001\nPixel 11 Pro\n\n\ngrizzly\nnosdcard\n"
            return True, DUMP if args[-1] == "dumpsys package packages" else DEXOPT
        self.device_list({"100.64.0.10:5556": {"hw": "00000WATCH0001", "model": "Pixel Watch 3", "kind": "watch",
                                                "addr": "100.64.0.10:5556"}})
        with mock.patch.object(db, "run_adb", fake_adb):
            res = db.check()
        self.assertEqual(res["unchecked"], ["Pixel Watch 3"])
        self.assertEqual([b["package"] for b in res["left"]], ["com.rohitvarma.clipboard", "com.rohitvarma.clipboard.test"])

    def test_away_devices_are_never_read_inside_ai(self):
        (self.home / "airuns").mkdir(parents=True)
        (self.home / "airuns" / "away-devices").write_text("100.64.0.10:5555\n")
        calls = []

        def fake_adb(args, timeout=15.0):
            calls.append(args)
            return True, "List of devices attached\n100.64.0.10:5555\tdevice\n" if args == ["devices"] else ""
        with mock.patch.dict(os.environ, {"AI_REAL_ADB": "/bin/true"}), mock.patch.object(db, "run_adb", fake_adb):
            self.assertEqual(db.devices(), [])
        self.assertEqual(calls, [["devices"]])

    def test_whole_scan_lists_debug_builds_and_his_uncompiled_release_apps(self):
        def fake_adb(args, timeout=15.0):
            return True, DUMP if args[-1] == "dumpsys package packages" else DEXOPT
        with mock.patch.object(db, "run_adb", fake_adb):
            res = db.scan_device(PIXEL)
        self.assertEqual([b["package"] for b in res["debug"]], ["com.rohitvarma.clipboard", "com.rohitvarma.clipboard.test"])
        self.assertEqual([u["package"] for u in res["uncompiled"]], ["com.rohitvarma.alarmy"])

    def test_a_hung_device_costs_one_time_limit_not_two(self):
        calls = []
        with mock.patch.object(db, "run_adb", lambda args, timeout=15.0: (calls.append(args), (False, ""))[1]):
            res = db.scan_device(WATCH)
        self.assertFalse(res["ok"])
        self.assertEqual(len(calls), 1)

    def test_the_deadline_caps_every_call(self):
        tok = db.set_deadline(-1)
        try:
            self.assertEqual(db.run_adb(["devices"]), (False, ""))
        finally:
            db.set_deadline(None, tok)

    def test_one_callers_end_leaves_anothers_deadline(self):
        first = db.set_deadline(30)
        second = db.set_deadline(30)
        db.set_deadline(None, second)  # the inner one ends: the outer one is back, not cleared
        self.assertIsNotNone(db._DEADLINE.get())
        db.set_deadline(None, first)
        self.assertIsNone(db._DEADLINE.get())
        import contextvars
        tok = db.set_deadline(30)
        try:  # another caller (another thread's context) has none of it
            self.assertIsNone(contextvars.Context().run(db._DEADLINE.get))
        finally:
            db.set_deadline(None, tok)

    def test_per_package_scan_reads_each_dump_and_its_dexopt(self):
        alarmy = ("Packages:\n  Package [com.rohitvarma.alarmy] (5e6f):\n    versionName=0.2.110-dev\n"
                  "    pkgFlags=[ HAS_CODE ]\nDexopt state:\n  [com.rohitvarma.alarmy]\n"
                  "      arm64: [status=verify] [reason=install]\n")
        clip = ("Packages:\n  Package [com.rohitvarma.clipboard] (1a2b):\n    versionName=0.5.43-dev\n"
                "    pkgFlags=[ DEBUGGABLE HAS_CODE ]\nDexopt state:\n  [com.rohitvarma.clipboard]\n"
                "      arm64: [status=verify]\n")
        calls = []

        def fake_adb(args, timeout=15.0):
            calls.append(args[-1])
            return True, f"{db.MARK}com.rohitvarma.alarmy\n{alarmy}{db.MARK}com.rohitvarma.clipboard\n{clip}" \
                         f"{db.MARK}com.rohitvarma.gone\n"
        with mock.patch.object(db, "run_adb", fake_adb):
            res = db.scan_device(PIXEL, only={"com.rohitvarma.alarmy", "com.rohitvarma.clipboard", "com.rohitvarma.gone"})
        self.assertEqual(len(calls), 1)  # one adb call for all of them
        self.assertEqual([b["package"] for b in res["debug"]], ["com.rohitvarma.clipboard"])
        self.assertEqual([u["package"] for u in res["uncompiled"]], ["com.rohitvarma.alarmy"])


class Installs(Home):
    def apk(self, rel):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"apk")
        return str(p)

    def got(self, cmd, cwd="/x"):
        return [(i["apk"], i["target"]) for i in db.installs_in([(cmd, cwd)]) if i["apk"]]

    def test_adb_install_with_device_flag(self):
        a = self.apk("app/build/outputs/apk/debug/app-debug.apk")
        self.assertEqual(self.got(f"adb -s 100.64.0.10:5555 install -r {a}"), [(a, "100.64.0.10:5555")])
        self.assertEqual(self.got(f"adb install -r {a}"), [(a, "")])  # the one device connected: any

    def test_installs_to_an_emulator_are_left_out(self):
        a = self.apk("app-debug.apk")
        self.assertEqual(self.got(f"adb -s emulator-5554 install -r {a}"), [])
        self.assertEqual(self.got(f"ANDROID_SERIAL=emulator-5556 adb install -r {a}"), [])
        b = self.apk("Proj/app/build/outputs/apk/debug/app-debug.apk")
        self.assertEqual(self.got("export ANDROID_SERIAL=emulator-5556; ./gradlew installDebug", f"{self.home}/Proj"), [])
        self.assertEqual(self.got(f"adb -s 127.0.0.1:5999 install -r {a}"), [(a, "127.0.0.1:5999")])  # judged later

    def test_android_serial_as_a_prefix_is_that_command_s_only(self):
        a = self.apk("Proj/app/build/outputs/apk/debug/app-debug.apk")
        here = f"{self.home}/Proj"
        cmd = "ANDROID_SERIAL=emulator-5556 adb shell true; ./gradlew installDebug"
        self.assertEqual(self.got(cmd, here), [(a, "")])  # Gradle installs on every device: not the emulator's alone
        cmd = "export ANDROID_SERIAL=100.64.0.10:5555; ./gradlew installDebug"
        self.assertEqual(self.got(cmd, here), [(a, "100.64.0.10:5555")])

    def test_mentions_are_not_installs(self):
        a = self.apk("app-debug.apk")
        for cmd in (f"echo adb -s 100.64.0.10:5555 install -r {a}", f"grep -n 'adb install -r {a}' notes.md",
                    f"python3 - <<'EOF'\nprint('adb install -r {a}')\nEOF",
                    f"rg 'gradlew installDebug' .", f"cat > x.sh <<EOF\nadb install -r {a}\nEOF"):
            self.assertEqual(self.got(cmd), [], cmd)
        self.assertEqual(self.got(f"timeout 60 adb -s 100.64.0.10:5555 install -r {a}"), [(a, "100.64.0.10:5555")])
        self.assertEqual(self.got(f"if adb -s P install -r {a}; then echo ok; fi"), [(a, "P")])

    def test_a_cd_inside_a_subshell_stays_there(self):
        a = self.apk("Proj/app/build/outputs/apk/debug/app-debug.apk")
        cmd = (f"cd {self.home}; (cd Proj && ./gradlew assembleDebug) && "
               "adb -s 100.64.0.10:5555 install -r Proj/app/build/outputs/apk/debug/app-debug.apk")
        self.assertEqual(self.got(cmd), [(a, "100.64.0.10:5555")])
        cmd = f"(cd {self.home}/Proj && adb -s P install -r app/build/outputs/apk/debug/app-debug.apk)"
        self.assertEqual(self.got(cmd), [(a, "P")])

    def test_a_push_to_a_folder_then_pm_install(self):
        a = self.apk("x.apk")
        cmd = f"adb -s P push {a} /data/local/tmp/; adb -s P shell pm install -r /data/local/tmp/x.apk"
        self.assertEqual(self.got(cmd), [(a, "P")])

    def test_a_target_from_command_output_is_any_device(self):
        a = self.apk("x.apk")
        self.assertEqual(self.got(f'W=$(adb mdns services | head -1); adb -s "$W" install -r {a}'), [(a, "")])
        cmd = f"for d in $(adb devices | awk 'NR>1{{print $1}}'); do adb -s $d install -r {a}; done"
        self.assertEqual(self.got(cmd), [(a, "")])
        p = self.apk("P/wear/build/outputs/apk/debug/wear-debug.apk")
        cmd = "W=$(adb devices | grep 47191 | cut -f1); ANDROID_SERIAL=$W ./gradlew :wear:installDebug"
        self.assertEqual(self.got(cmd, f"{self.home}/P"), [(p, "")])

    def test_the_third_review_s_forms(self):
        a = self.apk("x.apk")
        P = "100.64.0.10:5555"
        cases = {
            f"export PATH=$PATH:~/sdk ANDROID_SERIAL={P} && adb install -r {a}": [(a, P)],
            f"r=$(adb -s {P} install -r {a} 2>&1 | tail -1); echo $r": [(a, P)],
            f"echo {P} | xargs -I{{}} adb -s {{}} install -r {a}": [(a, "")],
            f"ADB=$(which adb); \"$ADB\" -s {P} install -r {a}": [(a, P)],
            f"timeout -s KILL 60 adb -s {P} install -r {a}": [(a, P)],
            f"bash <<'EOF'\nadb -s {P} install -r {a}\nEOF": [(a, P)],
            f"cat notes <<EOF && adb -s {P} install -r {a}\nbody\nEOF": [(a, P)],
            f"bash -c 'adb -s X install -r {a}' && adb -s Y install -r {a}": [(a, "X"), (a, "Y")],
            f"a(){{ adb -s ${{S}} \"$@\"; }}; S={P}; a install -r {a}": [(a, P)],
            f"adb -s {P} install -r {a} & adb -s 100.64.0.10:5556 install -r {a}; wait": [(a, P), (a, "100.64.0.10:5556")],
            f"adb -e install -r {a}": [],
            f"env ANDROID_SERIAL=emulator-5560 adb install -r {a}": [],
            f"adb -s {P} install -r {a} 2>&1 | tail -1": [(a, P)],
            f"cat > /tmp/q.sh <<'EOF'\nadb -s {P} install -r {a}\nEOF\nbash /tmp/q.sh": [(a, P)],
            f"cat > /tmp/q.sh <<'EOF'\nadb -s {P} install -r {a}\nEOF\necho saved": [],
            f'f=$(adb -s {P} shell dumpsys window); case "$f" in *launcher*) adb -s {P} install -r {a} ;; esac': [(a, P)],
            f"source $S/h.sh; A install -r {a}": [(a, "")],
            f"E=$S/e; $E install -r {a}": [],  # nothing says it's adb
            f"pip install {a}": [],
            f"P={P}; perl -e 'alarm 200; exec @ARGV' adb -s $P install -r {a}": [(a, P)],  # perl's -e isn't adb's
            'bash -c "source $S/p.sh; \\"\\${{P[@]}}\\" shell x"; ' + f"adb -s {P} install -r {a}": [(a, P)],
            f"A=~/sdk/adb; E=$S/e.sh; $E install -r {a}": [(a, "")],
            f"adb -s {P} shell x && bash work/capture.sh install {a}": [(a, "")],
        }
        for cmd, want in cases.items():
            self.assertEqual(self.got(cmd), want, cmd)

    def test_gradle_task_forms(self):
        a = self.apk("Proj/app/build/outputs/apk/debug/app-debug.apk")
        w = self.apk("Proj/wear/build/outputs/apk/debug/wear-debug.apk")
        root = f"{self.home}/Proj"
        self.assertEqual(self.got("./gradlew wear:installDebug", root), [(w, "")])  # no leading colon
        self.assertEqual(self.got("./gradlew :app:uninstallDebug", root), [])
        self.assertEqual(self.got("./gradlew --project-dir=app installDebug", str(self.home)), [])  # app/app/…: none
        self.assertEqual(sorted(self.got(f"./gradlew --project-dir={root} installDebug")), sorted([(a, ""), (w, "")]))
        self.assertEqual(self.got(f"JAVA_HOME=/x ANDROID_SERIAL=emulator-5560 ./gradlew :wear:installDebug", root), [])

    def test_relative_path_after_cd(self):
        a = self.apk("Clip/app/build/outputs/apk/debug/app-debug.apk")
        cmd = f"cd {self.home}/Clip && adb install -r -d app/build/outputs/apk/debug/app-debug.apk"
        self.assertEqual(self.got(cmd, "/elsewhere"), [(a, "")])

    def test_variable_and_glob(self):
        a = self.apk("out/App-v1-Android.apk")
        self.assertEqual(self.got(f'apk={self.home}/out/App-v1-Android.apk; adb -s X install -r "$apk"'), [(a, "X")])
        self.assertEqual(self.got(f"adb install -r {self.home}/out/*.apk"), [(a, "")])

    def test_his_agents_indirect_forms(self):
        # the forms the review found in 1,085 of 3,065 real installs to his devices (2026-12-03)
        a = self.apk("app/build/outputs/apk/debug/app-debug.apk")
        rel = "app/build/outputs/apk/debug/app-debug.apk"
        here = str(self.home)
        cases = [
            f'A="adb -s 100.64.0.10:5555"; $A install -r {rel}',
            f'A="adb -s 100.64.0.10:5555"; ${{=A}} install -r {rel}',
            f'a(){{ adb -s 100.64.0.10:5555 "$@"; }}; a install -r {rel}',
            f'ADB=~/Library/Android/sdk/platform-tools/adb; S=100.64.0.10:5555; $ADB -s $S install -r {rel}',
            "bash -c " + shlex.quote(f'A="adb -s 100.64.0.10:5555"; cd {here} && $A install -r {rel}'),
            f'adb -s 100.64.0.10:5555 wait-for-device && adb -s 100.64.0.10:5555 install -r -g {rel} && echo ok',
            f'apk=$PWD/{rel}; adb -s 100.64.0.10:5555 install -r --dexopt-compiler-filter speed $apk | tail -1',
            f'D=100.64.0.10:5555; adb -s $D push {rel} /data/local/tmp/x.apk; adb -s $D shell "pm install -r '
            f'/data/local/tmp/x.apk; rm /data/local/tmp/x.apk"',
        ]
        for cmd in cases:
            self.assertEqual(self.got(cmd, here), [(a, "100.64.0.10:5555")], cmd)

    def test_a_loop_over_devices_installs_on_each(self):
        a = self.apk("x.apk")
        cmd = f"for D in 100.64.0.10:5555 100.64.0.11:37847; do adb -s $D install -r {a}; done"
        self.assertEqual(self.got(cmd), [(a, "100.64.0.10:5555"), (a, "100.64.0.11:37847")])
        self.assertEqual(self.got(f"adb -s $UNKNOWN install -r {a}"), [(a, "")])  # can't tell: any device
        b1, b2 = self.apk("chronoface/build/outputs/apk/debug/chronoface-debug.apk"), self.apk("matrixface/m.apk")
        cmd = (f"cd {self.home}; W=100.64.0.10:5556; for f in chrono; do adb -s $W install -r "
               "${f}face/build/outputs/apk/debug/${f}face-debug.apk | tail -1; done")
        self.assertEqual(self.got(cmd), [(b1, "100.64.0.10:5556")])
        self.assertEqual(self.got(f"adb install -r {self.home}/$(git rev-parse HEAD).apk"), [])  # can't be read

    def test_records_read_each_apk_once(self):
        a = self.apk("x.apk")
        with mock.patch.object(db, "apk_package", return_value="com.rohitvarma.x"):
            recs, unread = db.records_of([(f"adb -s P install -r {a}", "/x"), (f"adb -s P install -r {a}", "/x")], now=7)
        self.assertEqual((recs, unread), ([{"package": "com.rohitvarma.x", "target": "P", "at": 7}], []))
        recs, unread = db.records_of([(f"adb -s P install -r {self.home}/gone.apk", "/x")], now=9)
        self.assertEqual((recs, unread), ([], [{"apk": f"{self.home}/gone.apk", "target": "P", "at": 9}]))

    def test_the_fourth_review_s_forms(self):
        a, b = self.apk("app.apk"), self.apk("wear.apk")
        cases = {
            f"D=100.64.0.10:5555; adb -s $D install -r {a}; D=100.64.0.10:5556; adb -s $D install -r {b}":
                [(a, "100.64.0.10:5555"), (b, "100.64.0.10:5556")],  # a variable set twice: each install its own
            f"cat >> CASES.md <<'EOF'\n| install | `adb -s P install -r {a}` |\nEOF\ngit add CASES.md": [],
            f"cat > t4.py <<'EOF'\nCMD = 'adb -s P install -r {a}'\nEOF\npython3 t4.py": [],
            f"cat > /tmp/i.sh <<'EOF'\nadb -s P install -r {a}\nEOF\nchmod +x /tmp/i.sh && /tmp/i.sh": [(a, "P")],
            f"# don't forget the phone\nadb -s P install -r {a}": [(a, "P")],
            f"adb -s P \\\n  install -r {a}": [(a, "P")],
            f"time ( adb -s P install -r {a} )": [(a, "P")],
            f"pushd {self.home}/w >/dev/null; popd; adb -s P install -r app.apk": [(a, "P")],
            f"export ANDROID_SERIAL=P; unset ANDROID_SERIAL; adb install -r {a}": [(a, "")],
            f"$ADB -s P install -r {a}": [(a, "P")],  # ADB set in his environment
            f"cd {self.home}/w2 && adb -s P install -r \"$PWD/../app.apk\"": [(a, "P")],  # $PWD after the cd
            f"S=$(adb devices | sed -n 2p | cut -f1) adb -s P install -r {a}": [(a, "P")],
            f"JAVA_HOME=$(/usr/libexec/java_home -v 17) adb -s P install -r {a}": [(a, "P")],
            f"cd {self.home} && adb -s P install -r \"$(pwd)/app.apk\"": [(a, "P")],
            f"cd {self.home}; A=$(pwd)/app.apk\nadb -s P install -r $A | tail -1": [(a, "P")],
            f'cd {self.home}; APK="$(pwd)/app.apk"; adb -s P install -r "$APK"': [(a, "P")],
            f"cat > /tmp/j.sh <<EOF\nP='adb -s Q'\n\\$P install -r {a}\nEOF\nbash /tmp/j.sh": [(a, "Q")],
        }
        for cmd, want in cases.items():
            self.assertEqual(self.got(cmd, str(self.home)), want, cmd)

    def test_chatgpt_and_gemini_steps_arrive_wrapped_in_a_shell(self):
        a = self.apk("w/app-debug.apk")
        cmd = "/bin/zsh -lc " + shlex.quote(f"cd {self.home}/w && adb -s 100.64.0.10:5556 install -r app-debug.apk")
        self.assertEqual(self.got(cmd), [(a, "100.64.0.10:5556")])

    def test_install_multiple(self):
        a = self.apk("s/base.apk")
        b = self.apk("s/split_config.arm64.apk")
        self.assertEqual(self.got(f"adb install-multiple -r {a} {b}"), [(a, ""), (b, "")])

    def test_gradle_install_tasks_find_their_module_s_apk(self):
        a = self.apk("Proj/app/build/outputs/apk/debug/app-debug.apk")
        root = f"{self.home}/Proj"
        self.assertEqual(db.installs_in([("./gradlew :app:installDebug", root)]),
                         [{"apk": a, "variant": "Debug", "target": ""}])
        f = self.apk("Proj/app/build/outputs/apk/prod/release/app-prod-release.apk")
        self.assertEqual(self.got("./gradlew installProdRelease", root), [(f, "")])
        w = self.apk("Proj/wear/build/outputs/apk/debug/wear-debug.apk")  # newer than app's
        self.assertEqual(self.got("./gradlew :app:installDebug", root), [(a, "")])  # its module, not the newest
        self.assertEqual(self.got("./gradlew :wear:installDebug", root), [(w, "")])
        self.assertEqual(sorted(self.got(f"./gradlew -p {root} installDebug")), sorted([(a, ""), (w, "")]))  # each

    def test_instrumentation_test_installs_are_not_his_app(self):
        self.apk("Proj/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk")
        self.assertEqual(self.got("./gradlew installDebugAndroidTest", f"{self.home}/Proj"), [])

    def test_steps_that_install_nothing(self):
        for cmd in ("pip install requests", "npm install", "adb devices", "brew install ffmpeg",
                    "adb shell pm list packages", "adb shell pm install /data/local/tmp/x.apk",
                    "adb shell cmd package install-existing com.x", "pip install foo.apk"):
            self.assertEqual(self.got(cmd), [], cmd)

    def test_install_step_marker(self):
        self.assertTrue(agent.install_step("adb -s X install -r a.apk"))
        self.assertTrue(agent.install_step("./gradlew installDebug"))
        self.assertTrue(agent.install_step('A="adb -s X"; $A install -r a.apk'))
        self.assertTrue(agent.install_step("source ~/proj/tools/devices.sh; A install -r app-debug.apk"))
        self.assertTrue(agent.install_step(". ./env.sh && deploy install app-debug.apk"))
        self.assertFalse(agent.install_step("pip install x"))
        self.assertFalse(agent.install_step("ls"))


class Exceptions(Home):
    def test_keep_records_with_an_end_time_and_unkeep_drops_it(self):
        item = db.keep("watch", "com.rohitvarma.wallmuse", "+12h", "overnight battery test", devs=[PIXEL, WATCH], now=1000)
        self.assertEqual(item["hw"], WATCH["hw"])
        self.assertEqual(item["until"], 1000 + 12 * 3600)
        self.assertEqual(len(db.load_exceptions()), 1)
        db.keep("watch", "com.rohitvarma.wallmuse", "+2h", "shorter", devs=[PIXEL, WATCH], now=1000)  # replaces
        self.assertEqual([e["why"] for e in db.load_exceptions()], ["shorter"])
        self.assertTrue(db.unkeep("watch", "com.rohitvarma.wallmuse", devs=[PIXEL, WATCH]))
        self.assertEqual(db.load_exceptions(), [])
        self.assertFalse(db.unkeep("watch", "com.rohitvarma.wallmuse", devs=[PIXEL, WATCH]))

    def test_no_longer_than_a_week_no_reason_no_past_time(self):
        with self.assertRaises(ValueError):
            db.keep("phone", "p", "+8d", "a long one", devs=[PIXEL])
        with self.assertRaises(ValueError):
            db.keep("phone", "p", "+2h", "  ", devs=[PIXEL])
        with self.assertRaises(ValueError):
            db.keep("phone", "p", "2020-01-01 09:00", "old", devs=[PIXEL])
        with self.assertRaises(ValueError):
            db.keep("phone", "p", "tomorrowish", "bad time", devs=[PIXEL])
        self.assertEqual(db.load_exceptions(), [])

    def test_device_words(self):
        both = [PIXEL, WATCH]
        self.assertEqual(db.pick_device("phone", both)["hw"], PIXEL["hw"])  # not the watch "via the phone's relay"
        self.assertEqual(db.pick_device("pixel", both)["hw"], PIXEL["hw"])
        self.assertEqual(db.pick_device("watch", both)["hw"], WATCH["hw"])
        self.assertEqual(db.pick_device("100.64.0.10:5555", both)["hw"], PIXEL["hw"])
        self.assertEqual(db.pick_device(WATCH["ids"][1], both)["hw"], WATCH["hw"])  # its other adb id
        self.assertEqual(db.pick_device("0000ZPIXEL0001", both)["hw"], PIXEL["hw"])
        with self.assertRaises(ValueError):
            db.pick_device("tablet", both)
        tab = {**PIXEL, "id": "T", "ids": ["T"], "hw": "TAB", "label": "Pixel Tablet", "kind": "tablet"}
        with self.assertRaises(ValueError):
            db.pick_device("phone", [{**PIXEL, "hw": "S1"}, {**PIXEL, "id": "O", "ids": ["O"], "hw": "OPPO"}])
        self.assertEqual(db.pick_device("tablet", both + [tab])["hw"], "TAB")
        oppo = {**PIXEL, "id": "O", "ids": ["O"], "hw": "OPPO", "label": "Oppo"}
        self.assertEqual(db.pick_device("phone", [PIXEL, oppo])["hw"], PIXEL["hw"])  # his Pixel when others are on

    def test_until_forms(self):
        self.assertEqual(db.parse_until("+90m", now=0), 5400)
        self.assertEqual(db.parse_until("+2d", now=0), 172800)
        self.assertGreater(db.parse_until("2026-12-04 09:00"), 0)
        self.assertGreater(db.parse_until("2026-12-04T09:00"), 0)


class Check(Home):
    def test_left_kept_and_ended(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "a", "version": "1"}, {"package": "b", "version": "1"},
                                           {"package": "c", "version": "1"}]}})
        now = time.time()
        db.keep("phone", "b", "+3h", "overnight test", now=now)
        db.keep("phone", "c", "+1h", "short test", now=now - 7200)  # ended an hour ago
        res = db.check(now=now)
        self.assertEqual([b["package"] for b in res["left"]], ["a"])
        self.assertEqual([b["package"] for b in res["kept"]], ["b"])
        self.assertEqual([b["package"] for b in res["expired"]], ["c"])
        lines = db.report_lines(res)
        self.assertTrue(any("its exception ended" in x for x in lines))
        self.assertTrue(any(x.startswith("kept") and "overnight test" in x for x in lines))

    def test_an_exception_is_per_device(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "a", "version": "1"}]},
                   WATCH["hw"]: {"debug": [{"package": "a", "version": "1"}]}})
        db.keep("watch", "a", "+3h", "watch test")
        res = db.check()
        self.assertEqual([b["device"] for b in res["left"]], ["Pixel 11 Pro"])
        self.assertEqual([b["device"] for b in res["kept"]], ["Pixel Watch 3"])

    def test_a_whole_check_remembers_what_each_device_had(self):
        def fake_adb(args, timeout=15.0):
            return True, DUMP if args[-1] == "dumpsys package packages" else DEXOPT
        with mock.patch.object(db, "run_adb", fake_adb):
            db.check(devs=[WATCH], now=5000)
        last = json.loads((self.home / "state" / "last-scan.json").read_text())
        self.assertEqual(last[WATCH["hw"]]["debug"], ["com.rohitvarma.clipboard", "com.rohitvarma.clipboard.test"])
        self.assertEqual(last[WATCH["hw"]]["at"], 5000)

    def test_a_check_of_a_few_packages_updates_what_the_device_had(self):
        (self.home / "state").mkdir(parents=True)
        (self.home / "state" / "last-scan.json").write_text(json.dumps(
            {WATCH["hw"]: {"at": 1, "label": "Pixel Watch 3", "debug": ["com.rohitvarma.wallmuse", "com.x"]}}))
        clip = ("Packages:\n  Package [com.rohitvarma.glassynotes] (1):\n    versionName=0.3.2-dev\n"
                "    pkgFlags=[ DEBUGGABLE HAS_CODE ]\n")
        wm = "Packages:\n  Package [com.rohitvarma.wallmuse] (2):\n    versionName=0.15\n    pkgFlags=[ HAS_CODE ]\n"

        def fake_adb(args, timeout=15.0):
            return True, f"{db.MARK}com.rohitvarma.glassynotes\n{clip}{db.MARK}com.rohitvarma.wallmuse\n{wm}"
        with mock.patch.object(db, "run_adb", fake_adb):
            db.check(only={"com.rohitvarma.glassynotes", "com.rohitvarma.wallmuse"}, devs=[WATCH], now=50)
        last = json.loads((self.home / "state" / "last-scan.json").read_text())
        self.assertEqual(last[WATCH["hw"]]["debug"], ["com.rohitvarma.glassynotes", "com.x"])  # wallmuse now release
        self.assertEqual(last[WATCH["hw"]]["at"], 50)  # when it was last seen

    def test_cli_exit_codes(self):
        self.fake({})
        with mock.patch("sys.stdout"):
            self.assertEqual(db.main(["check"]), 0)
        self.fake({PIXEL["hw"]: {"debug": [{"package": "a", "version": "1"}]}})
        with mock.patch("sys.stdout"):
            self.assertEqual(db.main(["check"]), 1)
            with mock.patch("sys.stderr"):
                self.assertEqual(db.main(["keep", "phone", "a", "--until", "+30d", "--why", "x"]), 2)


class Reminder(Home):
    def test_lists_every_debug_build_kept_ones_too(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]},
                   WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.wallmuse", "version": "1"}]}})
        db.keep("watch", "com.rohitvarma.wallmuse", "+5h", "overnight drift test")
        title, lines = db.reminder_text(db.check())
        self.assertEqual(title, "2 debug builds still on your devices")
        self.assertIn("Pixel 11 Pro: clipboard", lines)
        self.assertTrue(any(x.startswith("Pixel Watch 3: wallmuse kept until") and "overnight drift test" in x
                            for x in lines))

    def test_nothing_left_nothing_sent(self):
        self.fake({}, devs=(PIXEL,))
        with mock.patch.object(db, "run_adb") as adb, mock.patch.object(db, "post_on_mac") as mac:
            r = db.remind()
        self.assertEqual((r["title"], r["sent"]), ("", ""))
        adb.assert_not_called()
        mac.assert_not_called()
        self.assertIn("sent=nothing", (self.home / "state" / "remind.log").read_text())

    def test_posts_on_the_phone_quoted_for_its_shell(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(PIXEL,))
        sent = []
        with mock.patch.object(db, "run_adb", lambda args, timeout=15.0: (sent.append(args), (True, ""))[1]):
            r = db.remind()
        self.assertEqual(r["sent"], "phone")
        args = sent[0]
        self.assertEqual(args[:3], ["-s", "100.64.0.10:5555", "shell"])
        words = shlex.split(args[3])
        self.assertEqual(words[:5], ["cmd", "notification", "post", "-S", "bigtext"])
        self.assertIn("1 debug build still on your devices", words)
        self.assertEqual(words[-2:], ["debug-builds", "Pixel 11 Pro: clipboard"])

    def test_the_watch_not_connected_is_still_named_with_what_it_had(self):
        # the Alarmy case: the watch is off the network at 10:00
        (self.home / "state").mkdir(parents=True)
        (self.home / "state" / "last-scan.json").write_text(json.dumps(
            {WATCH["hw"]: {"at": time.time() - 3600, "label": "Pixel Watch 3", "debug": ["com.rohitvarma.wallmuse"]}}))
        self.fake({PIXEL["hw"]: {"debug": []}}, devs=(PIXEL,))
        with mock.patch.object(db, "post_on_phone", return_value=True) as post:
            r = db.remind()
        self.assertEqual(r["sent"], "phone")
        self.assertEqual(r["title"], "Debug builds may still be on a device not connected")
        self.assertTrue(any(x.startswith("Pixel Watch 3 (not connected): at its last check") and "wallmuse" in x
                            for x in r["lines"]))
        post.assert_called_once()

    def test_an_exception_on_a_device_not_connected_is_named(self):
        self.fake({}, devs=(PIXEL, WATCH))
        db.keep("watch", "com.rohitvarma.wallmuse", "+1h", "drift test", now=time.time() - 7200)  # ended
        self.fake({PIXEL["hw"]: {"debug": []}}, devs=(PIXEL,))
        with mock.patch.object(db, "post_on_phone", return_value=True):
            r = db.remind()
        self.assertTrue(any("wallmuse kept until (ENDED)" in x for x in r["lines"]))

    def test_only_his_pixel_gets_it_never_another_phone(self):
        oppo = {"id": "100.64.0.11:37847", "ids": ["100.64.0.11:37847"], "hw": "OPPO1", "label": "Oppo",
                "model": "CPH2797", "kind": "phone"}
        self.fake({"OPPO1": {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(oppo,))
        with mock.patch.object(db, "post_on_mac", return_value=True) as mac, \
                mock.patch.object(db, "post_on_phone", return_value=True) as phone:
            r = db.remind()
        self.assertEqual(r["sent"], "mac")
        phone.assert_not_called()
        mac.assert_called_once()

    def test_a_device_that_didnt_answer_is_named_once_by_its_serial(self):
        (self.home / "state").mkdir(parents=True)
        (self.home / "state" / "last-scan.json").write_text(json.dumps(
            {"OPPO1": {"at": 1, "label": "Oppo", "debug": ["com.rohitvarma.clipboard"]}}))
        oppo = {"id": "100.64.0.11:37847", "ids": ["100.64.0.11:37847"], "hw": "OPPO1", "label": "CPH2797",
                "model": "CPH2797", "kind": "phone"}
        self.fake({"OPPO1": {"ok": False}, PIXEL["hw"]: {"debug": []}}, devs=(PIXEL, oppo))
        with mock.patch.object(db, "post_on_phone", return_value=True):
            r = db.remind()
        self.assertEqual(sum("Oppo" in x or "CPH2797" in x for x in r["lines"]), 1)

    def test_a_device_that_didnt_answer_is_named_once(self):
        (self.home / "state").mkdir(parents=True)
        (self.home / "state" / "last-scan.json").write_text(json.dumps(
            {WATCH["hw"]: {"at": 1, "label": "Pixel Watch 3", "debug": ["com.rohitvarma.wallmuse"]}}))
        self.fake({WATCH["hw"]: {"ok": False}, PIXEL["hw"]: {"debug": []}}, devs=(PIXEL, WATCH))
        with mock.patch.object(db, "post_on_phone", return_value=True):
            r = db.remind()
        self.assertEqual([a["status"] for a in r["check"]["away"]], ["didn't answer"])
        self.assertTrue(any(x.startswith("Pixel Watch 3 (didn't answer): at its last check") and "wallmuse" in x
                            for x in r["lines"]))  # what it had, said once
        self.assertFalse(any("not connected" in x or x.startswith("didn't answer:") for x in r["lines"]))

    def test_phone_unreachable_the_mac_says_it(self):
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.wallmuse", "version": "1"}]}}, devs=(WATCH,))
        with mock.patch.object(db, "post_on_mac", return_value=True) as mac:
            r = db.remind()
        self.assertEqual(r["sent"], "mac")
        mac.assert_called_once()

    def test_no_device_at_all_the_mac_says_so(self):
        self.fake({}, devs=())
        with mock.patch.object(db, "post_on_mac", return_value=True) as mac:
            r = db.remind()
        self.assertEqual((r["title"], r["sent"]), ("Couldn't reach your Pixel to check for debug builds", "mac"))
        mac.assert_called_once()

    def test_reminder_connects_his_pixel_and_known_devices_first(self):
        (self.home / "state").mkdir(parents=True)
        (self.home / "state" / "last-scan.json").write_text(json.dumps(
            {WATCH["hw"]: {"at": 1, "label": "Pixel Watch 3", "debug": ["com.rohitvarma.wallmuse"]}}))
        self.device_list({"100.64.0.10:5556": {"hw": WATCH["hw"], "model": "Pixel Watch 3", "kind": "watch",
                                                "addr": "100.64.0.10:5556"}})
        calls = []

        def fake_adb(args, timeout=15.0):
            calls.append(args)
            return True, "List of devices attached\n" if args == ["devices"] else ""
        with mock.patch.object(db, "run_adb", fake_adb), mock.patch.object(db, "post_on_mac", return_value=True):
            db.remind()
        connects = [a[1] for a in calls if a[0] == "connect"]
        self.assertEqual(connects, ["100.64.0.10:5555", "100.64.0.10:5556"])
        self.assertNotIn("kill-server", json.dumps(calls))

    def test_a_device_not_checked_is_said(self):
        self.fake({WATCH["hw"]: {"ok": False}}, devs=(PIXEL, WATCH))
        with mock.patch.object(db, "run_adb", return_value=(True, "")):
            r = db.remind()
        self.assertEqual(r["title"], "Debug-build check couldn't reach a device")
        self.assertIn("didn't answer: Pixel Watch 3", r["lines"])


class StopHook(Home):
    def transcript(self, commands, path=None):
        f = Path(path) if path else self.home / "s1.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a") as fh:
            for cmd in commands:
                fh.write(json.dumps({"type": "assistant", "cwd": str(self.home), "message": {"content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}) + "\n")
        return str(f)

    def stdin(self, path, active=False):
        return json.dumps({"session_id": "s1", "transcript_path": path, "stop_hook_active": active})

    def setUp(self):
        super().setUp()
        self.apk = self.home / "app-debug.apk"
        self.apk.write_bytes(b"apk")
        self.pkg = mock.patch.object(db, "apk_package", lambda p, cache=None: "com.rohitvarma.clipboard"
                                     if p.endswith(".apk") else "")
        db.EMULATOR_IDS.clear()
        self.pkg.start()
        self.addCleanup(self.pkg.stop)

    def test_no_install_no_device_lookup(self):
        path = self.transcript(["ls", "./gradlew test"])
        with mock.patch.object(db, "devices") as devs:
            self.assertIsNone(db.stop_hook(self.stdin(path)))
        devs.assert_not_called()

    def test_a_debug_build_it_installed_blocks_once(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "0.5.43-dev"},
                                           {"package": "com.other.app", "version": "1"}]}})
        path = self.transcript([f"adb -s 100.64.0.10:5555 install -r {self.apk}"])
        out = db.stop_hook(self.stdin(path))
        self.assertEqual(out["decision"], "block")
        self.assertIn("com.rohitvarma.clipboard 0.5.43-dev", out["reason"])
        self.assertNotIn("com.other.app", out["reason"])  # never another chat's app
        self.assertIn("keep <adb id> <package>", out["reason"])
        self.assertIsNone(db.stop_hook(self.stdin(path, active=True)))  # sent back already: it may finish

    def test_only_the_device_it_installed_to(self):
        # phone and watch apps share a package (GlassyNotes, Alarmy): a phone install isn't blamed for the watch copy
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "0.3.2-dev"}]},
                   PIXEL["hw"]: {"debug": []}})
        path = self.transcript([f"adb -s 100.64.0.10:5555 install -r {self.apk}"])
        self.assertIsNone(db.stop_hook(self.stdin(path)))
        path2 = self.transcript([f"adb -s emulator-5554 install -r {self.apk}"], self.home / "s2.jsonl")
        self.assertIsNone(db.stop_hook(json.dumps({"session_id": "s2", "transcript_path": path2})))

    def test_an_install_is_looked_up_once(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        path = self.transcript([f"adb install -r {self.apk}"])
        self.assertIsNotNone(db.stop_hook(self.stdin(path)))
        self.transcript(["echo told Rohit there is no release build"])
        with mock.patch.object(db, "devices") as devs:
            self.assertIsNone(db.stop_hook(self.stdin(path)))  # his next message's stop: not again, no lookup
        devs.assert_not_called()
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "2"}]}})
        self.transcript(["echo another turn"])
        self.assertIsNone(db.stop_hook(self.stdin(path)))  # another chat's newer debug build: never blamed on it
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.transcript([f"adb install -r {self.apk}"])
        self.assertIsNotNone(db.stop_hook(self.stdin(path)))  # it installs the same debug build again: told again

    def test_a_chat_s_first_look_counts_its_current_turn_only(self):
        # an old chat resumed after the hook went live isn't blamed for old installs; a new chat's first turn counts
        f = self.home / "old.jsonl"
        rows = [
            {"type": "user", "timestamp": "2026-11-01T09:59:00Z", "message": {"content": "install it"}},
            {"type": "assistant", "timestamp": "2026-11-01T10:00:00Z", "cwd": str(self.home), "message": {"content": [
                {"type": "tool_use", "id": "a1", "name": "Bash",
                 "input": {"command": f"adb -s 100.64.0.10:5555 install -r {self.apk}"}}]}},
            {"type": "user", "timestamp": "2026-11-01T10:00:05Z", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "a1", "content": "Success"}]}},
            {"type": "assistant", "timestamp": "2026-11-01T10:00:09Z", "message": {"stop_reason": "end_turn",
                                                                                 "content": [{"type": "text", "text": "done"}]}},
            {"type": "user", "timestamp": "2026-12-04T09:00:00Z", "message": {"content": "what's the weather"}},
            {"type": "assistant", "timestamp": "2026-12-04T09:00:05Z", "cwd": str(self.home), "message": {"content": [
                {"type": "text", "text": "sunny"}]}},
        ]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.assertIsNone(db.stop_hook(json.dumps({"session_id": "old", "transcript_path": str(f)})))
        g = self.home / "new.jsonl"
        g.write_text("\n".join(json.dumps(r) for r in rows[:3]) + "\n")  # a new chat: this is its turn
        self.assertIsNotNone(db.stop_hook(json.dumps({"session_id": "new", "transcript_path": str(g)})))

    def test_any_device_install_stays_open_while_a_device_didnt_answer(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]},
                   WATCH["hw"]: {"ok": False}})
        path = self.transcript([f"adb install -r {self.apk}"])
        self.assertIsNotNone(db.stop_hook(self.stdin(path)))  # the Pixel's debug build: told
        state = json.loads((self.home / "state" / "hook-state" / "s1.json").read_text())
        self.assertEqual([r["looked"] for r in state["open"]], [[PIXEL["hw"]]])  # still open for the watch only
        self.transcript(["echo next turn"])
        self.assertIsNone(db.stop_hook(self.stdin(path)))  # the Pixel isn't looked at again, nor blamed again

    def test_an_install_stays_pinned_to_where_it_went(self):
        # it went to the Pixel (the only device then); at the stop only the watch is there: not closed, not blamed
        path = self.transcript([f"adb install -r {self.apk}"])
        self.fake({PIXEL["hw"]: {"debug": []}}, devs=(PIXEL,))
        recs, _ = db.records_of([(f"adb install -r {self.apk}", "/x")])
        db.pin(recs, db.connected_now())
        self.assertEqual(recs[0]["hws"], [PIXEL["hw"]])
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(WATCH,))
        res, open_ = db.look_up(recs)
        self.assertEqual((res["left"], [r["hws"] for r in open_]), ([], [[PIXEL["hw"]]]))

    def test_pinning_reads_the_device_s_own_serial(self):
        # real run 2026-12-03: `adb get-serialno` gave "100.64.0.10:5555" back, which matched nothing later
        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, "List of devices attached\n100.64.0.10:5555\tdevice\n127.0.0.1:5585\tdevice\n"
            if args[1] == "127.0.0.1:5585":
                return True, "EMULATOR1\nsdk\n\n1\nranchu\n"
            self.assertEqual(args[2:], ["shell", db.PROPS])
            return True, "0000ZPIXEL0001\nPixel 11 Pro\n\n\ngrizzly\nnosdcard\n"
        with mock.patch.object(db, "run_adb", fake_adb):
            self.assertEqual(db.connected_now(), {"100.64.0.10:5555": "0000ZPIXEL0001", "127.0.0.1:5585": ""})

    def test_an_install_with_no_target_while_only_an_emulator_was_there_is_let_go(self):
        recs = [{"package": "com.rohitvarma.alarmy", "target": "", "at": 1}]
        self.assertEqual(db.pin(recs, {"emulator-5554": ""}), [])
        recs = [{"package": "com.rohitvarma.alarmy", "target": "emulator-5554", "at": 1}]
        self.assertEqual(db.pin(recs, {"emulator-5554": ""}), [])
        recs = [{"package": "com.rohitvarma.alarmy", "target": "", "at": 1}]
        self.assertEqual(db.pin(recs, {})[0]["hws"], None)  # nothing at all: any device later

    def test_one_readable_and_one_unreadable_apk_in_a_command(self):
        # the readable one is looked up once; only the unreadable one is tried again
        self.pkg.stop()
        self.pkg = mock.patch.object(db, "apk_package", lambda p, cache=None: "com.rohitvarma.clipboard"
                                     if os.path.exists(p) else "")
        self.pkg.start()
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]},
                   WATCH["hw"]: {"debug": []}})
        path = self.transcript([f"adb -s 100.64.0.10:5555 install -r {self.apk} && "
                                f"adb -s 100.64.0.10:5556 install -r {self.home}/typo.apk"])
        self.assertIsNotNone(db.stop_hook(self.stdin(path)))
        for _ in range(2):
            self.transcript(["echo next turn"])
            self.assertIsNone(db.stop_hook(self.stdin(path)))
        state = json.loads((self.home / "state" / "hook-state" / "s1.json").read_text())
        self.assertEqual([u["apk"] for u in state["unread"]], [f"{self.home}/typo.apk"])

    def test_a_gradle_install_not_built_yet_is_tried_at_a_later_stop(self):
        self.pkg.stop()
        self.pkg = mock.patch.object(db, "apk_package", lambda p, cache=None: "com.rohitvarma.clipboard"
                                     if os.path.exists(p) else "")
        self.pkg.start()
        proj = self.home / "Proj"
        proj.mkdir()
        f = self.home / "g.jsonl"
        f.write_text(json.dumps({"type": "assistant", "cwd": str(proj), "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "./gradlew clean :app:installDebug"}}]}}) + "\n")
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(PIXEL,))
        stdin = json.dumps({"session_id": "g", "transcript_path": str(f)})
        self.assertIsNone(db.stop_hook(stdin))  # nothing built yet
        apk = proj / "app/build/outputs/apk/debug/app-debug.apk"
        apk.parent.mkdir(parents=True)
        apk.write_bytes(b"x")
        self.assertIsNotNone(db.stop_hook(stdin))

    def test_a_device_slow_to_answer_is_still_where_it_may_have_gone(self):
        mdns = "adb-00000WATCH0001-guCEX7._adb-tls-connect._tcp"

        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, f"List of devices attached\n100.64.0.10:5555\tdevice\n{mdns}\tdevice\n"
            if args[1] == mdns:
                return False, ""  # asleep
            return True, "0000ZPIXEL0001\nPixel 11 Pro\n\n\ngrizzly\nnosdcard\n"
        with mock.patch.object(db, "run_adb", fake_adb):
            conn = db.connected_now()
        self.assertEqual(conn, {"100.64.0.10:5555": "0000ZPIXEL0001", mdns: "00000WATCH0001"})
        recs = db.pin([{"package": "p", "target": "", "at": 1}], conn)
        self.assertEqual(recs[0]["hws"], ["00000WATCH0001", "0000ZPIXEL0001"])

    def test_a_late_found_install_to_an_emulator_only_is_let_go(self):
        def emu_only(args, timeout=15.0):
            return (True, "List of devices attached\nemulator-5554\tdevice\n") if args == ["devices"] else (False, "")
        with mock.patch.object(db, "run_adb", emu_only):  # the step ends with only an emulator there: let go then
            agent.note_install("chatL", "./gradlew installDebug", str(self.home / "P"))
        self.assertFalse(agent.has_pending_installs("chatL"))
        agent.note_install("chatL", "./gradlew installDebug", str(self.home / "P"))  # nothing answered: kept, unbuilt
        self.assertTrue(agent.has_pending_installs("chatL"))
        db.pending_take("chatL")
        # found only at the job's end (pinned then): an emulator-only list lets it go too
        db._pending_put("chatL", [{"unread": {"gradle": [str(self.home / "P"), "", "Debug"], "target": "", "at": time.time()}}])
        apk = self.home / "P/app/build/outputs/apk/debug/app-debug.apk"
        apk.parent.mkdir(parents=True)
        apk.write_bytes(b"x")

        def fake_adb(args, timeout=15.0):
            if args == ["devices"]:
                return True, "List of devices attached\nemulator-5554\tdevice\n"
            return False, ""
        with mock.patch.object(db, "run_adb", fake_adb), mock.patch.object(db, "apk_package", return_value="com.x"):
            got = db.check_pending("chatL")
        self.assertEqual((got["note"], got["open"]), ("", []))
        self.assertFalse(db.has_pending("chatL"))

    def test_a_bare_gradle_install_found_later_counts_every_module(self):
        root = self.home / "M"
        for mod in ("app", "wear"):
            a = root / mod / "build/outputs/apk/debug" / f"{mod}-debug.apk"
            a.parent.mkdir(parents=True)
            a.write_bytes(b"x")
        with mock.patch.object(db, "apk_package", side_effect=lambda p, cache=None: "com.x." + Path(p).parent.parent.parent.parent.parent.name):
            recs, unread = db.records_of([], now=5, unread=[{"gradle": [str(root), "", "Debug"], "target": "", "at": 5}])
        self.assertEqual(sorted(r["package"] for r in recs), ["com.x.app", "com.x.wear"])

    def test_a_loopback_forward_is_pinned_while_it_s_there(self):
        recs = [{"package": "com.rohitvarma.clipboard", "target": "127.0.0.1:5999", "at": time.time()}]
        db.pin(recs, {"127.0.0.1:5999": WATCH["hw"]})
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(WATCH,))
        res, open_ = db.look_up(recs)  # the forward is gone; the watch is listed by its relay
        self.assertEqual([b["device"] for b in res["left"]], ["Pixel Watch 3"])

    def test_an_apk_gone_by_the_stop_is_tried_again(self):
        self.pkg.stop()
        self.pkg = mock.patch.object(db, "apk_package", lambda p, cache=None: "com.rohitvarma.clipboard"
                                     if os.path.exists(p) else "")
        self.pkg.start()
        gone = self.home / "gone.apk"
        path = self.transcript([f"adb -s 100.64.0.10:5555 install -r {gone}"])
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.assertIsNone(db.stop_hook(self.stdin(path)))
        state = json.loads((self.home / "state" / "hook-state" / "s1.json").read_text())
        self.assertEqual(len(state["unread"]), 1)
        gone.write_bytes(b"apk")  # (rebuilt, or the cache has it)
        self.assertIsNotNone(db.stop_hook(self.stdin(path)))

    def test_a_failed_or_refused_install_step_isn_t_counted(self):
        f = self.home / "fail.jsonl"
        rows = [
            {"type": "assistant", "cwd": str(self.home), "message": {"content": [{"type": "tool_use", "id": "t1",
             "name": "Bash", "input": {"command": f"adb -s 100.64.0.10:5555 install -r {self.apk}"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
             "content": "Exit code 1\nFailure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]"}]}},
        ]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.assertIsNone(db.stop_hook(json.dumps({"session_id": "f1", "transcript_path": str(f)})))
        rows[0]["message"]["content"][0]["id"] = "t2"
        rows[1]["message"]["content"][0].update(tool_use_id="t2",
                                                content="Exit code 1\nPerforming Streamed Install\nSuccess\n0")
        with open(f, "a") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
        self.assertIsNotNone(db.stop_hook(json.dumps({"session_id": "f1", "transcript_path": str(f)})))

    def test_a_resumed_chat_s_replayed_steps_aren_t_new_installs(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        f = self.home / "r.jsonl"
        step = {"type": "tool_use", "id": "tu1", "name": "Bash",
                "input": {"command": f"adb -s 100.64.0.10:5555 install -r {self.apk}"}}
        done = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "Success"}]}}
        f.write_text(json.dumps({"type": "assistant", "cwd": str(self.home), "message": {"content": [step]}}) + "\n"
                     + json.dumps(done) + "\n")
        stdin = json.dumps({"session_id": "r", "transcript_path": str(f)})
        self.assertIsNotNone(db.stop_hook(stdin))
        with open(f, "a") as fh:  # the next day: a replay of the old request, then the same step id again
            fh.write(json.dumps({"type": "api-request-blob", "message": {"content": [step]}}) + "\n")
            fh.write(json.dumps({"type": "assistant", "cwd": str(self.home), "message": {"content": [step]}}) + "\n")
        self.assertIsNone(db.stop_hook(stdin))

    def test_mid_turn_notes_and_messages_don_t_start_a_turn(self):
        f = self.home / "mid.jsonl"
        rows = [
            {"type": "user", "timestamp": "2026-12-04T09:00:00Z", "message": {"content": "build and install"}},
            {"type": "assistant", "timestamp": "2026-12-04T09:01:00Z", "cwd": str(self.home), "message": {"content": [
                {"type": "tool_use", "id": "m1", "name": "Bash",
                 "input": {"command": f"adb -s 100.64.0.10:5555 install -r {self.apk}"}}]}},
            {"type": "user", "timestamp": "2026-12-04T09:01:05Z", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "m1", "content": "Success"}]}},
            {"type": "user", "isMeta": True, "timestamp": "2026-12-04T09:02:00Z",
             "message": {"content": [{"type": "text", "text": "[Image: original 1080x2400, displayed at 540x1200]"}]}},
            {"type": "user", "timestamp": "2026-12-04T09:03:00Z", "message": {"content": "also check the watch"}},
            {"type": "user", "timestamp": "2026-12-04T09:03:30Z", "message": {"content": "[Request interrupted by user]"}},
            {"type": "assistant", "timestamp": "2026-12-04T09:04:00Z", "message": {"stop_reason": "end_turn",
                                                                                 "content": [{"type": "text", "text": "done"}]}},
        ]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        self.assertEqual(db.turn_start(str(f)), db._stamp(rows[0]))
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.assertIsNotNone(db.stop_hook(json.dumps({"session_id": "mid", "transcript_path": str(f)})))
        with open(f, "a") as fh:  # the next turn
            fh.write(json.dumps({"type": "user", "timestamp": "2026-12-04T10:00:00Z", "message": {"content": "thanks"}}) + "\n")
        self.assertEqual(db.turn_start(str(f)), db._stamp({"timestamp": "2026-12-04T10:00:00Z"}))

    def test_a_background_install_moved_by_a_timeout_waits_too(self):
        f = self.home / "mv.jsonl"
        rows = [{"type": "assistant", "cwd": str(self.home), "message": {"content": [
                    {"type": "tool_use", "id": "v1", "name": "Bash", "input": {
                        "command": f"./build.sh && adb -s 100.64.0.10:5555 install -r {self.apk}"}}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "v1", "content":
                    "Command did not complete within its 600s timeout and was moved to the background (ID: q1)"}]}}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        self.fake({PIXEL["hw"]: {"debug": []}})
        stdin = json.dumps({"session_id": "mv", "transcript_path": str(f)})
        self.assertIsNone(db.stop_hook(stdin))
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        with open(f, "a") as fh:  # its end, as Claude Code records it while Claude works: a queue-operation
            fh.write(json.dumps({"type": "queue-operation", "operation": "enqueue", "content":
                                 "<task-notification>\n<task-id>q1</task-id>\n<tool-use-id>v1</tool-use-id>\n"
                                 "<status>completed</status>\n</task-notification>"}) + "\n")
        self.assertIsNotNone(db.stop_hook(stdin))

    def test_a_background_install_with_no_word_of_its_end_is_looked_up_after_a_while(self):
        state = {"waiting": {"z1": [f"adb -s 100.64.0.10:5555 install -r {self.apk}", str(self.home), time.time() - 3 * 3600]}}
        cmds, _ = db._read_commands(str(self.home / "none.jsonl"), 0, waiting=state["waiting"])
        self.assertEqual(cmds, [])  # (a missing file reads nothing)
        f = self.home / "z.jsonl"
        f.write_text("")
        cmds, _ = db._read_commands(str(f), 0, waiting=state["waiting"])
        self.assertEqual(len(cmds), 1)
        self.assertEqual(state["waiting"], {})

    def test_a_background_install_is_looked_at_once_it_has_ended(self):
        self.fake({PIXEL["hw"]: {"debug": []}})
        f = self.home / "bg.jsonl"
        rows = [{"type": "assistant", "sessionId": "bg", "cwd": str(self.home), "message": {"content": [
                    {"type": "tool_use", "id": "b1", "name": "Bash", "input": {
                        "command": f"until true; do sleep 5; done; adb -s 100.64.0.10:5555 install -r {self.apk}",
                        "run_in_background": True}}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b1",
                                                          "content": "Command running in background with ID: x"}]}}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        stdin = json.dumps({"session_id": "bg", "transcript_path": str(f)})
        self.assertIsNone(db.stop_hook(stdin))  # still waiting: nothing looked at yet
        state = json.loads((self.home / "state" / "hook-state" / "bg.json").read_text())
        self.assertEqual(list(state["waiting"]), ["b1"])
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        with open(f, "a") as fh:  # it installed, then its notification came
            fh.write(json.dumps({"type": "user", "message": {"content": "<task-notification>\n<task-id>x</task-id>\n"
                                 "<tool-use-id>b1</tool-use-id>\n<status>completed</status>\n</task-notification>"}}) + "\n")
        self.assertIsNotNone(db.stop_hook(stdin))

    def test_a_resumed_chat_s_copied_history_isn_t_new(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        f = self.home / "NEW.jsonl"
        f.write_text(json.dumps({"type": "assistant", "sessionId": "OLD", "cwd": str(self.home), "message": {
            "content": [{"type": "tool_use", "id": "o1", "name": "Bash", "input": {
                "command": f"adb -s 100.64.0.10:5555 install -r {self.apk}"}}]}}) + "\n")
        self.assertIsNone(db.stop_hook(json.dumps({"session_id": "NEW", "transcript_path": str(f)})))

    def test_a_slow_watch_pinned_by_its_address_is_found_later(self):
        recs = [{"package": "com.rohitvarma.clipboard", "target": "127.0.0.1:5999", "at": time.time(),
                 "hws": ["127.0.0.1:5999"]}]  # it didn't answer in time when pinned
        watch = {**WATCH, "ids": ["127.0.0.1:5999", "100.64.0.10:5556"]}
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(watch,))
        res, open_ = db.look_up(recs)
        self.assertEqual(([b["device"] for b in res["left"]], open_), (["Pixel Watch 3"], []))
        self.assertEqual(recs[0]["hws"], [WATCH["hw"]])  # remembered by its serial from now on

    def test_a_device_not_connected_keeps_the_install_for_a_later_stop(self):
        self.fake({PIXEL["hw"]: {"debug": []}}, devs=(PIXEL,))
        path = self.transcript([f"adb -s 100.64.0.10:5556 install -r {self.apk}"])
        self.assertIsNone(db.stop_hook(self.stdin(path)))
        state = json.loads((self.home / "state" / "hook-state" / "s1.json").read_text())
        self.assertEqual([r["target"] for r in state["open"]], ["100.64.0.10:5556"])
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.assertIn("Pixel Watch 3", db.stop_hook(self.stdin(path))["reason"])  # the watch is back

    def test_an_install_through_another_of_the_device_s_ids(self):
        watch = {**WATCH, "ids": ["100.64.0.10:5556"]}  # listed only through the relay now
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(watch,))
        path = self.transcript([f"adb -s adb-00000WATCH0001-guCEX7._adb-tls-connect._tcp install -r {self.apk}"])
        self.assertIn("Pixel Watch 3", db.stop_hook(self.stdin(path))["reason"])
        self.device_list({"192.168.50.117:5555": {"hw": PIXEL["hw"], "model": "Pixel 11 Pro", "kind": "phone",
                                                  "addr": "192.168.50.117:5555"}})
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}}, devs=(PIXEL,))
        path2 = self.transcript([f"adb -s 192.168.50.117:5555 install -r {self.apk}"], self.home / "s2.jsonl")
        out = db.stop_hook(json.dumps({"session_id": "s2", "transcript_path": path2}))
        self.assertIn("Pixel 11 Pro", out["reason"])  # its home Wi-Fi address, listed now by Tailscale

    def test_installs_by_its_subagents_count(self):
        main = self.transcript(["echo hi"])
        self.transcript([f"adb -s 100.64.0.10:5556 install -r {self.apk}"],
                        self.home / "s1" / "subagents" / "agent-1.jsonl")
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        out = db.stop_hook(self.stdin(main))
        self.assertIn("Pixel Watch 3", out["reason"])

    def test_release_build_back_or_exception_recorded_lets_it_finish(self):
        path = self.transcript([f"adb install -r {self.apk}"])
        self.fake({PIXEL["hw"]: {"debug": []}})
        self.assertIsNone(db.stop_hook(self.stdin(path)))
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        db.keep("phone", "com.rohitvarma.clipboard", "+8h", "overnight test")
        self.assertIsNone(db.stop_hook(self.stdin(path)))

    def test_uncompiled_release_build_it_installed(self):
        self.fake({PIXEL["hw"]: {"uncompiled": [{"package": "com.rohitvarma.clipboard", "version": "1",
                                                 "status": "verify"}]}})
        path = self.transcript([f"adb install -r {self.apk}"])
        out = db.stop_hook(self.stdin(path))
        self.assertIn("cmd package compile -m speed -f com.rohitvarma.clipboard", out["reason"])

    def test_a_rewritten_transcript_is_read_again(self):
        self.fake({PIXEL["hw"]: {"debug": []}})
        path = self.transcript(["echo " + "x" * 5000])
        db.stop_hook(self.stdin(path))
        Path(path).write_text("")
        self.transcript([f"adb install -r {self.apk}"])
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        self.assertIsNotNone(db.stop_hook(self.stdin(path)))

    def test_bad_input_never_breaks_the_chat(self):
        self.assertIsNone(db.stop_hook("not json"))
        self.assertIsNone(db.stop_hook(json.dumps({"transcript_path": str(self.home / "missing.jsonl")})))
        with mock.patch("sys.stdin") as stdin, mock.patch.object(db, "stop_hook", side_effect=RuntimeError):
            stdin.read.return_value = "{}"
            self.assertEqual(db.main(["stop-hook"]), 0)


class AiNote(Home):
    def test_nothing_installed_nothing_said(self):
        self.assertFalse(agent.has_pending_installs("chat1"))
        self.assertEqual(agent.debug_builds_note("chat1"), ("", "", ""))

    def test_a_debug_build_left_gives_the_note_and_the_chat_line(self):
        self.fake({PIXEL["hw"]: {"debug": [{"package": "com.rohitvarma.clipboard", "version": "1"}]}})
        apk = self.home / "a.apk"
        apk.write_bytes(b"x")
        agent.note_install("chat1", f"adb install -r {apk}", "/x")
        self.assertTrue(agent.has_pending_installs("chat1"))
        with mock.patch.object(db, "apk_package", return_value="com.rohitvarma.clipboard"):
            note, line, unchecked = agent.debug_builds_note("chat1")
        self.assertEqual(unchecked, "")
        self.assertIn("Before you finish (Rohit's rule, 2026-12-03)", note)
        self.assertIn("clipboard on your Pixel 11 Pro", line)
        self.assertTrue(line.startswith("📦"))
        self.assertFalse(agent.has_pending_installs("chat1"))  # looked up once: done

    def test_a_job_that_ended_on_a_card_leaves_them_for_the_next(self):
        agent.note_install("chat2", "adb -s X install -r a.apk", "/x")
        agent.note_install("chat2", "adb -s X install -r b.apk", "/x")
        self.assertEqual([(e["unread"]["apk"], e["unread"]["target"]) for e in db.pending_take("chat2")],
                         [("/x/a.apk", "X"), ("/x/b.apk", "X")])  # (no APK there yet: read at the check)
        self.assertEqual(db.pending_take("chat2"), [])

    def test_a_device_not_connected_keeps_it_and_says_so(self):
        self.fake({PIXEL["hw"]: {"debug": []}}, devs=(PIXEL,))
        self.device_list({"100.64.0.10:5556": {"hw": WATCH["hw"], "model": "Pixel Watch 3", "kind": "watch",
                                                "addr": "100.64.0.10:5556"}})
        apk = self.home / "w.apk"
        apk.write_bytes(b"x")
        agent.note_install("chat4", f"adb -s 100.64.0.10:5556 install -r {apk}", "/x")
        with mock.patch.object(db, "apk_package", return_value="com.rohitvarma.wallmuse"):
            note, line, unchecked = agent.debug_builds_note("chat4")
        self.assertEqual((note, line), ("", ""))
        self.assertIn("couldn't check your Pixel Watch 3", unchecked)
        self.assertTrue(agent.has_pending_installs("chat4"))  # looked at again at the chat's next end
        self.fake({WATCH["hw"]: {"debug": [{"package": "com.rohitvarma.wallmuse", "version": "1"}]}}, devs=(WATCH,))
        note, line, unchecked = agent.debug_builds_note("chat4")  # the APK may be gone by now: the package was kept
        self.assertIn("wallmuse on your Pixel Watch 3", line)
        self.assertFalse(agent.has_pending_installs("chat4"))

    def test_a_failure_inside_says_nothing(self):
        agent.note_install("chat3", "adb install -r a.apk", "/x")
        with mock.patch.object(db, "look_up", side_effect=RuntimeError("adb broke")):
            self.assertEqual(agent.debug_builds_note("chat3"), ("", "", ""))


class InTheRun(Home):
    """Where ai sends a lead back: once a job, never past an error, a pause, a card or a background wait."""

    def test_the_note_shows_as_ai_s_small_line_never_his_words(self):
        note = agent.DEBUG_HEAD + "Before you finish …)"
        self.assertTrue(note.startswith(chats.SENT_BACK))
        self.assertEqual(chats.sent_back_line(note), "📦 ai sent it back to put release builds on your devices")
        self.assertTrue(chats.PART_HEAD.search("his words\n" + note))  # taken in with his message: still ai's

    def test_claude_lead_once_and_only_at_a_clean_end(self):
        src = inspect.getsource(agent.run)
        i = src.index('and debug_watch["sent"] < DEBUG_SENDS')
        cond = src[i - 200:i + 220]
        for part in ("not final.is_error", "not paused", "not background", "not asked", "asyncio.TimeoutError",
                     "has_pending_installs"):
            self.assertIn(part, cond)
        self.assertIn('debug_watch["sent"] += 1', src[i:i + 1400])
        self.assertIn("note_install, my_chat or me_key", src)
        self.assertIn("safety_after, install_after", src)  # recorded once the step has run
        self.assertTrue(agent.install_went_through("Performing Streamed Install\nSuccess"))
        self.assertTrue(agent.install_went_through(agent.failure_text(  # the failure hook's own shape
            {"error": "Exit code 1\nPerforming Streamed Install\nSuccess\n0", "tool_response": None})))
        self.assertTrue(agent.install_went_through(agent.failure_text(
            {"tool_response": [{"type": "text", "text": "Exit code 1\nSuccess"}]})))
        self.assertTrue(agent.install_went_through("> Task :app:installDebug\nInstalled on 1 device."))
        self.assertFalse(agent.install_went_through("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: ...]"))
        i = inspect.getsource(agent.run).index("async def install_after")
        self.assertIn("PostToolUseFailure", inspect.getsource(agent.run)[i:i + 900])
        self.assertEqual(src.count("safety_after, install_after"), 2)  # a step that ended in an error too

    def test_chatgpt_and_gemini_lead_once_and_only_at_a_clean_end(self):
        src = inspect.getsource(codex_agent.run)
        i = src.index('if (st["installs_sent"] < agent.DEBUG_SENDS and not asked')
        cond = src[i:i + 200]
        for part in ("not asked", 'st["turn_status"] != "failed"', "has_pending_installs"):
            self.assertIn(part, cond)
        self.assertIn('st["installs_sent"] += 1', src[i:i + 1400])
        self.assertIn('out.working("Checking your devices for debug builds…")', src[i:i + 700])
        self.assertIn('st["keep_answer"] = None', src[i:i + 1200])  # its new answer is the job's
        self.assertIn("agent.note_install, chat_now() or me_key", src)
        j = src.index('done_item.get("type") == "commandExecution"')
        self.assertIn('!= "declined"', src[j:j + 120])  # a refused step installed nothing
        self.assertIn("install_went_through", src[j:j + 400])  # a failed one only if it says it went through


if __name__ == "__main__":
    unittest.main()
