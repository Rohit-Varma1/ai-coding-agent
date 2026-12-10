"""previewtool.py: start_preview / stop_preview, ai hosting a chat's preview link for every engine (2026-12-07: a
ChatGPT chat's `launchctl bootstrap` failed in Codex's sandbox, so its preview never started). Never touches his real
LaunchAgents or runs folder: temp folders, and launchctl replaced by a stand-in that runs the plist's own command."""

import json
import os
import plistlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import previewtool  # noqa: E402
import running  # noqa: E402


class Launchd:
    """launchctl as far as the tool uses it: bootstrap runs the plist's ProgramArguments, bootout stops it."""

    def __init__(self, fail: str = ""):
        self.procs, self.calls, self.fail = {}, [], fail

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[:2] == ["launchctl", "bootstrap"]:
            if self.fail:
                return SimpleNamespace(returncode=5, stdout="", stderr=self.fail)
            with open(cmd[3], "rb") as fh:
                p = plistlib.load(fh)
            self.procs[p["Label"]] = subprocess.Popen(p["ProgramArguments"], cwd=p["WorkingDirectory"],
                                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                      start_new_session=True)
        if cmd[:2] == ["launchctl", "bootout"]:
            pr = self.procs.pop(cmd[2].rsplit("/", 1)[1], None)
            if pr:
                os.killpg(pr.pid, signal.SIGTERM)
                pr.wait(5)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def close(self):
        for pr in self.procs.values():
            try:
                os.killpg(pr.pid, signal.SIGKILL)
            except OSError:
                pass


class Start(unittest.TestCase):
    def setUp(self):
        self.agents, self.runs, self.keep = (Path(tempfile.mkdtemp()) for _ in range(3))
        self.site = Path(tempfile.mkdtemp(dir="/tmp"))
        (self.site / "index.html").write_text("<h1>preview-ok</h1>")
        self.ld = Launchd()
        self.addCleanup(self.ld.close)

    def start(self, data, **kw):
        return previewtool.start(self.runs, self.site, "chat1", data, "100.1.2.3", agents=self.agents, run=self.ld,
                                 logs=self.runs / "previews", **kw)

    def test_serves_the_folder_and_names_the_chat(self):
        ok, text = self.start({"name": "study-cloud", "folder": str(self.site)})
        self.assertTrue(ok, text)
        port = int(text.split("http://100.1.2.3:")[1].split("/")[0])
        self.assertIn("preview-ok", urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode())
        with open(self.agents / "com.rohitvarma.ai-preview.study-cloud.plist", "rb") as fh:
            p = plistlib.load(fh)
        self.assertIn("0.0.0.0", p["ProgramArguments"])               # his phone reaches it, not only localhost
        self.assertEqual(p["WorkingDirectory"], str(self.site.resolve()))
        self.assertFalse(p["KeepAlive"])
        noted = json.loads(running.services_file(self.runs).read_text())["com.rohitvarma.ai-preview.study-cloud"]
        self.assertEqual(noted["chat"], "chat1")                       # the Left running row names it at once
        self.assertIn("stop_preview", text)
        # stop_preview: its service goes, the port goes, the file moves out
        ok, text = previewtool.stop(self.runs, {"name": "study-cloud"}, agents=self.agents, run=self.ld, keep=self.keep)
        self.assertTrue(ok, text)
        self.assertFalse((self.agents / "com.rohitvarma.ai-preview.study-cloud.plist").exists())
        self.assertFalse(previewtool._answers(port))

    def test_the_same_name_again_replaces_it(self):
        ok1, t1 = self.start({"name": "x", "folder": str(self.site)})
        ok2, t2 = self.start({"name": "x", "folder": str(self.site)})
        self.assertTrue(ok1 and ok2, (t1, t2))
        self.assertIn(["launchctl", "bootout", f"gui/{os.getuid()}/com.rohitvarma.ai-preview.x"], self.ld.calls)
        self.assertEqual(len(self.ld.procs), 1)

    def test_its_own_server_command_and_port(self):
        port = previewtool._free_port()
        ok, text = self.start({"name": "dev", "folder": str(self.site),
                               "command": f"{sys.executable} -m http.server {port} --bind 0.0.0.0", "port": port},
                              check=lambda c: None)
        self.assertTrue(ok, text)
        self.assertIn(f":{port}/", text)

    def test_refusals(self):
        cases = [({"name": "Bad Name!", "folder": str(self.site)}, "short name"),
                 ({"name": "a", "folder": "/nonexistent/x"}, "no folder"),
                 ({"name": "a", "folder": "/usr/share"}, "outside the home folder"),
                 ({"name": "a", "folder": str(self.site), "command": "npm run dev"}, "give the port"),
                 ({"name": "a", "folder": str(self.site), "port": "abc"}, "must be a number")]
        for data, words in cases:
            ok, text = self.start(data)
            self.assertFalse(ok, data)
            self.assertIn(words, text)
        self.assertEqual(self.ld.calls, [])  # nothing started

    def test_a_command_ai_would_refuse_never_runs_outside_the_sandbox(self):
        ok, text = self.start({"name": "a", "folder": str(self.site), "command": "rm -rf ~/Documents", "port": 8811},
                              check=lambda c: "deleting outside the project")
        self.assertFalse(ok)
        self.assertIn("deleting outside the project", text)
        self.assertEqual(self.ld.calls, [])

    def test_the_real_block_check_refuses_a_destructive_command(self):
        self.assertTrue(previewtool._blocked("rm -rf ~/Documents && python3 -m http.server 8811"))

    def test_launchctl_refusing_leaves_nothing_behind(self):
        self.ld.fail = "Bootstrap failed: 5: Input/output error"
        ok, text = self.start({"name": "a", "folder": str(self.site)})
        self.assertFalse(ok)
        self.assertIn("Input/output error", text)
        self.assertFalse((self.agents / "com.rohitvarma.ai-preview.a.plist").exists())

    def test_a_server_that_never_answers_says_so_with_its_log(self):
        ok, text = self.start({"name": "slow", "folder": str(self.site), "command": "echo boom; sleep 30", "port": 8899},
                              check=lambda c: None, wait=2)
        self.assertFalse(ok)
        self.assertIn("nothing answers on port 8899", text)

    def test_stop_with_a_bad_or_unknown_name(self):
        self.assertFalse(previewtool.stop(self.runs, {"name": ""}, agents=self.agents, run=self.ld, keep=self.keep)[0])
        ok, text = previewtool.stop(self.runs, {"name": "never-started"}, agents=self.agents, run=self.ld, keep=self.keep)
        self.assertFalse(ok)
        self.assertIn("already stopped", text)


if __name__ == "__main__":
    unittest.main()
