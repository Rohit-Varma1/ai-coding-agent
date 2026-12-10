"""Every finished job's evidence is kept after its lane is reused (CASES.md, "Every job's evidence is kept").
2026-11-15: the Audio Router ChatGPT chat on ai cloud crashed and the next job in its lane wiped the log.
Run: .venv/bin/python -m unittest tests.test_joblogs -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import joblogs  # noqa: E402


def lane(runs: Path, key="audio", **files):
    for suffix, text in files.items():
        (runs / f"{key}.{suffix.replace('_', '.')}").write_text(text)


JOB = {"chat": "3b6743219135", "folder": "/p/audio", "status": "crashed", "started": 1794778744.2, "ended": 1794778766.8,
       "model": "gpt-6-astra", "engine": "chatgpt", "result": "Crashed after 0 steps: CodexError: x", "task": "@claude u there"}


class Keep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_file_and_the_reason(self):
        lane(self.runs, log="the log", status='{"x": 1}', job_err="Traceback ai", codex_log="codex panic",
             crash_txt="Traceback agent")
        dest = joblogs.keep(self.runs, "audio", JOB)
        self.assertEqual(dest.parent.name, "3b6743219135")
        self.assertTrue(dest.name.endswith("-crashed"))
        got = {f.name: f.read_text() for f in dest.iterdir() if f.name != "job.json"}
        self.assertEqual(got, {"job.log": "the log", "job.status": '{"x": 1}', "job.job.err": "Traceback ai",
                               "job.codex.log": "codex panic", "job.crash.txt": "Traceback agent"})
        info = json.loads((dest / "job.json").read_text())
        self.assertEqual((info["status"], info["model"], info["lane_key"]), ("crashed", "gpt-6-astra", "audio"))
        self.assertIn("CodexError", info["result"])
        self.assertTrue(info["host"])
        # the lane itself is untouched: clearing it is the caller's job
        self.assertEqual((self.runs / "audio.log").read_text(), "the log")

    def test_kept_once(self):
        lane(self.runs, log="one")
        first = joblogs.keep(self.runs, "audio", JOB)
        (self.runs / "audio.log").write_text("changed")
        self.assertEqual(joblogs.keep(self.runs, "audio", JOB), first)
        self.assertEqual((first / "job.log").read_text(), "one")

    def test_nothing_written_nothing_kept(self):
        lane(self.runs, log="")
        self.assertIsNone(joblogs.keep(self.runs, "audio", JOB))
        self.assertIsNone(joblogs.keep(self.runs, "audio", None))  # a lane's first job
        self.assertIsNone(joblogs.keep(self.runs, "audio", {"status": "done"}))  # no start time
        self.assertFalse(joblogs.root(self.runs).exists())

    def test_a_job_without_a_chat_uses_the_lane(self):
        lane(self.runs, key="finder~2", log="x")
        dest = joblogs.keep(self.runs, "finder~2", {**JOB, "chat": None, "status": "stopped unexpectedly"})
        self.assertEqual(dest.parent.name, "finder-2")
        self.assertTrue(dest.name.endswith("-stopped-unexpectedly"))

    def test_a_huge_log_keeps_its_end(self):
        lane(self.runs, log="a" * 50 + "THE END")
        with mock.patch.object(joblogs, "MAX_BYTES", 10):
            dest = joblogs.keep(self.runs, "audio", JOB)
        text = (dest / "job.log").read_text()
        self.assertTrue(text.endswith("aaaTHE END"))
        self.assertIn("first 47 bytes left out", text)

    def test_oldest_go_first(self):
        lane(self.runs, log="x")
        for i in range(5):
            joblogs.keep(self.runs, "audio", {**JOB, "chat": f"c{i}", "started": JOB["started"] + i * 60})
        joblogs.prune(self.runs, keep_n=3)
        self.assertEqual(sorted(p.name for p in joblogs.root(self.runs).iterdir() if p.is_dir()), ["c2", "c3", "c4"])

    def test_a_failure_never_stops_the_job(self):
        lane(self.runs, log="x")
        (self.runs / "joblogs").write_text("a file where the folder goes")
        self.assertIsNone(joblogs.keep(self.runs, "audio", JOB))  # no exception

    def test_recent_newest_first(self):
        lane(self.runs, log="x")
        joblogs.keep(self.runs, "audio", {**JOB, "chat": "old", "started": 100.0})
        joblogs.keep(self.runs, "audio", {**JOB, "chat": "new", "started": 200.0})
        self.assertEqual([j["chat"] for j in joblogs.recent(self.runs)], ["new", "old"])


class Crash(unittest.TestCase):
    def test_traceback_beside_the_log(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "audio.log"
            try:
                raise RuntimeError("thread already has an active writer")
            except RuntimeError:
                joblogs.write_crash(str(log))
            text = (Path(d) / "audio.crash.txt").read_text()
            self.assertIn("Traceback", text)
            self.assertIn("RuntimeError: thread already has an active writer", text)
            joblogs.write_crash(None)  # no log file: nothing, no error


class TheLane(unittest.TestCase):
    """ai.start keeps the lane's last job before clearing it (read in the real code: the order matters)."""

    def test_kept_before_cleared(self):
        src = (Path(__file__).resolve().parent.parent / "ai.py").read_text()
        before = src.index("before = read_job(folder)")
        write = src.index("write_job(folder, job)", before)
        keep = src.index("joblogs.keep(RUNS, run_key(folder), before)")
        clear = src.index('log_file(folder).write_text("")', keep)
        self.assertLess(before, write)
        self.assertLess(write, keep)
        self.assertLess(keep, clear)
        self.assertLess(clear - keep, 200)  # straight after: nothing in between empties the lane


if __name__ == "__main__":
    unittest.main()
