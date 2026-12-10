"""The page's half of away mode and the phone queue (Rohit, 2026-11-23: "hey be right back in 10 min as example going
with pixel...so wait for when i come back", and "alert me someway on phone... so that i understand someone waiting on
me"). What a typed message reads as, the strip's words and buttons, a parked row, and the wiring into send(), the poll
and POPS. CASES.md, "Phone queue and away mode" (cases 9, 12, 15). Runs the page's own functions in node.
Run: .venv/bin/python -m unittest tests.test_phonequeue_page -v   (from the claude-agent folder)"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
STUBS = 'const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
DEVS = [{"serial": "100.64.0.10:5555", "name": "Pixel", "kind": "phone", "online": True, "default": True},
        {"serial": "100.64.0.10:5556", "name": "Pixel Watch 3", "kind": "watch", "online": True, "default": False},
        {"serial": "R5CT", "name": "Samsung", "kind": "phone", "online": True, "default": False}]
PIXEL, WATCH = DEVS[0]["serial"], DEVS[1]["serial"]


def cut(start: str, end: str) -> str:
    a = PAGE.index(start)
    return PAGE[a:PAGE.index(end, a)]


# the page's own code: the time and name helpers, the strip, the default device, and the reader with its patterns
CODE = (cut("const pqTime = ", "function drawPQ(){") + cut("const awayDefault = ", "function drawAway(){") +
        cut("const AWAY_UNIT = ", "// send()'s check"))


def run(expr: str):
    js = STUBS + CODE + "\nprocess.stdout.write(JSON.stringify(" + expr + "));\n"
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


def read(text: str, devs=DEVS):
    return run(f"awayRead({json.dumps(text)}, {json.dumps(devs)})")


@unittest.skipUnless(shutil.which("node"), "needs node")
class TypedAway(unittest.TestCase):
    def test_his_own_example(self):
        r = read("brb 10 min, taking the Pixel")
        self.assertEqual((r["minutes"], r["devices"], r["names"]), (10, [PIXEL], "Pixel"))

    def test_kinds_of_stepping_away(self):  # A12: the message STARTS with stepping away, or is only that phrase
        for text, minutes in [("be right back", 15), ("back in 20 min", 20), ("going for a quick run, half an hour", 30),
                              ("stepping out for 1 hour", 60), ("BRB", 15), ("heading out, back in ten min", 10),
                              ("going for a walk 1.5 hours", 90), ("brb 10", 10), ("back in 2h", 120),
                              ("back in 45 mins, taking the pixel", 45), ("afk", 15),
                              ("im heading out", 15), ("i am stepping out", 15),
                              ("20 min brb", 20), ("taking the pixel, brb", 15),
                              ("heading out.", 15), ("brb!", 15), ("back in 20", 20), ("back in an hour", 60),
                              ("back in half an hour", 30), ("hey, brb", 15), ("ok, heading out - 20 min", 20),
                              ("alright i'm stepping out!", 15), ("yo afk 5 min", 5), ("so going for a jog", 15),
                              ("guys! brb 15", 15), ("k im off for 1 hr", 60),
                              ("I'll be right back with the numbers", 15)]:
            with self.subTest(text=text):
                r = read(text)
                self.assertIsNotNone(r)
                self.assertEqual(r["minutes"], minutes)

    # the reviewers' messages that showed the card (pq-review.txt, 2026-11-23): none may now
    FALSE_POSITIVES = ["the crash came back in 2 builds, check it", "step out of the function in the debugger",
                       "why is it taking the phone so long to boot", "test taking my phone screenshot",
                       "it went back in a while loop", "put the padding back in 2 places", "revert it back in 3 files",
                       "the watch face goes back in 3 seconds", "bring the glow back in 2 builds",
                       "stop taking the phone screenshots", "taking the pixel out of dark mode", "don't step out of scope",
                       "going for a run of the full test suite", "step out of the function and retry"]

    def test_looks_like_away_or_not(self):  # case 15, made stricter by A12
        for text in self.FALSE_POSITIVES + [
                "back up the database", "put it back in a folder", "go back to the old layout", "running the tests now",
                "brb " + "and fix the layout of the settings screen " * 4, "I'm out of ideas", "i'm off by one somewhere",
                "stepping out of scope", "heading out of the loop early", "back in 3 seconds",
                "taking the pixel", "taking my phone, 45 mins", "brbx", "hey there, i'm out of ideas",
                "once it's merged i'm heading out", "afk detection is broken"]:
            with self.subTest(text=text[:40]):
                self.assertIsNone(read(text))

    # B3 (the second review, 2026-11-23): his own phrasings must show the card; dev talk must not. Exactly these lists.
    B3_MUST = [("hey be right back in 10 min as example going with pixel", 10), ("ok brb 10 min", 10),
               ("taking the pixel, back in 20 min", 20), ("going with the pixel, brb", 15), ("brb", 15),
               ("be right back", 15), ("back in 15 min", 15), ("going for a quick run, back in 30", 30),
               ("heading out for 20 min with the pixel", 20), ("i'm out for 10 min", 10), ("afk 10", 10)]
    B3_MUST_NOT = ["going for a run with the new build", "I'm out-of-date with main, rebase", "im off-by-one in the loop",
                   "afk mode should hide the glow", "put the padding back in 2 places", "bring the glow back in 2 builds",
                   "step out of the function and retry", "stop taking the phone screenshots"]

    def test_b3_his_phrasings_trigger(self):
        for text, minutes in self.B3_MUST:
            with self.subTest(text=text):
                r = read(text)
                self.assertIsNotNone(r)
                self.assertEqual(r["minutes"], minutes)
                self.assertEqual(r["devices"], [PIXEL])  # the Pixel: named, or his default

    def test_b3_dev_talk_does_not(self):
        for text in self.B3_MUST_NOT + self.FALSE_POSITIVES:
            with self.subTest(text=text):
                self.assertIsNone(read(text))

    def test_b3_long_messages_only_when_they_start_with_it(self):
        mid = "the fix is to move the padding and then rerun everything, brb 10 min after the emulator boots ok"
        self.assertGreater(len(mid), 80)
        self.assertIsNone(read(mid))  # a strong phrase in the middle of a long message: not away
        self.assertIsNone(read("so when the test finishes and the logs are in, we come back in 15 min to review it all"))
        start = "brb 10 min, taking the pixel; meanwhile keep going on the docs and the screenshots please"
        self.assertGreater(len(start), 80)
        self.assertEqual(read(start)["minutes"], 10)
        weak = "heading out for 20 min, keep going with the docs and the screenshots for the release notes please"
        self.assertGreater(len(weak), 80)
        self.assertEqual(read(weak)["minutes"], 20)
        self.assertIsNone(read("brb " + "x" * 120))  # 120 letters at most, whatever it says

    def test_b3_weak_phrases_only_first_and_only_with_what_may_follow(self):
        for text in ["heading out", "heading out!", "heading out, 10 min", "heading out for 10 min",
                     "heading out with my phone", "heading out taking the watch", "ok stepping out", "i am out."]:
            with self.subTest(text=text):
                self.assertIsNotNone(read(text))
        for text in ["heading out-of-band check", "now heading out", "i'm out of coffee", "stepping out the door to test",
                     "im off to fix the build", "going for a run with the new layout", "heading out with the release"]:
            with self.subTest(text=text):
                self.assertIsNone(read(text))

    def test_b3_afk_alone_or_with_a_time_or_device(self):
        self.assertEqual(read("afk")["minutes"], 15)
        self.assertEqual(read("afk 20 min")["minutes"], 20)
        self.assertEqual(read("afk, taking the watch")["devices"], [WATCH])
        for text in ["afk mode", "afk timer is wrong", "make afk 10x faster"]:
            self.assertIsNone(read(text), text)

    def test_b3_minutes_are_the_last_time_said(self):
        self.assertEqual(read("going for a quick run, back in 30")["minutes"], 30)
        self.assertEqual(read("brb 10 min, no, back in 20 min")["minutes"], 20)
        self.assertEqual(read("heading out for 1 hour, back in half an hour")["minutes"], 30)
        self.assertEqual(read("back in half an hour")["minutes"], 30)  # not the "an hour" inside it

    def test_c3_a_bare_number_then_words_is_minutes(self):  # C3: "brb 10 taking the pixel" read 15 (the default)
        for text, minutes, devices in [("brb 10 taking the pixel", 10, [PIXEL]), ("afk 10 with the pixel", 10, [PIXEL]),
                                       ("brb 20 going with pixel", 20, [PIXEL]), ("afk 30 taking the watch", 30, [WATCH]),
                                       ("be right back 25 taking the pixel", 25, [PIXEL]),
                                       ("brb, back in 40 taking the phone", 40, [PIXEL])]:
            with self.subTest(text=text):
                r = read(text)
                self.assertIsNotNone(r)
                self.assertEqual((r["minutes"], r["devices"]), (minutes, devices))
        # a unit after the number is still read as that unit; seconds or days aren't minutes (the default instead)
        self.assertEqual(read("brb 2 hours taking the pixel")["minutes"], 120)
        self.assertEqual(read("brb 10 min taking the pixel")["minutes"], 10)
        self.assertEqual(read("brb 30 seconds")["minutes"], 15)

    def test_b3_oppo_and_device_names(self):
        devs = DEVS + [{"serial": "OP", "name": "Work phone", "model": "OPPO CPH2797", "kind": "phone", "online": True}]
        self.assertEqual(read("brb, taking the oppo", devs)["devices"], ["OP"])
        self.assertEqual(read("heading out with the samsung")["devices"], ["R5CT"])

    def test_devices_from_the_words(self):
        self.assertEqual(read("brb, taking the watch")["devices"], [WATCH])
        self.assertEqual(read("going for a run with the pixel watch")["devices"], [WATCH])  # not the Pixel phone too
        self.assertEqual(sorted(read("brb 10 min, taking the Pixel and the watch")["devices"]), sorted([PIXEL, WATCH]))
        self.assertEqual(read("brb, taking the Samsung")["devices"], ["R5CT"])
        self.assertEqual(read("brb")["devices"], [PIXEL])  # no device said: his default
        self.assertEqual(read("brb, taking my phone")["devices"], [PIXEL])

    def test_no_device_list_yet(self):  # the Mac didn't answer /api/devices: empty, the Mac picks his default
        r = read("brb 10 min", [])
        self.assertEqual((r["devices"], r["names"]), ([], "Pixel"))

    def test_typed_back(self):
        back = lambda t: run(f"BACK_RE.test({json.dumps(t)})")
        for t in ["back", "Back.", "I'm back", "im back", "back now", "I'm back!", " back now. "]:
            self.assertTrue(back(t), t)
        for t in ["back up the database", "go back", "back in 10", "come back later", "back again", "i am back",
                  "I'm back with the logs"]:
            self.assertFalse(back(t), t)


@unittest.skipUnless(shutil.which("node"), "needs node")
class Strip(unittest.TestCase):
    NOW = 1_800_000_000

    def strip(self, d):
        return run(f"pqStripHtml({json.dumps(d)}, {self.NOW})")

    def test_nothing_to_show(self):
        self.assertEqual(self.strip(None), "")
        self.assertEqual(self.strip({"away": None, "queues": [], "parked": []}), "")
        self.assertEqual(self.strip({"away": None, "queues": [{"serial": "s", "name": "Pixel", "chats": []}], "parked": []}), "")

    def test_away(self):
        h = self.strip({"away": {"devices": [{"serial": PIXEL, "name": "Pixel"}], "since": self.NOW, "until": self.NOW + 600,
                                 "said": "brb"}, "queues": [], "parked": []})
        self.assertIn("Away with Pixel</b> · back about ", h)
        self.assertIn("data-pqback>I'm back<", h)
        self.assertIn('data-pqextend="10">+10 min<', h)

    def test_two_chats_waiting(self):
        q = {"serial": PIXEL, "name": "Pixel", "glow": True, "hold_until": None, "go_until": None,
             "chats": [{"chat": "a", "project": "GestureControl", "name": "Build", "what": "install build 636", "since": self.NOW},
                       {"chat": "b", "project": "Clipboard", "name": "Paste", "what": "tap through Settings", "since": self.NOW}]}
        h = self.strip({"away": None, "queues": [q], "parked": []})
        self.assertIn("2 chats are waiting for your Pixel", h)
        self.assertIn("GestureControl wants to install build 636", h)
        self.assertIn("Clipboard wants to tap through Settings", h)
        self.assertIn(f'data-pqgo="{PIXEL}">Go ahead<', h)
        self.assertIn(f'data-pqwait="{PIXEL}">Wait 10 min<', h)
        one = self.strip({"away": None, "queues": [{**q, "chats": q["chats"][:1]}], "parked": []})
        self.assertIn("1 chat is waiting for your Pixel", one)

    def test_held_and_going(self):
        q = {"serial": PIXEL, "name": "Pixel", "chats": [{"chat": "a", "project": "P", "what": "x"}], "go_until": None}
        held = self.strip({"queues": [{**q, "hold_until": self.NOW + 600}]})
        self.assertIn("held until", held)
        self.assertIn("Go ahead", held)
        self.assertNotIn("Wait 10 min", held)
        going = self.strip({"queues": [{**q, "hold_until": None, "go_until": self.NOW + 120}]})
        self.assertIn("going ahead until", going)
        self.assertNotIn("Go ahead<", going)
        self.assertIn("Wait 10 min", going)
        over = self.strip({"queues": [{**q, "hold_until": self.NOW - 1}]})  # a hold that ran out: both buttons again
        self.assertIn("Go ahead", over)
        self.assertIn("Wait 10 min", over)

    def test_words_are_escaped(self):
        h = self.strip({"queues": [{"serial": "s", "name": "<b>x", "chats": [{"project": "<i>", "what": "a&b"}]}]})
        self.assertNotIn("<i>", h)
        self.assertIn("&lt;b&gt;x", h)


class Wiring(unittest.TestCase):
    def test_send_checks_first(self):  # before anything goes to the chat, and only for his own typed words
        a = PAGE.index("async function send(mode, confirmCost, newChat, typed){")
        body = PAGE[a:PAGE.index("\n}\n", a)]
        check = body.index("awayTyped(text, mode)")
        self.assertLess(check, body.index('post(`/api/chat/${encodeURIComponent(S.current)}/send`, body)'))
        self.assertLess(check, body.index('post("/api/new"'))
        self.assertIn("typed && !confirmCost && !S.editing && !S.atts.length", body[check - 200:check])

    def test_only_enter_and_the_send_button_count_as_typed(self):  # A12: never a card answer, court pick or other send
        self.assertIn('if (voiceFirst()) return; send("auto", false, false, true); return; }', PAGE)  # Enter
        self.assertIn('send(s.dataset.send, false, false, s.dataset.send === "auto" || s.dataset.send === "urgent")', PAGE)
        import re
        typed = [m.start() for m in re.finditer(r'send\([^)]*,\s*(?:false|true),\s*(?:false|true),\s*(?!false\))', PAGE)]
        self.assertEqual(len(typed), 3, "only Enter, the send button and a voice message sent with Send pass typed")
        # B3: a voice message he sends with Send is his own words (putWords)
        self.assertIn('if (go && !moved) { send("auto", false, false, true); return; }', cut("function putWords(text){", "\n}\n"))
        for call in ('send("auto").then', 'send("urgent").finally', '$("#msg").value = `Allowed: go ahead and change «${title}».`; send("auto")'):
            self.assertIn(call, PAGE)  # a card's answer, a court pick, the stuck nudge, a Google Doc's Allow: untyped

    def test_the_card_focuses_just_send_it(self):  # A12: a second Enter sends his message, never starts away
        body = cut("function awayTyped(text, mode){", "\n}\n")
        self.assertIn('$("#away-send").focus({preventScroll: true});', body)
        self.assertNotIn('$("#away-yes").focus', body)
        self.assertNotIn("PQ.pass", PAGE)

    def test_the_page_says_why_away_ended(self):  # A9
        body = cut("async function loadPQ(){", "\n}\n")
        self.assertIn("was && PQ.d && !PQ.d.away && end?.words && end.back !== PQ.endSaid", body)
        self.assertIn("toast(end.words)", body)

    def test_endpoints(self):
        self.assertIn('api("/api/phonequeue")', PAGE)
        self.assertIn('post("/api/away", {devices, minutes, said: said || ""})', PAGE)
        self.assertIn('post("/api/away", {action: "back"})', PAGE)
        self.assertIn('post("/api/away", {action: "extend", minutes})', PAGE)
        self.assertIn('post("/api/phonequeue", {serial, action})', PAGE)

    def test_polled_with_the_list(self):
        self.assertIn("S.listT = setInterval(() => { if (!document.hidden) { loadChats(); loadPQ();", PAGE)

    def test_back_closes_the_pop(self):  # in POPS: the phone's Back and a tap outside close it
        pops = cut("const POPS = {", "function syncPops(){")
        self.assertIn("#awaypop", pops)
        self.assertIn("if (PQ.open) { PQ.open = false; drawAway(); }", pops)

    def test_parked_row(self):
        row = cut("function mrowHtml(c, need, pinned){", "\n}\n")
        self.assertIn("PQ.parked.has(c.id)", row)
        self.assertIn("⏸ waiting for you to be back", row)

    def test_button_and_bars_exist(self):
        self.assertIn('id="awaybtn"', PAGE)
        self.assertIn('class="pqbar" id="pqbar"', PAGE)


if __name__ == "__main__":
    unittest.main()
