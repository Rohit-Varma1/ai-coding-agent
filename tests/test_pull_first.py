"""ai cloud handoff (Rohit, 2026-11-13): before a job, ai takes in work pushed to GitHub (from the cloud box, or the
Mac), but only by fast-forward, never over his own work. CASES.md, "ai cloud". Real git repos in a temp folder.
Run: .venv/bin/python -m unittest tests.test_pull_first -v   (from the claude-agent folder)"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, check=True).stdout.strip()


class PullFirst(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.hub = root / "hub.git"  # GitHub's copy
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.hub)], check=True)
        self.mac, self.cloud = root / "mac", root / "cloud"
        for where in (self.mac, self.cloud):
            subprocess.run(["git", "clone", "-q", str(self.hub), str(where)], check=True, capture_output=True)
            git(where, "config", "user.email", "t@t")
            git(where, "config", "user.name", "t")
        (self.mac / "a.txt").write_text("one\n")
        git(self.mac, "add", ".")
        git(self.mac, "commit", "-qm", "first")
        git(self.mac, "push", "-q", "-u", "origin", "main")
        git(self.cloud, "pull", "-q", "origin", "main")
        git(self.cloud, "branch", "-q", "--set-upstream-to=origin/main", "main")
        self.config = mock.patch.dict(ai.CONFIG, {}, clear=False)
        self.config.start()
        ai.CONFIG.pop("pull_before_job", None)

    def tearDown(self):
        self.config.stop()
        self.tmp.cleanup()

    def cloud_pushes(self, n=1):
        for i in range(n):
            (self.cloud / f"c{i}.txt").write_text("from the cloud\n")
            git(self.cloud, "add", ".")
            git(self.cloud, "commit", "-qm", f"cloud {i}")
        git(self.cloud, "push", "-q")

    def test_takes_in_the_clouds_work(self):
        self.cloud_pushes(2)
        said = ai.pull_first(self.mac)
        self.assertIn("took in 2 new commits from GitHub", said)
        self.assertTrue((self.mac / "c1.txt").is_file())

    def test_up_to_date_says_nothing(self):
        self.assertEqual(ai.pull_first(self.mac), "")

    def test_his_uncommitted_work_is_never_touched(self):
        self.cloud_pushes()
        (self.mac / "a.txt").write_text("his edit\n")
        self.assertEqual(ai.pull_first(self.mac), "")
        self.assertEqual((self.mac / "a.txt").read_text(), "his edit\n")
        self.assertFalse((self.mac / "c0.txt").exists())

    def test_files_git_does_not_track_do_not_block_it(self):
        # 2026-11-13: the Mac's GestureControl had only .claude/ and a handover note lying around, and the cloud's
        # two commits weren't taken in
        self.cloud_pushes()
        (self.mac / ".claude").mkdir()
        (self.mac / "handover.md").write_text("notes\n")
        self.assertIn("took in 1 new commit", ai.pull_first(self.mac))
        self.assertEqual((self.mac / "handover.md").read_text(), "notes\n")

    def test_an_untracked_file_the_pull_would_overwrite_stops_it(self):
        self.cloud_pushes()  # adds c0.txt
        (self.mac / "c0.txt").write_text("his own c0\n")
        self.assertIn("didn't take in 1 new commit from GitHub: they add c0.txt", ai.pull_first(self.mac))
        self.assertEqual((self.mac / "c0.txt").read_text(), "his own c0\n")

    def test_an_ignored_file_is_never_overwritten(self):  # review, 2026-11-14: git overwrote it without a word
        (self.mac / ".gitignore").write_text("local.properties\n")
        git(self.mac, "add", ".")
        git(self.mac, "commit", "-qm", "ignore")
        git(self.mac, "push", "-q")
        git(self.cloud, "pull", "-q")
        (self.mac / "local.properties").write_text("sdk.dir=MINE\n")
        (self.cloud / "local.properties").write_text("sdk.dir=CLOUD\n")
        git(self.cloud, "add", "-f", "local.properties")
        git(self.cloud, "commit", "-qm", "cloud's own")
        git(self.cloud, "push", "-q")
        self.assertIn("they add local.properties", ai.pull_first(self.mac))
        self.assertEqual((self.mac / "local.properties").read_text(), "sdk.dir=MINE\n")

    def test_not_while_another_chat_works_in_the_folder(self):  # its files and undo snapshot stay true
        self.cloud_pushes()
        busy = {"status": "running", "folder": str(self.mac)}
        with mock.patch.object(ai, "read_job", return_value=busy), mock.patch.object(ai, "running", return_value=True):
            self.assertEqual(ai.pull_first(self.mac), "")
        self.assertFalse((self.mac / "c0.txt").exists())
        in_copy = {**busy, "workdir": str(Path(self.tmp.name) / "copy")}  # one working in a copy of its own doesn't count
        with mock.patch.object(ai, "read_job", return_value=in_copy), mock.patch.object(ai, "running", return_value=True):
            self.assertIn("took in 1 new commit", ai.pull_first(self.mac))

    def test_never_asks_for_a_password(self):
        src = Path(ai.__file__).read_text()
        self.assertIn('"GIT_TERMINAL_PROMPT": "0"', src)
        self.assertIn("stdin=subprocess.DEVNULL, env=quiet", src)

    def test_commits_not_pushed_yet_are_left_alone(self):
        self.cloud_pushes()
        (self.mac / "m.txt").write_text("mac only\n")
        git(self.mac, "add", ".")
        git(self.mac, "commit", "-qm", "mac")
        head = git(self.mac, "rev-parse", "HEAD")
        self.assertEqual(ai.pull_first(self.mac), "")
        self.assertEqual(git(self.mac, "rev-parse", "HEAD"), head)  # no merge, no rebase

    def test_no_upstream_or_not_git(self):
        git(self.mac, "branch", "-q", "--unset-upstream")
        self.cloud_pushes()
        self.assertEqual(ai.pull_first(self.mac), "")
        self.assertEqual(ai.pull_first(Path(self.tmp.name)), "")  # not a git project

    def test_offline_gives_up_quietly(self):
        self.cloud_pushes()
        git(self.mac, "remote", "set-url", "origin", str(Path(self.tmp.name) / "gone.git"))
        self.assertEqual(ai.pull_first(self.mac), "")

    def test_can_be_turned_off(self):
        self.cloud_pushes()
        ai.CONFIG["pull_before_job"] = False
        self.assertEqual(ai.pull_first(self.mac), "")
        self.assertFalse((self.mac / "c0.txt").exists())

    def test_start_calls_it_before_the_snapshot_and_not_for_a_background_compact(self):
        src = (Path(__file__).resolve().parent.parent / "ai.py").read_text()
        at = src.index("said = pull_first(folder)")
        self.assertIn("if not background:", src[at - 200:at])
        self.assertLess(at, src.index('job["snapshot"] = undo.snapshot(folder'))


if __name__ == "__main__":
    unittest.main()
