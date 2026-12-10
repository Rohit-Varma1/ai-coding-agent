"""Chat history links (history.py): reading which chat committed what from its conversation, linking commits to chats
(not to copies of them, nor ai's snapshots), the notes a job gets, who_changed, and a note for an earlier chat that
goes only on Rohit's Send. No model is called.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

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
import chats  # noqa: E402
import history  # noqa: E402
import peers  # noqa: E402
import team  # noqa: E402


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


def use(tid, name, inp, ts, cwd):
    return json.dumps({"type": "assistant", "timestamp": iso(ts), "cwd": cwd, "message": {"content": [
        {"type": "tool_use", "id": tid, "name": name, "input": inp}]}}, separators=(",", ":")) + "\n"


def result(tid, text, ts, cwd):
    return json.dumps({"type": "user", "timestamp": iso(ts), "cwd": cwd, "message": {"content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": False}]}}, separators=(",", ":")) + "\n"


def git(repo, *args, when=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    if when:
        env.update(GIT_AUTHOR_DATE=f"@{int(when)} +0000", GIT_COMMITTER_DATE=f"@{int(when)} +0000")
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True).stdout


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.runs = self.tmp / "runs"
        (self.runs / "chats").mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)})
        self.env.start()
        os.environ.pop("AI_QUIET", None)
        self.projects = self.tmp / "claude-projects"
        self.cp = mock.patch.object(history, "CLAUDE_PROJECTS", self.projects)
        self.cp.start()
        self.repo = (self.tmp / "App").resolve()
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "Keyboard.kt").write_text("".join(f"line {i}\n" for i in range(1, 41)))
        (self.repo / "AGENTS.md").write_text("notes\n")
        (self.repo / "build.gradle.kts").write_text("versionCode = 1\nversionName = \"1.0\"\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "First version", when=time.time() - 30 * 86400)
        self.convos = self.projects / history.slug(self.repo)
        self.convos.mkdir(parents=True)

    def tearDown(self):
        self.cp.stop()
        self.env.stop()

    def chat(self, cid, name, session, engine="claude", **more):
        rec = {"id": cid, "folder": str(self.repo), "kind": "ai", "session": session, "topic": name, "title": "",
               "engine": engine, "updated": time.time() - 3600, **more}
        (self.runs / "chats" / f"{cid}.json").write_text(json.dumps(rec))
        return rec

    def commit_by(self, session, subject, change, when, quiet=True):
        """A chat changes a file and commits it as chats do (-q, then the log line), written to its conversation."""
        path = self.repo / change
        path.write_text(path.read_text() + f"change at {when}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", subject, when=when)
        sha = git(self.repo, "rev-parse", "HEAD").strip()
        f = self.convos / f"{session}.jsonl"
        cmd = f'cd {self.repo} && git add -A && git commit -q -m "{subject}" && git log --oneline -1'
        with open(f, "a") as fh:
            fh.write(use(f"e{when}", "Edit", {"file_path": str(path), "old_string": "a", "new_string": "b"}, when - 60,
                         str(self.repo)))
            fh.write(use(f"t{when}", "Bash", {"command": cmd}, when - 2, str(self.repo)))
            fh.write(result(f"t{when}", f"{sha[:8]} {subject}", when + 1, str(self.repo)))
        return sha


class Reading(Base):
    def test_commit_steps_and_edits_read_incrementally(self):
        f = self.convos / "s1.jsonl"
        now = time.time()
        f.write_text(use("t1", "Bash", {"command": "git commit -q -m 'Fix the key'"}, now, "/x")
                     + use("e1", "Edit", {"file_path": "/x/a.kt"}, now, "/x"))
        entry = {}
        self.assertTrue(history.scan_file(f, entry))
        self.assertIn("t1", entry["pending"])  # no result yet: still running
        self.assertEqual(entry["edits"], {"/x/a.kt": history._when(iso(now))})
        with open(f, "a") as fh:
            fh.write(result("t1", "abc1234 Fix the key", now + 3, "/x"))
            fh.write('{"half a line')  # being written: read next time
        self.assertTrue(history.scan_file(f, entry))
        self.assertEqual(entry["pending"], {})
        self.assertEqual(len(entry["events"]), 1)
        self.assertEqual(entry["events"][0]["cwd"], "/x")
        self.assertEqual(entry["off"], f.stat().st_size - len('{"half a line'))
        self.assertFalse(history.scan_file(f, entry))  # nothing new

    def test_copies_of_sent_requests_are_not_read(self):
        f = self.convos / "s3.jsonl"
        now = time.time()
        blob = json.dumps({"type": "api-request-blob", "message": {"content": [
            {"type": "tool_use", "id": "t0", "name": "Bash", "input": {"command": "git commit -m old"}},
            {"type": "tool_use", "id": "e0", "name": "Edit", "input": {"file_path": "/x/a.kt"}}]}}) + "\n"
        f.write_text(use("e1", "Edit", {"file_path": "/x/a.kt"}, now, "/x") + blob)
        entry = {}
        history.scan_file(f, entry)
        self.assertEqual(entry["edits"], {"/x/a.kt": history._when(iso(now))})  # not dated 1970 by the copy
        self.assertEqual(entry["pending"], {})

    def test_a_step_never_finished_still_counts(self):
        f = self.convos / "s2.jsonl"
        old = time.time() - history.ORPHAN_AFTER - 100
        f.write_text(use("t1", "Bash", {"command": "git commit -m x"}, old, "/x"))
        entry = {}
        history.scan_file(f, entry)
        self.assertEqual(len(entry["events"]), 1)


class Linking(Base):
    def test_each_commit_goes_to_the_chat_that_made_it(self):
        now = time.time()
        self.chat("aaa111", "Samsung Fold keyboard theming issue", "s-fold")
        self.chat("bbb222", "Keyboard default dark skin flash", "s-flash")
        fold = self.commit_by("s-fold", "Keyboard theme: ?123 gets its cover", "src/Keyboard.kt", now - 9 * 3600)
        flash = self.commit_by("s-flash", "Keyboard theme: the base check never hides the skin", "src/Keyboard.kt", now - 600)
        history.refresh(self.repo)
        att = history.attribute(self.repo)
        self.assertEqual(att[fold]["chat"], "aaa111")
        self.assertEqual(att[flash]["chat"], "bbb222")
        self.assertEqual(att[fold]["how"], "subject")

    def test_snapshots_are_nobodys(self):
        now = time.time()
        self.chat("aaa111", "A", "s-a")
        self.commit_by("s-a", "ai snapshot: step 4: sed -i", "src/Keyboard.kt", now - 100)
        history.refresh(self.repo)
        self.assertEqual(history.attribute(self.repo), {})

    def test_a_copy_of_the_conversation_never_takes_the_commit(self):
        now = time.time()
        self.chat("aaa111", "Fold", "s-fold")
        sha = self.commit_by("s-fold", "Cover for ?123", "src/Keyboard.kt", now - 3600)
        # an edited message or a fork: a copy repeating the original's steps, under a session no chat knows
        (self.convos / "s-copy.jsonl").write_text((self.convos / "s-fold.jsonl").read_text())
        history.refresh(self.repo)
        self.assertEqual(history.attribute(self.repo)[sha]["chat"], "aaa111")
        history.note_fork("s-copy")  # ask_earlier_chat's copies are never even read
        self.assertNotIn("s-copy", [p.stem for p in history.session_paths(self.repo)])

    def test_two_chats_at_once_without_a_subject_are_nobodys(self):
        now = time.time()
        self.chat("aaa111", "A", "s-a")
        self.chat("bbb222", "B", "s-b")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "Mystery", when=now - 100)
        sha = git(self.repo, "rev-parse", "HEAD").strip()
        for s, start in (("s-a", now - 110), ("s-b", now - 104)):  # each its own commit step, both running then
            (self.convos / f"{s}.jsonl").write_text(use("t", "Bash", {"command": "git commit -F msg.txt"}, start,
                                                        str(self.repo)) + result("t", "ok", now - 90, str(self.repo)))
        history.refresh(self.repo)
        self.assertNotIn(sha, history.attribute(self.repo))


class Notes(Base):
    def setUp(self):
        super().setUp()
        now = time.time()
        self.chat("aaa111", "Samsung Fold keyboard theming issue", "s-fold")
        self.chat("bbb222", "Keyboard default dark skin flash", "s-flash")
        self.sha = self.commit_by("s-fold", "Keyboard theme: ?123 gets its cover", "src/Keyboard.kt", now - 9 * 3600)
        self.commit_by("s-fold", "Notes", "AGENTS.md", now - 9 * 3600 + 30)
        history.refresh(self.repo)

    def test_a_file_note_once_and_never_for_its_own_change(self):
        told = set()
        note = history.file_note(self.repo, "src/Keyboard.kt", "bbb222", told=told)
        self.assertTrue(note.startswith(history.NOTE_HEAD), note)
        self.assertIn("«Samsung Fold keyboard theming issue» (Claude chat aaa111", note)
        self.assertIn(self.sha[:7], note)
        self.assertEqual(history.file_note(self.repo, "src/Keyboard.kt", "bbb222", told=told), "")  # once per job
        self.assertEqual(history.file_note(self.repo, "src/Keyboard.kt", "aaa111"), "")  # its own change
        self.assertEqual(history.file_note(self.repo, "AGENTS.md", "bbb222"), "")  # notes change every job

    def test_a_version_bump_alone_gets_no_note(self):
        g = self.repo / "build.gradle.kts"
        now = time.time()
        g.write_text("versionCode = 2\nversionName = \"1.1\"\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "Release 1.1", when=now - 50)
        with open(self.convos / "s-fold.jsonl", "a") as fh:
            fh.write(use("tv", "Bash", {"command": 'git commit -q -m "Release 1.1"'}, now - 52, str(self.repo)))
            fh.write(result("tv", "ok", now - 49, str(self.repo)))
        history.refresh(self.repo)
        self.assertEqual(history.file_note(self.repo, "build.gradle.kts", "bbb222"), "")

    def test_the_note_as_the_window_shows_it(self):
        item = history.note_item(history.file_note(self.repo, "src/Keyboard.kt", "bbb222"))
        self.assertEqual(item["kind"], "heads")
        self.assertEqual(item["file"], "src/Keyboard.kt")
        self.assertEqual(item["chats"], [{"id": "aaa111", "name": "Samsung Fold keyboard theming issue"}])
        self.assertTrue(item["text"].startswith("«Samsung Fold keyboard theming issue» changed it "), item["text"])
        self.assertNotIn("»)", item["text"])

    def test_uncommitted_edits_are_named(self):
        now = time.time()
        k = self.repo / "src" / "Keyboard.kt"
        k.write_text(k.read_text() + "work in progress\n")
        with open(self.convos / "s-fold.jsonl", "a") as fh:
            fh.write(use("e9", "Edit", {"file_path": str(k)}, now - 30, str(self.repo)))
        history.refresh(self.repo)
        note = history.file_note(self.repo, str(k), "bbb222")
        self.assertIn("edited it", note)
        self.assertIn("not committed yet", note)

    def test_start_note_lists_other_chats_only(self):
        note = history.start_note(self.repo, "bbb222")
        self.assertIn("«Samsung Fold keyboard theming issue»", note)
        self.assertIn("Keyboard theme: ?123 gets its cover", note)
        self.assertEqual(history.start_note(self.repo, "aaa111"), "")

    def test_who_changed_names_the_chat(self):
        out = history.who_changed(self.repo, "src/Keyboard.kt", "", "bbb222")
        self.assertIn(self.sha[:7], out)
        self.assertIn("by «Samsung Fold keyboard theming issue» (Claude chat aaa111", out)
        self.assertIn("ask_earlier_chat", out)
        lines = history.who_changed(self.repo, "src/Keyboard.kt", "41", "bbb222")  # the line the Fold chat added
        self.assertIn(self.sha[:7], lines)
        self.assertIn("by «Samsung Fold", lines)
        self.assertIn("First version", history.who_changed(self.repo, "src/Keyboard.kt", "1-3"))
        self.assertIn("not made by a chat ai knows of", history.who_changed(self.repo, "src/Keyboard.kt", "1-3"))
        self.assertIn("isn't in this project", history.who_changed(self.repo, "/etc/hosts"))


class Asking(Base):
    def test_finding_the_chat(self):
        self.chat("aaa111", "Samsung Fold keyboard theming issue", "s-fold")
        self.chat("bbb222", "Keyboard default dark skin flash", "s-flash")
        self.assertEqual(history.find_chat(self.repo, "aaa111")[0]["id"], "aaa111")
        self.assertEqual(history.find_chat(self.repo, "«samsung fold keyboard theming issue»")[0]["id"], "aaa111")
        self.assertEqual(history.find_chat(self.repo, "Fold")[0]["id"], "aaa111")
        self.assertIn("More than one", history.find_chat(self.repo, "Keyboard")[1])
        self.assertIn("this chat", history.find_chat(self.repo, "aaa111", me="aaa111")[1])
        self.assertIn("No ai chat", history.find_chat(self.repo, "nothing like it")[1])

    def test_ask_runs_on_a_read_only_copy_and_the_copy_is_remembered(self):
        import asyncio
        self.chat("aaa111", "Fold", "s-fold")
        seen = {}

        async def fake_consult(engine, folder, prompt, model, effort, session, say, owner, lead, pictures=None,
                               fork=False, rules=None, read_only=False):
            seen.update(engine=engine, session=session, fork=fork, read_only=read_only, prompt=prompt, rules=rules)
            say("git show 9e3de7a")
            return {"text": "I changed the check; I tested on the Fold only.", "session": "s-copy", "error": None}
        said = []
        with mock.patch.object(team, "consult", fake_consult):
            text, ok, rec = asyncio.run(history.ask_tool(self.repo, "bbb222", "Flash chat", "Rohit", "Fold",
                                                         "Did you test the Pixel?", lambda n, l: said.append((n, l))))
        self.assertTrue(ok)
        self.assertEqual((seen["session"], seen["fork"], seen["read_only"]), ("s-fold", True, True))
        self.assertIn("«Flash chat»", seen["prompt"])
        self.assertIn("Did you test the Pixel?", seen["prompt"])
        self.assertEqual(said, [("Fold", "git show 9e3de7a")])
        m = history.ASKED_RE.match(text)
        self.assertEqual((m.group(1), m.group(2)), ("Fold", "aaa111"))
        self.assertIn("s-copy", json.loads(history.forks_file().read_text()))

    def test_a_working_chat_is_messaged_instead(self):
        import asyncio
        self.chat("aaa111", "Fold", "s-fold")
        (self.runs / "app.json").write_text(json.dumps({"chat": "aaa111", "status": "running", "pid": os.getpid()}))
        text, ok, _ = asyncio.run(history.ask_tool(self.repo, "", "x", "Rohit", "aaa111", "why?", lambda n, l: None))
        self.assertFalse(ok)
        self.assertIn("message_other_chat", text)

    def test_read_only_commands(self):
        for cmd in ("git log --oneline -5 -- a.kt", "sed -n 1,20p a.kt", "cat a.kt | grep x", "git show abc -- a.kt"):
            self.assertTrue(team.reads_only(cmd), cmd)
        for cmd in ("sed -i s/a/b/ a.kt", "echo x > f", "adb logcat -d", "git commit -m x", "./gradlew test",
                    "sed -n 5p a && sed -i s/a/b/ a"):
            self.assertFalse(team.reads_only(cmd), cmd)


class Sharing(Base):
    def test_only_send_delivers_and_it_reads_as_a_shared_note(self):
        fold = self.chat("aaa111", "Fold", "s-fold")
        text, ok, sh = history.share_tool(self.repo, "bbb222", "Keyboard default dark skin flash", "Fold",
                                          "Your ?123 change made the base check run more; fixed in 27b246a.")
        self.assertTrue(ok)
        self.assertTrue(history.SHARE_RE.match(text))
        self.assertEqual(peers.saved("aaa111"), [])  # nothing until he taps Send
        self.assertEqual([s["id"] for s in history.open_shares("bbb222")], [sh["id"]])
        got = history.decide(sh["id"], "send")
        self.assertTrue(got["ok"])
        self.assertEqual(got["share"]["status"], "sent")
        saved = peers.saved(fold["id"])
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0]["shared"])
        note = peers.queued(saved, self.repo)[0]["note"]
        self.assertIn("a later chat in this project", note)
        self.assertIn("Rohit read it and chose to send it", note)
        items = chats._peer_items(note)
        card = json.loads(items[0][1])
        self.assertEqual((items[0][0], card["name"], card.get("shared")), ("peer", "Keyboard default dark skin flash", True))
        self.assertIn("27b246a", card["text"])
        self.assertIn("Already sent", history.decide(sh["id"], "send")["msg"])  # never twice

    def test_not_now_sends_nothing(self):
        self.chat("aaa111", "Fold", "s-fold")
        _, _, sh = history.share_tool(self.repo, "bbb222", "B", "aaa111", "note")
        self.assertEqual(history.decide(sh["id"], "decline")["share"]["status"], "declined")
        self.assertEqual(peers.saved("aaa111"), [])
        self.assertEqual(history.open_shares("bbb222"), [])

    def test_refusals(self):
        self.chat("aaa111", "Fold", "s-fold")
        self.assertFalse(history.share_tool(self.repo, "bbb222", "B", "aaa111", "")[1])
        self.assertFalse(history.share_tool(self.repo, "bbb222", "B", "aaa111", "x" * 2000)[1])
        self.assertFalse(history.share_tool(self.repo, "aaa111", "B", "aaa111", "to myself")[1])


class LeadIn(Base):
    def test_left_messages_go_ahead_of_his_words_and_read_back_apart(self):
        saved = [{"from": "Receipt cent mismatch fix", "text": "Your change broke the totals; fixed in 4a6aec7.",
                  "at": time.time(), "shared": True}]
        sent = peers.with_lead("Where do things stand?", saved, self.repo)
        self.assertTrue(sent.startswith(peers.PEER_HEAD))
        self.assertTrue(sent.endswith("\n\nWhere do things stand?"))
        lead, words = peers.split_lead(sent)
        self.assertEqual(words, "Where do things stand?")
        card = json.loads(chats._peer_items(lead)[0][1])
        self.assertEqual((card["name"], card.get("shared")), ("Receipt cent mismatch fix", True))
        self.assertEqual(peers.with_lead("hi", [], self.repo), "hi")
        got = peers.queued(saved, self.repo)
        self.assertEqual(peers.owed_acks(got, []), [])  # answered to Rohit, not to a chat that has ended
        peers.keep_unread("ccc333", got)  # kept for a later run: still his shared note
        self.assertTrue(peers.saved("ccc333")[0]["shared"])
        self.assertEqual(peers.split_lead("hi"), ("", "hi"))
        import lessons
        self.assertEqual(lessons.his_words(sent, Path("/tmp/x.jsonl")), "Where do things stand?")
        f = self.tmp / "lead.jsonl"
        f.write_text(json.dumps({"type": "user", "timestamp": iso(time.time()), "message": {"content": sent}}) + "\n")
        with mock.patch.object(chats, "session_file", return_value=f):
            items, _ = chats.transcript("x", rich=True)
        self.assertEqual([w for w, _ in items], ["peer", "you"])
        self.assertEqual(items[1][1], "Where do things stand?")


class Window(Base):
    def test_cards_and_notes_in_the_chat(self):
        sh_data, _ = history.share(self.chat("aaa111", "Fold", "s-fold"), "Fixed your check.", "bbb222", "B", self.repo)
        note = history.NOTE_HEAD + ("src/Keyboard.kt: «Fold» (Claude chat aaa111, waiting, last active 9h ago) changed it "
                                    "yesterday 22:53 (9h ago) in 9e3de7a \"Cover\". If what you're chasing could come "
                                    "from that, who_changed shows which lines, and ask_earlier_chat asks the chat why "
                                    "and what it tested.)")
        now = time.time()
        f = self.tmp / "convo.jsonl"
        lines = [
            json.dumps({"type": "user", "timestamp": iso(now), "message": {"content": "why does the skin flash?"}}),
            json.dumps({"type": "attachment", "timestamp": iso(now), "attachment": {"type": "hook_additional_context",
                                                                                     "content": [note]}}),
            use("a1", "mcp__ai__ask_earlier_chat", {"chat": "Fold", "question": "Did you test the Pixel?"}, now, "/x").strip(),
            result("a1", history.asked_reply({"id": "aaa111", "topic": "Fold"}, "Only the Fold."), now, "/x").strip(),
            use("s1", "mcp__ai__share_with_earlier_chat", {"chat": "Fold", "message": "Fixed your check."}, now, "/x").strip(),
            result("s1", history.share_reply(sh_data), now, "/x").strip(),
        ]
        f.write_text("\n".join(lines) + "\n")
        with mock.patch.object(chats, "session_file", return_value=f):
            items, _ = chats.transcript("x", rich=True)
        links = [json.loads(t) for w, t in items if w == "link"]
        self.assertEqual([x["kind"] for x in links], ["heads", "asked", "share"])
        self.assertEqual(links[0]["chats"], [{"id": "aaa111", "name": "Fold"}])
        self.assertEqual((links[1]["chat"], links[1]["name"], links[1]["text"]), ("aaa111", "Fold", "Only the Fold."))
        self.assertEqual((links[2]["id"], links[2]["status"]), (sh_data["id"], "asked"))
        history.decide(sh_data["id"], "send")
        with mock.patch.object(chats, "session_file", return_value=f):
            items, _ = chats.transcript("x", rich=True)
        self.assertEqual(json.loads([t for w, t in items if w == "link"][-1])["status"], "sent")
        self.assertFalse([t for w, t in items if w == "you" and "From ai" in t])  # never shown as his words


if __name__ == "__main__":
    unittest.main()
