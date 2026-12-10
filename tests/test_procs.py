"""procs.py: a job's leftovers: strays stopped, servers kept and told to the next job (2026-11-18)."""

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
import gdocs  # noqa: E402
import procs  # noqa: E402

T = 1_800_000_000.0


class Leftovers(unittest.TestCase):
    def table(self):
        return {100: {"ppid": 1, "start": T - 50, "command": "ai _job"},          # the job
                200: {"ppid": 100, "start": T, "command": "node vite"},          # still under the job
                300: {"ppid": 1, "start": T + 5, "command": "/bin/sh -c python3 -m http.server"},
                301: {"ppid": 300, "start": T + 5, "command": "python3 -m http.server 8765"},
                400: {"ppid": 1, "start": T - 3600, "command": "python3 old.py"},  # before the job
                500: {"ppid": 900, "start": T + 9, "command": "vim notes"},       # his editor
                600: {"ppid": 1, "start": T + 9, "command": "adb -L tcp:5037 fork-server server"},
                700: {"ppid": 1, "start": T + 9, "command": "python3 elsewhere.py"}}

    def test_only_this_jobs_strays_in_its_folder(self):
        cwd = {200: "/p/app", 301: "/p/app/web", 700: "/other"}
        with mock.patch.object(procs, "_cwds", side_effect=lambda pids: {p: cwd[p] for p in pids if p in cwd}), \
                mock.patch.object(procs, "_ports", return_value={301: [8765]}):
            got = procs.leftovers(100, T - 50, [Path("/p/app")], self.table())
        self.assertEqual(sorted(p["pid"] for p in got), [200, 301])
        self.assertEqual(next(p for p in got if p["pid"] == 301)["ports"], [8765])

    def test_another_chats_chatgpt_helper_is_never_stopped(self):
        # 2026-12-05: a Claude test job's end stopped a ChatGPT job's codex-code-mode-host (orphaned, same project,
        # started during the job); ChatGPT logged "The exec runtime was replaced"
        table = {100: {"ppid": 1, "start": T - 50, "command": "ai _job"},
                 800: {"ppid": 1, "start": T + 3, "command": "/Applications/ChatGPT.app/Contents/Resources/codex-cli/"
                                                              "bin/codex-code-mode-host --listen grpc+stdio://"},
                 801: {"ppid": 1, "start": T + 3, "command": "/x/codex app-server"}}
        with mock.patch.object(procs, "_cwds", side_effect=lambda pids: {p: "/p/app" for p in pids}), \
                mock.patch.object(procs, "_ports", return_value={}):
            self.assertEqual(procs.leftovers(100, T - 50, [Path("/p/app")], table), [])

    def test_real_stray_and_server(self):
        d = Path(tempfile.mkdtemp())
        runs = Path(tempfile.mkdtemp())
        started = time.time()
        stray = subprocess.Popen(["sleep", "120"], cwd=d)  # (under the job, sharing its group: a plain stray)
        srv = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1"], cwd=d,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            time.sleep(1.5)
            got = procs.tidy(os.getpid(), started - 1, [d], str(d), "c1", runs)
            self.assertEqual([p["pid"] for p in got["stopped"]], [stray.pid])
            self.assertEqual([p["pid"] for p in got["kept"]], [srv.pid])
            self.assertIn("Reuse it", procs.note_for(str(d), runs))
            stray.wait(5)
            self.assertIsNone(srv.poll())
            with mock.patch.object(time, "time", return_value=time.time() + 13 * 3600):
                self.assertEqual(procs.expire(runs), [srv.pid])
        finally:
            for p in (stray, srv):
                if p.poll() is None:
                    p.kill()


class GoogleRetry(unittest.TestCase):
    def test_retry_once_on_a_hiccup(self):
        calls = []

        def once(req, timeout):
            calls.append(1)
            return {"error": "the Google Drive connector wasn't reached"} if len(calls) == 1 else {"revision": "r"}
        with mock.patch.object(gdocs, "_run_child_once", side_effect=once):
            self.assertEqual(gdocs._run_child({"op": "read"}, 5), {"revision": "r"})
        self.assertEqual(len(calls), 2)
        self.assertFalse(gdocs.retryable("Google said: Insufficient scope"))


if __name__ == "__main__":
    unittest.main()
