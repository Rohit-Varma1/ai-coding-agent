"""Move to ai cloud and back (Rohit, 2026-11-15: "about to leave, so the Mac would be off; maybe
before leaving I can do handoff and it gets hand off to cloud"). The Mac's files are never changed by a move; the box's
copy gets the Mac's branch, commit and unfinished work, and refuses (changing nothing) when it has work of its own; the
way back needs the Mac exactly as the chat left it. CASES.md "Move to ai cloud". The real moves (both engines, the box
started from off, the page) are real runs, not these.
Run: .venv/bin/python -m unittest tests.test_cloud_move -v   (from the claude-agent folder)"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cloudmove  # noqa: E402


def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def status(cwd):
    return subprocess.run(["git", "-C", str(cwd), "status", "--porcelain"], capture_output=True, text=True).stdout.splitlines()


class Moves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.mac, self.box = t / "mac", t / "box"
        self.mac.mkdir()
        sh(self.mac, "init", "-q", "-b", "main")
        sh(self.mac, "config", "user.email", "t@t"); sh(self.mac, "config", "user.name", "t")
        (self.mac / "notes.txt").write_text("one\ntwo\n")
        (self.mac / "gone.txt").write_text("bye\n")
        (self.mac / ".gitignore").write_text("local.properties\n")
        (self.mac / "local.properties").write_text("sdk.dir=MAC\n")
        sh(self.mac, "add", "-A"); sh(self.mac, "commit", "-qm", "init")
        subprocess.run(["git", "clone", "-q", str(self.mac), str(self.box)], check=True)
        sh(self.box, "config", "user.email", "t@t"); sh(self.box, "config", "user.name", "t")
        (self.box / "local.properties").write_text("sdk.dir=BOX\n")
        # the Mac moves on: a commit not on the box, then unfinished work (a change, a new file, a deletion, staged)
        (self.mac / "notes.txt").write_text("one\ntwo\nthree\n")
        sh(self.mac, "commit", "-qam", "three")
        (self.mac / "notes.txt").write_text("one\ntwo\nthree\nfour (not committed)\n")
        (self.mac / "added.txt").write_text("new\n")
        (self.mac / "gone.txt").unlink()
        (self.mac / "staged.txt").write_text("staged\n"); sh(self.mac, "add", "staged.txt")

    def tearDown(self):
        self.tmp.cleanup()

    def mac_state(self):
        return (sh(self.mac, "status", "--porcelain"), sh(self.mac, "rev-parse", "HEAD"), sh(self.mac, "branch", "--show-current"),
                sh(self.mac, "diff", "--cached", "--name-only"), sh(self.mac, "stash", "list"))

    def move(self):
        snap = cloudmove.snapshot(self.mac)
        sh(self.mac, "update-ref", "refs/ai-move/c1", snap["commit"])  # as send() does (and pushes it over SSH)
        sh(self.box, "fetch", "-q", "-f", str(self.mac), "refs/ai-move/c1:refs/ai-move/c1")
        return snap, cloudmove.apply_work(self.box, {**snap, "chat": "c1"})

    def back(self, snap):
        """The box worked on: a commit of its own, more unfinished work, one of the moved new files deleted."""
        (self.box / "boxfile.txt").write_text("from the box\n"); sh(self.box, "add", "boxfile.txt")
        sh(self.box, "commit", "-qm", "box commit", "--", "boxfile.txt")
        (self.box / "notes.txt").write_text("one\ntwo\nthree\nfour (not committed)\nfive (box)\n")
        (self.box / "staged.txt").unlink()
        boxsnap = cloudmove.snapshot(self.box, "back")
        sh(self.box, "update-ref", "refs/ai-back/c1", boxsnap["commit"])  # as give() does
        sh(self.mac, "fetch", "-q", str(self.box), "refs/ai-back/c1")
        return boxsnap, cloudmove.apply_work(self.mac, {**boxsnap, "chat": "c1"}, expect={"head": snap["head"], "commit": snap["commit"]})

    def test_the_macs_files_are_never_changed_by_a_move(self):
        before = self.mac_state()
        snap = cloudmove.snapshot(self.mac)
        self.assertEqual(self.mac_state(), before)
        self.assertEqual(sorted(snap["changed"]), ["added.txt", "gone.txt", "notes.txt", "staged.txt"])
        self.assertEqual(snap["ignored_skipped"], ["local.properties"])
        self.assertEqual((snap["branch"], snap["tree"]), ("main", cloudmove.files_tree(self.mac)))

    def test_the_box_gets_the_branch_commit_and_unfinished_work(self):
        snap, why = self.move()
        self.assertIsNone(why)
        self.assertEqual(sh(self.box, "rev-parse", "HEAD"), snap["head"])  # the Mac's unpushed commit is there
        self.assertEqual((self.box / "notes.txt").read_text(), "one\ntwo\nthree\nfour (not committed)\n")
        self.assertEqual((self.box / "added.txt").read_text(), "new\n")
        self.assertFalse((self.box / "gone.txt").exists())
        self.assertEqual((self.box / "local.properties").read_text(), "sdk.dir=BOX\n")  # the box keeps its own
        for line in (" M notes.txt", " D gone.txt", "?? added.txt", "?? staged.txt"):  # uncommitted there too
            self.assertIn(line, status(self.box))
        self.assertEqual(sh(self.box, "for-each-ref", "refs/ai-move"), "")  # its ref is gone

    def test_a_brand_new_copy_with_no_commit(self):
        empty = Path(self.tmp.name) / "empty"
        sh(Path(self.tmp.name), "init", "-q", str(empty))
        snap = cloudmove.snapshot(self.mac)
        sh(self.mac, "update-ref", "refs/ai-move/c1", snap["commit"])
        sh(empty, "fetch", "-q", str(self.mac), "refs/ai-move/c1:refs/ai-move/c1")
        self.assertIsNone(cloudmove.apply_work(empty, {**snap, "chat": "c1"}))
        self.assertEqual((sh(empty, "branch", "--show-current"), sh(empty, "rev-parse", "HEAD")), ("main", snap["head"]))
        self.assertIn("?? added.txt", status(empty))

    def test_the_boxs_own_uncommitted_work_is_kept(self):
        (self.box / "notes.txt").write_text("box edit\n")
        _, why = self.move()
        self.assertIn("work of its own not committed", why)
        self.assertEqual((self.box / "notes.txt").read_text(), "box edit\n")

    def test_a_second_chat_of_the_same_project_moves_too(self):  # real run 2026-11-15: it was refused
        self.move()
        _, why = self.move()
        self.assertIsNone(why)
        (self.box / "notes.txt").write_text("changed on the box since\n")  # the box's chat has worked on it: refused
        _, why = self.move()
        self.assertIn("work of its own not committed", why)
        self.assertEqual((self.box / "notes.txt").read_text(), "changed on the box since\n")

    def test_the_boxs_own_commits_are_kept(self):
        (self.box / "box.txt").write_text("x\n"); sh(self.box, "add", "box.txt"); sh(self.box, "commit", "-qm", "box")
        mine = sh(self.box, "rev-parse", "HEAD")
        _, why = self.move()
        self.assertIn("commits this side doesn't have", why)
        self.assertEqual(sh(self.box, "rev-parse", "HEAD"), mine)

    def test_no_branch_or_not_its_own_repo_is_refused(self):
        sh(self.mac, "checkout", "-q", "--detach")
        with self.assertRaises(cloudmove.Refused):
            cloudmove.snapshot(self.mac)
        (self.mac / "sub").mkdir()
        with self.assertRaises(cloudmove.Refused):
            cloudmove.snapshot(self.mac / "sub")

    # ---- the way back

    def test_back_brings_the_boxs_commits_and_work(self):
        snap, _ = self.move()
        boxsnap, why = self.back(snap)
        self.assertIsNone(why)
        self.assertEqual(sh(self.mac, "rev-parse", "HEAD"), boxsnap["head"])  # the box's commit, on main
        self.assertEqual(sh(self.mac, "branch", "--show-current"), "main")
        self.assertEqual((self.mac / "notes.txt").read_text(), "one\ntwo\nthree\nfour (not committed)\nfive (box)\n")
        self.assertEqual((self.mac / "boxfile.txt").read_text(), "from the box\n")
        self.assertFalse((self.mac / "staged.txt").exists())  # deleted on the box: deleted here, not left behind
        self.assertTrue((self.mac / "added.txt").exists())
        self.assertEqual((self.mac / "local.properties").read_text(), "sdk.dir=MAC\n")
        self.assertEqual(cloudmove.files_tree(self.mac), boxsnap["tree"])
        self.assertIn(" M notes.txt", status(self.mac))  # uncommitted, as on the box

    def test_back_is_refused_when_the_mac_changed_since(self):
        snap, _ = self.move()
        (self.mac / "notes.txt").write_text("edited on the Mac after the move\n")
        _, why = self.back(snap)
        self.assertEqual(why, "changed")
        self.assertEqual((self.mac / "notes.txt").read_text(), "edited on the Mac after the move\n")
        note = cloudmove.changed_note(self.mac, {"head": snap["head"], "commit": snap["commit"]})
        self.assertIn("files changed: notes.txt", note)
        self.assertIn("Nothing was changed on either side", note)

    def test_back_is_refused_when_the_mac_has_new_commits(self):
        snap, _ = self.move()
        sh(self.mac, "add", "-A"); sh(self.mac, "commit", "-qm", "on the Mac")
        _, why = self.back(snap)
        self.assertEqual(why, "changed")


class Paths(unittest.TestCase):
    def test_mac_paths_become_the_boxs_and_back(self):
        mac = str(cloudmove.MAC_ROOT)
        text = f'{{"cwd": "{mac}/Audio Steps", "dir": "{cloudmove.encoded(mac)}-Audio-Steps"}}'
        boxed = cloudmove.to_box(text)
        self.assertEqual(boxed, '{"cwd": "/home/ubuntu/projects/Audio Steps", "dir": "-home-ubuntu-projects-Audio-Steps"}')
        self.assertEqual(cloudmove.to_mac(boxed), text)
        self.assertEqual(cloudmove.to_mac(boxed, "/Users/x/AndroidStudioProjects"),
                         '{"cwd": "/Users/x/AndroidStudioProjects/Audio Steps", "dir": "-Users-x-AndroidStudioProjects-Audio-Steps"}')

    def test_only_projects_in_androidstudioprojects(self):
        self.assertEqual(cloudmove.box_folder(cloudmove.MAC_ROOT / "GestureControl"), "/home/ubuntu/projects/GestureControl")
        self.assertIsNone(cloudmove.box_folder(Path("/tmp/x")))
        self.assertIsNone(cloudmove.box_folder(cloudmove.MAC_ROOT / "a" / "b"))


class Files(unittest.TestCase):
    def test_conversation_files_go_where_the_other_side_finds_them(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            sid, thread = "11111111-2222-3333-4444-555555555555", "01a1dfdb-cb01-7690-83ba-6e4e3b2b98f1"
            mac = str(cloudmove.MAC_ROOT)
            claude = home / ".claude/projects" / cloudmove.encoded(mac + "/P") / f"{sid}.jsonl"
            claude.parent.mkdir(parents=True); claude.write_text(json.dumps({"cwd": mac + "/P"}) + "\n")
            codex_home, codex_chats = home / ".config/claude-agent/codex-home", home / ".config/claude-agent/runs/codex-chats"
            roll = codex_home / "sessions/2026/11/15" / f"rollout-2026-11-15T10-38-05-{thread}.jsonl"
            roll.parent.mkdir(parents=True); roll.write_text(json.dumps({"cwd": mac + "/P"}) + "\n")
            codex_chats.mkdir(parents=True); (codex_chats / f"{thread}.jsonl").write_text("{}\n")
            with mock.patch.object(Path, "home", return_value=home):
                files = cloudmove.conversation_files([sid, thread], "/home/ubuntu/projects/P", cloudmove.to_box,
                                                     codex_home, codex_chats, required=sid)
                with self.assertRaises(cloudmove.Refused):
                    cloudmove.conversation_files(["missing"], "/x", cloudmove.to_box, codex_home, codex_chats, required="missing")
            paths = sorted(f["path"] for f in files)
            self.assertEqual(paths, sorted([f".claude/projects/-home-ubuntu-projects-P/{sid}.jsonl",
                                            f".config/claude-agent/codex-home/sessions/2026/11/15/{roll.name}",
                                            f".config/claude-agent/runs/codex-chats/{thread}.jsonl"]))
            claude_out = next(f for f in files if f["path"].startswith(".claude"))
            self.assertIn("/home/ubuntu/projects/P", base64.b64decode(claude_out["data"]).decode())

    def test_writing_stays_in_the_home_folder_and_moves_an_older_rollout_aside(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            thread = "01a1dfdb-cb01-7690-83ba-6e4e3b2b98f1"
            older = home / ".config/claude-agent/codex-home/sessions/2026/11/14" / f"rollout-2026-11-14T09-00-00-{thread}.jsonl"
            older.parent.mkdir(parents=True); older.write_text("old\n")
            new = f".config/claude-agent/codex-home/sessions/2026/11/15/rollout-2026-11-15T10-38-05-{thread}.jsonl"
            b = lambda t: base64.b64encode(t.encode()).decode()
            with mock.patch.object(Path, "home", return_value=home):
                cloudmove.write_files([{"path": new, "data": b("new\n")}, {"path": "../outside.txt", "data": b("x")}],
                                      home / "old")
            self.assertEqual((home / new).read_text(), "new\n")
            self.assertFalse(older.exists())
            self.assertTrue((home / "old" / older.name).exists())
            self.assertFalse((home.parent / "outside.txt").exists())

    def test_a_chats_team_and_helper_picks_go_with_it(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            (runs / "team-sessions.json").write_text(json.dumps({"c1": {"chatgpt": "t1"}, "c2": {"claude": "s2"}}))
            (runs / "helper-picks.json").write_text(json.dumps({"c1": {"n": 2}}))
            got = cloudmove.side_entries(runs, "c1")
            self.assertEqual(got, {"team-sessions.json": {"chatgpt": "t1"}, "helper-picks.json": {"n": 2}})
            other = Path(d) / "other"; other.mkdir()
            (other / "team-sessions.json").write_text(json.dumps({"c2": {"claude": "s2"}}))
            cloudmove.put_side_entries(other, "c1", got)
            self.assertEqual(json.loads((other / "team-sessions.json").read_text()),
                             {"c2": {"claude": "s2"}, "c1": {"chatgpt": "t1"}})


class Progress(unittest.TestCase):
    def test_a_move_whose_process_has_gone_reads_as_cut_off(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            (runs / "moves").mkdir()
            dead = subprocess.Popen(["true"]); dead.wait()
            cloudmove.status_file(runs, "c1").write_text(json.dumps({"state": "moving", "pid": dead.pid, "started": time.time() - 30}))
            self.assertEqual(cloudmove.read_status(runs, "c1")["state"], "cut")
            mover = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "cloudmove"])
            try:
                cloudmove.status_file(runs, "c1").write_text(json.dumps({"state": "moving", "pid": mover.pid, "started": time.time() - 30}))
                self.assertEqual(cloudmove.read_status(runs, "c1")["state"], "moving")
                mover.kill(); time.sleep(0.3)  # killed, not yet reaped: a zombie still reads as gone
                self.assertEqual(cloudmove.read_status(runs, "c1")["state"], "cut")
            finally:
                mover.kill(); mover.wait()
            cloudmove.status_file(runs, "c1").write_text(json.dumps({"state": "moving", "pid": os.getpid(), "started": time.time() - 30}))
            self.assertEqual(cloudmove.read_status(runs, "c1")["state"], "cut")  # a live process that isn't a move
            cloudmove.status_file(runs, "c1").write_text(json.dumps({"state": "moving", "started": time.time() - 120}))
            self.assertEqual(cloudmove.read_status(runs, "c1")["state"], "cut")  # never got going


class Notify(unittest.TestCase):
    def test_his_phone_hears_how_it_ended_but_never_in_a_test(self):
        class AI:
            CONFIG = {"phone_remote": True, "ntfy_server": "https://ntfy.example"}
        sent = []
        with mock.patch("remote.ntfy_topic", return_value="topic"), \
                mock.patch("urllib.request.urlopen", side_effect=lambda req, timeout: sent.append(json.loads(req.data)) or mock.MagicMock()), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_QUIET", None)
            cloudmove.notify(AI, "☁ Safe to close your Mac", "“x” is on ai cloud now.", "https://box/c/1")
            os.environ["AI_QUIET"] = "1"
            cloudmove.notify(AI, "quiet", "never sent")
        self.assertEqual([(m["title"], m["click"]) for m in sent], [("☁ Safe to close your Mac", "https://box/c/1")])


class OnTheBox(unittest.TestCase):
    def transcript(self, *texts):
        import chats
        rows = [{"type": "user", "timestamp": "2026-11-15T10:47:00Z", "message": {"role": "user", "content": t}} for t in texts]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(r) + "\n" for r in rows))
            with mock.patch.object(chats, "session_file", return_value=f):
                return chats.transcript("s", 50, live={}, rich=True)[0]

    def test_ais_notes_show_as_notes_not_his_messages(self):  # real run 2026-11-15: it showed as his own message
        got = self.transcript("Remember HERON.", cloudmove.MOVE_NOTE, cloudmove.BACK_NOTE)
        self.assertEqual([w for w, _ in got], ["you", "note", "note"])
        self.assertIn("Moved here from your Mac", got[1][1])
        self.assertIn("Back on your Mac", got[2][1])


class Wording(unittest.TestCase):
    SRC = (ROOT / "cloudmove.py").read_text()

    def test_neither_side_is_told_to_commit_the_moved_work(self):  # real run 2026-11-15: it committed and pushed it
        for note in (cloudmove.MOVE_NOTE, cloudmove.BACK_NOTE):
            self.assertIn("don't commit them just because they moved", note)
            self.assertIn("same conversation", note)

    def test_the_record_is_read_after_the_stop(self):  # real run 2026-11-15: a new chat's conversation id came too late
        self.assertLess(self.SRC.index("was_running = stop_here(ai, folder, chat_id)"),
                        self.SRC.index("record = ai.chats.load(ai.RUNS, chat_id) or record"))

    def test_the_box_side_runs_detached(self):  # a Mac closing mid-move doesn't cut the box's half in two
        self.assertIn("setsid nohup .venv/bin/python cloudmove.py receive-file", self.SRC)

    def test_the_server_reaches_cloudbox(self):  # real run 2026-11-15: a local import hid it ("cannot access local variable")
        self.assertEqual((ROOT / "webapp.py").read_text().count("import cloudbox"), 1)

    def test_safe_to_close_only_after_the_box_has_it(self):
        page = (ROOT / "web" / "app.html").read_text()
        at = page.index('if (state === "done") {')
        self.assertIn("Safe to close your Mac", page[at:at + 900])
        self.assertNotIn("Safe to close", page[:at].split("async function movePoll(")[1])


if __name__ == "__main__":
    unittest.main()


class TheMacsCopy(unittest.TestCase):
    """2026-11-16: his moved Clipboard chat, which ended on a card, still sat in the Mac's Needs you with answers to
    tap (a tap was only refused). On ai cloud it needs him; on the Mac it only says where it went."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import sessions
        self.sessions = sessions
        self.runs = Path(tempfile.mkdtemp())
        self.view = {"chat": "c1", "folder": "/x/Clipboard", "kind": "ai", "live": True, "ended": time.time(), "seen": 0,
                     "asked": {"question": "Can you leave the Pixel on its home screen for 2 minutes?",
                               "options": ["Phone is free now", "Later"]}}

    def test_not_in_needs_you_once_moved(self):
        self.assertEqual(self.sessions.group_of(dict(self.view), "done", self.runs, ahead=0), "Needs you")
        moved = {**self.view, "moved": True}
        self.assertFalse(self.sessions.needs_you(moved, "done", self.runs))
        self.assertNotIn(self.sessions.group_of(moved, "done", self.runs, ahead=1), ("Needs you", "Ready to merge"))

    def test_back_on_the_mac_it_needs_him_again(self):
        self.assertTrue(self.sessions.needs_you({**self.view, "moved": False}, "done", self.runs))

    def test_its_row_has_no_answers(self):
        import webapp
        fake = mock.Mock()
        fake.question_answered.return_value = False
        fake.job_name.return_value = "Clipboard panel style effects"
        fake.project_label.return_value = "Clipboard"
        fake.chat_when.return_value = ""
        fake.sessions = self.sessions
        st = mock.patch.object(webapp, "_row_remind", lambda *a: None)
        st.start()
        self.addCleanup(st.stop)
        row = webapp._row(fake, {**self.view, "moved": True}, "done", False, False)
        self.assertIsNone(row["ask"])
        self.assertEqual(row["prev"], "☁ On ai cloud: answer it there")
        self.assertTrue(row["moved"])
        with mock.patch.object(webapp, "_preview", lambda *a: "Snow, Satin and Haze…"):
            here = webapp._row(fake, dict(self.view), "done", True, False)
        self.assertEqual(here["ask"]["options"], ["Phone is free now", "Later"])

    def test_the_card_in_the_chat_points_to_ai_cloud(self):
        page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
        self.assertIn("const away = live && S.chat?.moved && !S.chat?.running ? S.chat.moved : null;", page)
        self.assertIn("☁ This chat is on ai cloud now: ", page)
        self.assertIn('if (away) return `<div class="ask done away', page)  # .done: no answers to tap
