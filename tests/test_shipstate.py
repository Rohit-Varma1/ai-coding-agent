"""A project's ship line and Ship (shipstate.py, 2026-11-20)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shipstate  # noqa: E402

RELEASING = """| App | Slug | Source repository | Update manifest |
|---|---|---|---|
| Alarmy | `alarmy` | `Alarmy` | `alarmy-latest.json` |
| Gesture Control | `gesture-control` | `GestureControl` | `gesture-control-latest.json` |
"""


def git(folder, *a):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True,
                   capture_output=True)


class Ship(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        dl = self.root / "RohitDownloads"
        dl.mkdir()
        (dl / "RELEASING.md").write_text(RELEASING)
        (dl / "apps.json").write_text(json.dumps({"apps": [{"slug": "alarmy", "packageName": "com.x.alarmy"}]}))
        self.p = self.root / "Alarmy"
        self.p.mkdir()
        git(self.p, "init", "-q")
        (self.p / "a.txt").write_text("1")
        git(self.p, "add", "-A")
        git(self.p, "commit", "-qm", "one")
        first = subprocess.run(["git", "-C", str(self.p), "rev-parse", "--short=7", "HEAD"], capture_output=True,
                               text=True).stdout.strip()
        (dl / "alarmy-latest.json").write_text(json.dumps({"versionName": "0.2.97-dev", "commit": first}))
        (self.p / "a.txt").write_text("2")
        git(self.p, "commit", "-qam", "two")
        (self.p / "b.txt").write_text("new")

    def test_the_line_says_where_it_stands(self):
        st = shipstate.state(self.p, self.root, fresh=True)
        self.assertEqual(st["app"]["package"], "com.x.alarmy")
        self.assertEqual((st["uncommitted"], st["since"]), (1, 1))
        self.assertEqual(shipstate.words(st), "1 uncommitted · no remote branch · published 0.2.97-dev, 1 commit since")

    def test_right_after_a_release_leftovers_and_a_notes_commit_leave_nothing_to_ship(self):
        # GestureControl, 2026-11-22: "3 uncommitted" and Ship again right after his release, for .claude/,
        # .codex-attachments/ and an old handover note, plus the release chat's own notes commit
        (self.p / "b.txt").unlink()
        head = subprocess.run(["git", "-C", str(self.p), "rev-parse", "--short=7", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        (self.root / "RohitDownloads" / "alarmy-latest.json").write_text(json.dumps({"versionName": "0.2.98-dev", "commit": head}))
        (self.p / "docs" / "notes").mkdir(parents=True)
        (self.p / "docs" / "notes" / "releases.md").write_text("0.2.98-dev published\n")
        git(self.p, "add", "-A")
        git(self.p, "commit", "-qm", "Notes: published")
        for d in (".claude/worktrees", ".codex-attachments"):
            (self.p / d).mkdir(parents=True)
            (self.p / d / "x").write_text("x")
        (self.p / "handover-2026-10-21.md").write_text("old")
        subprocess.run(["git", "init", "-q", "--bare", str(self.root / "remote.git")], check=True)
        git(self.p, "remote", "add", "origin", str(self.root / "remote.git"))
        git(self.p, "push", "-q", "-u", "origin", "HEAD")
        with mock.patch.object(shipstate, "on_device", return_value="0.2.98-dev"):
            st = shipstate.state(self.p, self.root, phones=[{"serial": "s", "name": "Pixel 11 Pro"}], fresh=True)
        self.assertEqual((st["uncommitted"], st["since"], st["notes_since"], st["shipped"]), (0, 0, 1, True))
        self.assertEqual(sorted(st["leftovers"]), [".claude/", ".codex-attachments/", "handover-2026-10-21.md"])
        self.assertIn("nothing since (and 1 notes commit)", shipstate.words(st))
        # a real change still counts, and so does a phone on an older build
        (self.p / "a.txt").write_text("3")
        with mock.patch.object(shipstate, "on_device", return_value="0.2.97-dev"):
            st = shipstate.state(self.p, self.root, phones=[{"serial": "s", "name": "Pixel 11 Pro"}], fresh=True)
        self.assertEqual((st["uncommitted"], st["shipped"]), (1, False))
        git(self.p, "checkout", "--", "a.txt")
        with mock.patch.object(shipstate, "on_device", return_value="0.2.97-dev"):
            st = shipstate.state(self.p, self.root, phones=[{"serial": "s", "name": "Pixel 11 Pro"}], fresh=True)
        self.assertEqual((st["uncommitted"], st["shipped"]), (0, False))

    def test_which_build_each_phone_has(self):
        with mock.patch.object(shipstate, "on_device", return_value="0.2.96-dev"):
            st = shipstate.state(self.p, self.root, phones=[{"serial": "s", "name": "Pixel 11 Pro"}], fresh=True)
        self.assertIn("Pixel 11 Pro: 0.2.96-dev", shipstate.words(st))

    def test_the_card_version_when_theres_no_manifest(self):
        dl = self.root / "RohitDownloads"
        (dl / "alarmy-latest.json").unlink()
        (dl / "index.html").write_text('<article class="app-card"><p class="version development">Version 0.2.95-dev.abc1234 · '
                                       'Development</p><a href="alarmy-release-notes">x</a></article>')
        self.assertEqual(shipstate.published(dl, "alarmy"), {"version": "0.2.95-dev", "commit": "abc1234"})

    def test_a_project_without_an_app(self):
        other = self.root / "Notes"
        other.mkdir()
        st = shipstate.state(other, self.root, fresh=True)
        self.assertNotIn("app", st)

    def test_ship_prompt_is_his_go_ahead_and_follows_releasing(self):
        text = shipstate.ship_prompt("Alarmy", {"git": True, "uncommitted": 0, "unpushed": 0}, "Rohit")
        self.assertIn("go-ahead", text)
        self.assertIn("RELEASING.md", text)
        self.assertIn("unfinished work", text)


if __name__ == "__main__":
    unittest.main()
