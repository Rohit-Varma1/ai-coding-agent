"""running.py: the chats list's Left running section (2026-12-07): previews, servers, recorders, emulators chats left
up on the Mac, with the chat, age, when each stops by itself, its link and a Stop. Never touches his real LaunchAgents,
old-previews or runs folder: every path is a temp folder."""

import json
import os
import plistlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import procs  # noqa: E402
import running  # noqa: E402


def plist(folder: Path, label: str, age_h: float = 0.0, wd: str = "") -> Path:
    f = folder / f"{label}.plist"
    d = {"Label": label, "ProgramArguments": ["/usr/bin/python3", "-m", "http.server", "8765"]}
    if wd:
        d["WorkingDirectory"] = wd
    with open(f, "wb") as fh:
        plistlib.dump(d, fh)
    t = time.time() - age_h * 3600
    os.utime(f, (t, t))
    return f


def fake_run(launchctl: str = "", adb: str = "List of devices attached\n", calls: list | None = None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        if cmd[:2] == ["launchctl", "list"]:
            return SimpleNamespace(stdout="PID\tStatus\tLabel\n" + launchctl, returncode=0, stderr="")
        if cmd[:2] == ["adb", "devices"]:
            return SimpleNamespace(stdout=adb, returncode=0, stderr="")
        return SimpleNamespace(stdout="", returncode=0, stderr="")
    return run


class Base(unittest.TestCase):
    def setUp(self):
        self.agents = Path(tempfile.mkdtemp())
        self.runs = Path(tempfile.mkdtemp())
        self.keep = Path(tempfile.mkdtemp())


class NoteServices(Base):
    def test_previews_set_up_during_the_job_are_its_chats(self):
        started = time.time() - 600
        plist(self.agents, "com.rohitvarma.ai-preview.study-cloud")            # during the job
        plist(self.agents, "com.rohitvarma.ai-preview.old", age_h=2)           # before it
        plist(self.agents, "com.rohitvarma.ai-server")                         # his own: never
        got = running.note_services(started, "chat1", "/p/StudyCloud", self.runs, self.agents)
        self.assertEqual(got, ["com.rohitvarma.ai-preview.study-cloud"])
        d = json.loads(running.services_file(self.runs).read_text())
        self.assertEqual(d["com.rohitvarma.ai-preview.study-cloud"]["chat"], "chat1")
        self.assertNotIn("com.rohitvarma.ai-preview.old", d)

    def test_gone_ones_are_dropped(self):
        f = plist(self.agents, "com.rohitvarma.ai-preview.a")
        running.note_services(time.time() - 60, "c1", "/p/A", self.runs, self.agents)
        f.unlink()
        plist(self.agents, "com.rohitvarma.ai-preview.b")
        running.note_services(time.time() - 60, "c2", "/p/B", self.runs, self.agents)
        self.assertEqual(list(json.loads(running.services_file(self.runs).read_text())), ["com.rohitvarma.ai-preview.b"])


class Items(Base):
    def test_nothing_running_is_empty(self):
        self.assertEqual(running.items(self.runs, folder=self.agents, run=fake_run(), table={}), [])

    def test_a_preview_with_its_link_chat_age_and_stop_time(self):
        plist(self.agents, "com.rohitvarma.ai-preview.study-cloud", age_h=3, wd="/p/StudyCloud")
        plist(self.agents, "com.rohitvarma.ai-capture.logcat", age_h=1)
        plist(self.agents, "com.rohitvarma.whatsmirror-tailscale")  # his own: never listed
        running.services_file(self.runs).write_text(json.dumps(
            {"com.rohitvarma.ai-preview.study-cloud": {"chat": "abc", "project": "/p/StudyCloud"}}))
        # the job's end also noted the preview's own server (launchd started it during the job): listed once
        procs.servers_file(self.runs).write_text(json.dumps({"servers": [
            {"pid": 4100, "command": "python3 -m http.server 4342", "start": 0, "ports": [4342], "chat": "abc"}]}))
        table = {4100: {"ppid": 1, "start": 0, "command": "python3 -m http.server 4342"}}
        with mock.patch.object(procs, "_ports", side_effect=lambda pids: {4100: [4342]} if 4100 in pids else {}):
            got = running.items(self.runs, preview_hours=24, host="100.1.2.3", folder=self.agents, table=table,
                                run=fake_run("4100\t0\tcom.rohitvarma.ai-preview.study-cloud\n"
                                             "-\t0\tcom.rohitvarma.ai-capture.logcat\n"))
        self.assertEqual([g["key"] for g in got], ["com.rohitvarma.ai-capture.logcat",
                                                   "com.rohitvarma.ai-preview.study-cloud"])  # newest first
        p = got[1]
        self.assertEqual((p["kind"], p["name"], p["detail"], p["link"], p["chat"], p["project"]),
                         ("preview", "study-cloud", "localhost:4342", "http://100.1.2.3:4342/", "abc", "StudyCloud"))
        self.assertAlmostEqual(p["stops_at"] - p["started"], 24 * 3600, delta=1)
        self.assertTrue(p["alive"])
        r = got[0]
        self.assertEqual((r["kind"], r["detail"], r["link"], r["alive"]), ("recorder", "not running", "", False))

    def test_servers_and_detached_recorders_from_the_jobs_notes(self):
        T = time.time() - 100
        procs.servers_file(self.runs).write_text(json.dumps({"servers": [
            {"pid": 501, "command": "python3 -m http.server 8765", "start": T, "ports": [8765], "chat": "c1",
             "project": "/p/App", "noted": T},
            {"pid": 502, "command": "/bin/bash /tmp/rec.sh", "start": T, "ports": [], "detached": True, "chat": "c2",
             "project": "/p/App", "noted": T},
            {"pid": 503, "command": "python3 gone.py", "start": T, "ports": [], "noted": T},       # dead
            {"pid": 504, "command": "python3 old.py", "start": T, "ports": [], "noted": T}]}))      # pid reused
        table = {501: {"ppid": 1, "start": T, "command": "python3 -m http.server 8765"},
                 502: {"ppid": 1, "pgid": 502, "start": T, "command": "/bin/bash /tmp/rec.sh"},
                 504: {"ppid": 1, "start": T + 900, "command": "Safari"}}
        got = running.items(self.runs, server_hours=12, host="h", folder=self.agents, table=table, run=fake_run())
        self.assertEqual(sorted((g["kind"], g["key"], g["name"], g["link"]) for g in got),
                         [("recorder", "502", "rec.sh", ""), ("server", "501", "python3 -m http.server 8765", "http://h:8765/")])
        self.assertAlmostEqual(got[0]["stops_at"] - T, 12 * 3600, delta=1)

    def test_an_emulator_with_its_name_and_idle_limit(self):
        table = {77: {"ppid": 1, "start": 123.0, "command": "/sdk/emulator/qemu/darwin-aarch64/qemu-system-aarch64 "
                                                            "-avd Pixel_9_API_35 -port 5554"},
                 5: {"ppid": 1, "start": 1.0, "command": "/sdk/platform-tools/adb -L tcp:5037 fork-server server --reply-fd 4"}}
        got = running.items(self.runs, folder=self.agents, table=table,
                            run=fake_run(adb="List of devices attached\nemulator-5554\tdevice\n100.64.0.10:5555\tdevice\n"))
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["kind"], got[0]["key"], got[0]["name"], got[0]["started"], got[0]["stops"]),
                         ("emulator", "emulator-5554", "Pixel 9 API 35", 123.0, "after 30 min idle"))


    def test_no_adb_server_means_no_adb_call(self):
        calls = []
        self.assertEqual(running.items(self.runs, folder=self.agents, table={}, run=fake_run(calls=calls)), [])
        self.assertNotIn(["adb", "devices"], calls)  # (it would start adb's server: a read changes nothing)

    def test_one_qemu_two_serials_names_neither_by_guess(self):
        table = {77: {"ppid": 1, "start": 9.0, "command": "qemu-system-aarch64 -avd Pixel_9"},
                 5: {"ppid": 1, "start": 1.0, "command": "adb -L tcp:5037 fork-server server"}}
        got = running.items(self.runs, folder=self.agents, table=table,
                            run=fake_run(adb="List of devices attached\nemulator-5554\tdevice\nemulator-5556\tdevice\n"))
        self.assertEqual(sorted(g["name"] for g in got), ["emulator-5554", "emulator-5556"])


    def test_a_broken_plist_is_one_row_not_a_broken_section(self):
        (self.agents / "com.rohitvarma.ai-preview.bad.plist").write_text("<?xml version='1.0'?><plist><dict><key>")
        with open(self.agents / "com.rohitvarma.ai-preview.list.plist", "wb") as fh:
            plistlib.dump(["not", "a", "dict"], fh)
        plist(self.agents, "com.rohitvarma.ai-preview.good")
        got = running.items(self.runs, folder=self.agents, table={}, run=fake_run())
        self.assertEqual(sorted(g["name"] for g in got), ["bad", "good", "list"])


class OverlappingJobs(Base):
    def test_a_preview_already_claimed_stays_with_its_chat_unless_it_names_this_project(self):
        plist(self.agents, "com.rohitvarma.ai-preview.a", wd="/tmp")            # set up by chat A, while B ran too
        running.note_services(time.time() - 60, "A", "/p/A", self.runs, self.agents)
        running.note_services(time.time() - 600, "B", "/p/B", self.runs, self.agents)  # B's job ends later
        self.assertEqual(json.loads(running.services_file(self.runs).read_text())["com.rohitvarma.ai-preview.a"]["chat"], "A")
        b = Path(tempfile.mkdtemp())
        plist(self.agents, "com.rohitvarma.ai-preview.b", wd=str(b))
        running.services_file(self.runs).write_text(json.dumps({"com.rohitvarma.ai-preview.b": {"chat": "A"}}))
        running.note_services(time.time() - 60, "B", str(b), self.runs, self.agents)  # it serves B's own folder
        self.assertEqual(json.loads(running.services_file(self.runs).read_text())["com.rohitvarma.ai-preview.b"]["chat"], "B")


class Stop(Base):
    def test_a_failed_bootout_keeps_the_plist_and_says_so(self):
        plist(self.agents, "com.rohitvarma.ai-preview.x")

        def run(cmd, **kw):
            return SimpleNamespace(stdout="", stderr="Boot-out failed: 5: Input/output error", returncode=5)
        code, reply = running.stop(self.runs, "preview", "com.rohitvarma.ai-preview.x", folder=self.agents, run=run,
                                   keep=self.keep)
        self.assertEqual(code, 500)
        self.assertIn("Input/output error", reply["msg"])
        self.assertTrue((self.agents / "com.rohitvarma.ai-preview.x.plist").exists())

    def test_boots_out_the_plists_own_label(self):
        f = self.agents / "com.rohitvarma.ai-preview.file.plist"
        with open(f, "wb") as fh:
            plistlib.dump({"Label": "com.rohitvarma.ai-preview.real", "ProgramArguments": ["/bin/true"]}, fh)
        calls = []
        running.stop(self.runs, "preview", "com.rohitvarma.ai-preview.file", folder=self.agents,
                     run=fake_run(calls=calls), keep=self.keep)
        self.assertTrue(calls[0][2].endswith("/com.rohitvarma.ai-preview.real"))

    def test_not_loaded_still_counts_as_stopped(self):
        plist(self.agents, "com.rohitvarma.ai-preview.x")
        run = lambda cmd, **kw: SimpleNamespace(stdout="", stderr="Boot-out failed: 3: No such process", returncode=3)
        self.assertEqual(running.stop(self.runs, "preview", "com.rohitvarma.ai-preview.x", folder=self.agents, run=run,
                                      keep=self.keep)[0], 200)

    def test_a_preview_is_booted_out_and_never_starts_again(self):
        plist(self.agents, "com.rohitvarma.ai-preview.x")
        running.services_file(self.runs).write_text(json.dumps({"com.rohitvarma.ai-preview.x": {"chat": "c"}}))
        calls = []
        code, reply = running.stop(self.runs, "preview", "com.rohitvarma.ai-preview.x", folder=self.agents,
                                   run=fake_run(calls=calls), keep=self.keep)
        self.assertEqual((code, reply), (200, {"ok": True}))
        self.assertEqual(calls[0][:2], ["launchctl", "bootout"])
        self.assertTrue(calls[0][2].endswith("/com.rohitvarma.ai-preview.x"))
        self.assertFalse((self.agents / "com.rohitvarma.ai-preview.x.plist").exists())
        self.assertTrue((self.keep / "com.rohitvarma.ai-preview.x.plist").exists())
        self.assertEqual(json.loads(running.services_file(self.runs).read_text()), {})  # still a dict, entry gone

    def test_his_own_services_cant_be_stopped(self):
        plist(self.agents, "com.rohitvarma.ai-server")
        calls = []
        code, _ = running.stop(self.runs, "preview", "com.rohitvarma.ai-server", folder=self.agents,
                               run=fake_run(calls=calls), keep=self.keep)
        self.assertEqual((code, calls), (400, []))
        self.assertTrue((self.agents / "com.rohitvarma.ai-server.plist").exists())

    def test_one_already_gone(self):
        code, reply = running.stop(self.runs, "preview", "com.rohitvarma.ai-preview.gone", folder=self.agents,
                                   run=fake_run(), keep=self.keep)
        self.assertEqual((code, reply["msg"]), (404, "It already stopped."))

    def test_a_pid_not_noted_or_reused_is_never_killed(self):
        procs.servers_file(self.runs).write_text(json.dumps({"servers": [
            {"pid": os.getpid(), "command": "something else", "start": 1, "ports": [1]}]}))
        with mock.patch.object(os, "kill") as kill, mock.patch.object(os, "killpg") as killpg:
            self.assertEqual(running.stop(self.runs, "server", str(os.getpid()))[0], 404)
            self.assertEqual(running.stop(self.runs, "server", "999999")[0], 404)
        kill.assert_not_called()
        killpg.assert_not_called()

    def test_a_real_detached_recorder_and_its_child_stop_together(self):
        d = Path(tempfile.mkdtemp())
        script = d / "rec.sh"
        script.write_text("#!/bin/bash\nsleep 300 &\nwait\n")
        script.chmod(0o755)
        started = time.time()
        p = subprocess.Popen([str(script)], cwd=d, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1.0)
            table = procs._table()
            child = next(k for k, r in table.items() if r["ppid"] == p.pid)
            # the job ended: the launcher gone, so the recorder is an orphan (ppid 1) leading its own group
            table[p.pid]["ppid"] = 1
            with mock.patch.object(procs, "_table", return_value=table):
                got = procs.tidy(os.getpid() + 10_000_000, started - 1, [d], str(d), "c9", self.runs)
            self.assertEqual([k["pid"] for k in got["kept"]], [p.pid])  # its child is not listed separately
            self.assertEqual(got["stopped"], [])
            self.assertTrue(got["kept"][0]["detached"])
            rows = running.items(self.runs, folder=self.agents, run=fake_run())
            self.assertEqual([(r["kind"], r["name"], r["chat"]) for r in rows], [("recorder", "rec.sh", "c9")])
            code, _ = running.stop(self.runs, "recorder", str(p.pid))
            self.assertEqual(code, 200)
            p.wait(5)
            for _ in range(50):
                try:
                    os.kill(child, 0)
                    time.sleep(0.1)
                except OSError:
                    break
            with self.assertRaises(OSError):
                os.kill(child, 0)
            self.assertEqual(json.loads(procs.servers_file(self.runs).read_text())["servers"], [])
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass

    def test_an_emulator(self):
        calls = []
        self.assertEqual(running.stop(self.runs, "emulator", "emulator-5554", run=fake_run(calls=calls))[0], 200)
        self.assertEqual(calls, [["adb", "-s", "emulator-5554", "emu", "kill"]])
        self.assertEqual(running.stop(self.runs, "emulator", "100.64.0.10:5555", run=fake_run())[0], 400)


class TidyKinds(unittest.TestCase):
    def test_only_an_orphan_leading_its_own_group_counts_as_detached(self):
        T = 1_800_000_000.0
        table = {100: {"ppid": 1, "pgid": 100, "start": T - 50, "command": "ai _job"},
                 300: {"ppid": 1, "pgid": 300, "start": T + 5, "command": "/bin/bash /tmp/rec.sh"},   # detached
                 301: {"ppid": 300, "pgid": 300, "start": T + 5, "command": "adb logcat"},            # its child
                 400: {"ppid": 1, "pgid": 100, "start": T + 5, "command": "sleep 900"},               # nohup &
                 500: {"ppid": 1, "pgid": 500, "start": T + 5, "command": "/x/adb -L tcp:5037 fork-server server"},
                 600: {"ppid": 1, "pgid": 600, "start": T + 5, "command": "/usr/bin/java GradleDaemon"},
                 700: {"ppid": 1, "pgid": 700, "start": T + 5,   # ai's own wake-up, in its own session
                       "command": f"/x/Python -I {procs.AI_CODE}ai.py _wakeme c1 w1"}}
        with mock.patch.object(procs, "_cwds", side_effect=lambda pids: {p: "/p/app" for p in pids}), \
                mock.patch.object(procs, "_ports", return_value={}), \
                mock.patch.object(procs, "_session_leader", return_value=True), \
                mock.patch.object(procs, "_service_pids", return_value=[]):
            got = procs.leftovers(100, T - 50, [Path("/p/app")], table)
        self.assertEqual({p["pid"]: p.get("detached", False) for p in got}, {300: True, 400: False})

    def test_chatgpts_own_group_command_is_a_stray_not_a_recorder(self):
        # Codex puts each command in its own process group (pgid == pid) but not its own session: a ChatGPT job
        # stopped mid-command leaves it orphaned; it's stopped as before, never kept 12 h (the xhigh review)
        T = 1_800_000_000.0
        table = {100: {"ppid": 1, "pgid": 100, "start": T - 50, "command": "ai _job"},
                 300: {"ppid": 1, "pgid": 300, "tty": "??", "start": T + 5, "command": "node node_modules/.bin/vitest"}}
        with mock.patch.object(procs, "_cwds", side_effect=lambda pids: {p: "/p/app" for p in pids}), \
                mock.patch.object(procs, "_ports", return_value={}), \
                mock.patch.object(procs, "_session_leader", return_value=False), \
                mock.patch.object(procs, "_service_pids", return_value=[]):
            got = procs.leftovers(100, T - 50, [Path("/p/app")], table)
        self.assertEqual([(p["pid"], p.get("detached", False)) for p in got], [(300, False)])

    def test_ai_programs_and_preview_services_and_their_children_are_never_touched(self):
        T = 1_800_000_000.0
        table = {100: {"ppid": 1, "pgid": 100, "start": T - 50, "command": "ai _job"},
                 # another job orphaned by a server restart, and its test runner
                 400: {"ppid": 1, "pgid": 400, "start": T + 5, "command": f"/x/Python -I {procs.AI_CODE}ai.py _job /p/app 2"},
                 401: {"ppid": 400, "pgid": 400, "start": T + 6, "command": "claude --print"},
                 402: {"ppid": 401, "pgid": 402, "start": T + 7, "command": "python3 -m pytest"},
                 # a preview service launchd started during the job
                 500: {"ppid": 1, "pgid": 500, "start": T + 8, "command": "/usr/bin/python3 -m http.server 8797"},
                 # a server serving a folder inside ai's repo: an ordinary leftover
                 600: {"ppid": 1, "pgid": 100, "start": T + 9, "command": f"python3 -m http.server --directory {procs.AI_CODE}web 8765"}}
        with mock.patch.object(procs, "_cwds", side_effect=lambda pids: {p: "/p/app" for p in pids}), \
                mock.patch.object(procs, "_ports", return_value={600: [8765]}), \
                mock.patch.object(procs, "_session_leader", return_value=True), \
                mock.patch.object(procs, "_service_pids", return_value=[500]):
            got = procs.leftovers(100, T - 50, [Path("/p/app")], table)
        self.assertEqual([p["pid"] for p in got], [600])

    def test_a_bare_or_dash_c_shell_is_never_a_recorder(self):
        T = 1_800_000_000.0
        table = {100: {"ppid": 1, "pgid": 100, "start": T - 50, "command": "ai _job"}}
        for i, cmd in enumerate(["/bin/zsh", "-zsh", "/bin/zsh -c -l source x && eval 'sleep 9'", "bash -l",
                                 "/bin/sh -c python3 rec.py"]):
            table[200 + i] = {"ppid": 1, "pgid": 200 + i, "start": T + 5, "command": cmd}
        table[300] = {"ppid": 1, "pgid": 300, "start": T + 5, "command": "/bin/bash /p/app/rec.sh"}
        table[301] = {"ppid": 1, "pgid": 301, "start": T + 5, "command": "/bin/zsh -lc pytest"}  # Codex's way
        with mock.patch.object(procs, "_cwds", side_effect=lambda pids: {p: "/p/app" for p in pids}), \
                mock.patch.object(procs, "_ports", return_value={}), \
                mock.patch.object(procs, "_session_leader", return_value=True), \
                mock.patch.object(procs, "_service_pids", return_value=[]):
            got = procs.leftovers(100, T - 50, [Path("/p/app")], table)
        self.assertEqual([p["pid"] for p in got if p.get("detached")], [300])

    def test_expire_never_kills_a_reused_pid(self):
        runs = Path(tempfile.mkdtemp())
        procs.servers_file(runs).write_text(json.dumps({"servers": [
            {"pid": os.getpid(), "command": "/bin/bash /tmp/rec.sh", "start": 1, "ports": [], "detached": True,
             "noted": 1}]}))
        with mock.patch.object(os, "kill") as kill, mock.patch.object(os, "killpg") as killpg:
            self.assertEqual(procs.expire(runs), [])
        killpg.assert_not_called()
        self.assertFalse([c for c in kill.call_args_list if c.args[1] != 0])  # (only the alive check, signal 0)
        self.assertEqual(json.loads(procs.servers_file(runs).read_text())["servers"], [])


if __name__ == "__main__":
    unittest.main()
