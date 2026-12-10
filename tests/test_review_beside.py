"""A card's review beside his answer (ai.review_beside; Rohit, 2026-11-25: "start on what user said..then when gemini
responds..chatgpt looks into that... like seamless"), and the teammate's approval shown before the second opinion
("gemini didnt share there review"). How the run ends and where the points go: test_run_endings Beside."""
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import settings  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

APPROVED = "APPROVED\nIN SHORT: Result: meets your ask · Work: fine · Report: fine"
CHANGES = "CHANGES NEEDED\nIN SHORT: a gap\n- [must fix · sometimes · read in code · code] x"


class Runs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        self.p = mock.patch.object(ai, "RUNS", self.runs)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.d.cleanup()


class ThePage(Runs):
    def test_shown_while_its_process_lives(self):
        ai.side_review_file("c1").write_text(json.dumps({"pid": os.getpid(), "partner": "gemini", "lead": "chatgpt",
                                                         "began": 5.0e9, "kind": "review"}))
        ai.side_review_file("c1").with_suffix(".status").write_text(json.dumps(
            {"what": "Gemini is checking ChatGPT's work: reading Overlay.kt…"}))
        got = webapp._side_review(ai, {"kind": "ai", "chat": "c1"})
        self.assertEqual(got, {"partner": "Gemini", "lead": "ChatGPT", "began": 5.0e9, "what": "reading Overlay.kt",
                               "second": False})

    def test_a_record_from_before_the_mac_booted_is_stale(self):  # (a pid reused after a crash or a restart)
        ai.side_review_file("c1").write_text(json.dumps({"pid": os.getpid(), "partner": "gemini", "began": 5.0}))
        with mock.patch.object(ai, "boot_time", lambda: 1000.0):
            self.assertIsNone(ai.side_review("c1"))

    def test_two_reviews_in_one_chat_keep_their_own_files(self):
        self.assertNotEqual(ai.side_review_file("c1", 1), ai.side_review_file("c1", 2))
        for pid, began, who in ((os.getpid(), 5.0e9, "gemini"), (os.getppid(), 6.0e9, "claude")):
            ai.side_review_file("c1", pid).write_text(json.dumps({"pid": pid, "partner": who, "began": began}))
        self.assertEqual(ai.side_review("c1")["partner"], "claude")  # the latest shows

    def test_gone_once_its_process_is_gone_or_none(self):
        ai.side_review_file("c1").write_text(json.dumps({"pid": 999999, "partner": "gemini", "lead": "chatgpt"}))
        self.assertIsNone(webapp._side_review(ai, {"kind": "ai", "chat": "c1"}))
        self.assertIsNone(webapp._side_review(ai, {"kind": "ai", "chat": "c2"}))
        self.assertIsNone(webapp._side_review(ai, {"kind": "app", "chat": "c1"}))

    def test_the_chat_view_carries_it_and_the_page_draws_it(self):
        self.assertIn('"side_review": _side_review(ai, view)', inspect.getsource(webapp))
        html = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("mateLiveHtml(c) + sideReviewHtml(c)", html)
        self.assertIn("starts on it at once", html)
        self.assertIn("its points reach ${esc(r.lead)} as soon as they're ready", html)


class HisStop(Runs):
    def test_his_stop_stops_it(self):
        ai.side_review_file("c1", 4242).write_text(json.dumps({"pid": 4242, "began": 5.0e9}))
        ps = mock.Mock(stdout="/opt/homebrew/bin/python3 -I /x/claude-agent/ai.py _job gesturecontrol 1\n")
        with mock.patch.object(ai, "alive", lambda pid: True), mock.patch.object(ai.subprocess, "run", return_value=ps), \
                mock.patch.object(ai.os, "kill") as kill:
            self.assertTrue(ai.stop_beside("c1"))
        kill.assert_called_once_with(4242, ai.signal.SIGINT)

    def test_never_a_process_that_isnt_ai(self):  # (a pid reused by something else)
        ai.side_review_file("c1", 4242).write_text(json.dumps({"pid": 4242, "began": 5.0e9}))
        ps = mock.Mock(stdout="/Applications/Safari.app/Contents/MacOS/Safari\n")
        with mock.patch.object(ai, "alive", lambda pid: True), mock.patch.object(ai.subprocess, "run", return_value=ps), \
                mock.patch.object(ai.os, "kill") as kill:
            self.assertFalse(ai.stop_beside("c1"))
        kill.assert_not_called()

    def test_his_stop_with_only_the_review_running(self):
        import remote
        self.assertIn('if his and stop_beside((job or {}).get("chat")):', inspect.getsource(ai.stop))
        self.assertIn('ai.stop_beside(view.get("chat"))', inspect.getsource(webapp._send))
        self.assertIn('ai.stop_beside(view.get("chat"))', inspect.getsource(remote._send_to_chat))

    def test_a_stop_anywhere_is_caught(self):
        self.assertIn("signal.signal(signal.SIGINT, signal.default_int_handler)", inspect.getsource(ai.review_beside_pending))

    def test_never_itself_and_nothing_without_one(self):
        ai.side_review_file("c1").write_text(json.dumps({"pid": os.getpid()}))
        self.assertFalse(ai.stop_beside("c1"))
        self.assertFalse(ai.stop_beside("c9"))
        self.assertFalse(ai.stop_beside(None))

    def test_wired_into_his_stop_only(self):
        src = inspect.getsource(ai.stop)
        self.assertIn('    if his:\n        stop_beside(job.get("chat"))', src)


class TheReviewer(unittest.TestCase):
    def test_it_is_told_the_files_may_move(self):
        src = inspect.getsource(ai.teammate_turn)
        self.assertIn("files can change under you", src)
        # the lead's edits aren't blamed on it: since the card's job ended (his answer may start before the review)
        self.assertIn('if touched and beside and chat_ran_since(job.get("chat"), float(job.get("ended") or review_began)):', src)
        # and the second opinion beside his answer too
        self.assertIn("beside=beside)", inspect.getsource(ai.second_opinion))
        self.assertIn("second_opinion(folder, job, mate, lead, result, review, beside=True)", inspect.getsource(ai.review_beside))

    def test_the_old_take_leaves_the_lane_to_the_next_run(self):
        self.assertIn('if holder.get("beside"):  # the review beside his answer waits for it now', inspect.getsource(ai.take_begin))

    def test_the_note_waits_for_the_runs_process(self):
        src = inspect.getsource(ai.deliver_beside)
        self.assertIn('if j.get("pid") and alive(j["pid"]):', src)  # start clears the inbox before it launches it
        self.assertIn("tell=False", src)  # a refused follow-up looks again, never "your message wasn't read"

    def test_its_lines_go_to_its_own_log(self):
        for fn in (ai.teammate_turn, ai.second_opinion, ai.take_for_review):
            self.assertIn("team_log(folder)", inspect.getsource(fn))
            self.assertNotIn("runner.Out(str(log_file(folder)))", inspect.getsource(fn))
        self.assertEqual(ai.team_log(Path("/x")), ai.log_file(Path("/x")))
        with mock.patch.dict(ai._TEAM_LOG, {"/x": Path("/side.log")}):
            self.assertEqual(ai.team_log(Path("/x")), Path("/side.log"))

    def test_the_job_process_runs_it_after_the_job(self):
        self.assertIn("run_job(in_lane(argv[1], int(argv[2]) if len(argv) > 2 else 1))\n        review_beside_pending(own_err=True)",
                      inspect.getsource(ai.main))

    def test_the_old_takes_live_line_leaves_the_lane_alone(self):
        self.assertIn('if not holder.get("beside"):', inspect.getsource(ai.take_begin))


class ApprovalShownFirst(Runs):
    """2026-11-25, Rohit: "gemini didnt share there review...once gemini approves only then claude checks": the
    teammate's approval is drawn as soon as it approves, and the second opinion's working line says so."""

    def test_the_working_line_says_the_teammate_approved(self):
        self.assertIn('f"{team.NAMES[after]} approved · "', inspect.getsource(ai.teammate_turn))

    def test_kept_once_then_updated_by_the_second_opinion(self):
        rec = {"id": "c1", "last": {"ended": 10.0}, "team_checks": [{"at": 3.0, "check": {"verdict": "approved"}}]}
        saved = {}
        job = {"chat": "c1", "ended": 10.0, "result": "answer"}
        with mock.patch.object(ai.chats, "load", lambda r, c: json.loads(json.dumps(saved.get("r") or rec))), \
                mock.patch.object(ai.chats, "save", lambda r, x: saved.__setitem__("r", x)):
            ai.keep_beside_check(job, {"partner": "gemini", "verdict": "approved", "text": APPROVED, "round": 1})
            first = saved["r"]
            self.assertEqual([c["at"] for c in first["team_checks"]], [3.0, 10.0])
            self.assertEqual(first["last"]["team_check"]["verdict"], "approved")
            ai.keep_beside_check(job, {"partner": "gemini", "verdict": "approved", "text": APPROVED, "round": 1,
                                       "second": {"partner": "claude", "verdict": "approved", "text": APPROVED}})
        after = saved["r"]
        self.assertEqual([c["at"] for c in after["team_checks"]], [3.0, 10.0])  # replaced, not dropped or doubled
        self.assertEqual(after["team_checks"][1]["check"]["second"]["partner"], "claude")

    def test_review_beside_keeps_it_before_the_second(self):
        src = inspect.getsource(ai.review_beside)
        self.assertLess(src.index("keep_beside_check(job, dict(check))"), src.index("second_opinion(folder"))


class TheNote(unittest.TestCase):
    def test_working_and_after(self):
        w = team.review_note("gemini", CHANGES, 1, 2, lead="chatgpt", beside="working")
        self.assertIn("finished while you were already working on Rohit's reply", w)
        self.assertIn("His reply decides", w)
        self.assertIn("still applies to the work as it is now", w)
        self.assertNotIn("waited for Rohit's reply", w)
        a = team.review_note("gemini", CHANGES, 2, 2, lead="chatgpt", beside="after")
        self.assertIn("after you had already answered Rohit's reply", a)
        self.assertIn("This was the last review round", a)  # (a follow-up of ai's own: the rounds go on)
        w2 = team.review_note("gemini", CHANGES, 2, 2, lead="chatgpt", beside="working")
        self.assertNotIn("This was the last review round", w2)  # his reply started them afresh
        self.assertTrue(w.startswith(team.REVIEW_HEAD.format(partner="Gemini")))  # drawn as the teammate's card

    def test_no_beside_unchanged(self):
        held = team.review_note("gemini", CHANGES, 1, 2, lead="chatgpt", held=True)
        self.assertIn("this review waited for Rohit's reply", held)


class TheSetting(unittest.TestCase):
    def test_on_by_default_and_on_the_settings_page(self):
        self.assertTrue(settings.DEFAULTS["review_beside"])
        self.assertTrue(any(e.get("key") == "review_beside" and e.get("group") == "Team mode" for e in webapp.settings_schema(ai)))
        with mock.patch.dict(ai.CONFIG, {"review_beside": False}):
            self.assertFalse(ai.review_beside_on())


class HeldCardShown(Runs):
    """A review beside his card is kept on the chat record only (deliver_beside); the page reads a live job's file,
    which never gets it, so the card waiting for his answer was hidden (2026-11-28, «Fold Visual Recents animation»:
    "don't see chatgpt reviews except 1st one")."""

    def view(self, job_check=None, same_start=True):
        import chats
        proj = Path(self.d.name) / "Proj"
        proj.mkdir(exist_ok=True)
        held = {"partner": "chatgpt", "verdict": "changes", "text": CHANGES, "round": 1, "held": True}
        chats.save(self.runs, {"id": "c1", "folder": str(proj), "kind": "ai", "created": 1.0, "updated": 2.0,
                               "last": {"status": "done", "started": 100.0, "ended": 200.0, "team_check": held}})
        job = {"chat": "c1", "folder": str(proj), "status": "done", "started": 100.0 if same_start else 300.0,
               "ended": 200.0, "result": "x", "asked": {"question": "q"}}
        if job_check:
            job["team_check"] = job_check
        with mock.patch.object(ai, "projects", lambda: [proj]):
            ai.write_job(proj, job)
            ai._VIEWS["at"] = 0.0
            return ai.find_view("c1")

    def test_the_held_review_shows(self):
        self.assertEqual((self.view() or {}).get("team_check", {}).get("verdict"), "changes")

    def test_the_jobs_own_review_wins(self):
        own = {"partner": "chatgpt", "verdict": "approved", "text": APPROVED, "round": 1}
        self.assertEqual(self.view(own)["team_check"]["verdict"], "approved")

    def test_a_newer_job_doesnt_take_an_older_review(self):
        self.assertFalse((self.view(same_start=False) or {}).get("team_check"))


class CheckingInTheList(Runs):
    """A turn without a card ends at once and its review works beside it (2026-11-28): the list shows the chat under
    Running with what the teammate is doing, not as finished or needing him, while the review's file lives."""

    def view(self, side=True, checking=True):
        import chats
        proj = Path(self.d.name) / "Proj"
        proj.mkdir(exist_ok=True)
        chats.save(self.runs, {"id": "c1", "folder": str(proj), "kind": "ai", "created": 1.0, "updated": 2.0,
                               "last": {"status": "done", "started": 100.0, "ended": 200.0}})
        ai.write_job(proj, {"chat": "c1", "folder": str(proj), "status": "done", "started": 100.0, "ended": 200.0,
                            "result": "Changed the list order.", **({"checking": True} if checking else {})})
        if side:
            ai.side_review_file("c1").write_text(json.dumps({"pid": os.getpid(), "partner": "chatgpt", "lead": "claude",
                                                             "began": 5.0e9, "kind": "review"}))
            ai.side_review_file("c1").with_suffix(".status").write_text(json.dumps(
                {"what": "ChatGPT is checking Claude's work: running the tests…"}))
        with mock.patch.object(ai, "projects", lambda: [proj]):
            ai._VIEWS["at"] = 0.0
            return ai.find_view("c1")

    def test_checking_while_the_review_works(self):
        v = self.view()
        self.assertTrue(v["checking"])
        self.assertEqual(ai.sessions.group_of(v, "done", self.runs), "Running")
        self.assertFalse(ai.sessions.needs_you(v, "done", self.runs))
        self.assertEqual(webapp._preview(ai, v, "done"), "ChatGPT is checking Claude's work: running the tests")

    def test_not_once_the_review_is_gone(self):  # (its process ended, or crashed: the flag alone counts for nothing)
        v = self.view(side=False)
        self.assertFalse(v["checking"])
        self.assertNotEqual(ai.sessions.group_of(v, "done", self.runs), "Running")
        self.assertEqual(webapp._preview(ai, v, "done"), "Changed the list order.")

    def test_a_card_waiting_is_not_checking(self):  # (its card shows: he's the one it waits for)
        import chats
        v = self.view()
        chats.update(self.runs, "c1", last={"status": "done", "started": 100.0, "ended": 200.0, "asked": {"question": "A or B?"}})
        job = ai.read_job(Path(self.d.name) / "Proj")
        ai.write_job(Path(self.d.name) / "Proj", {**job, "asked": {"question": "A or B?"}})
        with mock.patch.object(ai, "projects", lambda: [Path(self.d.name) / "Proj"]):
            ai._VIEWS["at"] = 0.0
            self.assertFalse(ai.find_view("c1").get("checking"))

    def test_a_short_follow_up_ended_while_the_review_works(self):  # (the real run: the late take's reply took the lane)
        self.assertTrue(self.view(checking=False).get("checking"))


class CheckingLaneTaken(CheckingInTheList):
    """Another chat in the project took the lane while the review works: the chat record's last still says checking
    (the xhigh review 2026-11-28: it dropped out of Running)."""

    def test_still_checking_from_the_record(self):
        import chats
        proj = Path(self.d.name) / "Proj"
        proj.mkdir(exist_ok=True)
        chats.save(self.runs, {"id": "c1", "folder": str(proj), "kind": "ai", "created": 1.0, "updated": 2.0,
                               "last": {"status": "done", "started": 100.0, "ended": 200.0, "checking": True}})
        chats.save(self.runs, {"id": "c2", "folder": str(proj), "kind": "ai", "created": 3.0, "updated": 4.0, "last": {}})
        ai.write_job(proj, {"chat": "c2", "folder": str(proj), "status": "done", "started": 300.0, "ended": 400.0})
        ai.side_review_file("c1").write_text(json.dumps({"pid": os.getpid(), "partner": "chatgpt", "lead": "claude",
                                                         "began": 5.0e9, "kind": "review"}))
        with mock.patch.object(ai, "projects", lambda: [proj]):
            ai._VIEWS["at"] = 0.0
            v = ai.find_view("c1")
        self.assertTrue(v["checking"])
        self.assertEqual(ai.sessions.group_of(v, "done", self.runs), "Running")

    def test_the_row_counts_as_running_on_the_page(self):  # (the page's chip and filters read the row's state)
        v = self.view()
        self.assertEqual(webapp._row(ai, v, "done", False, False)["state"], "running")

    def test_second_opinion_wording_matches_the_chat(self):
        v = self.view()
        ai.side_review_file("c1").write_text(json.dumps({"pid": os.getpid(), "partner": "gemini", "lead": "claude",
                                                         "began": 5.0e9, "kind": "second"}))
        self.assertTrue(webapp._preview(ai, v, "done").startswith("Gemini gives a second opinion on Claude's work"))


class StopDuringTheTakeWait(Runs):
    """His Stop while a review beside waits for the teammate's own take ends the review (the xhigh review
    2026-11-28: the take wait swallowed it and the review went on to send its points)."""

    def test_it_stops(self):
        import threading
        ran = []
        holder = {"thread": threading.Thread(target=lambda: None), "partner": "chatgpt", "lock": threading.Lock(),
                  "delivered": False}
        with mock.patch.object(holder["thread"], "is_alive", lambda: True), \
                mock.patch.object(holder["thread"], "join", mock.Mock(side_effect=KeyboardInterrupt)), \
                mock.patch.object(ai, "teammate_turn", lambda *a, **k: ran.append(1)), \
                mock.patch.object(ai, "_views_changed", lambda: None):
            with self.assertRaises(KeyboardInterrupt):
                ai.take_for_review(Path(self.d.name), holder, reraise=True)
            self.assertEqual(ai.take_for_review(Path(self.d.name), holder), "")  # the blocking path's wait: as before
        self.assertEqual(ran, [])

    def test_the_reviewer_is_told_what_he_wrote_not_a_question(self):
        src = inspect.getsource(ai.teammate_turn)
        self.assertIn("written to the lead again", src)


if __name__ == "__main__":
    unittest.main()
