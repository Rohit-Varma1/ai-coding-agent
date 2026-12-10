"""A chat that stopped to wait for another chat's reply starts again by itself when the reply comes (Rohit, 2026-11-22:
"Should a stopped chat wake up by itself when the chat it's waiting on messages it?" "yes build it")."""
import inspect
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import peers  # noqa: E402


class Fixture(unittest.TestCase):
    """Two chats in one project: "c1" (Home misfire, key proj) and "c2" (Pixel pill, key proj~2), both working."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        (self.runs / "chats").mkdir()
        self.proj = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)})
        self.env.start()
        os.environ.pop("AI_QUIET", None)
        for key, chat, title in (("proj", "c1", "Home misfire"), ("proj~2", "c2", "Pixel pill")):
            self.working(key, chat, title)

    def tearDown(self):
        self.env.stop()

    def working(self, key, chat, title):
        (self.runs / f"{key}.json").write_text(json.dumps({"folder": str(self.proj), "status": "running", "pid": os.getpid(),
                                                            "chat": chat, "task": title, "started": time.time()}))
        (self.runs / f"{key}.agent").write_text(str(os.getpid()))
        (self.runs / "chats" / f"{chat}.json").write_text(json.dumps({"id": chat, "title": title, "updated": time.time(),
                                                                       "task": f"Test of waiting for another chat. {title} work"}))

    def stop(self, key):
        """The job ends: its record says done, its agent file is gone (the chat now waits for Rohit)."""
        j = json.loads((self.runs / f"{key}.json").read_text())
        j["status"] = "done"
        (self.runs / f"{key}.json").write_text(json.dumps(j))
        (self.runs / f"{key}.agent").unlink(missing_ok=True)

    def waits(self):
        return (json.loads(peers.wake_file(self.runs).read_text()) if peers.wake_file(self.runs).exists() else {}).get("waits") or {}


class Registering(Fixture):
    def test_wait_for_reply_registers_and_the_other_chat_is_told(self):
        ok, said = peers.send(self.proj, "proj", "Home misfire", "Tell me when you're done with the phone.", None,
                              self.runs, wait=True)
        self.assertTrue(ok)
        self.assertIn("starts you again by itself", said)
        self.assertEqual(self.waits()["c1"]["on_chat"], "c2")
        rest, got = peers.take([x.strip() for x in (self.runs / "proj~2.inbox").read_text().splitlines()])
        self.assertTrue(got[0]["wake"])
        self.assertEqual(got[0]["from_chat"], "c1")
        note = peers.message_note(got)
        self.assertIn("wait for your reply", note)
        self.assertIn("ai starts it again", note)

    def test_a_plain_message_or_an_ack_registers_nothing(self):
        peers.send(self.proj, "proj", "Home misfire", "FYI: I'm editing HomeGesture.kt", None, self.runs)
        peers.send(self.proj, "proj", "Home misfire", "Got it", None, self.runs, ack=True, wait=True)
        self.assertEqual(self.waits(), {})

    def test_waiting_on_a_chat_that_isnt_working_saves_and_registers(self):
        self.stop("proj~2")
        ok, said = peers.send(self.proj, "proj", "Home misfire", "Ping me when the pill is done", "Pixel pill",
                              self.runs, wait=True)
        self.assertTrue(ok, said)
        self.assertEqual(self.waits()["c1"]["on_chat"], "c2")
        self.assertTrue(peers.saved("c2", self.runs)[0]["wake"])


class Waking(Fixture):
    def wait_then_stop(self):
        peers.send(self.proj, "proj", "Home misfire", "Tell me when you're done with the phone.", None, self.runs, wait=True)
        self.stop("proj")  # c1 ends its turn: waiting

    def test_the_reply_wakes_the_waiting_chat_once(self):
        self.wait_then_stop()
        self.assertEqual(peers.due_wakes(set(), self.runs), [])  # nothing from c2 yet
        ok, said = peers.send(self.proj, "proj~2", "Pixel pill", "Done with the phone, it's yours.", "Home misfire", self.runs)
        self.assertTrue(ok, said)
        due = peers.due_wakes(set(), self.runs)
        self.assertEqual([d["chat"] for d in due], ["c1"])
        self.assertEqual(due[0]["on_name"], "Pixel pill")
        peers.woke("c1", self.runs)
        self.assertEqual(peers.due_wakes(set(), self.runs), [])  # never twice for one reply

    def test_a_reply_that_names_no_chat_reaches_the_waiting_one(self):
        # a real run (2026-11-22): ChatGPT replied without `to`, was told "no other chat is working", and the reply was lost
        self.wait_then_stop()
        ok, said = peers.send(self.proj, "proj~2", "Pixel pill", "Done with the phone.", None, self.runs)
        self.assertTrue(ok, said)
        self.assertIn("starts it again now", said)
        self.assertEqual([d["chat"] for d in peers.due_wakes(set(), self.runs)], ["c1"])

    def test_a_reply_by_an_old_or_cut_name_reaches_the_waiting_one(self):
        self.wait_then_stop()  # (real run: "Test of waiting for another chat. The…", its name before it got a title)
        ok, said = peers.send(self.proj, "proj~2", "Pixel pill", "Done.", "Test of waiting for another chat. Home…", self.runs)
        self.assertTrue(ok, said)
        self.assertEqual([d["chat"] for d in peers.due_wakes(set(), self.runs)], ["c1"])

    def test_a_misspelled_name_never_wakes_the_waiting_chat(self):
        self.wait_then_stop()
        ok, said = peers.send(self.proj, "proj~2", "Pixel pill", "Done.", "Keyboard lightz", self.runs)
        self.assertFalse(ok)
        self.assertEqual(peers.due_wakes(set(), self.runs), [])

    def test_an_unnamed_reply_with_another_chat_working_asks_which(self):
        self.wait_then_stop()
        self.working("proj~3", "c3", "Keyboard lights")
        ok, said = peers.send(self.proj, "proj~2", "Pixel pill", "Done.", None, self.runs)
        self.assertFalse(ok)
        self.assertIn("waiting for you", said)

    def test_the_note_names_the_waiting_chat(self):
        self.assertIn('to: "Home misfire"', peers.message_note([{"from": "Home misfire", "text": "x", "wake": True}]))

    def test_a_reply_left_unread_as_its_run_ended_still_wakes(self):
        # the review (2026-11-22): keep_unread dropped who it was from, so it never matched the wait
        self.wait_then_stop()
        peers.keep_unread("c1", [{"from": "Pixel pill", "from_key": "proj~2", "from_chat": "c2", "text": "done",
                                  "at": time.time()}], self.runs)
        self.assertEqual([d["chat"] for d in peers.due_wakes(set(), self.runs)], ["c1"])

    def test_a_reply_that_itself_waits_records_its_wait(self):
        self.wait_then_stop()
        peers.send(self.proj, "proj~2", "Pixel pill", "Done; tell me once you've checked it.", None, self.runs, wait=True)
        self.assertEqual(self.waits()["c2"]["on_chat"], "c1")

    def test_the_wake_note_says_to_wait_again_on_an_early_reply(self):
        self.assertIn("message it again with wait_for_reply true", peers.WAKE_NOTE)

    def test_the_wake_note_shows_as_ais_note(self):
        import chats
        self.assertTrue(chats.WOKE_RE.match(peers.WAKE_NOTE.format(name="Pixel pill")))

    def test_an_acknowledgement_never_wakes(self):
        self.wait_then_stop()
        peers.send(self.proj, "proj~2", "Pixel pill", "Got it, will tell you.", "Home misfire", self.runs, ack=True)
        self.assertEqual(peers.due_wakes(set(), self.runs), [])

    def test_another_chat_s_message_doesnt_wake_it(self):
        self.wait_then_stop()
        peers.save_for("c1", [{"from": "Keyboard", "from_key": "kb", "from_chat": "c9", "text": "hi", "at": time.time()}], self.runs)
        self.assertEqual(peers.due_wakes(set(), self.runs), [])

    def test_not_while_it_is_running(self):
        self.wait_then_stop()
        peers.send(self.proj, "proj~2", "Pixel pill", "Done.", "Home misfire", self.runs)
        self.assertEqual(peers.due_wakes({"c1"}, self.runs), [])  # Rohit messaged it meanwhile: its run reads it

    def test_his_own_message_ends_the_wait(self):
        self.wait_then_stop()
        peers.wake_clear("c1", self.runs)  # ai.start of a new run in c1
        peers.send(self.proj, "proj~2", "Pixel pill", "Done.", "Home misfire", self.runs)
        self.assertEqual(peers.due_wakes(set(), self.runs), [])

    def test_a_reply_read_during_the_run_ends_the_wait(self):
        peers.send(self.proj, "proj", "Home misfire", "Tell me when done.", None, self.runs, wait=True)
        peers.wake_done("c1", [{"from": "Pixel pill", "from_chat": "c2", "text": "done", "at": time.time()}], self.runs)
        self.assertEqual(self.waits(), {})

    def test_an_ack_read_during_the_run_keeps_the_wait(self):
        peers.send(self.proj, "proj", "Home misfire", "Tell me when done.", None, self.runs, wait=True)
        peers.wake_done("c1", [{"from": "Pixel pill", "from_chat": "c2", "text": "ok", "ack": True, "at": time.time()}], self.runs)
        self.assertIn("c1", self.waits())

    def test_an_old_wait_is_dropped(self):
        self.wait_then_stop()
        peers.send(self.proj, "proj~2", "Pixel pill", "Done.", "Home misfire", self.runs)
        later = time.time() + peers.WAKE_HOURS * 3600 + 60
        self.assertEqual(peers.due_wakes(set(), self.runs, now=later), [])
        self.assertEqual(self.waits(), {})

    def test_two_chats_cant_wake_each_other_all_day(self):
        for _ in range(peers.MAX_WAKES):
            peers.wait_for("c1", "c2", "proj~2", "Pixel pill", self.runs)
            peers.save_for("c1", [{"from": "Pixel pill", "from_chat": "c2", "text": "more", "at": time.time()}], self.runs)
            self.assertEqual(len(peers.due_wakes(set(), self.runs)), 1)
            peers.woke("c1", self.runs)
            peers.take_saved("c1", self.runs)
        peers.wait_for("c1", "c2", "proj~2", "Pixel pill", self.runs)
        peers.save_for("c1", [{"from": "Pixel pill", "from_chat": "c2", "text": "again", "at": time.time()}], self.runs)
        self.assertEqual(peers.due_wakes(set(), self.runs), [])


class Wiring(unittest.TestCase):
    def test_both_runners_offer_it_and_end_the_wait(self):
        import agent
        import codex_agent
        for mod in (agent, codex_agent):
            src = inspect.getsource(mod)
            self.assertIn('"wait_for_reply"', src, mod.__name__)
            self.assertIn('bool(data.get("wait_for_reply"))', src, mod.__name__)
            self.assertIn("peers.wake_done(", src, mod.__name__)

    def test_a_new_run_clears_the_wait_and_the_server_wakes(self):
        src = (ROOT / "ai.py").read_text()
        start = src[src.index("def start(folder: Path, task: str"):]
        body = start[:start.index("\ndef ", 10)]
        self.assertIn("peers.wake_clear(chat", body)
        # only once the run has started (a refused start keeps the wait), and not for ai's own follow-ups: called after
        # the job is written in the terminal (foreground) run and after its process started in the background one (the
        # second review of "Carry on after a plan limit resets", 2026-11-24: a terminal run never cleared it)
        began = body[body.index("    def his_run_began() -> None:"):body.index("    if foreground:\n        his_run_began()")]
        self.assertIn("peers.wake_clear(chat", began)
        self.assertIn("if not his_follow_up:", began)
        self.assertLess(body.index("write_job(folder, job)"), body.index("    if foreground:\n        his_run_began()"))
        self.assertLess(body.index('job["pid"] = proc.pid'), body.rindex("    his_run_began()"))
        self.assertIn("his_follow_up = follow_up and not internal", body)
        rem = (ROOT / "remote.py").read_text()
        self.assertIn("wake_waiting(ai, code_dir)", rem)

    def test_the_server_wakes_quietly_for_a_test_chat_and_only_once(self):
        import remote
        runs = Path(tempfile.mkdtemp())
        (runs / "chats").mkdir()
        (runs / "chats" / "c1.json").write_text(json.dumps({"id": "c1", "test": True}))
        spawned = []
        fake = SimpleNamespace(RUNS=runs, read_job_file=lambda f: None, running=lambda j: False,
                               chats=SimpleNamespace(load=lambda r, c: json.loads((runs / "chats" / f"{c}.json").read_text())))
        peers.wait_for("c1", "c2", "proj~2", "Pixel pill", runs)
        peers.save_for("c1", [{"from": "Pixel pill", "from_chat": "c2", "text": "done", "at": time.time()}], runs)
        with mock.patch.object(remote.subprocess, "Popen", lambda cmd, **kw: spawned.append((cmd, kw["env"]))):
            self.assertEqual(remote.wake_waiting(fake, Path("/x")), ["c1"])
            self.assertEqual(remote.wake_waiting(fake, Path("/x")), [])
        self.assertEqual(spawned[0][0][-3:], ["_wake", "c1", "Pixel pill"])
        self.assertEqual(spawned[0][1].get("AI_QUIET"), "1")

    def test_the_woken_turn_says_it_is_from_ai(self):
        self.assertIn("not from Rohit", peers.WAKE_NOTE)
        self.assertIn("{name}", peers.WAKE_NOTE)


if __name__ == "__main__":
    unittest.main()
