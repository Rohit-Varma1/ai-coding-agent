"""Every way a Team run can end, through ai.run_job's real end-of-run code (CASES.md, "Team run endings"). The lead
and the teammate are stand-ins; everything ai decides after the lead stops is real: the review, the teammate's own
take, his card, the follow-up, the notes under the chat.
2026-11-10: the take was dropped whenever the lead answered without changing anything, a path no test had. Each case
here is one line of CASES.md; a new ending gets a case in both.
Run: .venv/bin/python -m unittest tests.test_run_endings -v   (from the claude-agent folder)"""

import json
import os
import sys
import time
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import team  # noqa: E402

TAKE = "Approach: keep oldest first.\nCases: an empty list; done N after adding one."
CARD = "{'question': 'Oldest or newest first?', 'options': ['Oldest', 'Newest']}"
CHANGES = "CHANGES NEEDED\nIN SHORT: Result: meets your ask · Work: a gap · Report: fine\n- [must fix · sometimes · read in code · code] x"
APPROVED = "APPROVED\nIN SHORT: Result: meets your ask · Work: fine · Report: fine"


class FakeChild:
    """The lead's process: it has already finished, with this result."""

    def __init__(self, code, pid=4242):
        self.code, self.pid = code, pid

    def wait(self, timeout=None):
        return self.code

    def poll(self):
        return self.code


def holder(state):
    """The teammate's own take, as take_begin leaves it: "mid" (reached the lead mid-task), "after" (came back after the
    lead finished), "failed" (came back empty), "running" (still working when the run ended; never finishes here)."""
    h = {"partner": "chatgpt", "lead": "claude", "found": None, "began": 0, "delivered": False,
         "lock": threading.Lock(), "live": {}}
    if state in ("mid", "after"):
        h["found"] = {"text": TAKE}
        h["delivered"] = state == "mid"
    elif state == "failed":
        h["found"] = {"text": "", "error": "TimeoutError: no answer in 20 min"}
    t = threading.Thread(target=lambda: None)
    t.start()
    t.join()
    h["thread"] = t
    return h


def run(*, code=0, answer="My pick is oldest first.", work=False, asked=None, take="after", review=None,
        late=(), team_on=True, team_off_midway=False, team_on_midway=False, switch=None, looped=None, task=None, engine="claude",
        prev_last=None, job_extra=None, handover=None, ask_answer=None, record_extra=None, meanwhile=None,
        beside=False, then=None, second=None, then_card=False, team_off_then=False, refuse_after=False,
        result_extra=None):
    """One run, end to end through ai.run_job. Returns what ai did.
    beside: Settings review_beside (a card's review runs beside his answer, ai.review_beside); then the review runs as
    the job process does after run_job (review_beside_pending), with the chat as `then` leaves it: None (his card still
    waits), "working" (a run on his answer works now), "after" (that run ended done), "stopped" (it was stopped).
    second: the second opinion's verdict ("approved" / "changes"), when it's on."""
    with tempfile.TemporaryDirectory() as d, ExitStack() as st:
        d = Path(d)
        folder = d / "proj"
        folder.mkdir()
        runs = d / "runs"
        runs.mkdir()
        st.enter_context(mock.patch.object(ai, "RUNS", runs))
        st.enter_context(mock.patch.object(ai, "HISTORY", runs / "history.jsonl"))
        record = {"id": "c1", "team": (team_on and not team_off_midway) or team_on_midway, "folder": str(folder), "last": prev_last or {},
                  **(record_extra or {})}
        updates = []

        def chats_update(_runs, chat, **kw):
            updates.append(kw)
            record.update(kw)
        st.enter_context(mock.patch.object(ai.chats, "load", lambda _r, chat: dict(record) if chat == "c1" else None))
        st.enter_context(mock.patch.object(ai.chats, "update", chats_update))
        job = {"folder": str(folder), "chat": "c1", "task": task or "Should the list show oldest or newest first?",
               "prompt": "p", "model": "claude-opus-5-5" if engine == "claude" else "gpt-6.1-sol", "engine": engine,
               "budget": 5, "mode": "device", "status": "running", "team": team_on, "team_round": 0, "follow_up": True,
               "billing": "credits", "started": 1.0, **(job_extra or {})}
        ai.write_job(folder, job)
        result = {"result": answer, "asked": asked, "cost": 0.1, "session": "s1",
                  "work": [{"tool": "Edit", "exact": str(folder / "todo.py")}] if work else [],
                  **({"switch": switch} if switch else {}), **({"looped": looped} if looped else {}),
                  **(result_extra or {})}
        if code != 0:
            result = {"error": "it failed", "error_kind": "crash"} if code == 1 else {}

        def popen(cmd, **kw):
            (runs / f"{ai.run_key(folder)}.result").write_text(json.dumps(result))
            if handover:  # the lead called hand_over (agent.handover_tool)
                (runs / f"{ai.run_key(folder)}.handover").write_text(json.dumps({"note": handover}))
            return FakeChild(code)
        took = []
        import webapp
        st.enter_context(mock.patch.object(webapp, "takeover", lambda a, view, body, tap=False: took.append(body) or (200, {"msg": "ok"})))
        st.enter_context(mock.patch.object(ai, "find_view", lambda c: {"chat": c}))
        st.enter_context(mock.patch.object(ai.subprocess, "Popen", popen))
        h = holder(take) if take else None
        begun = []

        def take_begin(*a, **kw):
            begun.append(a[3])  # the partner it asked for its take
            return h
        st.enter_context(mock.patch.object(ai, "take_begin", take_begin))
        reviews = []

        def teammate_turn(folder_, job_, partner, lead, kind, q, result_=None, take="", beside=False):
            if kind == "ask":  # his "@chatgpt ..." before the run
                reviews.append({"partner": partner, "asked": q})
                return {"partner": partner, "verdict": None, "text": ask_answer or "Sure.", "round": 1}
            reviews.append({"partner": partner, "take": take, "beside": beside})
            if review is None:
                return {"partner": partner, "verdict": "approved", "text": APPROVED, "round": 1}
            if review == "stopped":
                return None
            if review == "error":
                return {"partner": partner, "verdict": "error", "text": "", "round": 1, "error": "it crashed"}
            return {"partner": partner, "verdict": "changes", "text": CHANGES, "round": 1,
                    "mode": "keep" if review == "shown" else "decide" if review == "decide" else ""}
        st.enter_context(mock.patch.object(ai, "teammate_turn", teammate_turn))
        st.enter_context(mock.patch.object(ai, "worth_review", lambda f, j, r: bool(work)))
        carried = []
        st.enter_context(mock.patch.object(ai, "carry_on_with",
                                           lambda there, j, msgs, team_round=0, both="", second_done=False, tell=True: carried.append(
                                               {"msgs": list(msgs), "team_round": team_round, "both": both,
                                                "second_done": second_done}) or True))
        st.enter_context(mock.patch.dict(ai.CONFIG, {"second_opinion": bool(second), "review_beside": beside}))  # (his own settings never reach these)
        st.enter_context(mock.patch.object(ai.chats, "save", lambda _r, rec: record.update(rec)))
        if second:
            st.enter_context(mock.patch.object(ai, "second_wanted", lambda j: True))
            st.enter_context(mock.patch.object(team, "third_engine", lambda lead, mate: "gemini"))
            st.enter_context(mock.patch.object(ai, "second_opinion", lambda f, j, mate, lead, res, rev, beside=False: {
                "partner": "gemini", "verdict": second, "text": APPROVED if second == "approved" else CHANGES,
                "round": 1, "model": "m", "effort": "low"}))
        st.enter_context(mock.patch.object(ai, "carry_on_at_effort", lambda *a: True))
        st.enter_context(mock.patch.object(ai, "leftover_messages", lambda f: list(late)))
        told = []
        st.enter_context(mock.patch.object(ai, "notify", lambda f, j: told.append("mac")))
        st.enter_context(mock.patch.object(ai.remote, "notify_phone", lambda *a: told.append("phone")))
        def summarise(*a, **k):  # (seconds in real life: a Haiku call; meanwhile: something else writes the chat then)
            if meanwhile:
                meanwhile(record)
            return "summary", None
        st.enter_context(mock.patch.object(ai.sessions, "summarise", summarise))

        def mark_idle_compact(*a, **k):  # (the real one writes his ~/.config idle file; a compaction's write comes next)
            if meanwhile and (job_extra or {}).get("background_compact"):
                meanwhile(record)
        st.enter_context(mock.patch.object(ai.chats, "mark_idle_compact", mark_idle_compact))
        st.enter_context(mock.patch.object(ai.search, "remember", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "move_chat", lambda *a: None))
        queued = []
        st.enter_context(mock.patch.object(ai, "start_next_in_queue", lambda f: queued.append(str(f))))
        st.enter_context(mock.patch.object(ai.signal, "signal", lambda *a: None))
        import peers
        st.enter_context(mock.patch.object(peers, "release_all", lambda *a, **k: None))
        st.enter_context(mock.patch.object(ai, "_both_live_write", lambda *a: None))
        st.enter_context(mock.patch.object(ai, "boot_time", lambda: 0))
        out = ai.run_job(folder)
        after = {}
        if beside:
            after["reviews_in_run"] = len([x for x in reviews if "take" in x])
            after["carried_in_run"] = len(carried)
            after["told_in_run"] = list(told)
            after["checking_in_run"] = bool((ai.read_job(folder) or {}).get("checking"))
            after["side_file_during"] = []
            # (the job ended 100 s ago, so a run on his answer can have started since and be past its first seconds)
            ended = float(out.get("ended") or 0) - 100
            if ai._BESIDE:
                ai._BESIDE["job"]["ended"] = ended
            if (record.get("last") or {}).get("ended"):
                record["last"] = {**record["last"], "ended": ended}
            if then == "working":  # his answer started a run in this lane, which works now
                ai.write_job(folder, {**job, "status": "running", "started": time.time() - 10, "pid": os.getpid()})
            elif then in ("after", "stopped"):
                ai.write_job(folder, {**job, "status": "done" if then == "after" else "stopped", "started": ended + 5,
                                      "ended": ended + 60})
                record["last"] = {"started": ended + 5, "ended": ended + 60,  # (the run on his answer is the last now)
                                  "status": "done" if then == "after" else "stopped",
                                  **(then_card if isinstance(then_card, dict) else  # (a dict: that run's own ending)
                                     {"asked": {"question": "And now?", "options": ["A", "B"]}} if then_card else {})}
            if team_off_then:
                record["team"] = False
            real_turn = ai.teammate_turn

            def watching_turn(*a, **k):  # (what the page sees while the review works)
                after["side_file_during"].append(ai.side_review("c1"))
                return real_turn(*a, **k)
            st.enter_context(mock.patch.object(ai, "teammate_turn", watching_turn))
            st.enter_context(mock.patch.object(ai, "BESIDE_WAIT", 0))  # (no 20 s watch for his reply in a test)
            after["queued_in_run"] = list(queued)
            if refuse_after:  # the follow-up with the review's points can't start (a lapsed sign-in, every lane busy)
                st.enter_context(mock.patch.object(ai, "carry_on_with", lambda *a, **k: False))
            ai.review_beside_pending()
            box = ai.inbox_file(folder)
            after["inbox"] = box.read_text().split("\n") if box.exists() else []
            after["side_file_after"] = ai.side_review_file("c1").exists()
            after["team_checks"] = record.get("team_checks") or []
            after["last"] = record.get("last") or {}
            after["checking_after"] = bool((ai.read_job(folder) or {}).get("checking"))
        log = ai.log_file(folder)
        return {"job": out, "carried": carried, "reviews": reviews, "told": told, "updates": updates, "begun": begun, "took": took,
                "queued": queued,
                "pending": record.get("team_pending"), "log": log.read_text() if log.exists() else "", **after}


def note_kind(msg):
    if msg.startswith(team.TAKE_HEAD.format(partner="ChatGPT")):
        return "take-late-card" if team.TAKE_TAIL_LATE_CARD.strip() in msg else "take-late"
    if msg.startswith("(From ChatGPT, your teammate in this chat, who reviewed"):
        return "review"
    return "his"


class QuickAnswer(unittest.TestCase):
    """The lead answered without changing anything: no review runs."""

    def test_take_after_no_card(self):
        r = run(take="after")
        self.assertEqual(r["reviews"], [])
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["take-late"])
        self.assertIn(TAKE, r["carried"][0]["msgs"][0])
        self.assertNotIn("take_missing", r["job"])

    def test_take_after_with_card_goes_out_first(self):
        r = run(take="after", asked=CARD)
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["take-late-card"])
        self.assertEqual(r["told"][:2], ["mac", "phone"])  # his card was told before the wait

    def test_take_after_and_he_replied_meanwhile(self):
        r = run(take="after", asked=CARD, late=["Oldest"])
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["take-late-card", "his"])

    def test_take_reached_it_mid_task(self):
        r = run(take="mid")
        self.assertEqual((r["carried"], r["reviews"]), ([], []))
        self.assertNotIn("take_missing", r["job"])

    def test_take_failed_is_said(self):
        r = run(take="failed")
        self.assertEqual(r["carried"], [])
        self.assertIn("didn't come back", r["job"]["take_missing"])
        self.assertIn("TimeoutError", r["job"]["take_missing"])

    def test_no_take_for_this_message(self):
        r = run(take=None)
        self.assertEqual(r["carried"], [])
        self.assertNotIn("take_missing", r["job"])


class Built(unittest.TestCase):
    """The lead changed the project: the review runs, with the take."""

    def test_review_gets_the_take_approved(self):
        r = run(work=True, take="after")
        self.assertEqual(r["reviews"][0]["take"], TAKE)
        self.assertEqual(r["carried"], [])
        self.assertNotIn("take_missing", r["job"])

    def test_review_changes_carry_on(self):
        r = run(work=True, take="after", review="changes")
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["review"])
        self.assertEqual(r["carried"][0]["team_round"], 1)

    def test_review_changes_with_card_wait_for_him(self):
        r = run(work=True, take="after", review="changes", asked=CARD)
        self.assertEqual(r["carried"], [])
        self.assertIn("note", r["pending"])
        self.assertTrue(r["job"]["team_check"]["held"])

    def test_review_changes_and_his_words(self):
        r = run(work=True, take="mid", review="changes", late=["also the Oppo"])
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["review", "his"])

    def test_review_error_is_shown(self):
        r = run(work=True, take="mid", review="error")
        self.assertEqual(r["job"]["team_check"]["verdict"], "error")
        self.assertEqual(r["carried"], [])

    def test_review_with_failed_take_says_so(self):
        r = run(work=True, take="failed")
        self.assertEqual(r["reviews"][0]["take"], "")
        self.assertIn("didn't come back", r["job"]["take_missing"])

    def test_stopped_during_review(self):
        r = run(work=True, take="mid", review="stopped")
        self.assertEqual(r["job"]["team_check"]["verdict"], "error")
        self.assertEqual(r["carried"], [])


class OfferCard(unittest.TestCase):
    """Team mode (2026-12-05): ai's own offer card (agent.OFFER_NOTE, "Start it / Not now" on new work; the runners
    save "offered") never holds the teammate's points about the work just done: they go back at once, and the lead is
    told to ask the offer again after the fix (team.REVIEW_CARD). A card the lead asked itself still holds them."""
    OFFER = {"question": "Add dark mode next?", "options": ["Start it", "Not now"]}

    def test_points_go_back_at_once(self):  # (Settings review_beside off: the review runs in the job)
        r = run(work=True, take="after", review="changes", asked=self.OFFER, result_extra={"offered": True})
        self.assertIsNone(r["pending"])
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["review"])
        self.assertFalse(r["job"]["team_check"].get("held"))
        msg = r["carried"][0]["msgs"][0]
        self.assertIn("Your card «Add dark mode next?» (ai asked you to put your offer to him) is still on his screen", msg)
        self.assertNotIn("waited for Rohit's reply", msg)

    def test_beside_points_go_back_at_once(self):  # (the default: the review runs beside, after the job)
        r = run(work=True, take="after", review="changes", asked=self.OFFER, beside=True, result_extra={"offered": True})
        self.assertIsNone(r["pending"])
        self.assertEqual(len(r["carried"]), 1)
        self.assertIn("Your card «Add dark mode next?»", r["carried"][0]["msgs"][0])
        self.assertFalse((r["last"].get("team_check") or {}).get("held"))

    def test_second_opinion_points_go_back_at_once(self):
        r = run(work=True, take="after", review=None, asked=self.OFFER, second="changes", result_extra={"offered": True})
        self.assertIsNone(r["pending"])
        self.assertTrue(any("second opinion" in m for m in r["carried"][0]["msgs"]))
        self.assertIn("Your card «Add dark mode next?»", r["carried"][0]["msgs"][0])

    def test_the_leads_own_card_still_holds_them(self):  # (as before: test_review_changes_with_card_wait_for_him)
        for beside in (False, True):
            r = run(work=True, take="after", review="changes", asked=self.OFFER, beside=beside)
            self.assertEqual(r["carried"], [])
            self.assertIn("this review waited for Rohit's reply", r["pending"]["note"])
            self.assertNotIn("Your card «", r["pending"]["note"])

    def test_approved_leaves_the_offer_card_open(self):
        r = run(work=True, take="after", review=None, asked=self.OFFER, result_extra={"offered": True})  # (None: approved)
        self.assertEqual(r["carried"], [])
        self.assertIsNone(r["pending"])

    def test_a_real_question_after_the_nudge_still_holds_them(self):  # (no answer turning the offer down)
        real = {"question": "Keep the old layout?", "options": ["Keep it", "Change it"]}
        for beside in (False, True):
            r = run(work=True, take="after", review="changes", asked=real, beside=beside, result_extra={"offered": True})
            self.assertEqual(r["carried"], [])
            self.assertIn("this review waited for Rohit's reply", r["pending"]["note"])

    def test_the_offer_asked_again_after_the_fix_is_still_an_offer(self):  # (round 2 isn't held: the review)
        fix_task = team.review_note("chatgpt", "CHANGES NEEDED\nIN SHORT: x\n- [must fix · sometimes · read in code · code] y",
                                    1, 3, lead="claude", card=self.OFFER["question"])
        for beside in (False, True):
            r = run(work=True, take="after", review="changes", asked=dict(self.OFFER), beside=beside, task=fix_task)
            self.assertIsNone(r["pending"])
            self.assertEqual(len(r["carried"]), 1)
            self.assertTrue(r["job"].get("offered"))
        reworded = {"question": "Shall I add a dark theme?", "options": ["Start it", "Not now"]}  # (another card: holds)
        r = run(work=True, take="after", review="changes", asked=reworded, task=fix_task)
        self.assertEqual(r["carried"], [])

    def test_beside_the_done_notice_waits_for_the_review(self):  # (as a turn without a card: its fix may follow)
        r = run(work=True, take="after", review="changes", asked=self.OFFER, beside=True, result_extra={"offered": True})
        self.assertTrue(r["job"].get("checking"))
        r = run(work=True, take="after", review="changes", asked=self.OFFER, beside=True)  # his own card: told at once
        self.assertFalse(r["job"].get("checking"))
        self.assertEqual(r["told"], ["mac", "phone"])

    def test_his_reply_ended_on_an_offer_and_the_follow_up_cant_start_the_points_wait(self):  # (second review)
        offer_end = {"asked": dict(self.OFFER), "offered": True}
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then="after",
                then_card=offer_end, refuse_after=True)
        self.assertEqual(r["carried"], [])
        self.assertIn("who reviewed your work", r["pending"]["note"])  # with his next message, never dropped
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then="after", then_card=offer_end)
        self.assertEqual(len(r["carried"]), 1)  # (and when it can start, a follow-up takes them)
        self.assertIsNone(r["pending"])

    def test_only_offer_shaped_answers_make_an_offer_card(self):  # (the second review: the wording overlaps)
        for opts in (["Love them", "Mostly skip them", "List is fine"], ["Remove it", "Leave it"],
                     ["Keep it", "Don't keep it"], ["Works — commit", "Hit an issue…"], ["Not now"]):
            card = {"asked": {"question": "q?", "options": opts}, "offered": True}
            self.assertFalse(ai.is_offer_card(card), opts)
            self.assertTrue(ai.card_holds_points(card), opts)
        for opts in (["Start it", "Not now"], ["Add tests", "Skip for now"], ["Yes, find more", "No thanks"],
                     ["Go ahead", "Maybe later"]):
            self.assertTrue(ai.is_offer_card({"asked": {"question": "q?", "options": opts}, "offered": True}), opts)
        self.assertFalse(ai.is_offer_card({"asked": {"question": "q?", "options": ["Start it", "Not now"]}}))  # no flag

    def test_the_flag_reaches_the_chat_record(self):  # (deliver_beside reads the chat's last job)
        r = run(work=True, take="after", review=None, asked=self.OFFER, beside=True, result_extra={"offered": True})
        self.assertTrue(r["job"].get("offered"))
        self.assertTrue(r["last"].get("offered"))


class Beside(unittest.TestCase):
    """A card's review runs beside his answer (ai.review_beside; Rohit, 2026-11-25: "chatgpt asked..i respond now we
    need to wait for gemini before chatgpt proceed... start on what user said..then when gemini responds..chatgpt looks
    into that... like seamless"). The job ends at once with his card; the review runs after run_job in the same process
    and its points go where the chat is by then."""

    def test_the_job_ends_at_once_and_the_review_runs_after(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True)
        self.assertEqual(r["reviews_in_run"], 0)  # nothing held the job: his card is shown and the lane is free
        self.assertEqual(r["job"]["status"], "done")
        self.assertEqual(r["told"], ["mac", "phone"])  # told once, as any ending with a card
        self.assertEqual(len([x for x in r["reviews"] if "take" in x]), 1)
        self.assertTrue(r["reviews"][-1]["beside"])
        self.assertEqual(r["reviews"][-1]["take"], TAKE)  # its own take still goes with the review

    def test_the_page_sees_it_while_it_works_and_not_after(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True)
        seen = r["side_file_during"][0]
        self.assertEqual((seen["partner"], seen["lead"], seen["kind"]), ("chatgpt", "claude", "review"))
        self.assertFalse(r["side_file_after"])

    def test_card_still_waiting_points_go_with_his_reply(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True)
        self.assertIn("this review waited for Rohit's reply", r["pending"]["note"])
        self.assertEqual(r["carried"], [])

    def test_his_answer_already_working_gets_them_mid_run(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then="working")
        line = next(x for x in r["inbox"] if x.startswith("(From ChatGPT, your teammate in this chat, who reviewed"))
        self.assertIn("finished while you were already working on Rohit's reply", line.replace("\x1f", "\n"))
        self.assertIsNone(r["pending"])
        self.assertEqual(r["carried"], [])

    def test_his_answer_already_answered_a_short_follow_up_takes_them(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then="after")
        self.assertEqual(len(r["carried"]), 1)
        self.assertIn("after you had already answered Rohit's reply", r["carried"][0]["msgs"][0])
        self.assertIsNone(r["pending"])

    def test_his_answer_stopped_they_wait_for_his_next_message(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then="stopped")
        self.assertEqual(r["carried"], [])
        self.assertIn("this review waited for Rohit's reply", r["pending"]["note"])  # (not "after you had answered")

    def test_his_answer_ended_on_a_new_card_they_wait_with_it(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then="after", then_card=True)
        self.assertEqual(r["carried"], [])  # the lead never runs ahead of his newest question
        self.assertIn("this review waited for Rohit's reply", r["pending"]["note"])

    def test_team_turned_off_meanwhile_nothing_goes(self):
        for then in ("working", "after", None):
            r = run(work=True, take="after", review="changes", asked=CARD, beside=True, then=then, team_off_then=True)
            self.assertEqual(r["carried"], [])
            self.assertFalse(any(x.startswith("(From ChatGPT") for x in r["inbox"]))
            self.assertIsNone(r["pending"])

    def test_card_still_waiting_shows_the_points_on_the_answer(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True)
        self.assertTrue(r["last"]["team_check"]["held"])  # "These points go to … with your reply", as before
        self.assertEqual(r["last"]["team_check"]["verdict"], "changes")

    def test_no_false_take_wasnt_used_line(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True)
        self.assertFalse(r["job"].get("take_missing"))

    def test_he_answered_before_the_job_ended_his_words_start_it_at_once(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=True, late=["Oldest"], then="working")
        self.assertEqual(r["carried_in_run"], 1)
        self.assertEqual(r["carried"][0]["msgs"], ["Oldest"])  # his words alone: no review waited in front of them
        self.assertTrue(any(x.startswith("(From ChatGPT, your teammate") for x in r["inbox"]))

    def test_approved_is_drawn_under_the_answer_and_nothing_goes_to_the_lead(self):
        r = run(work=True, take="after", review=None, asked=CARD, beside=True, then="working")
        self.assertEqual([c["check"]["verdict"] for c in r["team_checks"]], ["approved"])
        self.assertEqual(r["team_checks"][0]["at"], r["job"]["ended"])
        self.assertFalse(any(x.startswith("(From ChatGPT") for x in r["inbox"]))
        self.assertIsNone(r["pending"])

    def test_approved_with_the_card_still_waiting_shows_on_the_last_answer(self):
        r = run(work=True, take="after", review=None, asked=CARD, beside=True)
        self.assertEqual(r["last"]["team_check"]["verdict"], "approved")

    def test_second_opinion_runs_beside_too(self):
        r = run(work=True, take="after", review=None, asked=CARD, beside=True, second="changes", then="working")
        self.assertEqual([c["check"]["verdict"] for c in r["team_checks"]], ["approved"])
        self.assertNotIn("second", r["team_checks"][0]["check"])  # its points are in the chat, as its own card
        line = next(x for x in r["inbox"] if x.startswith("(From Gemini, your teammate in this chat, who reviewed your work as a second opinion"))
        self.assertIn("already working on Rohit's reply", line)

    def test_stopped_review_sends_nothing(self):
        r = run(work=True, take="after", review="stopped", asked=CARD, beside=True, then="working")
        self.assertEqual(r["carried"], [])
        self.assertIsNone(r["pending"])
        self.assertFalse(any(x.startswith("(From ChatGPT") for x in r["inbox"]))
        self.assertFalse(r["side_file_after"])

    # A turn without a card (2026-11-28, Rohit: "Yes build don't like waiting"): it ends at once too, so a message he
    # sends during the review starts the lead; the list shows it as checking, and "done" is told once the review settles.

    def test_no_card_the_job_ends_at_once(self):
        r = run(work=True, take="mid", review="changes", beside=True)
        self.assertEqual(r["reviews_in_run"], 0)
        self.assertEqual(r["job"]["status"], "done")
        self.assertTrue(r["checking_in_run"])  # the list keeps it under Running while the review works
        self.assertEqual(r["told_in_run"], [])  # no "done" notice before the review
        self.assertFalse(r["checking_after"])

    def test_no_card_nothing_from_him_the_points_go_back_at_once(self):
        r = run(work=True, take="mid", review="changes", beside=True)
        self.assertEqual(len(r["carried"]), 1)
        msg = r["carried"][0]["msgs"][0]
        self.assertTrue(msg.startswith("(From ChatGPT, your teammate in this chat, who reviewed"))
        self.assertNotIn("already answered", msg)  # a plain review note, as the old wait sent
        self.assertNotIn("waited for Rohit's reply", msg)
        self.assertEqual(r["carried"][0]["team_round"], 1)
        self.assertIsNone(r["pending"])
        self.assertEqual(r["told"], [])  # the follow-up tells him when it ends

    def test_no_card_approved_tells_done_after_the_review(self):
        r = run(work=True, take="mid", review=None, beside=True)
        self.assertEqual(r["told_in_run"], [])
        self.assertEqual(r["queued_in_run"], [])  # the overnight queue waits for the review too
        self.assertEqual(r["told"], ["mac", "phone"])
        self.assertEqual(len(r["queued"]), 1)  # and moves once it settles
        self.assertEqual(r["carried"], [])
        self.assertEqual([c["check"]["verdict"] for c in r["team_checks"]], ["approved"])

    def test_no_card_his_message_starts_the_lead_and_gets_the_points_mid_run(self):
        r = run(work=True, take="mid", review="changes", beside=True, then="working")
        line = next(x for x in r["inbox"] if x.startswith("(From ChatGPT, your teammate in this chat, who reviewed"))
        self.assertIn("finished while you were already working on Rohit's reply", line.replace("\x1f", "\n"))
        self.assertEqual(r["carried"], [])
        self.assertEqual(r["told"], [])  # his run tells him

    def test_no_card_his_message_already_answered_a_short_follow_up(self):
        r = run(work=True, take="mid", review="changes", beside=True, then="after")
        self.assertEqual(len(r["carried"]), 1)
        self.assertIn("after you had already answered Rohit's reply", r["carried"][0]["msgs"][0])

    def test_no_card_approved_after_his_run_nothing_more(self):
        r = run(work=True, take="mid", review=None, beside=True, then="after")
        self.assertEqual(r["told"], [])  # his run was told when it ended: no second "done" for the older turn
        self.assertEqual(r["carried"], [])

    def test_no_card_he_wrote_before_it_ended_his_words_start_at_once(self):
        r = run(work=True, take="mid", review="changes", beside=True, late=["Oldest"], then="working")
        self.assertEqual(r["carried_in_run"], 1)
        self.assertEqual(r["carried"][0]["msgs"], ["Oldest"])
        self.assertTrue(any(x.startswith("(From ChatGPT, your teammate") for x in r["inbox"]))

    def test_no_card_changes_the_queue_waits_for_the_follow_up(self):
        r = run(work=True, take="mid", review="changes", beside=True)
        self.assertEqual(r["queued"], [])  # the follow-up's own end moves it

    def test_no_card_follow_up_refused_points_wait_and_he_is_told(self):  # (the xhigh review 2026-11-28)
        r = run(work=True, take="mid", review="changes", beside=True, refuse_after=True)
        self.assertIn("who reviewed your work", r["pending"]["note"])  # they go with his next message
        self.assertTrue(r["last"]["team_check"]["held"])  # shown on the answer: "These points go to … with your reply"
        self.assertEqual(r["told"], ["mac", "phone"])

    def test_no_card_review_error_still_tells_done(self):
        r = run(work=True, take="mid", review="error", beside=True)
        self.assertEqual(r["told"], ["mac", "phone"])
        self.assertFalse(r["checking_after"])

    def test_no_card_stopped_review_tells_nothing_and_ends_checking(self):
        r = run(work=True, take="mid", review="stopped", beside=True)
        self.assertEqual(r["told"], [])
        self.assertEqual(r["carried"], [])
        self.assertFalse(r["checking_after"])

    def test_no_card_setting_off_is_the_old_wait(self):
        r = run(work=True, take="mid", review="changes", beside=False)
        self.assertEqual(len(r["carried"]), 1)
        self.assertFalse(r["job"].get("checking"))

    def test_nothing_worth_reviewing_ends_as_before(self):
        r = run(work=False, take=None, review="changes", beside=True)
        self.assertEqual(r["reviews_in_run"], 0)
        self.assertFalse(r["checking_in_run"])
        self.assertEqual(r["told"], ["mac", "phone"])

    def test_setting_off_is_the_old_wait(self):
        r = run(work=True, take="after", review="changes", asked=CARD, beside=False)
        self.assertEqual(len([x for x in r["reviews"] if "take" in x]), 1)
        self.assertTrue(r["job"]["team_check"]["held"])


class ShowFirst(unittest.TestCase):
    """Work he judges by eye (team.SHOW_FIRST_ASK). 2026-11-17: its review waited for him, shown beside the work (his
    unlock animation chat: each lead got sent back round after round before he saw anything). 2026-11-20, Rohit:
    "rather than me having to say carry on": it goes back at once; his version stays and the fixes come as a new one,
    and only his calls (taste, direction) go to him, as a card."""

    def test_the_points_go_back_at_once_keeping_his_version(self):
        r = run(work=True, take="after", review="shown")
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["review"])  # no wait for "carry on"
        self.assertIn("leave that version exactly as it is", r["carried"][0]["msgs"][0])
        self.assertFalse(r["job"]["team_check"].get("held"))
        self.assertNotIn("note", r.get("pending") or {})

    def test_his_calls_go_to_him_as_a_card(self):
        r = run(work=True, take="after", review="decide")
        msg = r["carried"][0]["msgs"][0]
        self.assertIn("ask him the rest with ask_rohit", msg)
        self.assertFalse(r["job"]["team_check"].get("held"))

    def test_he_wrote_meanwhile_it_carries_on_as_before(self):
        r = run(work=True, take="mid", review="shown", late=["make it pinker"])
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["review", "his"])

    def test_with_a_card_it_is_the_card_wait(self):
        r = run(work=True, take="after", review="shown", asked=CARD)
        self.assertEqual(r["carried"], [])  # the lead asked him a card: that still waits for his answer
        self.assertTrue(r["job"]["team_check"]["held"])
        self.assertIn("your question", r["pending"]["note"])

    def test_not_marked_it_goes_back_as_before(self):
        r = run(work=True, take="after", review="changes")
        self.assertEqual([note_kind(m) for m in r["carried"][0]["msgs"]], ["review"])

    def test_the_mark_is_read_and_taken_out(self):
        mode, text = team.show_first(CHANGES + "\n\nSHOW HIM FIRST: keep")
        self.assertEqual(mode, "keep")
        self.assertNotIn("SHOW HIM FIRST", text)
        self.assertEqual(team.verdict(text), "changes")
        self.assertEqual(team.show_first(CHANGES + "\n**SHOW HIM FIRST:** no")[0], "")
        self.assertEqual(team.show_first(CHANGES + "\n**SHOW HIM FIRST:** decide, a matter of taste")[0], "decide")
        self.assertEqual(team.show_first(CHANGES + "\nSHOW HIM FIRST: yes")[0], "keep")  # an old mark
        self.assertEqual(team.show_first(CHANGES)[0], "")  # no mark: as before

    def test_the_review_is_asked_for_the_mark(self):
        src = (Path(ai.__file__).parent / "ai.py").read_text()
        self.assertIn("team.SHOW_FIRST_ASK.format(lead=lead_name, owner=NAME) if kind == \"review\"", src)
        ask = team.SHOW_FIRST_ASK.format(lead="Claude", owner="Rohit")
        self.assertIn("SHOW HIM FIRST: keep", ask)
        self.assertIn("SHOW HIM FIRST: decide", ask)
        self.assertIn("go back to Claude at once in every case", ask)


class TeamOffTakeover(unittest.TestCase):
    """Team off, "@chatgpt take over" still hands the work over, to a new chat with Team off (2026-11-17)."""

    def test_typed_take_over_hands_over(self):
        r = run(take=None, team_on=False, task="@chatgpt take over, make it prettier",
                ask_answer="TAKE OVER\nI'll make three new ones.")
        self.assertEqual(r["took"], [{"note": "take over, make it prettier"}])

    def test_a_question_is_still_only_answered(self):
        r = run(take=None, team_on=False, task="@chatgpt what do you think of it?", ask_answer="It's fine.")
        self.assertEqual(r["took"], [])

    def test_the_lead_hand_over_mid_run(self):
        r = run(work=True, take=None, team_on=False, handover="ur turn")
        self.assertEqual(r["took"], [{"note": "ur turn"}])
        self.assertEqual(r["reviews"], [])

    def test_the_lead_is_told_it_goes_alone(self):
        lead = team.HANDOVER_LEAD_ALONE.format(name="Rohit", partner="ChatGPT")
        self.assertIn("on its own", lead)
        self.assertNotIn("you check its work", lead)


class OtherEndings(unittest.TestCase):
    def test_he_stopped_it(self):
        r = run(code=130, take="running")
        self.assertEqual((r["carried"], r["reviews"]), ([], []))
        self.assertNotIn("take_missing", r["job"])  # he stopped it: nothing to explain

    def test_it_crashed_take_unused_is_said(self):
        r = run(code=1, take="after")
        self.assertEqual((r["carried"], r["reviews"]), ([], []))
        self.assertIn("wasn't used: the run crashed", r["job"]["take_missing"])

    def test_handed_over_starts_the_takeover_without_a_review(self):
        # 2026-11-16: "@chatgpt ur turn to make me some really beautiful" while Claude worked; nothing handed over
        r = run(work=True, take=None, handover="make two new moving themes")
        self.assertEqual(r["took"], [{"note": "make two new moving themes"}])
        self.assertEqual((r["reviews"], r["carried"]), ([], []))

    def test_the_teammates_take_over_answer_too(self):
        r = run(take=None, job_extra={"handover": {"note": "ur turn"}})
        self.assertEqual(r["took"], [{"note": "ur turn"}])

    def test_no_takeover_when_he_stopped_it(self):
        r = run(code=130, take=None, handover="make themes")
        self.assertEqual(r["took"], [])

    def test_no_takeover_without_a_hand_over(self):
        self.assertEqual(run(work=True, take=None)["took"], [])

    def test_killed_by_the_system_is_a_crash(self):
        # 2026-11-15: an agent killed by SIGKILL (out of memory) showed "stopped", as if he had stopped it
        for engine, name in (("claude", "Claude"), ("chatgpt", "ChatGPT")):
            r = run(code=-9, take=None, engine=engine)
            self.assertEqual((r["job"]["status"], r["job"]["killed"]), ("crashed", "SIGKILL"))
            self.assertIn(f"the system killed its {name} agent (SIGKILL), not you", r["job"]["why"])
            self.assertEqual(r["carried"], [])
        r = run(code=-11, take=None)
        self.assertEqual((r["job"]["status"], r["job"]["killed"]), ("crashed", "SIGSEGV"))

    def test_his_stop_is_still_a_stop(self):
        # ai stop marks the job "stopping" first; SIGINT, SIGTERM and Ctrl+C (130) are a stop, never a crash
        for code, extra in ((-9, {"stopping": True}), (-2, None), (-15, None), (130, None)):
            r = run(code=code, take=None, job_extra=extra)
            self.assertEqual(r["job"]["status"], "stopped", code)
            self.assertNotIn("killed", r["job"])
            self.assertNotIn("why", r["job"])

    def test_team_turned_off_midway(self):
        r = run(take="after", team_off_midway=True)
        self.assertEqual((r["carried"], r["reviews"]), ([], []))

    def test_team_turned_on_midway_reviews_this_run(self):
        # Rohit, 2026-11-24: Team switched on while a new chat's first run worked, and no review came ("at least should
        # have gotten 1 review from teammate"): the run is now reviewed when it ends
        r = run(take=None, team_on=False, team_on_midway=True, work=True)
        self.assertEqual(len(r["reviews"]), 1)
        self.assertTrue(r["job"].get("team"))

    def test_team_off_all_along_no_review(self):
        r = run(take=None, team_on=False, work=True)
        self.assertEqual(r["reviews"], [])

    def test_effort_switch(self):
        r = run(take="after", switch={"effort": "high"})
        self.assertEqual(r["carried"], [])
        self.assertIn("wasn't used", r["job"]["take_missing"])

    def test_loop_breaker(self):
        r = run(take="after", looped={"count": 3, "error": "gradle failed"})
        self.assertEqual(r["carried"], [])

    def test_chatgpt_leads_claude_takes(self):
        r = run(take="after", engine="chatgpt")
        self.assertEqual(r["begun"], ["claude"])
        self.assertEqual(len(r["carried"]), 1)


class TheFollowUp(unittest.TestCase):
    """The lead's short reply to a late take."""

    def test_keeps_his_open_card(self):
        note = team.take_note("chatgpt", TAKE, late=True, asked=True)
        r = run(task=note, take=None, prev_last={"asked": CARD})
        self.assertEqual(r["job"]["asked"], CARD)

    def test_a_new_card_wins(self):
        note = team.take_note("chatgpt", TAKE, late=True, asked=True)
        r = run(task=note, take=None, asked="{'question': 'New?'}", prev_last={"asked": CARD})
        self.assertEqual(r["job"]["asked"], "{'question': 'New?'}")

    def test_not_when_he_had_answered(self):
        note = team.take_note("chatgpt", TAKE, late=True, asked=True) + "\n\nOldest"
        r = run(task=note, take=None, prev_last={"asked": CARD})
        self.assertFalse(r["job"].get("asked"))

    def test_no_take_of_a_take(self):
        self.assertFalse(ai.wants_take({"team": True, "chat": "c1", "task": team.take_note("chatgpt", TAKE, late=True)}))


if __name__ == "__main__":
    unittest.main()


class CarryingNote(unittest.TestCase):
    """2026-11-20: the chat says the review's points went back at once, under the review card."""

    def test_keep_and_decide_are_said(self):
        import chats
        for mode, said in (("keep", "the one you're looking at stays"), ("decide", "asks you about the rest")):
            note = team.review_note("chatgpt", CHANGES, 1, 3, lead="claude", mode=mode)
            items = chats._team_items(note, Path("/tmp/x.jsonl"))
            self.assertTrue(any(k == "note" and said in v for k, v in items), (mode, items))
        plain = chats._team_items(team.review_note("chatgpt", CHANGES, 1, 3, lead="claude"), Path("/tmp/x.jsonl"))
        self.assertFalse(any(k == "note" and v.startswith("🤝 ") for k, v in plain))


class ProgressNoteIsNotAnEnd(unittest.TestCase):
    """2026-11-21, Rohit: "Is this Gemini chat stuck or what". Gemini ended its turn with "Waiting for lintDebug, APK
    install, and final Flux GPU frame renders to finish." and the chat showed done with the work unfinished."""

    def test_progress_notes_are_caught_and_real_reports_are_not(self):
        import agent
        for t in ("Waiting for `lintDebug`, APK install, and final `Flux` GPU frame renders to finish.",
                  "Unit tests passed; waiting for `lintDebug`, APK install, and final Flux + Eclipse GPU frame verification to finish.",
                  "The build is still running.", "Checking done.txt in 15 seconds.", "I'll check back once lint is done."):
            self.assertTrue(agent.interim_answer(t), t)
        for t in ("Done. Brim is on your Pixel and every case passed.",
                  "Fixed the dock. I tested on the Pixel; waiting for you to try it.",
                  "Released 0.38.70. Waiting on your go-ahead to push.",
                  "Waiting for lint.\n\n| Case | How | Result |\n|---|---|---|\n| a | b | c |"):
            self.assertFalse(agent.interim_answer(t), t)
        self.assertIn("«Waiting for lint to finish.»", agent.interim_note("Waiting for lint\nto finish.", "Rohit"))

    def test_both_runners_send_it_back_at_most_twice(self):
        root = Path(__file__).resolve().parent.parent
        import agent
        self.assertEqual(agent.INTERIM_MAX, 2)
        self.assertIn("interim_answer(answer)", (root / "agent.py").read_text())
        self.assertIn("agent.interim_answer(said_now)", (root / "codex_agent.py").read_text())


class BrokenPictureAndApiErrors(unittest.TestCase):
    """2026-11-21, «Screenshot animations review»: a cut-off screenshot went to Gemini, its servers rejected it, every
    later turn failed the same way, and ai showed the error as the answer and called the chat done."""

    def test_a_cut_off_picture_is_caught(self):
        import images, struct, zlib
        d = Path(tempfile.mkdtemp())
        raw = b"".join(b"\x00" + b"\x10\x20\x30" * 64 for _ in range(64))
        def chunk(k, data):
            return struct.pack(">I", len(data)) + k + data + struct.pack(">I", zlib.crc32(k + data))
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)) + \
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        (d / "ok.png").write_bytes(png)
        (d / "cut.png").write_bytes(png[:len(png) // 2])
        (d / "empty.jpg").write_bytes(b"")
        (d / "notes.txt").write_text("x")
        self.assertEqual(images.broken(d / "ok.png"), "")
        self.assertIn("cut off", images.broken(d / "cut.png"))
        self.assertIn("empty", images.broken(d / "empty.jpg"))
        self.assertEqual(images.broken(d / "notes.txt"), "")
        self.assertIn("never send a broken picture", images.broken_note(d / "cut.png", "it's cut off").lower())

    def test_agys_error_text_is_a_failed_turn_not_an_answer(self):
        import agy_server
        t = "⚠ INVALID_ARGUMENT (code 400): Unable to process input: the file or media data is empty, corrupted, or malformed."
        self.assertTrue(agy_server.API_ERROR_RE.match(t))
        self.assertFalse(agy_server.API_ERROR_RE.match("Done: the build passed (code 400 was the old bug)."))
        self.assertIn("a picture in it is broken", agy_server.api_error_words(t))

    def test_the_chat_carries_over_and_shows_his_words_clean(self):
        import chats
        root = Path(__file__).resolve().parent.parent
        src = (root / "ai.py").read_text()
        self.assertIn('get("error_kind") == "broken_picture"', src)
        self.assertIn('record.get("session_broken")', src)
        self.assertIn('"prior_sessions": c.get("prior_sessions") or []', src)
        self.assertIn('"broken_picture" if failed and "a picture in it is broken"', (root / "codex_agent.py").read_text())
        self.assertIn('view.get("prior_sessions")', (root / "webapp.py").read_text())
        msg = "which file?\n\n(ai: this chat's earlier conversation can't be carried on: it (x) said\n- rohit: hi)"
        self.assertEqual(chats.PHONE_NOTE.sub("", msg), "which file?")

    def test_engines_refuse_broken_pictures_and_silent_endings_get_one_ask(self):
        root = Path(__file__).resolve().parent.parent
        self.assertIn('HookMatcher(matcher="Read", hooks=[picture_ok])', (root / "agent.py").read_text())
        self.assertIn("why = images.broken(path)", (root / "agy_server.py").read_text())
        self.assertIn('st["empty_told"] = True', (root / "codex_agent.py").read_text())


class SendBacksShowAsALine(unittest.TestCase):
    def test_ais_send_backs_are_small_lines_not_his_bubbles(self):
        import agent, chats
        note = agent.interim_note("Waiting for the build to finish.", "Rohit")
        self.assertTrue(note.startswith(chats.SENT_BACK))
        self.assertIn("sent it back", chats.sent_back_line(note))
        self.assertTrue("(From ai: your turn ended with no answer to Rohit. Carry on.)".startswith(chats.SENT_BACK))


class TheChatSpend(unittest.TestCase):
    """The job's cost goes into the chat's spend at its end (CASES.md, Side questions 9a). The F2 review, 2026-11-24:
    run_job read the record, then summed up (a Haiku call, seconds), then wrote record + job cost, so an aside's cost
    added in those seconds was wiped. Now it is added to what the record says at the moment of writing."""

    def test_an_asides_cost_added_while_it_sums_up_is_kept(self):
        def aside_answers(record):  # aside.add_cost, from the aside's own process, while this run sums up
            record["total_cost"] = (record.get("total_cost") or 0) + 0.25
            record["aside_cost"] = 0.25
        out = run(take=None, team_on=False, record_extra={"total_cost": 1.0}, meanwhile=aside_answers)
        spent = [u for u in out["updates"] if "total_cost" in u]
        self.assertEqual(len(spent), 1)
        self.assertAlmostEqual(spent[0]["total_cost"], 1.0 + 0.25 + 0.1)  # the chat's, the aside's, this run's

    def test_on_the_plan_too(self):
        out = run(take=None, team_on=False, record_extra={"plan_cost": 2.0}, job_extra={"billing": "plan"},
                  meanwhile=lambda r: r.update(plan_cost=r["plan_cost"] + 0.5))
        spent = [u for u in out["updates"] if "plan_cost" in u]
        self.assertAlmostEqual(spent[0]["plan_cost"], 2.0 + 0.5 + 0.1)
        self.assertFalse(any("total_cost" in u for u in out["updates"]))

    def test_the_idle_compactions_write_too(self):
        """(the second review's [6], and the rebase onto main's reworked compact_idle) a compaction while he's away
        reads the record, notes its idle span, then adds its cost: an aside's cost added in between is kept."""
        def aside_answers(record):
            record["total_cost"] = (record.get("total_cost") or 0) + 0.25
        out = run(take=None, team_on=False, record_extra={"total_cost": 1.0, "session": "s0"},
                  job_extra={"background_compact": True}, meanwhile=aside_answers)
        spent = [u for u in out["updates"] if "total_cost" in u]
        self.assertEqual(len(spent), 1)
        self.assertAlmostEqual(spent[0]["total_cost"], 1.0 + 0.25 + 0.1)
        self.assertIn("compacted_at", spent[0])  # (its own fields in the same write)
        self.assertEqual(spent[0]["session"], "s1")
        out = run(take=None, team_on=False, record_extra={"plan_cost": 2.0, "session": "s0"},
                  job_extra={"background_compact": True, "billing": "plan"},
                  meanwhile=lambda r: r.update(plan_cost=r["plan_cost"] + 0.5))
        self.assertAlmostEqual([u for u in out["updates"] if "plan_cost" in u][0]["plan_cost"], 2.0 + 0.5 + 0.1)


class ReviewCount(unittest.TestCase):
    """At most ai.CHAIN_MAX (4) reviews between two messages he types, his card answers included (the 2026-11-28 harness
    review: «Record touch dots» ran 28 review rounds on 5 messages, each card answer restarting the rounds)."""

    def test_after_four_no_review_and_he_is_told(self):
        r = run(work=True, take=None, review="changes", record_extra={"review_chain": 4})
        self.assertEqual([x for x in r["reviews"] if "take" in x], [])  # no review ran
        self.assertEqual(r["carried"], [])  # nothing goes back to the lead (its own take, if any, isn't a review)
        self.assertIn("No review this time: 4 reviews ran since your last typed message", r["log"])

    def test_under_four_it_reviews_as_before(self):
        r = run(work=True, take="after", review="changes", record_extra={"review_chain": 3})
        self.assertEqual(len([x for x in r["reviews"] if "take" in x]), 1)
        self.assertNotIn("No review this time", r["log"])

    def test_a_quick_answer_says_nothing(self):
        r = run(work=False, record_extra={"review_chain": 4})
        self.assertNotIn("No review this time", r["log"])

    def test_the_last_one_is_said_as_the_last_round(self):
        with mock.patch.object(ai.chats, "load", lambda runs, c: {"review_chain": 4}), \
                mock.patch.dict(ai.CONFIG, {"team_rounds": 3}):
            self.assertEqual(ai.rounds_shown("c1", 1), 1)
            note = team.review_note("chatgpt", CHANGES, 1, ai.rounds_shown("c1", 1))
        self.assertIn("This was the last review round", note)
        with mock.patch.object(ai.chats, "load", lambda runs, c: {"review_chain": 1}), \
                mock.patch.dict(ai.CONFIG, {"team_rounds": 3}):
            self.assertEqual(ai.rounds_shown("c1", 1), 3)

    def test_each_review_counts(self):
        with tempfile.TemporaryDirectory() as d, ExitStack() as st:
            d = Path(d)
            folder, runs = d / "proj", d / "runs"
            folder.mkdir()
            runs.mkdir()
            ai.chats.save(runs, {"id": "c1", "folder": str(folder), "kind": "ai", "team": True, "review_chain": 2})
            st.enter_context(mock.patch.object(ai, "RUNS", runs))
            st.enter_context(mock.patch.object(team, "run_consult", lambda *a, **k: {"text": APPROVED, "session": None, "steps": []}))
            job = {"folder": str(folder), "chat": "c1", "task": "Write slugify()", "team_round": 0}
            ai.teammate_turn(folder, job, "chatgpt", "claude", "review", "", {"result": "done", "work": []})
            self.assertEqual(ai.chats.load(runs, "c1")["review_chain"], 3)
            st.enter_context(mock.patch.object(team, "run_consult", lambda *a, **k: {"text": "", "error": "down", "session": None, "steps": []}))
            ai.teammate_turn(folder, job, "chatgpt", "claude", "review", "", {"result": "done", "work": []})
            self.assertEqual(ai.chats.load(runs, "c1")["review_chain"], 3)  # one that never ran doesn't count

    def test_his_typed_message_starts_them_again_a_card_answer_doesnt(self):
        import webapp
        from types import SimpleNamespace
        for body, want in (({"text": "now the Fold", "typed": True}, 0), ({"text": "Go with A"}, 4),
                           ({"text": "Go with A", "typed": True, "_tapped": True}, 4)):
            rec = {"id": "c1", "review_chain": 4}
            fake = SimpleNamespace(
                RUNS=Path("/nonexistent"), job_folder=lambda v: Path("/tmp/x"), read_job=lambda f: {}, running=lambda j: False,
                chats=SimpleNamespace(load=lambda runs, c: rec, update=lambda runs, c, **kw: rec.update(kw)),
                DEFAULTS={"model": "claude-opus-5-5", "effort": None, "budget": 5, "mode": "edits"},
                models=lambda: ["claude-opus-5-5"], efforts_for=lambda m: ("low", "high"), _VIEWS={"at": 1.0},
                start=lambda *a, **k: {"chat": "c1"})
            with mock.patch.object(webapp, "_attached", lambda a, b: []), mock.patch.object(webapp, "pricey", lambda *a: None):
                code, _ = webapp._send(fake, {"chat": "c1", "kind": "ai", "engine": "claude", "billing": "plan"}, body)
            self.assertEqual((code, rec["review_chain"]), (200, want), body)

    def test_the_limit_is_the_same_for_checkpoints(self):
        import inspect
        import agent
        self.assertEqual(ai.CHAIN_MAX, team.CHAIN_MAX)
        src = inspect.getsource(agent.checkpoint_review)
        self.assertIn("if used >= team.CHAIN_MAX:", src)
        self.assertIn("review_chain=int(", src)

    def test_a_corrected_message_starts_them_again(self):
        import webapp
        from types import SimpleNamespace
        rec = {"id": "c1", "review_chain": 4}
        fake = SimpleNamespace(RUNS=Path("/nonexistent"), job_folder=lambda v: Path("/nonexistent/x"),
                               read_job=lambda f: None,
                               chats=SimpleNamespace(load=lambda runs, c: rec, update=lambda runs, c, **kw: rec.update(kw)))
        with mock.patch.object(webapp, "_attached", lambda a, b: []):
            try:
                webapp.edit_latest(fake, {"chat": "c1", "kind": "ai"}, {"text": "now the Fold", "original": "x"})
            except Exception:  # (the rest of the edit needs a real chat: only the count matters here)
                pass
        self.assertEqual(rec["review_chain"], 0)

    def test_the_page_says_what_he_typed(self):
        page = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("...(typed ? {typed: true} : {})", page)

