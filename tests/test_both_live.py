"""Both review: the teammate's own review shows under the lead's working line as it goes (2026-11-09).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import webapp  # noqa: E402


class Doing(unittest.TestCase):
    def test_plain_words_for_a_step(self):
        self.assertEqual(ai.both_doing("nl -ba server.mjs | sed -n '1,20p'"), "reading server.mjs")
        self.assertEqual(ai.both_doing("cat README.md package.json; wc -l server.mjs public/client.js"),
                         "reading README.md, package.json and 2 more")
        self.assertEqual(ai.both_doing("node --input-type=module <<'JS' fs.readFileSync('public/client.js')"),
                         "running a check on client.js")
        self.assertEqual(ai.both_doing("rg -n openChat public"), "searching the code")
        self.assertEqual(ai.both_doing("git log -5 --oneline"), "looking at git")
        self.assertEqual(ai.both_doing("./gradlew test"), "running a check")


class Live(unittest.TestCase):
    def test_written_read_and_only_for_this_run(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ai, "RUNS", Path(d)):
            folder = Path(d) / "proj"
            now = time.time()
            job = {"both": "review", "started": now}
            self.assertIsNone(webapp._mate_live(ai, folder, job))
            ai._both_live_write(folder, {"partner": "ChatGPT", "began": now, "steps": 3, "doing": "reading a.kt",
                                         "phase": "own"})
            got = webapp._mate_live(ai, folder, job)
            self.assertEqual((got["partner"], got["steps"], got["doing"]), ("ChatGPT", 3, "reading a.kt"))
            self.assertIsNone(webapp._mate_live(ai, folder, {**job, "both": ""}))  # not a Both review
            self.assertIsNone(webapp._mate_live(ai, folder, {**job, "started": now + 3600}))  # an earlier run's file
            ai._both_live_write(folder, {**got, "phase": "check"})  # the working line says it then
            self.assertIsNone(webapp._mate_live(ai, folder, job))


if __name__ == "__main__":
    unittest.main()
