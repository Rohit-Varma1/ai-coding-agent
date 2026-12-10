"""safetynet.py: a git command that throws work away gets a 🛟 card and one-tap restore (2026-11-18)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import safetynet  # noqa: E402
import undo  # noqa: E402


class Detect(unittest.TestCase):
    def test_destructive(self):
        for c in ["git reset --hard", "git reset --hard HEAD~1", "cd app && git checkout -- .", "git checkout .",
                  "git checkout -f main", "git restore src/a.kt", "git restore --worktree --staged x", "git clean -fd",
                  "git clean -xdf", "git stash", "git stash -u", "git stash push -m wip", "git switch --discard-changes main",
                  "git -C /p reset --hard origin/main"]:
            self.assertTrue(safetynet.is_destructive(c), c)

    def test_safe(self):
        for c in ["git status", "git diff", "git log --oneline", "git reset HEAD file", "git reset --soft HEAD~1",
                  "git restore --staged x", "git checkout main", "git checkout -b feature", "git stash list",
                  "git stash pop", "git clean -n", "git commit -am x", "echo git reset --hard-ly"]:
            self.assertFalse(safetynet.is_destructive(c), c)


class RecordAndRestore(unittest.TestCase):
    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True)

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.runs = Path(tempfile.mkdtemp())
        self.git("init", "-q")
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")
        (self.repo / "a.txt").write_text("one\n")
        (self.repo / "b.txt").write_text("keep\n")
        self.git("add", ".")
        self.git("commit", "-qm", "c1")

    def test_reset_hard_is_put_back_and_only_those_files(self):
        (self.repo / "a.txt").write_text("my uncommitted work\n")
        (self.repo / "new.txt").write_text("brand new\n")
        ref = undo.snapshot(self.repo, "step 1: git reset --hard", "ai-steps")
        self.git("reset", "--hard")
        self.git("clean", "-fq")
        (self.repo / "b.txt").write_text("changed after\n")  # a later change: must not be undone
        rec = safetynet.record(self.repo, "c1", ref, "git reset --hard && git clean -f", self.runs)
        # b.txt was changed into something new, not thrown away: no card for it, and Put back leaves it
        self.assertEqual(sorted(rec["files"]), ["a.txt", "new.txt"])
        lines = safetynet.log_file(self.runs).read_text().splitlines()
        safetynet.log_file(self.runs).write_text(json.dumps(rec) + "\n")
        got = safetynet.restore(rec["id"], self.runs)
        self.assertTrue(got["ok"], got)
        self.assertEqual((self.repo / "a.txt").read_text(), "my uncommitted work\n")
        self.assertEqual((self.repo / "new.txt").read_text(), "brand new\n")
        self.assertEqual((self.repo / "b.txt").read_text(), "changed after\n")
        self.assertEqual(safetynet.records("c1", self.runs)[0]["status"], "restored")
        self.assertIn("Already", safetynet.restore(rec["id"], self.runs)["msg"])
        self.assertTrue(lines)

    def test_nothing_discarded_no_card(self):
        ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("reset", "--hard")
        self.assertIsNone(safetynet.record(self.repo, "c1", ref, "git reset --hard", self.runs))


# The command from Rohit's GestureControl chat (2026-11-21) that raised a false card: a Python heredoc edits the
# project's file, then `git checkout -- app` runs in a throwaway copy in /tmp.
GC_COMMAND = (
    "python3 - <<'EOF'\n"
    "p='app/src/main/java/com/rohitvarma/gesturecontrol/WindowScrollCapture.kt'\n"
    "s=open(p).read()\n"
    "a='''        val scroller = findScrollable(service, windowId, bounds) ?: return null\n"
    "'''\n"
    "b='''        val scroller = findScrollable(service, windowId, bounds) ?: return null\n"
    "        Log.i(TAG, \"Window: scrolling\")\n"
    "'''\n"
    "assert a in s; s=s.replace(a,b)\n"
    "open(p,'w').write(s)\n"
    "EOF\n"
    "git diff app/src/main/java/com/rohitvarma/gesturecontrol/WindowScrollCapture.kt > /tmp/longshot.patch && "
    "cd /tmp/gc-longshot && git checkout -q -- app && git apply /tmp/longshot.patch && "
    "./gradlew :app:assembleDebug -q 2>&1 | tail -15"
)


class WhereItRuns(unittest.TestCase):
    def where(self, command, start="/proj"):
        return [str(w) if w is not None else None for _, w in safetynet.discards(command, start)]

    def test_follows_cd_and_dash_C(self):
        self.assertEqual(self.where(GC_COMMAND), ["/tmp/gc-longshot"])
        self.assertEqual(self.where("cd /tmp/x && git checkout -- ."), ["/tmp/x"])
        self.assertEqual(self.where("cd app && git checkout -- ."), ["/proj/app"])
        self.assertEqual(self.where("git -C /other reset --hard"), ["/other"])
        self.assertEqual(self.where("git reset --hard"), ["/proj"])
        self.assertEqual(self.where("(cd /tmp/y && git stash)"), ["/tmp/y"])
        self.assertEqual(self.where("cd ~/w && git clean -fd"), [str(Path.home() / "w")])

    def test_unknown_folder_still_counts(self):
        self.assertEqual(self.where('cd "$W" && git reset --hard'), [None])
        self.assertEqual(self.where("cd - && git reset --hard"), [None])
        self.assertEqual(self.where("git --work-tree=/x checkout -- ."), [None])
        # Claude's shell may already sit deeper than the project (SnappyWatchFace, tooling/): a relative climb out
        # can't be told, so it still counts; one from an absolute path can
        self.assertEqual(self.where("cd .. && git checkout -- ."), [None])
        self.assertEqual(self.where("git -C ../other reset --hard"), [None])
        self.assertEqual(self.where("cd app/.. && git stash"), ["/proj"])
        self.assertEqual(self.where("cd /tmp/x && cd ../y && git stash"), ["/tmp/x/../y"])
        self.assertEqual(self.where("(cd /tmp/a) && git reset --hard"), ["/proj"])  # the subshell's cd ends with it

    def test_heredoc_body_is_not_a_command(self):
        self.assertFalse(safetynet.is_destructive("cat > notes.md <<'EOF'\ngit reset --hard\nEOF\necho done"))
        self.assertFalse(safetynet.is_destructive("python3 - <<EOF\nimport os\nos.system('x')\nEOF"))
        self.assertTrue(safetynet.is_destructive("cat > n <<'EOF'\nhi\nEOF\ngit reset --hard"))


class OnlyWhatGitThrewAway(unittest.TestCase):
    def git(self, *a, repo=None):
        return subprocess.run(["git", "-C", str(repo or self.repo), *a], check=True, capture_output=True,
                              text=True).stdout

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve()
        self.runs = Path(tempfile.mkdtemp())
        self.git("init", "-q")
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")
        for n, body in (("a.txt", "one\n"), ("b.txt", "two\n")):
            (self.repo / n).write_text(body)
        self.git("add", ".")
        self.git("commit", "-qm", "c1")

    def record(self, command):
        return safetynet.record(self.repo, "c", self.ref, command, self.runs)

    def test_gesturecontrol_case_no_card(self):
        """The job's own edit in the project, git run on a copy elsewhere: nothing lost, no card."""
        copy = Path(tempfile.mkdtemp()).resolve() / "copy"
        subprocess.run(["git", "clone", "-q", str(self.repo), str(copy)], check=True)
        (copy / "a.txt").write_text("copy's change\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        (self.repo / "a.txt").write_text("the job's edit\n")  # the heredoc's edit
        self.git("checkout", "-q", "--", ".", repo=copy)  # cd /tmp/copy && git checkout -- .
        self.assertIsNone(self.record(f"python3 - <<'EOF'\nedit\nEOF\ncd {copy} && git checkout -q -- ."))
        self.assertEqual((self.repo / "a.txt").read_text(), "the job's edit\n")

    def test_edit_in_same_command_left_out(self):
        (self.repo / "a.txt").write_text("his work\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("checkout", "--", "a.txt")
        (self.repo / "b.txt").write_text("the job's edit\n")
        (self.repo / "made.txt").write_text("new\n")
        rec = self.record("git checkout -- a.txt; sed -i '' s/two/x/ b.txt; echo new > made.txt")
        self.assertEqual(rec["files"], ["a.txt"])

    def test_stash_and_clean(self):
        (self.repo / "a.txt").write_text("his work\n")
        (self.repo / "scratch.txt").write_text("his notes\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("stash", "-q")
        self.git("clean", "-fq")
        rec = self.record("git stash && git clean -f")
        self.assertEqual(sorted(rec["files"]), ["a.txt", "scratch.txt"])

    def test_deleted_tracked_file_is_not_git(self):
        (self.repo / "a.txt").write_text("his work\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("checkout", "--", "a.txt")
        (self.repo / "b.txt").unlink()  # rm b.txt in the same command: the job's doing, not git's
        self.assertEqual(self.record("git checkout -- a.txt && rm b.txt")["files"], ["a.txt"])

    def test_older_version_named_in_command(self):
        first = self.git("rev-parse", "HEAD").strip()
        (self.repo / "a.txt").write_text("second\n")
        self.git("commit", "-qam", "c2")
        (self.repo / "a.txt").write_text("his work\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("restore", "--source", first, "a.txt")
        self.assertEqual(self.record(f"git restore --source {first} a.txt")["files"], ["a.txt"])

    def test_reset_hard_from_project_subfolder(self):
        (self.repo / "app").mkdir()
        (self.repo / "app" / "c.txt").write_text("c\n")
        self.git("add", ".")
        self.git("commit", "-qm", "c3")
        (self.repo / "app" / "c.txt").write_text("his work\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("reset", "-q", "--hard")
        self.assertEqual(self.record("cd app && git reset --hard")["files"], ["app/c.txt"])

    def test_dismissed_card_hidden(self):
        (self.repo / "a.txt").write_text("his work\n")
        self.ref = undo.snapshot(self.repo, "s", "ai-steps")
        self.git("checkout", "--", "a.txt")
        rec = self.record("git checkout -- a.txt")
        self.assertEqual(len(safetynet.records("c", self.runs)), 1)
        with safetynet.log_file(self.runs).open("a") as f:
            f.write(json.dumps({"id": rec["id"], "update": {"status": "dismissed"}}) + "\n")
        self.assertEqual(safetynet.records("c", self.runs), [])


class Wired(unittest.TestCase):
    def test_both_engines_and_page(self):
        here = Path(safetynet.__file__).parent
        self.assertIn("safety_after", (here / "agent.py").read_text())
        self.assertIn("safetynet.record, folder, chat_now(), ref_, cmd_)", (here / "codex_agent.py").read_text())
        self.assertIn('if (who === "safety") return safetyHtml(text, a);', (here / "web" / "app.html").read_text())
        self.assertIn("/api/safety/", (here / "webapp.py").read_text())


if __name__ == "__main__":
    unittest.main()
