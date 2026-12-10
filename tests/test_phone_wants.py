"""A chat that needs his device while he uses it never stops to wait for him: it stays on the device's wants list (the
glow and the Go ahead notification go on, even after its turn ended), and ai tells it (running) or starts it again
(ended) the moment the device is free (Rohit, 2026-11-29: "our harness automatically sends message as well to agent
that it's ready"). In his Alarmy chat a job ended "LATER: ... your phone is awake ... I won't take over the screen"
and then asked a card "leave the phone alone? Start it": nothing glowed and he had to tap. CASES.md, "Phone queue:
the wants list". Devices, adb, glow and pushes are faked; every file is in a temp folder.
Run: .venv/bin/python -m unittest tests.test_phone_wants -v   (from the claude-agent folder)"""

import asyncio
import inspect
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402
import handsoff  # noqa: E402
import phonequeue as pq  # noqa: E402
from tests.test_phonequeue import Base, PIXEL, OPPO  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class Wants(Base):
    def setUp(self):
        super().setUp()
        pq._LOOKED.clear()
        self.steered = []

    def want(self, key, serial=PIXEL, ago=60.0, what="tap through the widget settings"):
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": key}):
            ok = pq.want_add(self.runs, pq.me(self.runs), serial, what, since=time.time() - ago)

        def older(d):  # listed `ago` seconds ago
            for e in (d.get("wants") or {}).values():
                e["added"] = min(float(e.get("added") or time.time()), time.time() - ago)
        pq._update(self.runs, older)
        return ok

    def free(self, answer="quiet", running=(), ended=None, now=None, **kw):
        def steer(chat, key, note):
            self.steered.append((chat, key, note))
            return kw.get("steer_ok", True)
        return pq.free_pass(self.runs, now or time.time(), lambda s: answer, running=lambda: set(running),
                            wake=lambda c, n: self.woke.append((c, n)), steer=steer, ended=ended,
                            tests=kw.get("tests", False))


class TheList(Wants):
    def test_1_listed_shows_in_the_queue_glow_and_notification_with_no_step_waiting(self):
        self.assertTrue(self.want("gc", ago=30))
        q = pq.queues(self.runs)[PIXEL]
        self.assertEqual([(c["chat"], c["how"]) for c in q["chats"]], [("c1", "wake")])
        did = self.tick(free=lambda s: None)  # (he's still on it)
        self.assertIn((PIXEL, "show", 1), did["glow"])
        self.assertEqual(did["push"], [(PIXEL, "queue", 1)])
        self.assertEqual(self.sent[-1]["title"], "1 chat is waiting for your Pixel")

    def test_2_free_and_ended_starts_the_chat_again_with_ais_note(self):
        self.want("gc")
        did = self.free("quiet")
        self.assertEqual(did, [("c1", PIXEL, "woke")])
        chat, note = self.woke[0]
        self.assertEqual(chat, "c1")
        self.assertTrue(pq.FREE_RE.match(note), note)
        self.assertIn("he left it untouched", note)
        self.assertNotIn("c1", pq.wants(self.runs))

    def test_3_free_and_running_steers_it_instead(self):
        self.want("gc")
        self.assertEqual(self.free("off", running={"c1"}), [("c1", PIXEL, "steered")])
        self.assertEqual(self.woke, [])
        self.assertEqual(self.steered[0][:2], ("c1", "gc"))
        self.assertIn("its screen went off", self.steered[0][2])

    def test_3a_a_steer_that_finds_no_run_puts_it_back_for_a_start(self):
        self.want("gc")
        self.free("quiet", running={"c1"}, steer_ok=False)
        self.assertIn("c1", pq.wants(self.runs))

    def test_4_still_in_use_nothing(self):
        self.want("gc")
        self.assertEqual(self.free(None), [])
        self.assertIn("c1", pq.wants(self.runs))

    def test_5_wait_10_min_holds_it_even_when_free(self):
        self.want("gc")
        pq.hold(self.runs, PIXEL)
        self.assertEqual(self.free("quiet"), [])
        self.assertIn("c1", pq.wants(self.runs))

    def test_6_go_ahead_starts_it_without_a_look(self):
        self.want("gc")
        pq.go(self.runs, PIXEL)
        looked = []
        pq.free_pass(self.runs, time.time(), lambda s: looked.append(s), running=lambda: set(),
                     wake=lambda c, n: self.woke.append((c, n)))
        self.assertEqual(looked, [])
        self.assertIn("he tapped Go ahead", self.woke[0][1])

    def test_7_a_device_hes_away_with_parks_it_and_is_never_looked_at(self):
        pq.away_start(self.runs, [PIXEL], 10)
        self.assertFalse(self.want("gc"))
        self.assertIn("c1", pq.read(self.runs).get("parked") or {})
        self.assertNotIn(PIXEL, pq.queues(self.runs))
        self.assertEqual(self.free("quiet"), [])

    def test_8_just_listed_waits_the_quiet_time(self):
        self.want("gc", ago=3)
        self.assertEqual(self.free("quiet"), [])

    def test_9_its_own_step_waiting_in_the_gate_is_left_to_go_on_by_itself(self):
        self.want("gc")
        self.add("gc")
        self.assertEqual(self.free("quiet"), [])

    def test_10_two_chats_on_one_device_one_per_look_oldest_first(self):
        self.want("ai2", ago=120)
        self.want("gc", ago=60)
        self.assertEqual([c for c, *_ in self.free("quiet")], ["c2"])
        pq._LOOKED.clear()
        self.assertEqual([c for c, *_ in self.free("quiet")], ["c1"])

    def test_11_asks_failed_or_stopped_is_not_started_and_the_next_may_go(self):
        self.want("ai2", ago=120)
        self.want("gc", ago=60)
        did = self.free("quiet", ended=lambda c: "asks" if c == "c2" else None)
        self.assertEqual(did, [("c2", PIXEL, "asks"), ("c1", PIXEL, "woke")])

    def test_12_never_twice(self):
        self.want("gc")
        self.free("quiet")
        pq._LOOKED.clear()
        self.assertEqual(self.free("quiet"), [])
        self.assertEqual(len(self.woke), 1)

    def test_13_stale_after_six_hours(self):
        self.want("gc", ago=pq.WANT_KEEP + 60)
        self.assertEqual(pq.wants(self.runs), {})
        self.tick(free=lambda s: None)
        self.assertEqual(pq.read(self.runs).get("wants"), {})

    def test_14_one_entry_per_chat_the_newest_device(self):
        self.want("gc", serial=PIXEL)
        self.want("gc", serial=OPPO)
        self.assertEqual(pq.wants(self.runs)["c1"]["serial"], OPPO)

    def test_15_a_step_leaving_keeps_the_glow_while_another_chat_is_listed(self):
        self.want("ai2")
        wid = self.add("gc")
        pq._update(self.runs, lambda d: d.setdefault("glow", {}).__setitem__(PIXEL, {"count": 2, "at": time.time(), "has": True}))
        self.assertFalse(pq.leave(self.runs, wid, glow=lambda *a, **k: "hidden"))  # (not hidden: c2 still waits)

    def test_16_the_page_gets_the_list(self):
        self.want("gc")
        self.assertEqual(pq.payload(self.runs)["wants"], [{"chat": "c1", "serial": PIXEL, "device": "Pixel"}])

    def test_17_the_live_tick_runs_the_pass(self):
        self.want("gc")
        did = self.tick(free=lambda s: "quiet")
        self.assertEqual(did["freed"], [("c1", PIXEL, "woke")])


class TestChats(Wants):
    def test_a_test_chat_only_with_the_real_run_seam_and_never_in_his_queue(self):
        self.job("t", "ct", "aitest", "test", test=True)
        self.assertFalse(self.want("t"))
        with mock.patch.dict(os.environ, {"AI_TEST_PHONE_WANTS": "1"}):
            self.assertTrue(self.want("t"))
        self.assertEqual(pq.wants(self.runs), {})  # his queue, glow, notification and the live pass never see it
        self.assertNotIn(PIXEL, pq.queues(self.runs))
        self.assertEqual(self.free("quiet"), [])
        self.assertEqual(self.free("quiet", tests=True), [("ct", PIXEL, "woke")])


class WhatWaitingDoes(Wants):
    def run_wait(self, touches, key="gc", **kw):
        seq = iter(touches)
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": key}), mock.patch.object(pq, "can_reach", return_value=True):
            return asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, touch=lambda s: next(seq), poll=0, **kw))

    def test_a_step_waiting_puts_its_chat_on_the_list_and_takes_it_off_when_it_goes(self):
        now = time.time()
        seen = []
        orig = pq.want_add

        def spy(*a, **k):
            seen.append(a[2])
            return orig(*a, **k)
        with mock.patch.object(pq, "want_add", spy):
            got = self.run_wait([now - 2, now - 60])
        self.assertEqual(got["state"], "waited")
        self.assertEqual(seen, [PIXEL])
        self.assertNotIn("c1", pq.wants(self.runs))

    def test_still_busy_leaves_it_on_the_list(self):
        now = time.time()
        got = self.run_wait([now - 1] * 50, wait_max=0.01)
        self.assertEqual(got["state"], "busy")
        self.assertIn("c1", pq.wants(self.runs))

    def test_free_for_wants(self):
        now = time.time()
        st = lambda **x: (lambda s, **k: x)  # noqa: E731
        self.assertEqual(handsoff.free_for_wants(PIXEL, self.runs, st(touched=now - 2, awake=False)), "off")
        self.assertEqual(handsoff.free_for_wants(PIXEL, self.runs, st(touched=now - 20, awake=True)), "quiet")
        self.assertIsNone(handsoff.free_for_wants(PIXEL, self.runs, st(touched=now - 3, awake=True)))
        self.assertEqual(handsoff.free_for_wants(PIXEL, self.runs, lambda s, **k: None), "unread")  # never free
        self.assertIsNone(handsoff.free_for_wants(PIXEL, self.runs, st(touched=None, awake=True)))
        handsoff.note_step(self.runs, PIXEL, now - 4, now - 2)  # an ai job's own tap: not his
        self.assertEqual(handsoff.free_for_wants(PIXEL, self.runs, st(touched=now - 3, awake=True)), "quiet")

    def test_the_oneplus_form_indented_and_the_latest_screen(self):  # (read on his OnePlus Open, 2026-11-29)
        out = ("  mWakefulness=Awake\n mLastUserActivityTime(excludingAttention)=40272627\nDisplay Group User Activity:\n"
               "  lastUserActivityTime=40272627 (477383 ms ago)\n  lastUserActivityTimeNoChangeLights=39587593 (1162417 ms ago)\n"
               "  lastUserActivityTime=40272699 (5000 ms ago)\n")
        self.assertAlmostEqual(time.time() - handsoff._touched(out), 5, delta=1)  # the latest of its two screens
        with mock.patch.object(handsoff.subprocess, "run", return_value=mock.Mock(stdout=out)):
            self.assertAlmostEqual(time.time() - handsoff.last_touch(PIXEL), 5, delta=1)  # hands-off reads it too now

    def test_the_pixels_number_line_never_reads_as_asleep(self):  # (his Pixel 11 Pro prints "mWakefulness=1" as well)
        out = "mWakefulness=1\nlastUserActivityTime=2 (1915 ms ago)\nmWakefulness=Awake\n"
        with mock.patch.object(handsoff.subprocess, "run", return_value=mock.Mock(stdout=out)):
            self.assertTrue(handsoff.device_state(PIXEL)["awake"])
        with mock.patch.object(handsoff.subprocess, "run", return_value=mock.Mock(stdout="  mWakefulness=Dozing\nmWakefulness=3\n")):
            self.assertFalse(handsoff.device_state(PIXEL)["awake"])

    def test_device_state_reads_one_adb_call(self):
        out = "lastUserActivityTime=+1m2s (62000 ms ago)\n  mWakefulness=Asleep\n"
        with mock.patch.object(handsoff.subprocess, "run", return_value=mock.Mock(stdout=out)) as run:
            st = handsoff.device_state(PIXEL)
        self.assertEqual(run.call_count, 1)
        self.assertFalse(st["awake"])
        self.assertAlmostEqual(time.time() - st["touched"], 62, delta=2)
        with mock.patch.object(handsoff.subprocess, "run", return_value=mock.Mock(stdout="")):
            self.assertIsNone(handsoff.device_state(PIXEL))


class TheNoteInTheChat(unittest.TestCase):
    NOTE = pq.FREE_NOTE.format(owner="Rohit", his="his", names="Pixel", how=pq.FREE_HOW["quiet"])
    BACK = "(From ai, not from Rohit: " + pq.BACK_NOTE.format(owner="Rohit", his="his", names="Pixel") + ")"

    def read(self, records):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(r) + "\n" for r in records))
            with mock.patch.object(chats, "session_file", return_value=f):
                return chats.transcript("s", 1000, rich=True)[0], chats.latest_message("s")

    def user(self, text, t="2026-11-29T19:00:00Z"):
        return {"type": "user", "timestamp": t, "uuid": "u" + t, "message": {"role": "user", "content": text}}

    def test_a_start_with_it_is_a_note_not_his_words(self):
        items, last = self.read([self.user("go"), self.user(self.NOTE, "2026-11-29T19:05:00Z")])
        self.assertEqual(items[-1], ("note", "📱 ai carried this chat on by itself: your Pixel is free (he left it untouched)"))
        self.assertEqual(last["text"], "go")

    def test_taken_in_mid_step_is_a_note(self):
        items, _ = self.read([self.user("go"), {"type": "queue-operation", "operation": "remove",
                                                "reason": "absorbed_mid_turn", "timestamp": "2026-11-29T19:05:00Z",
                                                "content": self.NOTE}])
        self.assertEqual(items[-1][0], "note")

    def test_joined_with_his_words_each_its_own(self):
        items, _ = self.read([self.user("go"), self.user("also check the dark mode\n" + self.NOTE)])
        self.assertEqual([w for w, _ in items], ["you", "you", "note"])

    def test_he_is_back_with_his_pixel_is_a_note_too(self):  # (it showed as his bubble before)
        items, last = self.read([self.user("go"), self.user(self.BACK, "2026-11-29T19:05:00Z")])
        self.assertEqual(items[-1], ("note", "📱 ai carried this chat on by itself: you're back with your Pixel"))
        self.assertEqual(last["text"], "go")


class TheRunners(unittest.TestCase):
    ALARMY = ("Your dark green shows as dark olive on your real Pixel widget.\n\n- LATER: the Save & Apply check. Your "
              "phone is awake on the home screen right now, so you're probably holding it, and the check means "
              "opening Alarmy's widget settings and tapping through them. I won't take over the screen while you're on it.")

    def test_his_alarmy_ending_is_caught(self):
        self.assertTrue(agent.phone_wait(self.ALARMY))
        self.assertTrue(agent.phone_wait("All done except one step. I'll run it once you're done with the phone: "
                                         "you're using the Pixel right now."))

    def test_ordinary_endings_are_not(self):  # (incl. the reviewers' examples, 2026-11-29)
        for t in ("Installed on your Pixel; try it and tell me.", "Waiting for you to try it on your phone.",
                  "Released. Later today the cloud box picks it up.", "The phone is awake now, screenshot taken.",
                  "Installed 0.39.16-dev on your Pixel; your phone is on it now.\n\nLater: release it to Rohit Downloads "
                  "once you've tried it.", "The watch is on 0.1.6-dev now.\n\nLater: compare the battery drain.",
                  "The always-on screen is on now. I'll tidy the CASES table later.",
                  "Take your time while you're on the train; I'll look at the logs later.",
                  "Done.\n\n- You're using the Pixel build now.\n- Later: the watch face."):
            self.assertFalse(agent.phone_wait(t), t)

    def test_his_alarmy_card_is_caught(self):
        self.assertTrue(agent.phone_wait_card("Shall I run the Save & Apply colour check on your Pixel now?",
                                              "it takes over your screen with taps in Alarmy's widget settings, so I'm "
                                              "asking first: leave the phone alone for about a minute",
                                              ["Start it", "Not now"]))
        self.assertTrue(agent.phone_wait_card("Can I have the Pixel to myself for about ten minutes?"))

    def test_ordinary_cards_are_not(self):  # (incl. the reviewers' examples, 2026-11-29)
        for q in ("Install it on your phone?", "Which colour do you prefer?", "Release it to your phone now?",
                  "Shall I test it on the Fold or the Pixel?", "Leave the watch face as it is, or switch to Corridor?",
                  "Should I leave the lock screen widget in place?", "Use the screen-off timer for 5 minutes instead of 2?",
                  "Can you use the watch for a while and tell me how the battery looks?",
                  "Are you done with the screen layout, or keep tweaking?", "Leave the old lock screen layout, or replace it?",
                  "Should the folder view stay?"):
            self.assertFalse(agent.phone_wait_card(q), q)

    def test_the_note_rides_the_teammate_note_branch_never_his_numbered_message(self):
        note = TheNoteInTheChat.NOTE
        team, rest = agent.split_team([note, "his words"])
        self.assertEqual((team, rest), ([note], ["his words"]))
        self.assertTrue(agent.FREE_LINE.match(note))
        self.assertIs(codex_agent.split_team, agent.split_team)

    def test_both_runners_catch_the_card_and_the_ending(self):
        a, c = inspect.getsource(agent), inspect.getsource(codex_agent)
        self.assertIn("if phone_wait_card(question, why_field,", a)
        self.assertIn("and not args.ask and phone_wait(answer)):", a)
        self.assertIn("and not waits_for_wakeup(me_key, wakes_set) and not phone_wait(answer)", a)
        self.assertIn("and not phone_listed(KEY_FILE.parent / \"runs\")):", a)
        self.assertIn("if agent.phone_wait_card(question,", c)
        self.assertIn("and agent.phone_wait(bar_answer)):", c)
        self.assertIn("and not agent.phone_wait(said_now)", c)
        self.assertIn("and not agent.phone_listed(STATE / \"runs\")):", c)
        self.assertNotIn("phone_state", a)  # (no flag kept for the whole job: the reviews, 2026-11-29)
        self.assertNotIn("st.get(\"phone_listed\")", c)

    def test_the_turns_end_gives_the_note_its_own_turn(self):
        self.assertIn('freed = [m for m in late_raw if FREE_LINE.match(m)]', inspect.getsource(agent))

    def test_the_device_rules_and_the_busy_note_never_suggest_a_card(self):
        self.assertIn("never a question card asking them to leave it", agent.DEVICE_RULES)
        self.assertNotIn("ask him with a question card", handsoff.busy_note(PIXEL, 3))

    def test_the_card_note(self):
        n = agent.PHONE_CARD_NOTE.format(owner="Rohit", device="Pixel")
        self.assertIn("wants list", n)
        self.assertTrue(n.startswith("(From ai: "))


class Wiring(unittest.TestCase):
    def test_the_start_passes_the_note_whole(self):
        src = (ROOT / "ai.py").read_text()
        self.assertIn('if argv[0] == "_phonefree" and len(argv) >= 3:', src)
        self.assertIn('wake_chat(argv[1], "", note=argv[2])', src)
        self.assertIn('"_phonefree" if freed else "_back"', (ROOT / "phonequeue.py").read_text())

    def test_his_message_stop_and_his_own_run_take_it_off(self):
        self.assertIn("phonequeue.want_drop(ai.RUNS, (view or {}).get(\"chat\") or \"\")", (ROOT / "webapp.py").read_text())
        ai_src = (ROOT / "ai.py").read_text()
        self.assertIn('phonequeue.want_drop(RUNS, chat or "")', ai_src)
        self.assertIn('phonequeue.want_drop(RUNS, fresh["chat"])', ai_src)

    def test_a_timed_wake_up_is_not_held_by_it_and_compaction_keeps_its_cache(self):
        # (the reviews: an unreachable device would have held the chat's own wake_me for 6 h)
        self.assertNotIn("phonequeue.wants(", (ROOT / "remote.py").read_text())
        self.assertIn("set(phonequeue.wants(RUNS, pq, tests=True))", (ROOT / "ai.py").read_text())

    def test_the_waiting_list_never_shows_it_as_his_sent_message(self):
        import webapp
        self.assertTrue(webapp.phonequeue_free(TheNoteInTheChat.NOTE))

    def test_the_page_row(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn("📱 waits for your ${esc(wanting)} to be free", page)
        self.assertIn("PQ.wants = wants;", page)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(Wants):
    """From the two reviews (xhigh, medium) of 2026-11-29: each fails on the first version."""

    def busy(self, serial):  # he's on it: screen on, his touch 2 s ago
        return {"touched": time.time() - 2, "awake": True}

    def test_listed_only_when_he_really_is_on_the_device(self):
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            with mock.patch.object(handsoff, "device_state", lambda s, **k: {"touched": time.time() - 300, "awake": True}):
                self.assertEqual(agent.phone_wait_list(self.runs, "x", "you're on the phone"), "")
            with mock.patch.object(handsoff, "device_state", lambda s, **k: None):
                self.assertEqual(agent.phone_wait_list(self.runs, "x", "you're on the phone"), "")
            with mock.patch.object(handsoff, "device_state", lambda s, **k: self.busy(s)):
                self.assertEqual(agent.phone_wait_list(self.runs, "x", "you're on the phone"), "Pixel")
        self.assertIn("c1", pq.wants(self.runs))

    def test_a_run_the_free_note_started_doesnt_list_itself_again(self):
        note = pq.FREE_NOTE.format(owner="Rohit", his="his", names="Pixel", how="he left it untouched")
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}), \
                mock.patch.object(handsoff, "device_state", lambda s, **k: self.busy(s)):
            self.assertEqual(agent.phone_wait_list(self.runs, "x", "you're on the phone", task=note), "")

    def test_the_device_the_text_names(self):
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}), \
                mock.patch.object(handsoff, "device_state", lambda s, **k: self.busy(s)):
            self.assertEqual(agent.phone_wait_list(self.runs, "x", "LATER: you're using the Oppo right now"), "Oppo")
        self.assertEqual(pq.wants(self.runs)["c1"]["serial"], OPPO)

    def test_the_same_phone_listed_twice_takes_his_default_address(self):  # (the final real run, 2026-11-29)
        lan = "192.168.50.117:5555"
        known = json.loads((self.runs / "device-list.json").read_text())
        known[lan] = {"name": "", "model": "Pixel 11 Pro", "kind": "phone", "seen": time.time() + 5}
        (self.runs / "device-list.json").write_text(json.dumps(known))
        self.assertEqual(agent._named_device(self.runs, "Can I have the Pixel to myself?"), PIXEL)

    def test_listed_its_end_is_not_sent_back_as_a_progress_note(self):
        self.want("gc")
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            self.assertTrue(agent.phone_listed(self.runs))
            pq.want_drop(self.runs, "c1")
            self.assertFalse(agent.phone_listed(self.runs))

    def test_a_scripts_press_that_gives_up_lists_its_chat_and_one_that_goes_takes_it_off(self):
        now = time.time()
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            why = handsoff.check_press(PIXEL, self.runs, touch=lambda s: time.time() - 1, wait_max=0.01, poll=0)
        self.assertIn("wants list", why)
        self.assertIn("c1", pq.wants(self.runs))
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            self.assertIsNone(handsoff.check_press(PIXEL, self.runs, touch=lambda s: now - 120, poll=0))
        self.assertNotIn("c1", pq.wants(self.runs))

    def test_his_message_mid_wait_doesnt_leave_it_off_the_list_when_the_wait_gives_up(self):
        calls = {"n": 0}

        def touch(s):
            calls["n"] += 1
            if calls["n"] == 2:
                pq.want_drop(self.runs, "c1")  # his message while the step waits (webapp.unpark)
            return time.time() - 1
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}), mock.patch.object(pq, "can_reach", return_value=True):
            got = asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, touch=touch, poll=0, wait_max=0.05))
        self.assertEqual(got["state"], "busy")
        self.assertIn("c1", pq.wants(self.runs))

    def test_a_refused_start_puts_it_back(self):
        self.want("gc")
        self.free("quiet")
        self.assertNotIn("c1", pq.wants(self.runs))
        self.assertTrue(pq.want_restore(self.runs, "c1"))
        self.assertIn("c1", pq.wants(self.runs))
        src = (ROOT / "ai.py").read_text()
        self.assertIn('if got == "skipped" and "still working" not in (WAKE_SKIP.get("why") or ""):', src)

    def test_an_unreadable_device_rests_a_minute(self):
        self.want("gc")
        looks = []
        f = lambda s: looks.append(s) or "unread"  # noqa: E731
        now = time.time()
        pq.free_pass(self.runs, now, f, running=lambda: set(), wake=lambda c, n: None)
        pq.free_pass(self.runs, now + 20, f, running=lambda: set(), wake=lambda c, n: None)
        self.assertEqual(len(looks), 1)
        pq.free_pass(self.runs, now + 70, f, running=lambda: set(), wake=lambda c, n: None)
        self.assertEqual(len(looks), 2)

    def test_a_device_not_on_adb_this_minute_isnt_looked_at(self):
        self.want("gc")
        with mock.patch.dict(pq._ONLINE, {"at": time.time(), "serials": {OPPO}}):
            looks = []
            pq.free_pass(self.runs, time.time(), lambda s: looks.append(s) or "quiet", running=lambda: set(),
                         wake=lambda c, n: None)
        self.assertEqual(looks, [])

    def test_a_steer_to_a_chat_with_an_open_card_is_refused_and_it_stays_listed(self):
        self.want("gc")
        self.free("quiet", running={"c1"}, steer_ok=False)
        self.assertIn("c1", pq.wants(self.runs))
        self.assertIn("view.get(\"asked\") or {}).get(\"question\") and not ai.question_answered(view)",
                      inspect.getsource(pq.hooks))

    def test_only_a_real_open_card_counts_as_asking(self):
        src = inspect.getsource(pq.hooks)
        self.assertIn("def wants_ended(chat):", src)
        self.assertIn('"wants_ended": wants_ended', src)
        self.assertIn("ended=wants_ended or ended", inspect.getsource(pq.tick))

    def test_hands_off_switched_off_carries_listed_chats_on(self):
        self.want("gc")
        did = self.tick(on=False, free=lambda s: None)
        self.assertEqual(did["freed"], [("c1", PIXEL, "woke")])
        self.assertIn("hands-off is off", self.woke[0][1])

    def test_a_raw_serial_name_still_reads_as_the_note(self):
        note = pq.free_note(self.runs, "100.1.2.3:4444", "quiet")
        self.assertTrue(pq.FREE_RE.match(note), note)
        self.assertTrue(agent.FREE_LINE.match(note))

    def test_leftovers_put_the_note_after_his_words_and_never_past_an_open_card(self):
        import ai
        note = pq.FREE_NOTE.format(owner="Rohit", his="his", names="Pixel", how="he left it untouched")
        src = inspect.getsource(ai.leftover_messages)
        self.assertIn("out += freed[-1:]", src)
        self.assertIn("phonequeue.want_restore(RUNS, job.get(\"chat\") or \"\")", src)
        self.assertEqual(chats.split_parts("check dark mode too\n\n" + note), ["check dark mode too", note])

    def test_his_message_to_a_running_chat_keeps_the_listing(self):
        self.assertIn('if ai.state_of(view or {}) != "running":', (ROOT / "webapp.py").read_text())

    def test_the_wait_advice_runs_it_in_the_background(self):
        self.assertIn("in the background", handsoff.wait_words(PIXEL))
