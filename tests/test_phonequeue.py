"""The phone queue and away mode (phonequeue.py, 2026-11-23). The devices, adb, the glow and the pushes are faked;
every file goes in a temp runs folder (never his live state)."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import handsoff  # noqa: E402
import phonequeue as pq  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PIXEL = "100.64.0.10:5555"
OPPO = "100.64.0.11:39669"
GLOW_REPLY = "Phone queue: showing n=1 ttl=90 flash=yes\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        (self.runs / "chats").mkdir()
        env = {k: v for k, v in os.environ.items() if k not in ("AI_QUIET", "AI_QUIET_PHONE", "AI_JOB_KEY")}
        self.patches = [mock.patch.dict(os.environ, env, clear=True),
                        mock.patch.object(handsoff, "on", return_value=True),
                        mock.patch.object(handsoff, "name_of", lambda s: "your phone"),
                        mock.patch.object(pq, "default_phone", return_value=PIXEL),
                        mock.patch.object(pq, "owner", return_value="Rohit"),
                        mock.patch.object(pq, "_settings", return_value={}),
                        mock.patch.object(pq, "wifi_ssid", return_value=None)]
        for p in self.patches:
            p.start()
        (self.runs / "device-list.json").write_text(json.dumps({
            PIXEL: {"name": "", "model": "Pixel 11 Pro", "kind": "phone", "seen": time.time()},
            OPPO: {"name": "Oppo", "model": "CPH2797", "kind": "phone", "seen": time.time()}}))
        self.job("gc", "c1", "GestureControl", "Glow build")
        self.job("ai2", "c2", "claude-agent", "War room")
        self.sent, self.cleared, self.glows, self.woke = [], [], [], []
        self.glow_reply = GLOW_REPLY

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def job(self, key, chat, project, title, test=False):
        (self.runs / f"{key}.json").write_text(json.dumps({"chat": chat, "folder": f"/x/{project}", "task": "t",
                                                           "status": "running", "pid": os.getpid()}))
        (self.runs / "chats" / f"{chat}.json").write_text(json.dumps({"id": chat, "title": title, "test": test}))

    def add(self, key, what="install GestureControl-636", ago=25.0, serial=PIXEL):
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": key}):
            return pq.waiting_add(self.runs, serial, what, since=time.time() - ago)

    def tick(self, **kw):
        def glow(serial, op, count=0, **more):
            self.glows.append((serial, op, count, more))
            return self.glow_reply
        args = dict(send=self.sent.append, clear=self.cleared.append, glow=glow,
                    buttons=lambda serial, act: f"https://mac/phone?a={act}-{serial}", click=lambda p: "https://mac" + p,
                    wake=lambda chat, note: self.woke.append((chat, note)), running=lambda: set(), on=True, quiet_=False)
        args.update(kw)
        return pq.tick(self.runs, **args)

    def tick_at(self, now, **kw):
        """A tick at a later clock with the waiting steps still alive (their processes would keep touching them)."""
        def fresh(d):
            for e in (d.get("waiting") or {}).values():
                e["seen"] = now
        pq._update(self.runs, fresh)
        return self.tick(now=now, **kw)


class Describe(unittest.TestCase):
    def test_steps_in_his_words(self):
        cases = {f"adb -s {PIXEL} install -r app/build/GestureControl-0.37.44.apk": "install GestureControl-0.37.44",
                 "./gradlew :app:installDebug": "install a build",
                 f"adb -s {PIXEL} shell input tap 1 2": "tap the screen",
                 f"adb -s {PIXEL} shell input keyevent 4": "press keys",
                 f"adb -s {PIXEL} shell input text hi": "type on the screen",
                 f"adb -s {PIXEL} shell input swipe 1 2 3 4": "swipe on the screen",
                 f"adb -s {PIXEL} shell am start -n com.rohitvarma.gesturecontrol/.Main": "open gesturecontrol",
                 f"adb -s {PIXEL} shell cmd statusbar expand-notifications": "open the notification shade",
                 "./gradlew connectedAndroidTest": "run its device tests",
                 "bash scripts/wear-test.sh": "run wear-test.sh"}
        for c, want in cases.items():
            self.assertEqual(pq.describe(c), want, c)


class Queue(Base):
    def test_1_a_waiting_step_glows_and_notifies_once_after_20s(self):
        self.add("gc", ago=5)
        did = self.tick()
        self.assertEqual((did["glow"], did["push"]), ([], []))  # not yet: 5 s
        self.add("gc", ago=25)  # (the same chat again: counted once)
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "show", 1)])
        self.assertEqual(self.glows[0][3], {"strength": 60, "breath": 3200})
        self.assertEqual(len(self.sent), 1)
        m = self.sent[0]
        self.assertEqual(m["title"], "1 chat is waiting for your Pixel")
        self.assertEqual(m["message"], "GestureControl wants to install GestureControl-636")
        self.assertEqual([a["label"] for a in m["actions"]], ["Go ahead", "Wait 10 min"])
        self.assertTrue(all(a["url"].startswith("https://mac/phone?a=") and a["method"] == "POST" for a in m["actions"]))
        self.assertEqual(m["_meta"]["tag"], f"phone-{PIXEL}")
        self.assertIs(m["_meta"]["renotify"], True)  # it alerts: sound, buzz, and his watch (2026-11-25)
        self.assertNotIn("update", m["_meta"])
        self.assertNotIn("silent", m["_meta"])  # the first one of a queue may buzz
        self.tick()  # nothing changed: no second push, the glow isn't sent again within 30 s
        self.assertEqual((len(self.sent), len(self.glows)), (1, 1))

    def test_1_the_gate_puts_the_step_in_the_queue_while_it_waits(self):
        seen = []

        def touch(serial):
            q = pq.queues(self.runs)
            seen.append(q.get(PIXEL, {}).get("chats"))
            return time.time() - 1 if len(seen) < 3 else time.time() - 100  # he stops on the third look
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            why = asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 5 5", [f"device:{PIXEL}"], self.runs,
                                            touch=touch, poll=0.01))
        self.assertIsNone(why)
        self.assertEqual(seen[0], None)  # not in the queue before it waits
        self.assertEqual(seen[2][0]["what"], "tap the screen")
        self.assertEqual(seen[2][0]["project"], "GestureControl")
        self.assertEqual(pq.queues(self.runs), {})  # gone when it ran

    def test_2_a_second_chat_updates_in_place_and_flashes_again(self):
        self.add("gc")
        self.tick()
        now = time.time()
        (self.runs / "turns.json").write_text(json.dumps({"_waiters": {f"device:{PIXEL}": {
            "ai2": {"since": now - 3, "seen": now}}}}))
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "show", 2)])  # a higher count: Gesture Control flashes once more
        m = self.sent[-1]
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(m["title"], "2 chats are waiting for your Pixel")
        self.assertEqual(m["message"].splitlines(), ["GestureControl wants to install GestureControl-636",
                                                     "claude-agent wants to use it next"])
        # the glow flashed for the second chat, so the notification alerts again, in place (Rohit, 2026-11-25:
        # "whenever the flashes and the edge light comes, the notification is also sent... I wear my watch"; it was
        # a silent update before, A6)
        self.assertEqual(m["_meta"]["tag"], f"phone-{PIXEL}")
        self.assertIs(m["_meta"]["renotify"], True)
        self.assertNotIn("silent", m["_meta"])
        self.assertNotIn("update", m["_meta"])  # (ntfy too, when ai's own notifications fail)
        import remote
        wp = remote.to_webpush(remote.clean(SimpleNamespace(CONFIG={}), m), m["_meta"]["tag"], True, False)
        self.assertEqual((wp["tag"], wp.get("renotify", True), wp.get("silent", False)), (f"phone-{PIXEL}", True, False))
        sw = (ROOT / "web" / "sw.js").read_text()
        self.assertIn("renotify: !!d.tag && d.renotify !== false && !d.silent", sw)  # sw.js: shown again with its buzz
        self.assertIn("silent: !!d.silent", sw)

    def test_2_every_flash_alerts_the_notification_and_nothing_else_does(self):
        # Rohit, 2026-11-25: "whenever the flashes and the edge light comes, the notification is also sent to the
        # phone, because I wear my watch". Gesture Control's reply says whether a show flashed.
        self.add("gc")
        self.tick()  # the first glow (flash=yes) and the first notification, alerting
        self.assertEqual(len(self.sent), 1)
        self.glow_reply = "Phone queue: showing n=1 ttl=90 flash=no\n"  # the 30 s refresh: no flash
        did = self.tick_at(time.time() + 35)
        self.assertEqual(did["glow"], [(PIXEL, "show", 1)])
        self.assertEqual(len(self.sent), 1)  # no notification for a refresh
        self.glow_reply = "Phone queue: showing n=1 ttl=90 flash=yes\n"  # it flashed again (the glow had gone off)
        did = self.tick_at(time.time() + 140)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(did["alerts"], [(PIXEL, 1)])
        m = self.sent[-1]
        self.assertIs(m["_meta"]["renotify"], True)
        self.assertNotIn("silent", m["_meta"])

    def test_2_one_chat_leaving_is_a_silent_update(self):
        self.add("gc")
        now = time.time()
        (self.runs / "turns.json").write_text(json.dumps({"_waiters": {f"device:{PIXEL}": {
            "ai2": {"since": now - 3, "seen": now}}}}))
        self.tick()
        (self.runs / "turns.json").write_text(json.dumps({"_waiters": {}}))
        self.glow_reply = "Phone queue: showing n=1 ttl=90 flash=no\n"  # fewer chats: Gemini's glow doesn't flash
        did = self.tick()
        m = self.sent[-1]
        self.assertEqual(m["title"], "1 chat is waiting for your Pixel")
        self.assertEqual((m["_meta"]["silent"], m["_meta"]["update"], m["_meta"]["renotify"]), (True, True, False))
        self.assertNotIn("alerts", did)

    def test_2_a_flash_right_after_its_alert_doesnt_buzz_twice(self):
        # a screenshot paused the glow while a second chat joined: the notification alerted for it, and the glow's
        # flash a few seconds later (same chats) mustn't buzz his watch a second time
        self.add("gc")
        self.tick()
        now = time.time()
        (self.runs / "turns.json").write_text(json.dumps({"_waiters": {f"device:{PIXEL}": {
            "ai2": {"since": now - 3, "seen": now}}}}))
        pq._update(self.runs, lambda d: d.update(paused={PIXEL: time.time() + 5}))
        did = self.tick()
        self.assertEqual(did["glow"], [])  # paused: not shown
        self.assertEqual(did["alerts"], [(PIXEL, 2)])  # but more chats wait: it alerted
        pq._update(self.runs, lambda d: d.update(paused={}))
        self.glow_reply = "Phone queue: showing n=2 ttl=90 flash=yes\n"
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "show", 2)])
        self.assertNotIn("alerts", did)
        self.assertEqual(len(self.sent), 2)

    def test_2_back_after_wait_10_min_alerts(self):
        self.add("gc")
        self.tick()
        pq.hold(self.runs, PIXEL)
        self.tick()  # held: the silent "Waiting until …"
        self.assertTrue(self.sent[-1]["_meta"]["silent"])
        pq._update(self.runs, lambda d: d.update(hold={}))  # the 10 minutes are up
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "show", 1)])
        self.assertEqual(did["alerts"], [(PIXEL, 1)])
        self.assertIs(self.sent[-1]["_meta"]["renotify"], True)

    def test_2_a_phone_with_no_glow_alerts_when_more_chats_wait(self):
        self.glow_reply = "No services match\n"  # no glow there: the notification is all he gets
        self.add("gc")
        self.tick()
        now = time.time()
        (self.runs / "turns.json").write_text(json.dumps({"_waiters": {f"device:{PIXEL}": {
            "ai2": {"since": now - 3, "seen": now}}}}))
        did = self.tick()
        self.assertEqual(did["alerts"], [(PIXEL, 2)])

    def test_2_the_free_one_goes_out_urgent_so_a_frozen_app_gets_it(self):
        # his Pixel, 2026-11-25: sent at "normal" urgency, the close never arrived while the ai app sat frozen
        m = pq.done_message(self.runs, PIXEL)
        self.assertGreaterEqual(m["priority"], 3)  # remote.send_out: priority 3+ is webpush's Urgency high
        self.assertTrue(m["_meta"]["silent"])  # still no sound or buzz
        self.assertIn('urgent=int(msg.get("priority") or 3) >= 3', (ROOT / "remote.py").read_text())

    def test_2_the_glow_is_refreshed_every_30s_with_a_90s_ttl(self):
        self.add("gc")
        self.tick()

        def older(d):
            d["glow"][PIXEL]["at"] -= 31
        pq._update(self.runs, older)
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "show", 1)])
        self.assertEqual(len(self.sent), 1)  # the notification isn't sent again for a refresh

    def test_3_he_stops_the_queue_empties_glow_and_notification_go(self):
        wid = self.add("gc")
        self.tick()
        pq.waiting_remove(self.runs, wid)
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "hide", 0)])
        # A6: no blank "clear" push; one silent "free" notification under the same tag, closed by sw.js after 4 s
        self.assertEqual(self.cleared, [])
        self.assertEqual(did["done"], [PIXEL])
        m = self.sent[-1]
        self.assertEqual(m["title"], "✓ Your Pixel is free for the chats")
        self.assertEqual({k: m["_meta"][k] for k in ("tag", "silent", "update", "renotify", "close_after", "away_ok")},
                         {"tag": f"phone-{PIXEL}", "silent": True, "update": True, "renotify": False, "close_after": 4,
                          "away_ok": True})
        self.assertEqual(pq.read(self.runs)["pushed"], {})
        self.assertEqual(self.tick()["done"], [])  # once

    def test_3_a_dead_steps_entry_drops_out(self):
        wid = self.add("gc")

        def dead(d):
            d["waiting"][wid]["seen"] -= pq.STALE + 1
        pq._update(self.runs, dead)
        self.assertEqual(pq.queues(self.runs), {})

    def test_4_go_ahead_runs_steps_though_he_touches_it(self):
        pq.go(self.runs, PIXEL)
        got = asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, touch=lambda s: time.time() - 1, poll=0.01,
                                                wait_max=5))
        self.assertEqual((got["state"], got.get("go")), ("free", True))
        self.assertIsNone(handsoff.check_press(PIXEL, self.runs, touch=lambda s: time.time() - 1, wait_max=5,
                                               poll=0.01))
        self.assertGreater(pq.go_until(self.runs, PIXEL), time.time() + pq.GO_FOR - 5)

        def expired(d):
            d["go"][PIXEL] = time.time() - 1
        pq._update(self.runs, expired)
        self.assertEqual(pq.go_until(self.runs, PIXEL), 0)  # after 2 min, normal rules
        got = asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, touch=lambda s: time.time() - 1, poll=0.01,
                                                wait_max=0.05))
        self.assertEqual(got["state"], "busy")

    def test_4_go_ahead_from_the_push_while_steps_wait(self):
        self.add("gc")
        self.tick()
        rec = {"phone_act": "go", "serial": PIXEL}
        code, msg = pq.push_button(SimpleNamespace(RUNS=self.runs), rec)
        self.assertEqual(code, 200)
        self.assertIn("Going ahead", msg)
        self.assertTrue(pq.read(self.runs)["pushed"][PIXEL]["tapped"])
        did = self.tick()  # Go ahead: the step still in the list doesn't keep the glow on
        self.assertEqual(did["glow"], [(PIXEL, "hide", 0)])
        self.assertEqual((self.cleared, did["done"], len(self.sent)), ([], [], 1))  # the tap closed it: nothing more

    def test_5_wait_10_min_holds_hides_the_glow_and_says_until_when(self):
        self.add("gc")
        self.tick()
        pq.hold(self.runs, PIXEL)  # from the page's strip: the notification is still showing
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "hide", 0)])
        m = self.sent[-1]
        until = pq.hm(pq.hold_until(self.runs, PIXEL))
        self.assertEqual(m["title"], f"Waiting until {until} for your Pixel")
        self.assertEqual([a["label"] for a in m["actions"]], ["Go ahead"])
        self.assertTrue(m["_meta"]["update"])
        self.assertTrue(m["_meta"]["silent"])

    def test_5_wait_tapped_on_the_push_sends_no_waiting_notification(self):  # A6 (fc3d[1], xhigh[12])
        self.add("gc")
        self.tick()
        code, msg = pq.push_button(SimpleNamespace(RUNS=self.runs), {"phone_act": "wait", "serial": PIXEL})
        self.assertEqual(code, 200)
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "hide", 0)])
        self.assertEqual((did["push"], len(self.sent)), ([], 1))  # the tap closed it; the page strip says until when
        self.assertEqual(self.tick()["push"], [])  # not later either
        self.assertTrue(pq.read(self.runs)["pushed"][PIXEL]["tapped"])
        wid = list(pq.read(self.runs)["waiting"])[0]
        pq.waiting_remove(self.runs, wid)
        self.assertEqual(self.tick()["done"], [])  # closed by the tap: no "free" one either

    def test_5_a_held_step_waits_even_while_he_is_quiet(self):
        def short(d):
            d.setdefault("hold", {})[PIXEL] = time.time() + 0.4
        pq._update(self.runs, short)
        t = time.time()
        got = asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, touch=lambda s: None, poll=0.02, wait_max=0.05))
        self.assertEqual(got["state"], "waited")
        self.assertGreaterEqual(time.time() - t, 0.35)  # held until the hold ended, then normal rules

    def test_6_the_wait_is_10_min_while_queued_then_it_gives_up_as_today(self):
        self.assertEqual(handsoff.QUEUE_MAX, 600)
        # A2 (xhigh[13]): 10 min only for a step whose queue entry was added and when something can reach him
        self.assertEqual(handsoff._limit(None), handsoff.WAIT_MAX)  # not queued
        self.assertEqual(handsoff._limit(None, self.runs, PIXEL, queued=True), handsoff.WAIT_MAX)  # nothing reaches him
        with mock.patch.object(pq, "_settings", return_value={"phone_remote": True, "ntfy_topic": "t"}):
            self.assertEqual(handsoff._limit(None, self.runs, PIXEL, queued=True), handsoff.QUEUE_MAX)  # a push channel
            self.assertEqual(handsoff._limit(None, self.runs, PIXEL, queued=False), handsoff.WAIT_MAX)
            with mock.patch.dict(os.environ, {"AI_QUIET": "1"}):
                self.assertEqual(handsoff._limit(None, self.runs, PIXEL, queued=True), handsoff.WAIT_MAX)  # a test run
        with mock.patch.object(pq, "_settings", return_value={"phone_remote": False, "ntfy_topic": "t"}):
            self.assertEqual(handsoff._limit(None, self.runs, PIXEL, queued=True), handsoff.WAIT_MAX)  # remote off

        def known(d):
            d.setdefault("gc", {})[PIXEL] = {"has": True, "at": time.time()}
        pq._update(self.runs, known)
        self.assertEqual(handsoff._limit(None, self.runs, PIXEL, queued=True), handsoff.QUEUE_MAX)  # a glow known there
        self.assertEqual(handsoff._limit(None, self.runs, OPPO, queued=True), handsoff.WAIT_MAX)  # not on another
        self.assertIsNone(self.add("gc", serial="localhost:5555"))  # a localhost emulator never queues
        why = asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 1 2", [f"device:{PIXEL}"], self.runs,
                                        touch=lambda s: time.time() - 1, wait_max=0.05, poll=0.01))
        self.assertIn("is using your phone right now", why)
        self.assertEqual(pq.queues(self.runs), {})  # it left the queue when it gave up
        # the Claude hook's time limit leaves room for the turn, the 10 min and his Wait 10 min
        self.assertIn("peers.WAIT_MAX + handsoff_mod.GATE_MOST + 120", (ROOT / "agent.py").read_text())
        self.assertGreaterEqual(handsoff.GATE_MOST, handsoff.QUEUE_MAX + pq.HOLD_FOR)

    def test_7_no_glow_on_an_old_build_or_without_the_service_but_the_notification_goes(self):
        for reply in ("ACTIVITY MANAGER SERVICES\n  GestureOverlayService dump\n", "No services match: com.x\n"):
            self.setUp()
            self.glow_reply = reply
            self.add("gc")
            self.tick()
            self.assertEqual(len(self.sent), 1)
            self.assertIs(pq.read(self.runs)["glow"][PIXEL]["has"], False)
            self.tick()
            self.assertEqual(len(self.glows), 1)  # not asked again every 30 s
            wid = list(pq.read(self.runs)["waiting"])[0]
            pq.waiting_remove(self.runs, wid)
            self.tick()
            self.assertEqual([g[1] for g in self.glows], ["show"])  # nothing to hide on a phone with no glow
            self.tearDown()
        self.setUp()
        self.assertTrue(pq.has_glow(GLOW_REPLY))
        self.assertFalse(pq.has_glow("x\n  Phone queue: indented\n"))

    def test_7_an_adb_failure_is_not_an_old_build(self):  # A5 (fc3d[0], xhigh[7])
        self.add("gc")
        self.glow_reply = GLOW_REPLY
        self.tick()
        self.assertIs(pq.read(self.runs)["glow"][PIXEL]["has"], True)

        def older(d):
            d["glow"][PIXEL]["at"] -= 31
        pq._update(self.runs, older)
        self.glow_reply = None  # the 30 s refresh: adb timed out (Tailscale over cellular)
        did = self.tick()
        self.assertEqual(did["failed"], [PIXEL])
        g = pq.read(self.runs)["glow"][PIXEL]
        self.assertIs(g["has"], True)  # the old value kept: not "no glow on this phone"
        self.glow_reply = GLOW_REPLY
        did = self.tick()  # asked again at the very next look, not 10 min later
        self.assertEqual((did["glow"], did["failed"]), ([(PIXEL, "show", 1)], []))
        self.assertIs(pq.read(self.runs)["gc"][PIXEL]["has"], True)

    def test_7_a_first_show_that_failed_still_hides_when_the_queue_empties(self):
        wid = self.add("gc")
        self.glow_reply = None
        self.tick()
        self.assertIsNone(pq.read(self.runs)["glow"][PIXEL]["has"])  # unknown, not False
        self.assertNotIn(PIXEL, pq.read(self.runs).get("gc") or {})
        self.tick()
        self.assertEqual([g[1] for g in self.glows], ["show", "show"])  # retried every look
        pq.waiting_remove(self.runs, wid)
        did = self.tick()
        self.assertEqual(did["glow"], [(PIXEL, "hide", 0)])  # it may have been added: hidden all the same

    def test_7_a_failed_call_keeps_the_back_off_of_a_phone_with_no_glow(self):  # B5 (A5 nit)
        self.glow_reply = "ACTIVITY MANAGER SERVICES\n  GestureOverlayService dump\n"  # an older build
        self.add("gc")
        t0 = time.time()
        self.tick_at(t0)
        self.assertIs(pq.read(self.runs)["glow"][PIXEL]["has"], False)
        self.glow_reply = None
        self.add("ai2")  # count 2: asked again (the back-off is per count), and adb fails this time
        did = self.tick_at(t0 + 5)
        self.assertEqual(did["failed"], [PIXEL])
        g = pq.read(self.runs)["glow"][PIXEL]
        self.assertEqual((g["has"], g["count"]), (False, 2))  # still a phone with no glow, its back-off going on
        for k in range(10, 600, 5):  # not asked again every 5 s for the next 10 minutes
            self.tick_at(t0 + k)
        self.assertEqual([x[1] for x in self.glows], ["show", "show"])
        self.tick_at(t0 + 5 + pq.NO_GLOW_AGAIN + 1)
        self.assertEqual(len(self.glows), 3)  # asked again once the 10 minutes are over

    def test_7_two_failures_in_a_row_rest_a_minute(self):  # B5
        self.add("gc")
        t0 = time.time()
        self.glow_reply = None
        self.tick_at(t0)
        self.tick_at(t0 + 5)  # retried at the next look (one failure is a hiccup)
        self.assertEqual(len(self.glows), 2)
        self.assertEqual(pq.read(self.runs)["glow"][PIXEL]["fails"], 2)
        for k in range(10, 65, 5):  # two in a row: no glow call for 60 s
            self.tick_at(t0 + k)
        self.assertEqual(len(self.glows), 2)
        self.glow_reply = GLOW_REPLY
        did = self.tick_at(t0 + 5 + pq.FAIL_REST + 0.5)
        self.assertEqual(did["glow"], [(PIXEL, "show", 1)])
        g = pq.read(self.runs)["glow"][PIXEL]
        self.assertEqual((g["has"], g.get("fails")), (True, None))  # a real reply starts the count again
        wid = list(pq.read(self.runs)["waiting"])[0]
        pq.waiting_remove(self.runs, wid)
        self.assertEqual(self.tick_at(t0 + 70)["glow"], [(PIXEL, "hide", 0)])

    def test_7_the_rest_ends_before_the_glow_runs_out(self):  # C5: a 60 s rest let a shown glow expire (flash)
        for offset in (0.0, 1.0, 2.5, 4.0):
            with self.subTest(offset=offset):
                self.setUp()
                self.add("gc")
                t0 = time.time()
                calls = []

                def glow(serial, op, count=0, **kw):
                    calls.append((now, op))
                    return reply[0]
                reply = [GLOW_REPLY]
                now = t0
                self.tick_at(t0, glow=glow)  # a good show at t0: Gesture Control keeps it until t0 + 90
                reply[0] = None  # then adb fails at the refresh and the retry
                k = offset + 5
                while k < 130:
                    now = t0 + k
                    self.tick_at(now, glow=glow)
                    if len(calls) == 4:
                        break
                    k += 5
                fails = [t for t, op in calls[1:3]]
                self.assertEqual(len(fails), 2)
                self.assertLess(fails[1] - t0, pq.GLOW_TTL - pq.FAIL_MARGIN)  # (both failed well before)
                nxt = calls[3][0]
                self.assertLessEqual(nxt - t0, pq.GLOW_TTL - pq.FAIL_MARGIN)  # no later than good + 90 - 15
                self.assertGreater(nxt - fails[1], 2 * pq.TICK_EVERY)  # still a rest, not every look
                self.tearDown()
        self.setUp()

    def test_7_the_rest_ends_before_a_paused_glow_runs_out(self):  # C5 with C2: a capture pause made it live longer
        self.add("gc")
        t0 = time.time()
        calls, reply = [], [GLOW_REPLY]
        clock = [t0]

        def glow(serial, op, count=0, **kw):
            calls.append((clock[0] - t0, op, reply[0] is not None))
            return reply[0]
        self.tick_at(t0, glow=glow)  # a good show at t0
        with mock.patch("time.time", return_value=t0 + 10):  # a 100 s recording: Gesture Control keeps it to t0+142
            self.assertTrue(pq.pause_for_capture(self.runs, PIXEL, ["shell", "screenrecord", "--time-limit", "100",
                                                                    "/sdcard/a.mp4"],
                                                 glow=lambda s, op, **kw: "Phone queue: paused 102s\n", settle=0))
        life = pq.glow_life(pq.read(self.runs)["glow"][PIXEL])
        self.assertGreaterEqual(life - t0, 140)
        reply[0] = None  # adb fails from here on
        for k in range(5, 260, 5):
            clock[0] = t0 + k
            if k == 200:
                reply[0] = GLOW_REPLY
            self.tick_at(t0 + k, glow=glow)
        after = [c for c in calls if c[0] > 112]
        fails = [c for c in after if not c[2]][:2]
        self.assertEqual(len(fails), 2)
        nxt = [c for c in after if c[0] > fails[1][0]][0]
        self.assertLess(nxt[0], life - t0, "the next glow call must come before the paused glow's life runs out")

    def test_7_after_the_glow_ran_out_the_rest_is_a_minute_again(self):  # C5: not every 5 s for ever
        self.add("gc")
        t0 = time.time()
        self.tick_at(t0)
        self.glow_reply = None
        for k in range(30, 200, 5):
            self.tick_at(t0 + k)
        # the refresh and retry (30, 35), the call before the TTL (70 or 75) and those up to t0 + 90, then a minute apart
        self.assertLessEqual(len(self.glows), 1 + 2 + 5 + 3)

    def test_7_glow_cmd_tells_adb_failures_from_replies(self):
        d = Path(tempfile.mkdtemp())
        fake = d / "adb"
        for script, want in [("echo 'error: device offline' >&2; exit 1", None), ("exit 0", None),
                             ("echo 'adb: device unauthorized.' >&2; exit 1", None),
                             ("echo 'No services match: x'", "No services match: x\n"),
                             ("echo 'Phone queue: paused 3s'", "Phone queue: paused 3s\n")]:
            fake.write_text("#!/bin/sh\n" + script + "\n")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"AI_REAL_ADB": str(fake)}):
                self.assertEqual(pq.glow_cmd(PIXEL, "status"), want, script)
        log = d / "args"
        fake.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\necho 'Phone queue: paused 3s'\n")
        with mock.patch.dict(os.environ, {"AI_REAL_ADB": str(fake)}):
            pq.glow_cmd(PIXEL, "pause", seconds=3)
        self.assertTrue(log.read_text().strip().endswith("phone-queue pause 3"))

    def test_8_the_glow_command_carries_a_90s_ttl(self):
        d = Path(tempfile.mkdtemp())
        log = d / "args"
        fake = d / "adb"
        fake.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\necho 'Phone queue: showing n=2 ttl=90 flash=yes'\n")
        fake.chmod(0o755)
        with mock.patch.dict(os.environ, {"AI_REAL_ADB": str(fake)}):
            reply = pq.glow_cmd(PIXEL, "show", 2)
            pq.glow_cmd(PIXEL, "hide")
        self.assertTrue(pq.has_glow(reply))
        lines = log.read_text().splitlines()
        svc = "shell dumpsys activity service com.rohitvarma.gesturecontrol/.GestureOverlayService phone-queue"
        self.assertEqual(lines, [f"-s {PIXEL} {svc} show 2 90 60 3200", f"-s {PIXEL} {svc} hide"])
        self.assertLess(pq.GLOW_EVERY, pq.GLOW_TTL)  # refreshed well inside its TTL; a sleeping Mac lets it lapse

    def test_14_test_runs_emulators_and_hands_off_off_have_no_queue(self):
        with mock.patch.dict(os.environ, {"AI_QUIET": "1", "AI_JOB_KEY": "gc"}):
            self.assertIsNone(pq.waiting_add(self.runs, PIXEL, "tap"))
        self.assertIsNone(self.add("gc", serial="emulator-5554"))
        self.job("t1", "ct", "GestureControl", "test chat", test=True)
        self.assertIsNone(self.add("t1"))
        self.add("gc")
        did = self.tick(quiet_=True)
        self.assertEqual((did["glow"], did["push"], self.sent), ([], [], []))
        self.tick()
        did = self.tick(on=False)  # hands_off switched off: what showed goes
        self.assertEqual(did["glow"], [(PIXEL, "hide", 0)])
        self.assertEqual(did["done"], [PIXEL])
        with mock.patch.object(handsoff, "on", return_value=False):
            self.assertIsNone(asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 1 2", [f"device:{PIXEL}"],
                                                        self.runs, touch=lambda s: time.time())))


class Away(Base):
    def ai(self):
        return SimpleNamespace(RUNS=self.runs, CONFIG={}, PHONE=PIXEL)

    def test_9_away_from_the_page_and_typed(self):
        code, reply = pq.page_post_away(self.ai(), {"minutes": 10})
        self.assertEqual(code, 200)
        a = reply["away"]
        self.assertEqual(([x["serial"] for x in a["devices"]], a["names"], a["source"]), ([PIXEL], "Pixel", "page"))
        self.assertAlmostEqual(a["until"] - a["since"], 600, delta=2)
        self.assertEqual((self.runs / "away-devices").read_text(), PIXEL + "\n")
        pq.away_back(self.runs)
        code, reply = pq.page_post_away(self.ai(), {"minutes": 10, "said": "brb 10 min, taking the Pixel",
                                                    "devices": [PIXEL]})
        self.assertEqual((reply["away"]["source"], reply["away"]["said"]), ("typed", "brb 10 min, taking the Pixel"))
        got = pq.payload(self.runs)
        self.assertEqual(got["away"]["until_hm"], pq.hm(got["away"]["until"]))
        self.assertEqual(got["minutes"], [10, 20, 30, 60])
        self.assertEqual([(d["serial"], d["default"]) for d in got["devices"]][:1], [(PIXEL, True)])

    def test_9_extend_and_bad_input(self):
        pq.away_start(self.runs, [PIXEL], 10)
        until = pq.away(self.runs)["until"]
        code, reply = pq.page_post_away(self.ai(), {"action": "extend", "minutes": 10})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(reply["away"]["until"] - until, 600, delta=2)
        self.assertEqual(pq.page_post_away(self.ai(), {"devices": ["emulator-5554"]})[0], 400)
        self.assertEqual(pq.page_post_away(self.ai(), {"minutes": "soon"})[0], 400)

    def test_10_any_adb_step_on_the_away_device_is_refused_at_once_and_parks(self):
        pq.away_start(self.runs, [PIXEL], 10, "typed", "brb 10 min, taking the Pixel")
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            note = pq.away_refusal(self.runs, [f"device:{PIXEL}", "gradle:/x/GestureControl"])
            self.assertIsNone(pq.away_refusal(self.runs, [f"device:{OPPO}"]))
            self.assertIsNone(pq.away_refusal(self.runs, ["device:emulator-5554"]))
        until = pq.hm(pq.away(self.runs)["until"])
        self.assertEqual(note, f"Rohit is away with his Pixel until about {until} (he said: «brb 10 min, taking the "
                               "Pixel»). Don't use it. Do everything that doesn't need it. When only Pixel steps are "
                               "left, end your turn and say what's left: ai starts this chat again by itself when he's "
                               "back.")
        self.assertEqual(list(pq.read(self.runs)["parked"]), ["c1"])
        self.assertEqual(pq.payload(self.runs)["parked"][0]["name"], "Glow build")

    def test_10_both_engines_check_away_before_the_turn(self):
        for f in ("agent.py", "codex_agent.py"):
            src = (ROOT / f).read_text()
            self.assertIn("phonequeue.away_refusal", src, f)
            self.assertIn('os.environ["AI_JOB_KEY"] = me_key', src, f)
            self.assertLess(src.index("phonequeue.away_refusal"), src.index("busy = await peers.take_turn("), f)

    def test_10_both_engines_check_away_again_once_they_have_the_turn(self):  # A3 (fc3d[2])
        for f, after in (("agent.py", "if busy is None:"), ("codex_agent.py", 'peer_state["held"].add(step)')):
            src = (ROOT / f).read_text()
            turn = src.index("busy = await peers.take_turn(")
            again = src.index("phonequeue.away_refusal", turn)
            gate = src.index("handsoff.gate(", turn)
            self.assertLess(again, gate, f)  # before the gate and before the step runs
            block = src[again:again + 700]
            self.assertIn("if gone:", block, f)
            self.assertIn("peers.step_done, me_key, step", block, f)  # the turn is let go
            if f == "agent.py":
                self.assertLess(src.index(after, turn), again)
                self.assertLess(again, src.index("turns_held.add(step)", turn))
            else:
                self.assertLess(again, src.index(after, turn))

    def test_10_the_stand_in_adb_refuses_every_command_to_the_away_device(self):
        pq.away_start(self.runs, [PIXEL], 10)
        sent = []
        run = lambda args: sent.append(args) or 0
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}), mock.patch("sys.stderr"):
            self.assertEqual(handsoff.shim(["-s", PIXEL, "logcat", "-d"], runs=self.runs, run=run), 1)
            self.assertEqual(handsoff.shim(["-s", PIXEL, "install", "-r", "a.apk"], runs=self.runs, run=run), 1)
            self.assertEqual(handsoff.shim(["-s", OPPO, "logcat", "-d"], runs=self.runs, run=run), 0)
            self.assertEqual(handsoff.shim(["devices", "-l"], runs=self.runs, run=run), 0)
            self.assertEqual(handsoff.shim(["-s", "emulator-5554", "shell", "input", "tap", "1", "1"], runs=self.runs,
                                           run=run), 0)
        self.assertEqual([a[1:3] for a in sent], [["-s", OPPO], ["devices", "-l"], ["-s", "emulator-5554"]])
        self.assertIn("c1", pq.read(self.runs)["parked"])

    def test_10_bin_adb_sends_a_plain_command_through_the_check_while_away(self):
        d = Path(tempfile.mkdtemp())
        fake = d / "adb"
        fake.write_text("#!/bin/sh\necho real \"$@\"\n")
        fake.chmod(0o755)
        env = {**os.environ, "AI_REAL_ADB": str(fake), "AI_HANDS_PY": sys.executable, "AI_HANDS_RUNS": str(self.runs),
               "AI_JOB_KEY": "gc"}
        adb = str(handsoff.BIN / "adb")
        out = subprocess.run([adb, "-s", PIXEL, "logcat", "-d"], capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout.strip(), "real -s 100.64.0.10:5555 logcat -d")  # not away: straight through
        pq.away_start(self.runs, [PIXEL], 10)
        out = subprocess.run([adb, "-s", PIXEL, "logcat", "-d"], capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout, "")
        self.assertIn("is away with his", out.stderr)
        out = subprocess.run([adb, "-s", OPPO, "logcat", "-d"], capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout.strip(), f"real -s {OPPO} logcat -d")
        pq.away_back(self.runs)
        self.assertFalse((self.runs / "away-devices").exists())

    def test_10_a_step_waiting_for_him_when_he_leaves_is_refused(self):
        calls = {"n": 0}

        def touch(serial):
            calls["n"] += 1
            if calls["n"] == 2:
                pq.away_start(self.runs, [PIXEL], 10)
            return time.time() - 1
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            why = asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 1 2", [f"device:{PIXEL}"], self.runs,
                                            touch=touch, poll=0.01, wait_max=5))
        self.assertIn("is away with his Pixel", why)
        self.assertIn("c1", pq.read(self.runs)["parked"])
        self.assertEqual(pq.queues(self.runs), {})

    def test_11_pushes_are_held_while_away_and_summed_up_when_back(self):
        import remote
        ai = SimpleNamespace(RUNS=self.runs, CONFIG={}, settings=SimpleNamespace(load=lambda: {"notify_via": "app"}))
        sent = []
        with mock.patch("webpush.send", side_effect=lambda runs, note, **kw: sent.append(note) or
                        {"sent": 1, "errors": []}):
            pq.away_start(self.runs, [PIXEL], 10)
            for chat, why in (("a", "finished"), ("b", "finished"), ("c", "finished"), ("d", "asks you"),
                              ("a", "finished")):
                got = remote.send_out(ai, {"title": f"{chat} done", "message": "x",
                                           "_meta": {"project": "P", "chat": chat.upper(), "why": why, "chat_id": chat}})
                self.assertTrue(got.get("held"))
            self.assertEqual(sent, [])
            remote.send_out(ai, {"title": "Sent ✓", "message": "x", "_meta": {"away_ok": True}})  # his own tap's receipt
            self.assertEqual(len(sent), 1)
            got = pq.away_back(self.runs, "page")
            out = []
            pq.after_back(self.runs, got, send=out.append)
        self.assertEqual(out[0]["title"], "While you were out: 3 chats finished · 1 asks you something")
        self.assertEqual(pq.read(self.runs)["held"], [])
        self.assertEqual(pq.summary([], {}), None)

    def test_11_reminders_he_set_go_through_the_rest_is_held(self):  # A7 (fc3d[5], xhigh[11])
        import remote
        ai = SimpleNamespace(RUNS=self.runs, CONFIG={}, settings=SimpleNamespace(load=lambda: {"notify_via": "app"}))
        sent = []
        with mock.patch("webpush.send", side_effect=lambda runs, note, **kw: sent.append(note) or
                        {"sent": 1, "errors": []}):
            pq.away_start(self.runs, [PIXEL], 10)
            for meta in ({"project": "P", "chat": "C", "why": "reminder"},  # a chat's Remind me (notify_reminder)
                         {"project": "P", "chat": "C", "why": "reminder"}):  # a line's (notify_line_reminder)
                self.assertNotIn("held", remote.send_out(ai, {"title": "⏰ Reminder", "message": "x", "_meta": meta}))
            self.assertEqual(len(sent), 2)
            held = [{"why": "finished", "chat_id": "a"}, {"why": "asks you", "chat_id": "b"},
                    {"why": "may be stuck", "chat_id": "c"}, {"why": "still running", "chat_id": "d"},
                    {"why": "failed", "chat_id": "e"}]
            for meta in held:
                self.assertTrue(remote.send_out(ai, {"title": "t", "message": "x", "_meta": {"project": "P", **meta}})["held"])
            self.assertTrue(remote.send_out(ai, {"title": "Your morning", "message": "digest"})["held"])  # the digest
            self.assertEqual(len(sent), 2)
            got = pq.away_back(self.runs, "page")
        text = pq.summary(got["held"], got["parked"])
        # only pushes about a chat count, by kind; "still running" says nothing final; the digest isn't a chat
        self.assertEqual(text, "While you were out: 1 chat finished · 1 asks you something · 1 may be stuck · 1 failed")
        self.assertEqual(pq.summary([{"why": "finished", "chat": "a"}, {"why": "finished", "chat": "b"}], {}),
                         "While you were out: 2 chats finished")
        self.assertEqual(pq.summary([{"why": "asks you", "chat": "a"}, {"why": "asks you", "chat": "b"}], {}),
                         "While you were out: 2 ask you something")
        self.assertIsNone(pq.summary([{"why": "finished", "chat": ""}, {"why": "still running", "chat": "x"}], {}))

    def test_11_a_parked_chat_counts_by_its_held_push(self):
        held = [{"why": "finished", "chat": "p1"}, {"why": "asks you", "chat": "p2"}]
        self.assertEqual(pq.summary(held, {"p1": {}, "p2": {}, "p3": {}}),
                         "While you were out: 1 chat finished · 1 asks you something")
        # a parked chat not started again because it asks him, failed or was stopped: said so
        self.assertEqual(pq.summary(held, {"p1": {}, "p2": {}, "p3": {}}, {"p1": "stopped", "p3": "asks"}),
                         "While you were out: 2 ask you something · 1 stopped")

    def test_12_back_from_the_page_starts_parked_chats_once(self):
        pq.away_start(self.runs, [PIXEL], 10)
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            pq.away_refusal(self.runs, [f"device:{PIXEL}"])
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "ai2"}):
            pq.away_refusal(self.runs, [f"device:{PIXEL}"])
        woke = []
        done = threading.Event()
        hooks = {"wake": lambda chat, note: woke.append((chat, note)) or done.set(), "running": lambda: {"c2"},
                 "send": lambda m: None}
        with mock.patch.object(pq, "_back_hooks", return_value=hooks):
            code, reply = pq.page_post_away(self.ai(), {"action": "back"})
            self.assertTrue(done.wait(5))
        self.assertEqual((code, reply["away"], reply["carry_on"]), (200, None, 2))
        self.assertEqual(woke, [("c1", "Rohit is back with his Pixel: carry on with the steps that needed it.")])
        self.assertEqual(list(pq.read(self.runs)["parked"]), ["c2"])  # still running: started once it stops
        did = self.tick(running=lambda: set())
        self.assertEqual(did["woke"], ["c2"])
        self.assertEqual(self.tick(running=lambda: set())["woke"], [])  # never twice

    def test_12_a_parked_chat_that_carries_on_by_itself_is_unparked(self):
        pq.away_start(self.runs, [PIXEL], 10)
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            pq.away_refusal(self.runs, [f"device:{PIXEL}"])
            pq.away_back(self.runs)
            self.assertIsNone(pq.away_refusal(self.runs, [f"device:{PIXEL}"]))
        self.assertEqual(pq.read(self.runs)["parked"], {})

    def test_12_back_from_the_push_button(self):
        pq.away_start(self.runs, [PIXEL], 10)
        with mock.patch.object(pq, "_back_hooks", return_value={}):
            self.assertEqual(pq.push_button(self.ai(), {"phone_act": "back"})[0], 200)
        self.assertIsNone(pq.away(self.runs))
        self.assertEqual(pq.push_button(self.ai(), {"phone_act": "nope"})[0], 403)

    def mac_looks(self, t0, events, end, every=5.0, first=0.0):
        """Ticks every `every` s from t0+first to t0+end with a realistic Mac: its idle is the time since the last HID
        event before the look (so with no input it grows by the tick interval). The first look that ended away, or
        None."""
        evs = sorted(t0 + e for e in events)
        k = first
        while k <= end:
            now = t0 + k
            last = max([e for e in evs if e <= now], default=t0 - 3600)
            if self.tick(now=now, idle=lambda: now - last)["back"] == "mac":
                return k
            k += every
        return None

    def test_12_back_by_mac_input_needs_input_after_an_earlier_look(self):  # B1 (A9 again: one event ended it)
        t0 = time.time()
        pq.away_start(self.runs, [PIXEL], 180, now=t0)  # long enough that the time never ends it in this test
        # he keeps typing at the Mac for 3 minutes after starting away (notes to two chats), then leaves: never "back"
        self.assertIsNone(self.mac_looks(t0, [x * 2.0 for x in range(90)], end=180))
        self.assertFalse(pq.away(self.runs).get("left"))
        # the Mac sits idle: once its idle passes 2 min at a look, he has left
        self.assertIsNone(self.mac_looks(t0, [178.0], end=310, first=185))
        self.assertTrue(pq.away(self.runs)["left"])
        # ONE HID event (a stray click, another agent's computer-use, a wake), then nothing for 10 minutes: never back,
        # whatever the phase of the event against the 5 s looks
        for phase in (0.2, 1.0, 2.5, 4.0, 4.9):
            with self.subTest(phase=phase):
                e = 320 + phase
                self.assertIsNone(self.mac_looks(t0, [178.0, e], end=e + 600, first=315))
                self.assertIsNotNone(pq.away(self.runs))
                self.mac_looks(t0, [178.0, e], end=e + 600 + 130, first=e + 600 + 5)  # idle 2 min again: left
                self.assertTrue(pq.away(self.runs)["left"])
                self.assertIsNone(pq.away(self.runs)["input_at"])
        # an event, then another 20+ s later: he's back
        base = 320 + 5 * 760.0
        got = self.mac_looks(t0, [178.0, base, base + 25], end=base + 60, first=base - 5)
        self.assertIsNotNone(got)
        self.assertLessEqual(got, base + 25 + 5)  # at the first look after the second event
        self.assertIsNone(pq.away(self.runs))
        p = pq.payload(self.runs)
        self.assertEqual(p["ended"]["words"], "Away ended: you used the Mac")  # what the page says

    def test_12_back_by_mac_two_events_any_time_apart_within_the_idle_window(self):  # B1
        for gap in (21, 25, 40, 60, 100):
            with self.subTest(gap=gap):
                self.setUp()
                t0 = time.time()
                pq.away_start(self.runs, [PIXEL], 60, now=t0)
                self.assertIsNone(self.mac_looks(t0, [], end=130))  # never touched since: idle > 2 min, left
                self.assertTrue(pq.away(self.runs)["left"])
                got = self.mac_looks(t0, [200.5, 200.5 + gap], end=200.5 + gap + 30, first=135)
                self.assertIsNotNone(got, gap)
                self.assertGreater(got, 200.5 + gap - 0.01)  # not before the second event
                self.tearDown()
        self.setUp()

    def test_12_back_by_mac_two_events_too_close_count_as_one(self):  # B1: two events 5 s apart, then nothing
        t0 = time.time()
        pq.away_start(self.runs, [PIXEL], 60, now=t0)
        self.mac_looks(t0, [], end=130)
        # both events before the first look that sees them, then silence: the later look's idle is older than that look
        self.assertIsNone(self.mac_looks(t0, [200.2, 201.0], end=800, first=135))
        self.assertIsNotNone(pq.away(self.runs))

    def test_12_back_by_mac_rule_in_numbers(self):  # C1: event times e = t_read - idle; e2 > e1 + 2, t2 - t1 >= 20
        t0 = time.time()
        pq.away_start(self.runs, [PIXEL], 60, now=t0)
        self.assertIsNone(self.tick(now=t0 + 10, idle=lambda: 150.0)["back"])  # left
        self.assertIsNone(self.tick(now=t0 + 20, idle=lambda: 3.0)["back"])  # input: e1 = t0 + 17, read at t0 + 20
        a = pq.away(self.runs)
        self.assertEqual((a["input_at"], a["input_event"]), (t0 + 20, t0 + 17))
        self.assertIsNone(self.tick(now=t0 + 35, idle=lambda: 1.0)["back"])  # a newer event, but 15 s: not 20 apart
        self.assertIsNone(self.tick(now=t0 + 40, idle=lambda: 23.0)["back"])  # e = t0 + 17: the same event
        self.assertIsNone(self.tick(now=t0 + 40, idle=lambda: 21.0)["back"])  # e = e1 + 2: not newer than e1 + 2
        self.assertIsNone(self.tick(now=t0 + 60, idle=lambda: 30.5)["back"])  # newer, but idle 30 s or more
        self.assertEqual(self.tick(now=t0 + 41, idle=lambda: 21.9)["back"], "mac")  # e = e1 + 2.1, 21 s after t1

    def test_12_back_by_mac_uses_the_moment_idle_was_read(self):  # C1: the tick's start drifts from the read
        t0 = time.time()
        pq.away_start(self.runs, [PIXEL], 60, now=t0)
        self.tick(now=t0 + 10, idle=lambda: 150.0)  # left
        # one HID event at t0 + 100, during a tick that started at t0 + 95 and read the idle 8 s later (slow adb first)
        clk = {"t": 0.0}

        def look(start, delay, event=t0 + 100):
            clk["t"] = start + delay
            return self.tick(now=start, idle=lambda: clk["t"] - event, clock=lambda: clk["t"])["back"]
        self.assertIsNone(look(t0 + 95, 8.0))  # idle 3: input, its event at t0 + 100
        self.assertEqual(pq.away(self.runs)["input_event"], t0 + 100)
        # then quick ticks 21 s and more later and nothing else: the same event at every look. (B1 timed the first look
        # from its start, t0 + 95, so at t0 + 116 an idle of 16 < 21 - 2 read as a newer event and ended away)
        for start in range(116, 130):
            self.assertIsNone(look(t0 + start, 0.0), start)
        self.assertIsNotNone(pq.away(self.runs))

    def test_12_back_by_mac_one_event_never_ends_it_with_slow_ticks(self):  # C1: 500 runs, 0-8 s before the read
        import random
        rng = random.Random(1123)
        t0 = time.time()
        with mock.patch.object(pq, "AWAY_END", 10 ** 9):
            pq.away_start(self.runs, [PIXEL], 24 * 60, now=t0)
            events = [t0 + 150 + i * 170 + rng.uniform(0, 20) for i in range(500)]  # each alone, 150 s or more apart
            clk = {"t": 0.0}
            ends, noticed, start, last_seen = [], 0, t0, None
            while start < events[-1] + 140:
                clk["t"] = start + rng.uniform(0, 8)  # adb calls in the tick before the idle is read
                before = [e for e in events if e <= clk["t"]]
                last = before[-1] if before else t0 - 3600
                did = self.tick(now=start, idle=lambda: clk["t"] - last, clock=lambda: clk["t"])
                if did["back"]:
                    ends.append(clk["t"])
                    pq.away_start(self.runs, [PIXEL], 24 * 60, now=start)
                ev = (pq.away(self.runs) or {}).get("input_event")
                if ev and ev != last_seen:
                    noticed, last_seen = noticed + 1, ev
                start = clk["t"] + rng.uniform(0, 1) + pq.TICK_EVERY  # the rest of the tick, then the ticker's sleep
        self.assertEqual(ends, [])
        self.assertEqual(noticed, 500)  # every event was seen as input at a look (the test isn't empty)

    def test_12_back_by_mac_two_events_21_to_100_s_apart_end_it_with_slow_ticks(self):  # C1
        import random
        rng = random.Random(2311)
        clk = {"t": 0.0}
        for run in range(200):
            t0 = time.time() + run * 1000
            pq.away_start(self.runs, [PIXEL], 60, now=t0)
            e1 = t0 + 140 + rng.uniform(0, 10)
            e2 = e1 + rng.uniform(21, 100)
            got, start = None, t0
            while start < e2 + 60 and got is None:
                clk["t"] = start + rng.uniform(0, 8)
                last = max([e for e in (e1, e2) if e <= clk["t"]], default=t0 - 3600)
                if self.tick(now=start, idle=lambda: clk["t"] - last, clock=lambda: clk["t"])["back"] == "mac":
                    got = clk["t"]
                start = clk["t"] + rng.uniform(0, 1) + pq.TICK_EVERY
            with self.subTest(run=run, gap=round(e2 - e1, 1)):
                self.assertIsNotNone(got)
                self.assertGreaterEqual(got, e2)  # never before the second event
                self.assertLess(got, e2 + pq.MAC_ACTIVE)  # while its idle still says input
            pq.away_back(self.runs, now=t0 + 900)

    def test_12_the_page_says_why_away_ended(self):
        for reason, words in (("time", "Away ended: your time was up"), ("wifi", "Away ended: your Pixel is back on its Wi-Fi"),
                              ("hours", "Away ended after 6 hours"), ("page", "")):
            pq.away_start(self.runs, [PIXEL], 10)
            pq.away_back(self.runs, reason)
            self.assertEqual(pq.payload(self.runs)["ended"]["words"], words, reason)
        pq.away_start(self.runs, [PIXEL], 10)
        self.assertIsNone(pq.payload(self.runs)["ended"])  # away again: nothing about the last one

    def test_12_time_up_and_back_on_the_same_wifi(self):
        pq.away_start(self.runs, [PIXEL], 10)
        pq.record_wifi(self.runs, wifi=lambda s: "Home")

        def time_up(d):
            d["away"]["until"] = time.time() - 1
        pq._update(self.runs, time_up)
        did = self.tick(wifi=lambda s: "Home")
        self.assertEqual(did["back"], "wifi")

    def test_13_time_up_elsewhere_or_unreadable_extends_then_asks_after_3h(self):
        pq.away_start(self.runs, [PIXEL], 10)
        pq.record_wifi(self.runs, wifi=lambda s: "Home")

        def time_up(d):
            d["away"]["until"] = time.time() - 1
        for wifi in (lambda s: "Work", lambda s: None):
            pq._update(self.runs, time_up)
            did = self.tick(wifi=wifi)
            self.assertEqual((did["back"], did["extended"]), (None, True))
            self.assertAlmostEqual(pq.away(self.runs)["until"], time.time() + pq.EXTEND, delta=3)

        def three_hours(d):
            d["away"]["since"] = time.time() - pq.AWAY_MOST - 1
            d["away"]["until"] = time.time() - 1
        pq._update(self.runs, three_hours)
        did = self.tick(wifi=lambda s: None)
        self.assertTrue(did["asked"])
        m = self.sent[-1]
        self.assertEqual(m["title"], "Still away? ai is holding phone steps")
        self.assertEqual(m["actions"][0]["label"], "I'm back")
        self.assertTrue(m["_meta"]["away_ok"])
        self.assertTrue(pq.away(self.runs))  # still holding
        # A10 (fc3d[6], xhigh[6]): then a look every 30 min, never every tick
        self.assertAlmostEqual(pq.away(self.runs)["until"], time.time() + pq.LOOK_LATE, delta=3)
        looks = []
        for _ in range(4):
            self.tick(wifi=lambda s: looks.append(s))
        self.assertEqual((looks, len(self.sent)), ([], 1))  # no Wi-Fi look and asked once
        pq._update(self.runs, time_up)
        self.tick(wifi=lambda s: looks.append(s))
        self.assertEqual((looks, len(self.sent)), ([PIXEL], 1))  # the half-hourly look, no second ask
        pq._update(self.runs, time_up)
        self.assertEqual(self.tick(wifi=lambda s: "Home")["back"], "wifi")  # home later still ends it

    def test_13_an_unreadable_phone_is_looked_at_once_per_5_min(self):
        pq.away_start(self.runs, [PIXEL], 10)
        pq.record_wifi(self.runs, wifi=lambda s: "Home")

        def time_up(d):
            d["away"]["until"] = time.time() - 1
        pq._update(self.runs, time_up)
        looks = []
        for _ in range(5):
            self.tick(wifi=lambda s: looks.append(s))  # None: can't tell
        self.assertEqual(looks, [PIXEL])
        self.assertAlmostEqual(pq.away(self.runs)["until"], time.time() + pq.EXTEND, delta=3)

    def test_13_starting_wifi_unknown_the_time_alone_ends_it(self):
        pq.away_start(self.runs, [PIXEL], 10)
        pq.record_wifi(self.runs, wifi=lambda s: None)  # on cellular as he left

        def time_up(d):
            d["away"]["until"] = time.time() - 1
        self.assertIsNone(self.tick(wifi=lambda s: "Work")["back"])  # not yet up
        pq._update(self.runs, time_up)
        looks = []
        self.assertEqual(self.tick(wifi=lambda s: looks.append(s))["back"], "time")
        self.assertEqual(looks, [])

    def test_13_away_ends_after_6_hours_with_a_push(self):
        pq.away_start(self.runs, [PIXEL], 10)
        pq.record_wifi(self.runs, wifi=lambda s: "Home")
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            pq.away_refusal(self.runs, [f"device:{PIXEL}"])

        def six_hours(d):
            d["away"]["since"] = time.time() - pq.AWAY_END - 1
            d["away"]["until"] = time.time() + 600  # (even mid-look)
            d["away"]["asked"] = True
            d["held"] = [{"why": "finished", "chat": "c2", "name": "War room"}]
        pq._update(self.runs, six_hours)
        did = self.tick(wifi=lambda s: "Work")
        self.assertEqual(did["back"], "hours")
        self.assertIsNone(pq.away(self.runs))
        m = self.sent[-1]
        self.assertEqual(m["title"], "Away ended after 6 hours")
        self.assertIn("While you were out: 1 chat finished", m["message"])
        self.assertEqual(did["woke"], ["c1"])


class StandInAdb(Base):
    """A1 (xhigh[0]): bin/adb checks the serial against runs/away-devices in the shell; only a match (or a command naming
    no device: adb's default, his phone) goes to Python, which then replaces itself with the real adb."""

    def setUp(self):
        super().setUp()
        self.d = Path(tempfile.mkdtemp())
        self.fake = self.d / "adb"
        self.fake.write_text("#!/bin/sh\necho \"real $$ $*\"\n")
        self.fake.chmod(0o755)
        self.marker = self.d / "python-ran"
        self.fakepy = self.d / "py"
        self.fakepy.write_text(f"#!/bin/sh\necho ran >> {self.marker}\nexit 0\n")
        self.fakepy.chmod(0o755)

    def env(self, py=None, **more):
        e = {**os.environ, "AI_REAL_ADB": str(self.fake), "AI_HANDS_PY": py or sys.executable,
             "AI_HANDS_RUNS": str(self.runs), "AI_JOB_KEY": "gc", "HOME": str(self.d), **more}  # (never his settings)
        if "ANDROID_SERIAL" not in more:
            e.pop("ANDROID_SERIAL", None)
        return e

    def adb(self, *args, py=None, env=None):
        return subprocess.run([str(handsoff.BIN / "adb"), *args], capture_output=True, text=True,
                              env=self.env(py, **(env or {})))

    def python_ran(self):
        n = len(self.marker.read_text().splitlines()) if self.marker.exists() else 0
        self.marker.unlink(missing_ok=True)
        return n

    def test_other_devices_and_emulators_never_start_python_while_away(self):
        pq.away_start(self.runs, [PIXEL], 10)
        for args in (["-s", "emulator-5554", "logcat", "-d"], ["-s", OPPO, "install", "a.apk"], ["-e", "logcat"],
                     ["-s", "localhost:5555", "shell", "getprop"]):
            out = self.adb(*args, py=str(self.fakepy))
            self.assertTrue(out.stdout.startswith("real "), args)
            self.assertEqual(self.python_ran(), 0, args)
        self.adb("-s", PIXEL, "logcat", "-d", py=str(self.fakepy))
        self.assertEqual(self.python_ran(), 1)  # his away device: checked
        self.adb("logcat", "-d", py=str(self.fakepy))
        self.assertEqual(self.python_ran(), 1)  # no device named: adb's default, his phone to ai (logcat's own -d)
        self.adb("-d", "logcat", py=str(self.fakepy))
        self.assertEqual(self.python_ran(), 0)  # adb's -d: a USB device, not checked
        self.adb("logcat", py=str(self.fakepy), env={"ANDROID_SERIAL": OPPO})
        self.assertEqual(self.python_ran(), 0)  # ANDROID_SERIAL names another
        self.adb("logcat", py=str(self.fakepy), env={"ANDROID_SERIAL": PIXEL})
        self.assertEqual(self.python_ran(), 1)

    def test_not_away_nothing_goes_to_python(self):
        out = self.adb("-s", PIXEL, "logcat", "-d", py=str(self.fakepy))
        self.assertTrue(out.stdout.startswith("real "))
        self.assertEqual(self.python_ran(), 0)

    def test_python_replaces_itself_with_the_real_adb(self):  # same pid: a kill reaches adb, its exit code is its own
        pq.away_start(self.runs, [PIXEL], 10)
        p = subprocess.Popen([str(handsoff.BIN / "adb"), "devices"], stdout=subprocess.PIPE, text=True, env=self.env())
        out, _ = p.communicate(timeout=30)
        self.assertEqual(out.split()[:2], ["real", str(p.pid)])  # (adb devices names no device: through Python)
        self.fake.write_text("#!/bin/sh\nexit 7\n")
        self.assertEqual(self.adb("-s", OPPO, "logcat").returncode, 7)
        self.fake.write_text("#!/bin/sh\nkill -TERM $$\n")
        self.assertEqual(self.adb("devices").returncode, -15)  # killed by a signal, as adb itself was

    def test_the_refusal_still_works_end_to_end(self):
        pq.away_start(self.runs, [PIXEL], 10)
        out = self.adb("-s", PIXEL, "exec-out", "screencap", "-p")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("is away with his Pixel", out.stderr)


class Waits(Base):
    """A2 (xhigh[5], xhigh[13]): a script's press waits WAIT_MAX at most; only the hook's gate waits up to QUEUE_MAX,
    and only when its entry was added and something can reach him."""

    def test_a_scripts_press_waits_wait_max_at_most_even_when_held(self):
        pq.hold(self.runs, PIXEL)  # his Wait 10 min
        with mock.patch.object(handsoff, "WAIT_MAX", 0.2), mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            t = time.time()
            why = handsoff.check_press(PIXEL, self.runs, touch=lambda s: None, poll=0.02)
        self.assertIn("is using your phone right now", why)
        self.assertLess(time.time() - t, 2)

    def test_the_gate_waits_queue_max_only_when_something_reaches_him(self):
        def run():
            t = time.time()
            with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
                got = asyncio.run(handsoff.wait_for_him(PIXEL, self.runs, touch=lambda s: time.time() - 1, poll=0.02))
            return got["state"], time.time() - t
        with mock.patch.object(handsoff, "WAIT_MAX", 0.15), mock.patch.object(handsoff, "QUEUE_MAX", 0.8):
            state, took = run()
            self.assertEqual(state, "busy")
            self.assertLess(took, 0.6)  # no push channel, no glow known: 45 s (here 0.15 s), as before
            with mock.patch.object(pq, "_settings", return_value={"phone_remote": True, "ntfy_topic": "t"}):
                state, took = run()
            self.assertEqual(state, "busy")
            self.assertGreaterEqual(took, 0.75)  # the push can call him: 10 min (here 0.8 s)


class Leave(Base):
    """A4 (xhigh[3]): a step that gets its go hides the glow itself before it runs, when it was the last one waiting."""

    def shown(self):
        def put(d):
            d.setdefault("glow", {})[PIXEL] = {"count": 1, "at": time.time(), "has": True}
        pq._update(self.runs, put)

    def test_the_last_one_hides_the_glow(self):
        wid = self.add("gc")
        self.shown()
        hid = []
        self.assertTrue(pq.leave(self.runs, wid, glow=lambda s, op, **kw: hid.append((s, op)) or "Phone queue: hidden"))
        self.assertEqual(hid, [(PIXEL, "hide")])
        d = pq.read(self.runs)
        self.assertEqual((d["waiting"], d["glow"]), ({}, {}))
        self.assertEqual(self.tick()["glow"], [])  # the ticker has nothing left to hide

    def test_not_while_another_still_waits(self):
        w1 = self.add("gc")
        self.add("ai2")
        self.shown()
        hid = []
        self.assertFalse(pq.leave(self.runs, w1, glow=lambda s, op, **kw: hid.append(op) or "x"))
        self.assertEqual(hid, [])
        self.assertIn(PIXEL, pq.read(self.runs)["glow"])

    def test_a_failed_hide_is_left_to_the_ticker(self):
        wid = self.add("gc")
        self.shown()
        self.assertFalse(pq.leave(self.runs, wid, glow=lambda s, op, **kw: None))
        self.assertIn(PIXEL, pq.read(self.runs)["glow"])
        self.assertEqual(self.tick()["glow"], [(PIXEL, "hide", 0)])

    def test_the_gate_hides_before_it_returns(self):
        calls = []

        def touch(serial):
            calls.append("touch")
            if len(calls) == 2:
                self.shown()  # the ticker showed it meanwhile
            return time.time() - 1 if len(calls) < 3 else time.time() - 100

        def glow(serial, op, **kw):
            calls.append(op)
            return "Phone queue: hidden"
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}), mock.patch.object(pq, "glow_cmd", glow):
            why = asyncio.run(handsoff.gate(f"adb -s {PIXEL} shell input tap 5 5", [f"device:{PIXEL}"], self.runs,
                                            touch=touch, poll=0.01))
        self.assertIsNone(why)
        self.assertEqual(calls[-1], "hide")  # hidden as it got its go, before the step runs
        self.assertEqual(pq.read(self.runs)["glow"], {})

    def test_a_scripts_press_hides_too(self):
        n = []

        def touch(serial):
            n.append(1)
            if len(n) == 1:
                self.shown()
            return time.time() - 1 if len(n) < 3 else time.time() - 100
        hid = []
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}), \
                mock.patch.object(pq, "glow_cmd", lambda s, op, **kw: hid.append(op) or "Phone queue: hidden"):
            self.assertIsNone(handsoff.check_press(PIXEL, self.runs, touch=touch, wait_max=5, poll=0.01))
        self.assertEqual(hid, ["hide"])

    def test_the_ticker_does_not_show_it_again_after_the_step_left(self):
        wid = self.add("gc")
        snap = pq.read(self.runs)
        pq.waiting_remove(self.runs, wid)  # it left (and hid the glow) between the ticker's read and its show
        real_read, calls = pq.read, []

        def read(runs):
            calls.append(1)
            return snap if len(calls) == 1 else real_read(runs)
        with mock.patch.object(pq, "read", read):
            did = self.tick()
        self.assertEqual((did["glow"], self.glows), ([], []))


class Capture(Base):
    """A4 (fc3d[8]): a screenshot or recording on a device whose glow shows asks it to step aside first."""

    def test_how_long(self):
        self.assertEqual(pq.capture_seconds(["-s", PIXEL, "exec-out", "screencap", "-p"]), 3)
        self.assertEqual(pq.capture_seconds(["-s", PIXEL, "shell", "screencap", "/sdcard/a.png"]), 3)
        self.assertEqual(pq.capture_seconds(["shell", "screenrecord", "--time-limit", "20", "/sdcard/a.mp4"]), 22)
        self.assertEqual(pq.capture_seconds(["shell", "screenrecord --time-limit=8 /sdcard/a.mp4"]), 10)
        self.assertEqual(pq.capture_seconds(["shell", "screenrecord", "/sdcard/a.mp4"]), 180)
        self.assertIsNone(pq.capture_seconds(["shell", "input", "tap", "1", "1"]))

    def test_the_shim_pauses_a_showing_glow_then_runs(self):
        asked, ran = [], []
        run = lambda args: ran.append(args) or 0
        glow = lambda s, op, **kw: asked.append((s, op, kw.get("seconds"))) or "Phone queue: paused 3s\n"
        with mock.patch.object(pq, "glow_cmd", glow), mock.patch("time.sleep"):
            handsoff.shim(["-s", PIXEL, "exec-out", "screencap", "-p"], runs=self.runs, run=run)
            self.assertEqual(asked, [])  # no glow showing: nothing asked

            def put(d):
                d.setdefault("glow", {})[PIXEL] = {"count": 1, "at": time.time(), "has": True}
            pq._update(self.runs, put)
            handsoff.shim(["-s", PIXEL, "exec-out", "screencap", "-p"], runs=self.runs, run=run)
            handsoff.shim(["-s", PIXEL, "shell", "screenrecord", "--time-limit", "30", "/sdcard/x.mp4"], runs=self.runs,
                          run=run)
            handsoff.shim(["-s", PIXEL, "logcat", "-d"], runs=self.runs, run=run)
        self.assertEqual(asked, [(PIXEL, "pause", 3), (PIXEL, "pause", 32)])
        self.assertEqual(len(ran), 4)  # every command still ran

    def test_no_show_at_all_while_a_capture_paused_the_glow(self):  # B2 (A4 again: a refresh ended the pause)
        self.add("gc")
        t0 = time.time()
        self.tick_at(t0)
        self.assertEqual([x[1] for x in self.glows], ["show"])
        glow = lambda s, op, **kw: self.glows.append((s, op, kw.get("seconds"), {})) or "Phone queue: paused 32s\n"
        with mock.patch("time.time", return_value=t0 + 1):
            self.assertTrue(pq.pause_for_capture(self.runs, PIXEL, ["shell", "screenrecord", "--time-limit", "30", "x"],
                                                 glow=glow, settle=0))
        self.assertAlmostEqual(pq.read(self.runs)["paused"][PIXEL], t0 + 33, delta=0.01)
        self.add("ai2")  # a second chat joins during the recording: count 2
        for k in range(5, 33, 5):  # refresh due at 30 s and a count rise: neither shown while paused
            did = self.tick_at(t0 + k)
            self.assertEqual(did["glow"], [], k)
        self.assertEqual([x[1] for x in self.glows], ["show", "pause"])
        self.assertEqual(len([m for m in self.sent if "2 chats" in m["title"]]), 1)  # the notification still updates
        did = self.tick_at(t0 + 34)  # the pause is over: the higher count is shown now (Gesture Control flashes)
        self.assertEqual(did["glow"], [(PIXEL, "show", 2)])
        self.assertNotIn(PIXEL, pq.read(self.runs).get("paused") or {})  # an old pause is dropped

    def test_a_pause_that_did_not_take_is_not_noted(self):  # B2: adb failed, or nothing was showing
        for reply in (None, "Phone queue: hidden\n"):
            with self.subTest(reply=reply):
                def put(d):
                    d.setdefault("glow", {})[PIXEL] = {"count": 1, "at": time.time(), "has": True}
                pq._update(self.runs, put)
                pq.pause_for_capture(self.runs, PIXEL, ["exec-out", "screencap", "-p"], glow=lambda *a, **k: reply,
                                     settle=0)
                self.assertNotIn(PIXEL, pq.read(self.runs).get("paused") or {})
                self.assertNotIn("until", pq.read(self.runs)["glow"][PIXEL])  # nor a longer life for the glow (C2)
                pq.pause_for_capture(self.runs, PIXEL, ["shell", "screenrecord", "/sdcard/a.mp4"],
                                     glow=lambda *a, **k: reply, settle=0)
                self.assertNotIn(PIXEL, pq.read(self.runs).get("recording") or {})  # nor a recording to pause (C6)

    def test_the_pause_is_noted_before_gesture_control_is_asked(self):  # B2: no look in between can send a show
        self.add("gc")
        self.tick()
        seen = []

        def glow(s, op, **kw):
            seen.append(pq.read(self.runs).get("paused", {}).get(PIXEL))
            return "Phone queue: paused 3s\n"
        pq.pause_for_capture(self.runs, PIXEL, ["exec-out", "screencap", "-p"], glow=glow, settle=0)
        self.assertIsNotNone(seen[0])
        # and a tick that read the file before the pause still looks again right before its show
        self.assertFalse(pq._still_wanted(self.runs, PIXEL, time.time()))
        self.assertTrue(pq._still_wanted(self.runs, PIXEL, time.time() + 4))

    def test_a_screenshot_right_after_a_long_pause_is_still_paused(self):  # C2: the glow outlives its TTL then
        for limit, sec in ((100, 102), (178, 180)):
            with self.subTest(sec=sec):
                self.setUp()
                self.add("gc")
                t0 = time.time()
                self.tick_at(t0)  # shown at t0: its TTL alone would end at t0 + 90
                asked = []
                glow = lambda s, op, **kw: asked.append((op, kw.get("seconds"))) or f"Phone queue: paused {sec}s\n"
                with mock.patch("time.time", return_value=t0 + 1):
                    self.assertTrue(pq.pause_for_capture(self.runs, PIXEL, ["shell", "screenrecord", "--time-limit",
                                                                            str(limit), "/sdcard/a.mp4"],
                                                         glow=glow, settle=0))
                for k in range(5, sec, 5):  # looks during the recording send nothing
                    self.assertEqual(self.tick_at(t0 + k)["glow"], [])
                end = t0 + 1 + sec
                with mock.patch("time.time", return_value=end + 2):  # a screenshot just after the pause ended
                    self.assertTrue(pq.glow_showing(self.runs, PIXEL))
                    self.assertTrue(pq.pause_for_capture(self.runs, PIXEL, ["exec-out", "screencap", "-p"], glow=glow,
                                                         settle=0))
                self.assertEqual(asked, [("pause", sec), ("pause", 3)])
                # its life: the pause's end + 30 s (Gesture Control's G5), then not showing
                self.assertFalse(pq.glow_showing(self.runs, PIXEL, now=end + 3 + 3 + pq.PAUSE_KEEP + 1))
                self.tearDown()
        self.setUp()

    def test_an_open_ended_recording_pauses_a_minute_at_a_time(self):  # C6
        self.assertTrue(pq.record_open(["-s", PIXEL, "shell", "screenrecord", "/sdcard/a.mp4"]))
        self.assertTrue(pq.record_open(["exec-out", "screenrecord --output-format=h264 -"]))
        self.assertFalse(pq.record_open(["shell", "screenrecord", "--time-limit", "30", "/sdcard/a.mp4"]))
        self.assertFalse(pq.record_open(["shell", "screenrecord --time-limit=8 /sdcard/a.mp4"]))
        self.assertFalse(pq.record_open(["exec-out", "screencap", "-p"]))
        self.assertEqual(pq.capture_seconds(["shell", "screenrecord", "/sdcard/a.mp4"]), 180)  # (adb's own limit)
        self.add("gc")
        t0 = time.time()
        self.tick_at(t0)
        replies = lambda s, op, **kw: self.glows.append((s, op, kw.get("seconds"), {})) or "Phone queue: paused 60s\n"
        with mock.patch.object(pq, "glow_cmd", replies), mock.patch("time.time", return_value=t0 + 1):
            handsoff.shim(["-s", PIXEL, "shell", "screenrecord", "/sdcard/a.mp4"], runs=self.runs, run=lambda a: 0)
        self.assertEqual(self.glows[-1][1:3], ("pause", 60))  # a minute, not 3 minutes blind
        self.assertAlmostEqual(pq.read(self.runs)["paused"][PIXEL], t0 + 61, delta=0.01)
        self.assertIn(PIXEL, pq.read(self.runs)["recording"])
        running = {"on": True}
        looked = []

        def recording(serial):
            looked.append(serial)
            return running["on"]

        def glow(serial, op, count=0, **kw):
            self.glows.append((serial, op, kw.get("seconds") or count, {}))
            return "Phone queue: paused 60s\n" if op == "pause" else GLOW_REPLY
        seen = []
        for k in range(5, 240, 5):
            if k == 150:
                running["on"] = False  # the recording ended (or was stopped)
            did = self.tick_at(t0 + k, glow=glow, recording=recording)
            seen.append((k, did["glow"], did["repaused"]))
        pauses = [k for k, g, r in seen if r]
        self.assertEqual(pauses, [55, 105])  # every 50 s while it runs (from the shim's at t0 + 1)
        shows = [k for k, g, r in seen if g]
        self.assertEqual(shows[0], 165)  # the glow comes back when the last pause (t0 + 105 + 60) runs out
        self.assertNotIn(PIXEL, pq.read(self.runs).get("recording") or {})
        self.assertEqual(set(looked), {PIXEL})

    def test_a_recording_stopped_early_frees_the_glow_within_a_minute(self):  # C6
        self.add("gc")
        t0 = time.time()
        self.tick_at(t0)
        g = lambda s, op, **kw: "Phone queue: paused 60s\n"
        with mock.patch("time.time", return_value=t0 + 1):
            pq.pause_for_capture(self.runs, PIXEL, ["shell", "screenrecord", "/sdcard/a.mp4"], glow=g, settle=0)
        shown = None
        for k in range(5, 200, 5):
            did = self.tick_at(t0 + k, recording=lambda s: False)
            self.assertEqual(did["repaused"], [])
            if did["glow"] and shown is None:
                shown = k
        self.assertEqual(shown, 65)  # at the first look after t0 + 61, not t0 + 181

    def test_the_process_look(self):  # C6: an adb screenrecord for this device in the Mac's process list
        lines = [f"/opt/sdk/platform-tools/adb -s {PIXEL} shell screenrecord /sdcard/x.mp4",
                 "/usr/bin/python3 tool.py screenrecord", f"adb -s {OPPO} logcat"]
        self.assertTrue(pq.screenrecord_for(PIXEL, lines))
        self.assertFalse(pq.screenrecord_for(OPPO, lines))
        self.assertFalse(pq.screenrecord_for(PIXEL, lines[1:]))
        self.assertTrue(pq.screenrecord_for(OPPO, ["adb shell screenrecord /sdcard/y.mp4"]))  # no device named: kept
        with mock.patch("subprocess.run", side_effect=OSError("no ps")):
            self.assertFalse(pq.screenrecord_running(PIXEL))  # can't look: the pause runs out

    def test_the_queue_emptying_during_a_pause_still_hides(self):  # B2: only shows wait for the pause
        wid = self.add("gc")
        t0 = time.time()
        self.tick(now=t0)

        def put(d):
            d["paused"] = {PIXEL: t0 + 100}
        pq._update(self.runs, put)
        pq.waiting_remove(self.runs, wid)
        self.assertEqual(self.tick(now=t0 + 5)["glow"], [(PIXEL, "hide", 0)])

    def test_bin_adb_sends_a_screenshot_through_python_only_where_the_glow_shows(self):
        d = Path(tempfile.mkdtemp())
        fake, marker, fakepy = d / "adb", d / "ran", d / "py"
        fake.write_text("#!/bin/sh\necho real\n")
        fakepy.write_text(f"#!/bin/sh\necho ran >> {marker}\n")
        fake.chmod(0o755)
        fakepy.chmod(0o755)
        env = {**os.environ, "AI_REAL_ADB": str(fake), "AI_HANDS_PY": str(fakepy), "AI_HANDS_RUNS": str(self.runs),
               "HOME": str(d)}
        env.pop("ANDROID_SERIAL", None)
        adb = str(handsoff.BIN / "adb")
        subprocess.run([adb, "-s", PIXEL, "exec-out", "screencap", "-p"], env=env, capture_output=True)
        self.assertFalse(marker.exists())  # no glow anywhere: straight to adb
        pq._write_glow_flag(self.runs, [PIXEL])
        subprocess.run([adb, "-s", OPPO, "exec-out", "screencap", "-p"], env=env, capture_output=True)
        subprocess.run([adb, "-s", PIXEL, "logcat", "-d"], env=env, capture_output=True)
        self.assertFalse(marker.exists())  # another device, or not a screenshot
        subprocess.run([adb, "-s", PIXEL, "exec-out", "screencap", "-p"], env=env, capture_output=True)
        self.assertTrue(marker.exists())

    def test_the_ticker_keeps_the_glow_flag_file(self):
        wid = self.add("gc")
        self.tick()
        self.assertEqual((self.runs / "glow-devices").read_text(), PIXEL + "\n")
        pq.waiting_remove(self.runs, wid)
        self.tick()
        self.assertFalse((self.runs / "glow-devices").exists())


class Pushes(Base):
    """A6: the "free" notification closes itself on sw.js 5; an older sw.js gets the old clear."""

    def test_send_out_routes_by_sw_version(self):
        import remote
        ai = SimpleNamespace(RUNS=self.runs, CONFIG={}, settings=SimpleNamespace(load=lambda: {"notify_via": "app"}))
        calls = []
        with mock.patch("webpush.send", side_effect=lambda runs, note, **kw: calls.append((note, kw)) or
                        {"sent": 1, "errors": []}):
            remote.send_out(ai, pq.done_message(self.runs, PIXEL))
        (note, kw), (old, okw) = calls
        self.assertEqual((note["tag"], note["silent"], note["close_after"], note["renotify"]), (f"phone-{PIXEL}", True, 4, False))
        self.assertEqual(kw["min_sw"], remote.SW_CLOSES)
        self.assertEqual((old["clear"], okw["min_sw"], okw["max_sw"]), (f"phone-{PIXEL}", remote.SW_CLEARS, remote.SW_CLOSES - 1))
        sw = (ROOT / "web" / "sw.js").read_text()
        self.assertIn(f"const SW_VERSION = {remote.SW_CLOSES};", sw)
        self.assertIn("d.close_after", sw)

    def test_every_queue_push_carries_a_rising_number(self):  # B4 (A6: a late "free" closed a newer queue)
        wid = self.add("gc")
        t0 = time.time()
        self.tick_at(t0)
        self.add("ai2")
        self.tick_at(t0 + 5)
        pq.waiting_remove(self.runs, wid)
        pq.waiting_remove(self.runs, [k for k in pq.read(self.runs)["waiting"]][0])
        self.tick_at(t0 + 10)
        self.add("gc")
        self.tick_at(t0 + 10)  # a new queue on the same device, in the same millisecond as the "free"
        seqs = [m["_meta"]["seq"] for m in self.sent]
        self.assertEqual(len(seqs), 4)
        self.assertEqual(seqs, sorted(set(seqs)))  # strictly rising, across queues
        self.assertEqual(self.sent[2]["_meta"].get("close_after"), pq.DONE_CLOSE)
        self.assertEqual(pq.read(self.runs)["seq"][PIXEL], seqs[-1])

        def lose(d):  # the state file lost: still higher than any number a phone may hold
            d.pop("seq", None)
        pq._update(self.runs, lose)
        self.add("ai2")
        self.tick_at(t0 + 15)
        self.assertGreater(self.sent[-1]["_meta"]["seq"], seqs[-1])

    def test_the_number_reaches_the_phone(self):  # B4: to_webpush carries it with the tag
        import remote
        n = remote.to_webpush({"title": "t", "message": "m"}, f"phone-{PIXEL}", False, True, 4, seq=7)
        self.assertEqual((n["seq"], n["close_after"], n["tag"]), (7, 4, f"phone-{PIXEL}"))
        self.assertNotIn("seq", remote.to_webpush({"title": "t"}, "chat-x"))
        ai = SimpleNamespace(RUNS=self.runs, CONFIG={}, settings=SimpleNamespace(load=lambda: {"notify_via": "app"}))
        calls = []
        msg = pq.done_message(self.runs, PIXEL)
        msg["_meta"]["seq"] = 12
        with mock.patch("webpush.send", side_effect=lambda runs, note, **kw: calls.append(note) or
                        {"sent": 1, "errors": []}):
            remote.send_out(ai, msg)
        self.assertEqual(calls[0]["seq"], 12)

    SW_HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const shown = [];  // the notifications on the phone: {title, tag, data, closed}
const handlers = {};
const reg = {
  showNotification(title, o) {  // a tag replaces the one showing under it, as Chrome does
    for (const n of shown) if (o.tag && n.tag === o.tag && !n.closed) n.closed = "replaced";
    shown.push({title, tag: o.tag, data: o.data, closed: false, close() { this.closed = "closed"; }});
    return Promise.resolve();
  },
  getNotifications(f) { return Promise.resolve(shown.filter(n => !n.closed && (!f || !f.tag || n.tag === f.tag))); },
  pushManager: {getSubscription: () => Promise.resolve(null)},
};
const self = {registration: reg, addEventListener: (k, f) => { handlers[k] = f; }, skipWaiting() {}, clients: {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), {self, fetch: () => Promise.resolve({ok: true}),
  setTimeout: (f) => f(), Promise, URL, console});
const push = async d => { const ws = []; handlers.push({data: {json: () => d, text: () => ""}, waitUntil: p => ws.push(p)});
  await Promise.all(ws); };
(async () => {
  const T = "phone-P";
  for (const d of JSON.parse(process.argv[2])) await push({tag: T, renotify: false, ...d});
  process.stdout.write(JSON.stringify(shown.map(n => ({title: n.title, seq: n.data.seq, open: !n.closed}))));
})();
"""

    def sw(self, pushes):
        out = subprocess.run(["node", "-e", self.SW_HARNESS, str(ROOT / "web" / "sw.js"), json.dumps(pushes)],
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)

    @unittest.skipUnless(__import__("shutil").which("node"), "needs node")
    def test_sw_never_lets_an_older_push_win(self):  # B4: sw.js, run in node with a fake registration
        # in order: the queue, its update, then "free" closes itself
        got = self.sw([{"title": "1 chat", "seq": 1}, {"title": "2 chats", "seq": 2, "silent": True},
                       {"title": "free", "seq": 3, "silent": True, "close_after": 4}])
        self.assertEqual([n["title"] for n in got if n["open"]], [])
        # a "free" that arrives after a newer queue (seq 5) shows nothing and closes nothing
        got = self.sw([{"title": "1 chat", "seq": 1}, {"title": "1 chat again", "seq": 5},
                       {"title": "free", "seq": 3, "silent": True, "close_after": 4}])
        self.assertEqual([(n["title"], n["seq"]) for n in got if n["open"]], [("1 chat again", 5)])
        self.assertNotIn("free", [n["title"] for n in got])
        # a late update never replaces a newer one
        got = self.sw([{"title": "2 chats", "seq": 4}, {"title": "1 chat (late)", "seq": 2, "silent": True}])
        self.assertEqual([n["title"] for n in got if n["open"]], ["2 chats"])
        # nor brings back an older list after the newer one closed itself (this worker remembers the number)
        got = self.sw([{"title": "free", "seq": 6, "close_after": 4}, {"title": "1 chat (late)", "seq": 5}])
        self.assertEqual([n["title"] for n in got if n["open"]], [])
        # a push with no number (a chat's own) is shown as before
        got = self.sw([{"title": "chat finished", "tag": "chat-x"}])
        self.assertEqual([n["title"] for n in got if n["open"]], ["chat finished"])

    # two push handlers at the same time: getNotifications answers only when the script says, in the order it says
    # (Chrome's calls are IPC; one handler's answer can come before or after the other's show)
    SW_INTERLEAVE = r"""
const fs = require("fs"), vm = require("vm");
const shown = [], handlers = {}, gets = [], timers = [];
const reg = {
  showNotification(title, o) {
    for (const n of shown) if (o.tag && n.tag === o.tag && !n.closed) n.closed = "replaced";
    shown.push({title, tag: o.tag, data: o.data, closed: false, close() { this.closed = "closed"; }});
    return Promise.resolve();
  },
  getNotifications(f) {  // what was showing when asked; answered later
    const snap = shown.filter(n => !n.closed && (!f || !f.tag || n.tag === f.tag));
    return new Promise(r => gets.push(() => r(snap)));
  },
  pushManager: {getSubscription: () => Promise.resolve(null)},
};
const self = {registration: reg, addEventListener: (k, f) => { handlers[k] = f; }, skipWaiting() {}, clients: {}};
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), {self, fetch: () => Promise.resolve({ok: true}),
  setTimeout: f => timers.push(f), Promise, URL, console});
const flush = () => new Promise(r => setImmediate(r));
(async () => {
  const pending = [];  // getNotifications answers not given yet, by name of the push that asked
  for (const step of JSON.parse(process.argv[2])) {
    if (step.push) {
      const before = gets.length;
      handlers.push({data: {json: () => ({tag: "phone-P", renotify: false, ...step.push}), text: () => ""},
                     waitUntil: () => {}});
      for (let i = before; i < gets.length; i++) pending.push({name: step.push.title, go: gets[i]});
    } else if (step.answer) {  // answer the getNotifications call this push made (the oldest one not answered)
      const i = pending.findIndex(p => p.name === step.answer);
      if (i < 0) continue;  // that push asked nothing (it was dropped before it waited)
      const [p] = pending.splice(i, 1);
      const before = gets.length;
      p.go();
      await flush();
      for (let k = before; k < gets.length; k++) pending.push({name: step.answer, go: gets[k]});
    } else if (step.timers) {
      const before = gets.length;
      timers.splice(0).forEach(f => f());
      await flush();
      for (let k = before; k < gets.length; k++) pending.push({name: step.timers, go: gets[k]});
    }
    await flush();
  }
  process.stdout.write(JSON.stringify(shown.map(n => ({title: n.title, seq: n.data.seq, closed: n.closed}))));
})();
"""

    def sw_steps(self, steps):
        out = subprocess.run(["node", "-e", self.SW_INTERLEAVE, str(ROOT / "web" / "sw.js"), json.dumps(steps)],
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)

    @unittest.skipUnless(__import__("shutil").which("node"), "needs node")
    def test_sw_two_handlers_at_once_never_let_the_older_win(self):  # C4
        # the newer (5) comes in first, the older (3) right after, before either got its answer: both answers empty
        got = self.sw_steps([{"push": {"title": "new", "seq": 5}}, {"push": {"title": "old", "seq": 3}},
                             {"answer": "new"}, {"answer": "old"}])
        self.assertEqual([(n["title"], n["closed"]) for n in got], [("new", False)])  # the older showed nothing
        # the older comes in first; the newer's answer comes back first and it shows; the older's answer (from before)
        # comes back empty: it must still not replace the newer
        got = self.sw_steps([{"push": {"title": "old", "seq": 3}}, {"push": {"title": "new", "seq": 5}},
                             {"answer": "new"}, {"answer": "old"}])
        self.assertEqual([(n["title"], n["closed"]) for n in got], [("new", False)])
        # "free" (4) waits to close itself; a newer queue (6) comes in meanwhile: free doesn't close (6 replaces it)
        got = self.sw_steps([{"push": {"title": "free", "seq": 4, "close_after": 4, "silent": True}}, {"answer": "free"},
                             {"push": {"title": "queue", "seq": 6}}, {"timers": "free"}, {"answer": "free"},
                             {"answer": "queue"}])
        self.assertEqual([(n["title"], n["closed"]) for n in got], [("free", "replaced"), ("queue", False)])
        # in order, nothing at the same time: free still closes itself
        got = self.sw_steps([{"push": {"title": "queue", "seq": 1}}, {"answer": "queue"},
                             {"push": {"title": "free", "seq": 2, "close_after": 4}}, {"answer": "free"},
                             {"timers": "free"}, {"answer": "free"}])
        self.assertEqual([(n["title"], n["closed"]) for n in got], [("queue", "replaced"), ("free", "closed")])

    def test_webpush_max_sw(self):
        import webpush
        subs = [{"endpoint": "a", "sw": 4, "keys": {"p256dh": "", "auth": ""}},
                {"endpoint": "b", "sw": 5, "keys": {"p256dh": "", "auth": ""}}]
        seen = []
        with mock.patch.object(webpush, "subscriptions", return_value=subs), \
                mock.patch.object(webpush, "_keys", return_value=(None, b"k")), \
                mock.patch.object(webpush, "encrypt", side_effect=lambda data, p, a: seen.append("x") or b""), \
                mock.patch.object(webpush, "_jwt", return_value="j"), \
                mock.patch("urllib.request.urlopen", return_value=SimpleNamespace(read=lambda: b"")):
            webpush.send(self.runs, {"clear": "t"}, min_sw=2, max_sw=4)
        self.assertEqual(len(seen), 1)


class Parked(Base):
    """A8 (xhigh[2], xhigh[9])."""

    def park(self, *keys):
        pq.away_start(self.runs, [PIXEL], 10)
        for key in keys:
            with mock.patch.dict(os.environ, {"AI_JOB_KEY": key}):
                pq.away_refusal(self.runs, [f"device:{PIXEL}"])

    def test_unpark_is_true_for_one_caller_only(self):
        self.park("gc")
        got = []
        threads = [threading.Thread(target=lambda: got.append(pq.unpark(self.runs, "c1"))) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(got), [False] * 5 + [True])

    def test_two_wakes_at_once_start_a_chat_once(self):
        self.park("gc", "ai2")
        pq.away_back(self.runs)
        woke = []
        lock = threading.Lock()

        def wake(chat, note):
            with lock:
                woke.append(chat)
        threads = [threading.Thread(target=pq.wake_parked, args=(self.runs, wake, lambda: set())) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(woke), ["c1", "c2"])

    def test_one_that_asks_him_failed_or_was_stopped_is_not_started_again(self):
        self.park("gc", "ai2")
        self.job("x3", "c3", "Clipboard", "Paste")
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "x3"}):
            pq.away_refusal(self.runs, [f"device:{PIXEL}"])
        got = pq.away_back(self.runs, "page")
        sent = []
        woke = pq.after_back(self.runs, got, send=sent.append, wake=lambda c, n: None, running=lambda: set(),
                             ended=lambda chat: {"c1": "asks", "c3": "stopped"}.get(chat))
        self.assertEqual(woke, ["c2"])
        self.assertEqual(pq.read(self.runs)["parked"], {})  # all unparked
        self.assertEqual(sent[0]["title"], "While you were out: 1 asks you something · 1 stopped")

    def test_his_message_stop_or_archive_unparks(self):
        import webapp
        ai = SimpleNamespace(RUNS=self.runs)
        for body in ({"mode": "auto", "text": "carry on"}, {"mode": "stop"}):
            self.park("gc")
            with mock.patch.object(webapp, "_send", return_value=(200, {})), mock.patch.object(webapp, "answered"):
                webapp.send(ai, {"chat": "c1"}, body)
            self.assertNotIn("c1", pq.read(self.runs)["parked"], body)
            pq.away_back(self.runs)
        self.park("gc")
        with mock.patch.object(webapp, "_send", return_value=(409, {})), mock.patch.object(webapp, "answered"):
            webapp.send(ai, {"chat": "c1"}, {"text": "x"})
        self.assertIn("c1", pq.read(self.runs)["parked"])  # not sent: still parked
        view = {"chat": "c1"}
        ai2 = SimpleNamespace(RUNS=self.runs, find_view=lambda c: view, state_of=lambda v: "done",
                              set_chat=lambda v, **kw: None)
        webapp.post(ai2, "/api/chat/c1/archive", {"on": True}, None)
        self.assertNotIn("c1", pq.read(self.runs)["parked"])
        src = (ROOT / "remote.py").read_text()
        self.assertIn("webapp.unpark(ai, view)", src)  # the old phone page's send too

    def test_the_ended_hook_reads_the_chat(self):
        views = {"a": {"status": "done", "asked": {"question": "Bump it?"}}, "b": {"status": "failed"},
                 "c": {"status": "stopped"}, "d": {"status": "done", "result": "All done."}, "e": None,
                 "f": {"status": "done", "archived": True}}
        import sessions
        ai = SimpleNamespace(RUNS=self.runs, CONFIG={}, find_view=lambda c: views[c], sessions=sessions,
                             state_of=lambda v: v.get("status"), chats=None, read_job_file=None, running=None)
        h = pq.hooks(ai)
        self.assertEqual({c: h["ended"](c) for c in views},
                         {"a": "asks", "b": "failed", "c": "stopped", "d": None, "e": "stopped", "f": "stopped"})
        self.assertIs(h["recording"], pq.screenrecord_running)  # C6: the ticker's real process look


class Ticker(Base):
    """A11 (xhigh[8]): no ticker in a quiet or loopback test server; a quiet tick touches nothing."""

    def test_a_quiet_tick_leaves_his_glow_notification_and_chats_alone(self):
        self.add("gc")
        self.tick()  # his real server showed the glow and the notification
        pq.away_start(self.runs, [PIXEL], 10)
        with mock.patch.dict(os.environ, {"AI_JOB_KEY": "gc"}):
            pq.away_refusal(self.runs, [f"device:{PIXEL}"])
        pq.away_back(self.runs)
        before = pq.read(self.runs)
        n = (len(self.glows), len(self.sent))
        did = self.tick(quiet_=True)
        self.assertEqual((did["glow"], did["done"], did["woke"]), ([], [], []))
        self.assertEqual((len(self.glows), len(self.sent), self.woke), (*n, []))
        after = pq.read(self.runs)
        self.assertEqual((after["glow"], after["pushed"], after["parked"]), (before["glow"], before["pushed"], before["parked"]))

    def test_only_his_real_server_ticks(self):
        import remote
        self.assertTrue(pq.should_tick(remote.REAL_PORT, remote.REAL_PORT))
        self.assertFalse(pq.should_tick(48001, remote.REAL_PORT))
        with mock.patch.dict(os.environ, {"AI_QUIET": "1"}):
            self.assertFalse(pq.should_tick(remote.REAL_PORT, remote.REAL_PORT))
        self.assertIn("phonequeue.should_tick(PORT, REAL_PORT)", (ROOT / "remote.py").read_text())


class Page(Base):
    def test_endpoints(self):
        import webapp
        ai = SimpleNamespace(RUNS=self.runs, CONFIG={}, PHONE=PIXEL)
        self.add("gc")
        code, body, kind = webapp.get(ai, "/api/phonequeue", {})
        got = json.loads(body)
        self.assertEqual((code, kind), (200, "application/json"))
        self.assertEqual(set(got), {"on", "away", "queues", "parked", "wants", "devices", "minutes", "ended", "at"})  # (wants: 2026-11-29)
        q = got["queues"][0]
        self.assertEqual((q["serial"], q["name"], q["count"], q["showing"]), (PIXEL, "Pixel", 1, True))
        self.assertEqual(q["chats"][0]["what"], "install GestureControl-636")
        code, body, _ = webapp.post(ai, "/api/phonequeue", {"serial": PIXEL, "action": "wait"}, None)
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["queues"][0]["hold_hm"])
        self.assertEqual(webapp.post(ai, "/api/phonequeue", {"serial": PIXEL, "action": "x"}, None)[0], 400)
        with mock.patch.object(pq, "record_wifi"):
            code, body, _ = webapp.post(ai, "/api/away", {"minutes": 20, "devices": [PIXEL]}, None)
        self.assertEqual(json.loads(body)["away"]["names"], "Pixel")
        with mock.patch.object(pq, "_back_hooks", return_value={}):
            code, body, _ = webapp.post(ai, "/api/away", {"action": "back"}, None)
        self.assertEqual(json.loads(body)["away"], None)

    def test_the_push_buttons_route(self):
        src = (ROOT / "remote.py").read_text()
        self.assertIn('parsed.path == "/phone"', src)
        self.assertIn("phonequeue.start_ticker(ai)", src)


if __name__ == "__main__":
    unittest.main()
