"""Two things from 2026-12-04, his «notes sync» chat (CASES.md, "Messages that arrive as a run ends" and
"Question cards"):
- LATE_MAIL_NOTE: ChatGPT's round-3 review came 0.1 s after Claude's answer, while the run's end checks awaited; the
  mail reader handed it to Claude Code and the run closed a moment later, so nobody worked on it. The run now looks,
  right before it ends, whether its mail reader took anything since it last waited for Claude, and waits for that turn.
  Proven in real runs (a note written to the inbox during the end checks, AI_TEST_LATE_MAIL): before the fix the
  Claude and ChatGPT leads ended without reading it; after it Claude, ChatGPT and Gemini answered it.
- SHOT_CARD: a card asking him for Notely screenshots while Notely was on his Pixel. Held once with where the app is.
Run: .venv/bin/python -m unittest tests.test_late_mail -v   (from the claude-agent folder)"""

import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PIXEL = "100.64.0.10:5555"
# a sample launcher package list, in the format of cmd package query-activities
PKGS = ["com.notely.app", "com.example.tracker", "com.rohitvarma.glassynotes", "com.rohitvarma.glassytiles",
        "com.example.settings", "com.chatly", "com.example.notes", "com.example.calendar", "com.example.gallery",
        "com.example.gallerygo", "com.example.quicklaunch", "com.example.alarms", "com.example.clipper",
        "com.example.screenlink.launch", "com.example.search", "com.example.refresher",
        "com.rohitvarma.forumintentinspector", "com.forum.frontpage", "com.example.cursor", "com.example.audiomix",
        "com.example.dns", "com.example.browser", "com.example.scenes", "com.example.games", "com.example.studio"]


class Phones(unittest.TestCase):
    """own_app_card with a stand-in device list and adb (no real device is reached)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)
        now = time.time()
        (self.runs / "device-list.json").write_text(json.dumps({
            PIXEL: {"kind": "phone", "model": "Pixel 11 Pro", "seen": now},
            "192.168.1.20:5555": {"kind": "phone", "model": "SM F971U1", "seen": now - 3600},  # not seen lately
            "emulator-5560": {"kind": "emulator", "model": "Android SDK built for arm64", "seen": now}}))
        self.calls = []

        def fake_run(cmd, **kw):
            self.calls.append(cmd)
            if self.offline:
                raise subprocess.TimeoutExpired(cmd, 6)
            return subprocess.CompletedProcess(cmd, 0, stdout="".join(f"{p}/{p}.MainActivity\n" for p in PKGS), stderr="")
        self.offline = False
        self.patches = [mock.patch("subprocess.run", fake_run),
                        mock.patch("phonequeue.default_phone", lambda: PIXEL),
                        mock.patch("phonequeue.device_name", lambda runs, serial: "Pixel")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def card(self, question, why="", options=()):
        return agent.own_app_card(self.runs, question, why, options)

    def test_the_glassy_card_is_held_with_where_notely_is(self):
        got = self.card("Can you send a screenshot of Notely's note entries for Dec 3?",
                        "I don't know Notely's screens, so I'll give you exact taps from your screenshot.")
        self.assertEqual(got, {"app": "Notely", "package": "com.notely.app", "packages": ["com.notely.app"],
                               "serial": PIXEL, "device": "Pixel"})

    def test_a_sentences_first_word_is_never_the_app(self):
        for q in ("Find the 10:15 entry in Notely and send me a screenshot of it.",
                  "Refresh Notely and send me a screenshot of the list.",
                  "Next, please send a screenshot of Notely's notes log."):
            self.assertEqual((self.card(q) or {}).get("package"), "com.notely.app", q)

    def test_a_name_of_two_words_is_one_app(self):
        got = self.card("Can you send a screenshot of what Quick Launch shows?")
        self.assertEqual((got or {}).get("package"), "com.example.quicklaunch", "not screenlink.launch")
        self.assertEqual(got["app"], "Quick Launch")
        self.assertIsNone(self.card("Can you send a screenshot of what Quick Launch shows in Quick Controls?"),
                          "two names: never held on a guess")

    def test_two_apps_named_is_never_held(self):
        self.assertIsNone(self.card("Can you send a screenshot of the Audio settings in Notely?"))

    def test_his_own_app_counts(self):
        got = self.card("Send me a screenshot of Glassy's notes sheet for Dec 2.")
        self.assertEqual((got or {}).get("packages"), ["com.rohitvarma.glassynotes", "com.rohitvarma.glassytiles"])
        self.assertIn("(or com.rohitvarma.glassytiles)", agent.own_app_note("Rohit", got))
        got = self.card("Could you send me a screenshot of the Forum home feed?")
        self.assertEqual((got or {}).get("package"), "com.forum.frontpage", "a whole name before his app's start")
        got = self.card("Can you send a screenshot of Gallery's album list?")
        self.assertEqual((got or {}).get("package"), "com.example.gallery", "a whole name before its start")
        got = self.card("Could you send a screenshot of Chatly's chat list?")
        self.assertEqual((got or {}).get("package"), "com.chatly")

    def test_no_screenshot_asked_no_hold(self):
        self.assertIsNone(self.card("Should Notely get the notes from Glassy instead?"))
        self.assertEqual(self.calls, [], "no adb call for a card that asks for no screenshot")

    def test_an_app_not_on_his_phones_goes_through(self):
        self.assertIsNone(self.card("Can you send a screenshot of the Shortcuts notes automation?"))

    def test_questions_of_taste_are_never_held(self):
        # the eight cards the xhigh review found held (2026-12-04): a screen named, nothing asked to be shown
        for q, opts in (("Which lock screen design should Gesture Control use?", ()),
                        ("Should the Alarmy watch face show seconds on the always-on screen?", ()),
                        ("Should the Clipboard app show what you copied on the lock screen?", ()),
                        ("Keep the current home screen layout, or switch to the new one?", ()),
                        ("Which theme should the settings screen use?", ("Dark Theme", "Light Theme")),
                        ("Ready to publish 0.3.78 to Rohit Downloads? The release notes screen is updated.", ()),
                        ("Which Material You colour should the Calendar screen use?", ()),
                        ("Which screen should open first when you tap the Notes tile?", ("History", "Today"))):
            self.assertIsNone(self.card(q, "", opts), q)
        # and the twelve the second round found ("what it shows", "what opens", "pictures of")
        for q in ("Should the Glassy widget change what it shows at night?",
                  "Ship Glassy 1.2 now? What it shows matches the draft.",
                  "Should Wonderland change what opens when you tap the card?",
                  "Do you want the Refresh button to change what the list shows?",
                  "Should the Clipboard toast keep what it says now, or say 'Copied'?",
                  "Should tapping the Alarmy tile change what opens?",
                  "Do you prefer these pictures of the Calendar card designs?",
                  "Is Chrome showing what the page says after the fix?",
                  "Should I take a screenshot of the Alarmy tile for the release notes?",
                  "Want me to post the photos of the Calendar designs to the page?"):
            self.assertIsNone(self.card(q), q)
        self.assertEqual(self.calls, [], "no adb call for any of those")
        # and the third round's: features, test results, releases, offers in the why field, Mac things, a watch
        # (a plain request naming something that isn't on the phone looks it up once, and finds no app)
        for q in ("Should Gesture Control take a screenshot when you double-tap the back?",
                  "Did the Alarmy tile take you to the alarm screen when you tapped it?",
                  "OK to post screenshots of Glassy Widgets to Rohit Downloads?",
                  "Should we take screenshots of Glassy for the release notes?",
                  "Which of these Glassy themes do you prefer: send me your pick from the screenshots above?",
                  "Before I release Glassy, can you post screenshots of the widget in the release notes?",
                  "Please send a screenshot of the error in Android Studio.",
                  "Could you send a screenshot of the Finder window with the APK folder?",
                  "Please send a screenshot of the build confirmation email.",
                  "Can you send a screenshot of the Alarmy face on your watch?",
                  "Can you send a screenshot of what Google Wallet shows for Dec 3? It should match Glassy."):
            self.assertIsNone(self.card(q), q)
        self.assertIsNone(self.card("Which of the two layouts do you prefer for Glassy's notes sheet?",
                                    "I'll take screenshots of both on your Pixel and post them above the card."))

    def test_requests_worded_naturally_are_held(self):
        for q in ("I can't see Notely's screens. Can you send a screenshot of the note entries in Notely?",
                  "Would you mind sending a screenshot of Notely's data sources?",
                  "Could you take a quick screenshot of Notely's settings?",
                  "Can you send a screenshot of Notely's note entries so I can compare them?"):
            self.assertEqual((self.card(q) or {}).get("package"), "com.notely.app", q)

    def test_a_device_ai_cant_look_at_goes_through(self):
        self.assertIsNone(self.card("Can you send a screenshot of Notely's Dec 3 entries on your iPhone?",
                                    "The Pixel copy has none; I looked with screencap."))
        self.assertIsNone(self.card("Could you send a screenshot of what Chrome shows on your Mac?"))

    def test_a_device_that_cant_be_read_isnt_asked_again_for_a_minute(self):
        self.offline = True
        self.card("Can you send a screenshot of Notely's note entries?")
        self.card("Can you send a screenshot of Notely's settings?")
        self.assertEqual(len(self.calls), 1)
        kept = json.loads((self.runs / "app-lists.json").read_text())
        kept[PIXEL]["at"] -= agent.APP_LIST_FAILED + 1
        (self.runs / "app-lists.json").write_text(json.dumps(kept))
        self.offline = False
        self.assertIsNotNone(self.card("Can you send a screenshot of Notely's settings?"))
        self.assertEqual(len(self.calls), 2)

    def test_generic_words_never_match(self):
        # Google Wallet's iPhone screens (the same chat): "Google" and "Wallet" match nothing on their own
        self.assertIsNone(self.card("At the final confirmation, what does Google Wallet say? Send a screenshot."))
        self.assertIsNone(self.card("Tap Settings and send a screenshot of that screen."))

    def test_a_phone_that_cant_be_reached_goes_through(self):
        self.offline = True
        self.assertIsNone(self.card("Can you send a screenshot of Notely's note entries?"))

    def test_only_his_default_phone_is_asked(self):
        self.card("Can you send a screenshot of the Shortcuts list?")
        asked = {c[2] for c in self.calls}
        self.assertEqual(asked, {PIXEL}, "not the phone unseen for an hour, never an emulator")

    def test_the_package_list_is_kept_ten_minutes(self):
        self.card("Can you send a screenshot of Notely's note entries?")
        self.card("Can you send a screenshot of Notely's settings?")
        self.assertEqual(len(self.calls), 1)
        kept = json.loads((self.runs / "app-lists.json").read_text())
        kept[PIXEL]["at"] -= agent.APP_LIST_FOR + 1
        (self.runs / "app-lists.json").write_text(json.dumps(kept))
        self.card("Can you send a screenshot of Notely's settings?")
        self.assertEqual(len(self.calls), 2)

    def test_the_note_is_a_held_card_and_says_where(self):
        app = self.card("Can you send a screenshot of Notely's note entries for Dec 3?")
        note = agent.own_app_note("Rohit", app)
        self.assertTrue(note.startswith(agent.CARD_HELD), "the page drops a held card's attempt by these words")
        for bit in ("Notely", "com.notely.app", f"adb -s {PIXEL}", "Pixel", "never monkey", "ask_rohit again"):
            self.assertIn(bit, note)


class TheLateMailCount(unittest.TestCase):
    """agent.LateMail, the count the Claude lead's run end reads (the reviews' cases, 2026-12-04)."""

    def came(self, mail, wait=0.2):
        import asyncio
        return asyncio.run(mail.came(wait))

    def test_nothing_came_the_run_ends(self):
        m = agent.LateMail()
        m.listen()
        self.assertFalse(self.came(m))

    def test_a_note_handed_over_during_the_end_checks_gets_its_turn(self):  # the 12-04 chat
        m = agent.LateMail()
        m.listen()  # the 0.01 s wait after Claude's answer
        m.took(); m.hand(); m.finished()  # the review, handed over while the end checks awaited
        self.assertTrue(self.came(m))
        self.assertTrue(m.late, "its turn gets at least the 3 s wait")
        m.began()
        self.assertFalse(m.late)

    def test_a_batch_still_being_handed_over_at_the_last_wait_is_seen(self):  # the reviews' race
        m = agent.LateMail()
        m.took()  # taken just as Claude's answer arrived; post_mail awaits peer_mail before sending it
        m.listen()  # the run's last wait starts meanwhile
        m.hand(); m.finished()
        self.assertTrue(self.came(m))

    def test_the_end_waits_for_a_hand_over_under_way(self):
        import asyncio
        m = agent.LateMail()
        m.listen()

        async def go():
            m.took()
            end = asyncio.ensure_future(m.came(2.0))
            await asyncio.sleep(0.1)
            self.assertFalse(end.done(), "it waits while the batch is being handed over")
            m.hand(); m.finished()
            return await end
        self.assertTrue(asyncio.run(go()))

    def test_mail_that_makes_no_turn_doesnt_keep_the_run(self):
        m = agent.LateMail()
        m.listen()
        m.took(); m.finished()  # another chat's note between turns, a bump for nothing: nothing handed over
        self.assertFalse(self.came(m))

    def test_mail_handed_over_mid_turn_isnt_counted_again(self):
        m = agent.LateMail()
        m.took(); m.hand(); m.finished()  # during a step: taken in at its end
        m.listen()  # the wait after the answer
        self.assertFalse(self.came(m))

    def test_a_backstop_says_so(self):
        m = agent.LateMail()
        m.listen()
        for _ in range(agent.LATE_MAIL_ENDS):
            m.took(); m.hand(); m.finished()
            self.assertTrue(self.came(m))
        self.assertFalse(m.capped)
        m.took(); m.hand(); m.finished()
        self.assertFalse(self.came(m))
        self.assertTrue(m.capped, "the run then says it ends without that message's turn")


class Wiring(unittest.TestCase):
    """Where the checks sit in the two leads' run loops (read from the source: the loops need a live engine)."""

    agent_src = (ROOT / "agent.py").read_text()
    codex_src = (ROOT / "codex_agent.py").read_text()

    def test_the_mail_reader_marks_a_batch_before_any_await(self):
        for src in (self.agent_src, self.codex_src):
            take = src.index("raw, bumps = take_bumps(take_messages(inbox))")
            nxt = src.index("await peer_mail(peer_msgs)", take)  # its first await
            self.assertIn("if raw or bumps:", src[take:nxt])
            self.assertTrue(re.search(r'mail_seq\.took\(\)|mail_busy\["on"\] = True', src[take:nxt]))

    def test_claude_looks_for_late_mail_right_before_it_ends(self):
        end = self.agent_src.index("if background and final is not None:\n                            gave_up[\"n\"]")
        look = self.agent_src.rindex("await late_mail_came()", 0, end)
        between = self.agent_src[look + len("await late_mail_came()"):end]
        self.assertIn("continue", between)
        self.assertEqual(between.count("await"), 0, "no await between the look and the run's end")
        self.assertIn("mail_seq.listen()", self.agent_src)
        mailman = self.agent_src[self.agent_src.index("async def post_mail():"):self.agent_src.index("mailman = asyncio.create_task(post_mail())")]
        self.assertEqual(mailman.count("mail_seq.hand()"), 4, "each hand-over to Claude between turns is counted")
        self.assertEqual(mailman.count("await client.query("), 4, "every hand-over in it is one of those four")

    def test_chatgpt_and_gemini_look_for_late_mail_right_before_they_end(self):
        offer = self.codex_src.index("await begin_turn(OFFER_NOTE)")
        brk = self.codex_src.index("            break\n", offer)
        block = self.codex_src[offer:brk]
        self.assertIn("if queued_turns and late_ends", block)
        after_look = block[block.index("if queued_turns and late_ends"):]
        self.assertIn("continue", after_look)
        tail = self.codex_src[brk:self.codex_src.index("mailman.cancel()", brk)]
        self.assertNotIn("await", tail, "no await between the look and mailman.cancel()")

    def test_both_leads_hold_a_screenshot_card_before_the_other_card_checks(self):
        a = self.agent_src
        self.assertLess(a.index("own_app_card, KEY_FILE.parent"), a.index("if not card_hold(question"))
        self.assertIn('card_holds.setdefault("apps", set())', a)  # once an app a job, however it's worded
        self.assertIn('st.setdefault("app_holds", set())', self.codex_src)
        c = self.codex_src
        self.assertLess(c.index("agent.own_app_card, STATE"), c.index("why = card_hold(question"))

    def test_the_caps(self):
        self.assertGreaterEqual(agent.LATE_MAIL_ENDS, 50)
        self.assertIn("mail_seq.capped", self.agent_src)
        self.assertIn("agent.put_back(inbox, queued_turns)", self.codex_src)
        self.assertGreater(agent.LATE_MAIL_WAIT, 1)


if __name__ == "__main__":
    unittest.main()
