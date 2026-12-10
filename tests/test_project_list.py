"""The project list (new chat, ai <name>): one entry per project. A second working copy made with `git worktree add`
(GestureControl-lantern) isn't a project of its own (Rohit, 2026-11-11: the new-chat list showed three GestureControls).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402


class ProjectList(unittest.TestCase):
    def listed(self, make):
        with tempfile.TemporaryDirectory() as d:
            root, side = Path(d) / "projects", Path(d) / "side"
            root.mkdir()
            side.mkdir()
            make(root, side)
            with mock.patch.object(ai, "ROOT", root), mock.patch.object(ai, "WORKTREES", side):
                return [p.name for p in ai.projects()]

    def test_worktree_copies_are_not_projects(self):
        def make(root, side):
            (root / "GestureControl" / ".git" / "worktrees" / "GestureControl-lantern").mkdir(parents=True)
            (root / "GestureControl-lantern").mkdir()
            (root / "GestureControl-lantern" / ".git").write_text(
                f"gitdir: {root}/GestureControl/.git/worktrees/GestureControl-lantern\n")
            (root / "GestureSeed" / ".git").mkdir(parents=True)  # its own repository: a project
            (root / "Notes").mkdir()  # no git at all: still a project
        self.assertEqual(self.listed(make), ["GestureControl", "GestureSeed", "Notes"])

    def test_ais_own_side_copies_stay(self):
        def make(root, side):
            (root / "GestureControl" / ".git").mkdir(parents=True)
            (side / "GestureControl-2").mkdir()
            (side / "GestureControl-2" / ".git").write_text(f"gitdir: {root}/GestureControl/.git/worktrees/GestureControl-2\n")
        self.assertEqual(self.listed(make), ["GestureControl", "GestureControl-2"])

    def test_a_submodule_style_git_file_is_kept(self):
        def make(root, side):
            (root / "Lib").mkdir()
            (root / "Lib" / ".git").write_text("gitdir: ../.git/modules/Lib\n")
        self.assertEqual(self.listed(make), ["Lib"])

    def test_short_name_finds_the_one_project(self):
        def make(root, side):
            (root / "GestureControl" / ".git" / "worktrees").mkdir(parents=True)
            for w in ("GestureControl-lantern", "GestureControl-update-check"):
                (root / w).mkdir()
                (root / w / ".git").write_text(f"gitdir: {root}/GestureControl/.git/worktrees/{w}\n")
        with tempfile.TemporaryDirectory() as d:
            root, side = Path(d) / "projects", Path(d) / "side"
            root.mkdir()
            side.mkdir()
            make(root, side)
            with mock.patch.object(ai, "ROOT", root), mock.patch.object(ai, "WORKTREES", side):
                self.assertEqual(ai.find_project("gesturec").name, "GestureControl")


if __name__ == "__main__":
    unittest.main()
