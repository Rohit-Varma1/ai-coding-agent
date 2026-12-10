"""A screenshot or screen recording he just took, offered above the reply box (phoneshots.py; Rohit, 2026-11-28: the
Claude app's keyboard offers a fresh screenshot, "our tool never does that"). No phone here: adb's answers are given."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import phoneshots  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()
REMOTE = (ROOT / "remote.py").read_text()
S = "100.64.0.12:5555"
NOW = 1795916114


def listing(*rows):
    return "\n".join([str(NOW), *(f"{NOW - age}|{size}|{path}" for age, size, path in rows), phoneshots.END]) + "\n"


def fine_listing(*rows, clock=".900000000"):
    """As the phones answer now (read on his Pixel and Oppo, 2026-12-09): the clock and each file's time to the
    nanosecond. rows: (seconds ago, the fraction of its second, size, path)."""
    return "\n".join([f"{NOW}{clock}", *(f"{NOW - age}|2026-11-29 10:04:09.{frac} -0500|{size}|{path}"
                                         for age, frac, size, path in rows), phoneshots.END]) + "\n"


class WhatIsOffered(unittest.TestCase):
    def test_the_newest_fresh_screenshot(self):
        text = listing((100, 500, "/sdcard/Pictures/Screenshots/a.png"), (12, 700, "/sdcard/DCIM/Screenshots/b One UI Home.jpg"))
        got = phoneshots.parse(text, S)
        self.assertEqual([(f["name"], f["kind"], f["age"]) for f in got], [("b One UI Home.jpg", "picture", 12), ("a.png", "picture", 100)])
        self.assertEqual(phoneshots.newest(S, run=lambda s, c: text)["name"], "b One UI Home.jpg")

    def test_two_taken_seconds_apart_are_both_offered(self):
        # Rohit, 2026-11-29, his OnePlus Open: screenshots at 10:04:09 and 10:04:18, only the newer one was offered
        text = listing((249, 1126140, "/sdcard/Pictures/Screenshots/Screenshot_2026-11-29-10-04-09-14_40deb.jpg"),
                       (240, 536282, "/sdcard/Pictures/Screenshots/Screenshot_2026-11-29-10-04-18-33_40deb.jpg"))
        self.assertEqual(phoneshots.fresh(S, run=lambda s, c: text), [])  # both past three minutes by then
        text = listing((29, 1126140, "/sdcard/Pictures/Screenshots/Screenshot_2026-11-29-10-04-09-14_40deb.jpg"),
                       (20, 536282, "/sdcard/Pictures/Screenshots/Screenshot_2026-11-29-10-04-18-33_40deb.jpg"))
        got = phoneshots.fresh(S, run=lambda s, c: text)
        self.assertEqual([f["name"][22:30] for f in got], ["10-04-18", "10-04-09"])  # newest first
        told = phoneshots.offer(got)
        self.assertEqual([s["id"] for s in told["shots"]], [f["id"] for f in got])
        self.assertEqual(told["shot"], told["shots"][0])  # a page opened before this still gets the newest
        self.assertEqual(set(told["shots"][1]), {"id", "kind", "name", "size", "age"})

    def test_two_in_the_same_second_are_two(self):
        got = phoneshots.fresh(S, run=lambda s, c: listing((5, 9, "/sdcard/Pictures/Screenshots/a.png"), (5, 9, "/sdcard/Pictures/Screenshots/b.png")))
        self.assertEqual(len({f["id"] for f in got}), 2)

    def test_two_in_the_same_second_keep_the_order_taken_whichever_the_phone_lists_first(self):
        # ChatGPT's review, 2026-11-29: reversing the listing reversed the two
        a = (5, "120000000", 9, "/sdcard/Pictures/Screenshots/Screenshot_20261129-100409.png")
        b = (5, "870000000", 9, "/sdcard/Pictures/Screenshots/Screenshot_20261129-100409 (1).png")
        for rows in ((a, b), (b, a)):
            got = phoneshots.fresh(S, run=lambda s, c: fine_listing(*rows))
            self.assertEqual([f["name"][-7:] for f in got], ["(1).png", "409.png"], rows)  # newest first: b, then a
            self.assertEqual([f["age"] for f in got], [5.03, 5.78])  # what the page orders by
        # the page's row is oldest first and "Add both" adds in that order: by age alone, so ages never tie
        self.assertIn("offers.slice().sort((a, b) => ageOf(b) - ageOf(a)).map((o, n) =>", PAGE)

    def test_the_same_second_and_no_finer_file_time_goes_by_the_names(self):
        # his OnePlus Open's names carry hundredths of a second (…-10-04-09-14_…); the letters after are no time
        a = (5, 9, "/sdcard/Pictures/Screenshots/Screenshot_2026-11-29-10-04-09-14_9fdeb.jpg")
        b = (5, 9, "/sdcard/Pictures/Screenshots/Screenshot_2026-11-29-10-04-09-83_40deb.jpg")
        for rows in ((a, b), (b, a)):
            got = phoneshots.fresh(S, run=lambda s, c: listing(*rows))
            self.assertEqual([f["name"][28:33] for f in got], ["09-83", "09-14"], rows)
            self.assertLess(got[0]["age"], got[1]["age"])  # never a tie: the page's order follows
        self.assertEqual(phoneshots._stamp("Screenshot_2026-11-29-10-04-09-14_40deb.jpg"), (2026, 11, 29, 10, 4, 9, 14))
        self.assertEqual(phoneshots._stamp("Screenshot_20261129-100409.png"), (20261129, 100409))
        self.assertEqual(phoneshots._stamp("a.png"), ())
        # names that say nothing: still one order, whichever comes first
        x, y = (5, 9, "/sdcard/Pictures/Screenshots/a.png"), (5, 9, "/sdcard/Pictures/Screenshots/b.png")
        self.assertEqual(phoneshots.fresh(S, run=lambda s, c: listing(x, y)), phoneshots.fresh(S, run=lambda s, c: listing(y, x)))

    def test_different_seconds_are_ordered_as_before_and_ids_stay(self):
        a, b = (9, 500, "/sdcard/Pictures/Screenshots/z.png"), (4, 700, "/sdcard/Pictures/Screenshots/a.png")
        plain = phoneshots.fresh(S, run=lambda s, c: listing(a, b))
        fine = phoneshots.fresh(S, run=lambda s, c: fine_listing((9, "990000000", 500, a[2]), (4, "010000000", 700, b[2])))
        self.assertEqual([f["name"] for f in plain], ["a.png", "z.png"])
        self.assertEqual([f["id"] for f in fine], [f["id"] for f in plain])  # a chip already on his screen still works
        self.assertEqual([f["age"] for f in plain], [4, 9])
        self.assertEqual([f["age"] for f in fine], [4.89, 8.91])
        # a name with a bar in it still reads
        odd = phoneshots.fresh(S, run=lambda s, c: fine_listing((4, "5", 7, "/sdcard/Pictures/Screenshots/a|b.png")))
        self.assertEqual(odd[0]["name"], "a|b.png")

    def test_the_phone_is_asked_for_the_finer_times_and_an_end_line(self):
        cmd = phoneshots.list_command()
        self.assertTrue(cmd.startswith("date +%s.%N; "))
        self.assertIn("stat -c '%Y|%y|%s|%n' {} +", cmd)
        self.assertTrue(cmd.endswith("done 2>/dev/null; echo '#end'"))

    def test_at_most_four_at_once_the_newest(self):
        rows = [(10 * n, 5, f"/sdcard/Pictures/Screenshots/s{n}.png") for n in range(1, 8)]
        self.assertEqual([f["name"] for f in phoneshots.fresh(S, run=lambda s, c: listing(*rows))], ["s1.png", "s2.png", "s3.png", "s4.png"])

    def test_one_file_is_still_told_both_ways(self):
        shot = phoneshots.parse(listing((5, 5, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        self.assertEqual(phoneshots.offer(shot), phoneshots.offer([shot]))
        self.assertEqual(phoneshots.offer([]), {})

    def test_older_than_three_minutes_is_not_offered_but_a_chip_already_shown_still_works(self):
        text = listing((200, 500, "/sdcard/Pictures/Screenshots/a.png"))
        self.assertEqual(phoneshots.parse(text, S), [])
        self.assertIsNone(phoneshots.newest(S, run=lambda s, c: text))
        key = phoneshots.parse(text, S, phoneshots.TAKE_WITHIN)[0]["id"]
        self.assertEqual(phoneshots.find(S, key, run=lambda s, c: text)["name"], "a.png")
        self.assertIsNone(phoneshots.find(S, key, run=lambda s, c: listing((1000, 500, "/sdcard/Pictures/Screenshots/a.png"))))

    def test_a_recording_still_being_made_waits(self):
        rec = "/sdcard/DCIM/Screen recordings/Screen_Recording_1.mp4"
        self.assertEqual(phoneshots.parse(listing((1, 9000, rec)), S), [])           # touched a second ago
        self.assertEqual(phoneshots.parse(listing((5, 9000, "/sdcard/Movies/.pending-1-screen-1.mp4")), S), [])
        self.assertEqual(phoneshots.parse(listing((5, 9000, rec)), S)[0]["kind"], "video")

    def test_in_movies_only_a_screen_recording(self):
        got = phoneshots.parse(listing((9, 5, "/sdcard/Movies/My holiday film.mp4"), (9, 5, "/sdcard/Movies/Clipboard Screen_recording_20261128_182755.mp4"),
                                       (9, 5, "/sdcard/Movies/screen-20261128-101010.mp4")), S)
        self.assertEqual(sorted(f["name"] for f in got), ["Clipboard Screen_recording_20261128_182755.mp4", "screen-20261128-101010.mp4"])

    def test_other_folders_other_files_empty_and_huge_ones_are_left(self):
        rows = [(5, 5, "/sdcard/DCIM/Camera/IMG_1.jpg"), (5, 5, "/sdcard/Pictures/Screenshots/notes.txt"),
                (5, 0, "/sdcard/Pictures/Screenshots/empty.png"), (5, phoneshots.PICTURE_BYTES + 1, "/sdcard/Pictures/Screenshots/big.png"),
                (5, 5, "/sdcard/Pictures/Screenshots/sub/deep.png"), (5, 5, "/sdcard/Download/Screenshot.png")]
        self.assertEqual(phoneshots.parse(listing(*rows), S), [])

    def test_a_phone_that_does_not_answer_offers_nothing(self):
        for text in ("", "error: device offline\n", "not a number\n1|2|/sdcard/Pictures/Screenshots/a.png\n"):
            self.assertEqual(phoneshots.parse(text, S), [])

    def test_the_page_is_never_told_the_path_and_never_names_one(self):
        shot = phoneshots.parse(listing((5, 5, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        self.assertEqual(set(phoneshots.offer(shot)["shot"]), {"id", "kind", "name", "size", "age"})
        self.assertEqual(phoneshots.offer(None), {})
        for bad in ("", "../../etc/passwd", "/sdcard/Pictures/Screenshots/a.png", "A" * 20, "0" * 19):
            self.assertIsNone(phoneshots.find(S, bad, run=lambda s, c: self.fail("the phone was asked for a made-up id")))

    def test_the_same_file_on_another_phone_is_another_id(self):
        text = listing((5, 5, "/sdcard/Pictures/Screenshots/a.png"))
        self.assertNotEqual(phoneshots.parse(text, S)[0]["id"], phoneshots.parse(text, "100.64.0.10:5555")[0]["id"])

    def test_the_listing_only_reads_names_in_its_own_folders(self):
        cmd = phoneshots.list_command()
        self.assertIn("-maxdepth 1 -type f", cmd)
        self.assertNotIn("cat ", cmd)
        for d in phoneshots.PICTURE_DIRS + phoneshots.VIDEO_DIRS + phoneshots.MIXED_DIRS:
            self.assertIn(f"'{d}'", cmd)


class WhichPhone(unittest.TestCase):
    ATTACHED = {"100.64.0.10:5555": {"state": "device"}, "100.64.0.12:5555": {"state": "device"},
                "100.64.0.10:5556": {"state": "device"},
                "100.64.0.11:37847": {"state": "offline"}, "emulator-5554": {"state": "device"}}
    KINDS = {"100.64.0.10:5555": "phone", "100.64.0.12:5555": "phone", "100.64.0.10:5556": "watch",
             "100.64.0.11:37847": "phone", "emulator-5554": "emulator"}

    def test_the_phone_the_request_came_from(self):
        self.assertEqual(phoneshots.device_for("100.64.0.12", self.ATTACHED, self.KINDS), "100.64.0.12:5555")
        self.assertEqual(phoneshots.device_for("100.64.0.10", self.ATTACHED, self.KINDS), "100.64.0.10:5555")

    def test_never_a_guess(self):
        for ip in ("", "100.1.1.1", "100.64.0.11", "100.64.0.16", "127.0.0.1"):  # the Mac, an offline phone, a near miss
            self.assertIsNone(phoneshots.device_for(ip, self.ATTACHED, self.KINDS))

    def test_never_the_watch_at_the_phones_address(self):
        # the watch's relay is the Pixel's address on port 5556: with the Pixel itself offline the first build chose it
        only_watch = {"100.64.0.10:5556": {"state": "device"}, "100.64.0.10:5555": {"state": "offline"}}
        self.assertIsNone(phoneshots.device_for("100.64.0.10", only_watch, self.KINDS))
        self.assertIsNone(phoneshots.device_for("100.64.0.10", {"100.64.0.10:5556": {"state": "device"}}, self.KINDS))
        watch_first = {"100.64.0.10:5556": {"state": "device"}, "100.64.0.10:5555": {"state": "device"}}
        self.assertEqual(phoneshots.device_for("100.64.0.10", watch_first, self.KINDS), "100.64.0.10:5555")

    def test_a_device_ai_knows_nothing_about_is_not_used(self):
        self.assertIsNone(phoneshots.device_for("100.9.9.9", {"100.9.9.9:5555": {"state": "device"}}, {}))

    def test_through_tailscale_serve_the_address_tailscale_passes_on(self):
        self.assertEqual(phoneshots.caller_ip("127.0.0.1", {"X-Forwarded-For": "100.64.0.12"}), "100.64.0.12")
        self.assertEqual(phoneshots.caller_ip("127.0.0.1", {"X-Forwarded-For": "100.64.0.12, 10.0.0.1"}), "100.64.0.12")
        self.assertEqual(phoneshots.caller_ip("127.0.0.1", {}), "")
        self.assertEqual(phoneshots.caller_ip("127.0.0.1", {"X-Forwarded-For": "evil; rm"}), "")

    def test_on_the_plain_address_the_header_is_not_believed(self):
        self.assertEqual(phoneshots.caller_ip("100.64.0.10", {"X-Forwarded-For": "100.64.0.12"}), "100.64.0.10")


class TheCopy(unittest.TestCase):
    def test_a_copy_that_came_short_is_not_kept(self):
        shot = phoneshots.parse(listing((5, 10, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(phoneshots.copy_of(Path(tmp), S, shot, fetch=lambda s, p: b"short"))
            self.assertEqual(list(phoneshots.cache(Path(tmp)).glob("*")), [])
            copy = phoneshots.copy_of(Path(tmp), S, shot, fetch=lambda s, p: b"0123456789")
            self.assertEqual(copy.read_bytes(), b"0123456789")
            again = phoneshots.copy_of(Path(tmp), S, shot, fetch=lambda s, p: self.fail("copied twice"))
            self.assertEqual(again, copy)

    def test_the_chips_small_picture_keeps_no_full_copy(self):
        # the first build kept the whole screenshot on the Mac for the preview, even after × (ChatGPT's review)
        shot = phoneshots.parse(listing((5, 10, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        with tempfile.TemporaryDirectory() as tmp:
            seen = []
            small = lambda p: (seen.append(p.read_bytes()), b"tiny")[1]
            self.assertEqual(phoneshots.thumb_of(Path(tmp), S, shot, small, fetch=lambda s, p: b"0123456789"), b"tiny")
            self.assertEqual(seen, [b"0123456789"])
            self.assertEqual([f.name for f in phoneshots.cache(Path(tmp)).glob("*")], [shot["id"] + ".thumb.png"])
            again = phoneshots.thumb_of(Path(tmp), S, shot, small, fetch=lambda s, p: self.fail("read off the phone twice"))
            self.assertEqual(again, b"tiny")
            self.assertIsNone(phoneshots.thumb_of(Path(tmp), S, {**shot, "id": "f" * 20}, small, fetch=lambda s, p: b"short"))
            self.assertEqual(len(list(phoneshots.cache(Path(tmp)).glob("*"))), 1)

    def test_several_small_pictures_are_made_side_by_side_and_each_file_once(self):
        import threading
        shots = phoneshots.parse(listing((5, 10, "/sdcard/Pictures/Screenshots/a.png"), (6, 10, "/sdcard/Pictures/Screenshots/b.png")), S)
        with tempfile.TemporaryDirectory() as tmp:
            gate, pulls, got = threading.Barrier(2), [], []

            def fetch(s, p):
                pulls.append(p)
                gate.wait(timeout=5)  # passes only if both files are being read at the same moment
                return b"0123456789"
            ts = [threading.Thread(target=lambda f=f: got.append(phoneshots.thumb_of(Path(tmp), S, f, lambda p: b"tiny", fetch))) for f in shots]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(got, [b"tiny", b"tiny"])
            self.assertEqual(sorted(pulls), ["/sdcard/Pictures/Screenshots/a.png", "/sdcard/Pictures/Screenshots/b.png"])
            same = [threading.Thread(target=lambda: got.append(phoneshots.thumb_of(Path(tmp), S, shots[0], lambda p: b"tiny", lambda s, p: pulls.append(p) or b"0123456789"))) for _ in range(3)]
            [t.start() for t in same]; [t.join() for t in same]
            self.assertEqual(len(pulls), 2)  # the same file again: its kept small picture, never read off the phone twice

    def test_two_copies_at_once_do_not_share_a_half_made_file(self):
        import threading
        shot = phoneshots.parse(listing((5, 10, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        with tempfile.TemporaryDirectory() as tmp:
            gate, got = threading.Barrier(2), []

            def fetch(s, p):
                gate.wait(timeout=5)  # both are mid-copy at the same moment
                return b"0123456789"
            out = [Path(tmp) / "one.png", Path(tmp) / "two.png"]
            ts = [threading.Thread(target=lambda o=o: got.append(phoneshots.pull(S, shot, o, fetch))) for o in out]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(got, [True, True])
            same = [threading.Thread(target=lambda: got.append(phoneshots.pull(S, shot, out[0], lambda s, p: b"0123456789"))) for _ in range(2)]
            [t.start() for t in same]; [t.join() for t in same]
            self.assertEqual(got[2:], [True, True])
            self.assertEqual([f.name for f in Path(tmp).glob("*.part")], [])

    def test_a_silent_phone_may_be_tried_again_and_a_missing_file_is_gone(self):
        text = listing((5, 10, "/sdcard/Pictures/Screenshots/a.png"))
        key = phoneshots.parse(text, S)[0]["id"]
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: text)[0], "ok")
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: ""), ("away", None))
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: "error: closed\n"), ("away", None))
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: listing()), ("gone", None))

    def test_a_listing_cut_short_after_the_clock_is_not_gone(self):
        # ChatGPT's review, 2026-11-29: adb dropped after the phone's clock, before its file list, and the chip
        # went for good ("gone")
        text = listing((5, 10, "/sdcard/Pictures/Screenshots/a.png"))
        key = phoneshots.parse(text, S)[0]["id"]
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: f"{NOW}\n"), ("away", None))
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: f"{NOW}.123456789\n"), ("away", None))
        other = f"{NOW}\n{NOW - 5}|10|/sdcard/Pictures/Screenshots/other.png\n"  # cut after another file's line
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: other), ("away", None))
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: other + phoneshots.END + "\n"), ("gone", None))
        cut = text.replace(phoneshots.END + "\n", "")  # cut after its own line: it is there, so it is taken
        self.assertEqual(phoneshots.look(S, key, run=lambda s, c: cut)[0], "ok")
        self.assertFalse(phoneshots.complete(phoneshots.END + "\n"))  # an end line alone is no answer
        self.assertTrue(phoneshots.complete(f"{NOW}.5\n{phoneshots.END}\n"))  # a phone with no such files

    def test_adb_ending_badly_is_never_a_whole_listing(self):
        # the review's own case: the clock came back, then adb failed (a non-zero exit)
        import subprocess
        from unittest import mock
        text = listing((5, 10, "/sdcard/Pictures/Screenshots/a.png"))
        key = phoneshots.parse(text, S)[0]["id"]

        def adb(out, code):
            return mock.patch.object(phoneshots.subprocess, "run", return_value=subprocess.CompletedProcess([], code, out, ""))
        with adb(f"{NOW}\n", 1):
            self.assertEqual(phoneshots.look(S, key), ("away", None))
        with adb(listing(), 1):  # even with its end line: a failed adb's list is not trusted to be whole
            self.assertEqual(phoneshots.look(S, key), ("away", None))
        with adb(text, 1):
            self.assertEqual(phoneshots.look(S, key)[0], "ok")
        with adb(listing(), 0):
            self.assertEqual(phoneshots.look(S, key), ("gone", None))
        with adb(text, 0):
            self.assertEqual(phoneshots.look(S, key)[0], "ok")
        with mock.patch.object(phoneshots.subprocess, "run", side_effect=subprocess.TimeoutExpired("adb", 6)):
            self.assertEqual(phoneshots.look(S, key), ("away", None))

    def test_ais_own_copies_go(self):
        import os, time
        with tempfile.TemporaryDirectory() as tmp:
            c = phoneshots.cache(Path(tmp)); c.mkdir()
            now = time.time()
            for name, age in (("a.thumb.png", 1000), ("b.thumb.png", 100), ("c.png", 4000), ("d.png", 100), ("e.png.ab12.part", 120)):
                (c / name).write_bytes(b"x"); os.utime(c / name, (now - age, now - age))
            phoneshots.tidy(Path(tmp), now)
            self.assertEqual(sorted(f.name for f in c.glob("*")), ["b.thumb.png", "d.png"])

    def test_copies_go_on_time_without_a_phone_asking(self):
        # ChatGPT's review: only the next ask cleared them, so an added screenshot could stay past its hour
        import os, time
        with tempfile.TemporaryDirectory() as tmp:
            c = phoneshots.cache(Path(tmp)); c.mkdir()
            old = c / "old.png"; old.write_bytes(b"x"); os.utime(old, (time.time() - 4000, time.time() - 4000))
            slept = []

            def sleep(s):  # between the first and second turn a copy passes its hour
                slept.append(s)
                late = c / "late.png"; late.write_bytes(b"x"); os.utime(late, (time.time() - 4000, time.time() - 4000))
            phoneshots.keep_tidy(Path(tmp), every=300, sleep=sleep, turns=2)
            self.assertEqual(slept, [300])
            self.assertEqual(list(c.glob("*")), [])
        self.assertIn("threading.Thread(target=phoneshots.keep_tidy, args=(ai.images.PASTED,), daemon=True).start()", REMOTE)
        self.assertLess(REMOTE.index("target=phoneshots.keep_tidy"), REMOTE.index("class Handler(BaseHTTPRequestHandler)"))  # at startup

    def test_a_missing_cache_folder_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            phoneshots.keep_tidy(Path(tmp) / "nowhere", sleep=lambda s: None, turns=1)

    def test_a_name_with_a_quote_is_quoted(self):
        self.assertEqual(phoneshots._q("/sdcard/Movies/it's.mp4"), "'/sdcard/Movies/it'\\''s.mp4'")


class ThePageAndTheServer(unittest.TestCase):
    def test_the_chip_sits_above_the_attachments_in_the_reply_box(self):
        self.assertIn('<div class="pshot" id="pshot" hidden></div>\n        <div class="atts" id="atts"></div>', PAGE)

    def test_nothing_is_added_without_his_tap_and_no_is_remembered(self):
        self.assertIn('k === "all" ? all() : k === "add" ? add(b.dataset.id) : no(b.dataset.id);', PAGE)
        self.assertIn("function no(id){ if (!offers.some(o => o.id === id)) return; mark(id); offers = offers.filter(o => o.id !== id); draw(); }", PAGE)
        self.assertIn("got.filter(s => !gone.includes(s.id) && !adding.has(s.id))", PAGE)
        self.assertEqual(PAGE.count('post("/api/phoneshot/take"'), 1)  # only inside add()

    def test_it_stays_with_the_chat_he_tapped_in_and_send_waits_for_it(self):
        # ChatGPT's review, 2026-11-28: a slow copy landed in whichever chat was open, and a message sent meanwhile left without it
        self.assertIn('const wait = {url: "", pct: 0, video: "", err: "", wait: "Adding…", xhr: {abort(){ live = false; stop.abort(); }}};', PAGE)
        self.assertIn("const shot = offers.find(o => o.id === id); if (!shot) return;", PAGE)
        self.assertIn("const home = S.atts;", PAGE)
        self.assertIn("if (made && live && i >= 0) { home[i] = made; mark(shot.id); }", PAGE)
        self.assertIn("if (home === S.atts) drawAtts();", PAGE)
        self.assertIn('toast(S.atts.some(a => a.wait) ? "Wait for it to finish adding."', PAGE)
        self.assertIn('a.wait || a.pct + "%"', PAGE)

    def test_taking_the_tile_out_stops_the_rest(self):
        # ChatGPT's review: after ×, the page still read the whole screenshot back from the Mac
        self.assertIn("xhr: {abort(){ live = false; stop.abort(); }}", PAGE)
        self.assertIn("if (!live) {}  // taken out while the Mac was getting it: not read back at all", PAGE)
        self.assertIn("await fetch(shotUrl(d.picture), {signal: stop.signal})", PAGE)

    def test_only_a_real_picture_is_attached_and_a_failure_can_be_tried_again(self):
        self.assertIn("r.ok ? await r.blob() : null", PAGE)
        self.assertIn(r"/^image\/(png|jpeg|webp|gif)$/.test(blob.type)", PAGE)
        self.assertIn("if (!live || d.gone) mark(shot.id);", PAGE)
        self.assertIn("else if (!offers.some(o => o.id === shot.id)) offers = newestFew([...offers, shot]);", PAGE)

    def test_a_damaged_picture_is_never_attached_or_counted_as_added(self):
        # ChatGPT's review, 2026-11-29: a 200 labelled image/png with unreadable bytes made a broken tile and the
        # screenshot counted as used. The page decodes it first (run in Chrome: CASES.md); the Mac checks its start
        self.assertIn("if (made && !(await shows(made))) { made = null; bad = true; }", PAGE)
        self.assertIn("im.onload = () => res(im.naturalWidth > 0 && im.naturalHeight > 0); im.onerror = () => res(false);", PAGE)
        self.assertLess(PAGE.index("if (made && !(await shows(made)))"), PAGE.index("if (made && live && i >= 0) { home[i] = made; mark(shot.id); }"))
        self.assertIn('why = bad ? "That screenshot came through damaged." :', PAGE)
        with tempfile.TemporaryDirectory() as tmp:
            for name, data, real in (("a.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20, True), ("b.jpg", b"\xff\xd8\xff\xe0" + b"0" * 20, True),
                                     ("c.webp", b"RIFF\x10\x00\x00\x00WEBPVP8 ", True), ("d.png", b"<html>Not found</html>", False),
                                     ("e.png", b"", False), ("f.png", b"\x00" * 64, False)):
                f = Path(tmp) / name; f.write_bytes(data)
                self.assertEqual(phoneshots.is_picture(f), real, name)
            self.assertFalse(phoneshots.is_picture(Path(tmp) / "nowhere.png"))

    def test_the_mac_reads_a_damaged_copy_off_the_phone_once_more(self):
        import types
        import webapp
        from unittest import mock
        shot = phoneshots.parse(listing((5, 22, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        good, bad = b"\x89PNG\r\n\x1a\n" + b"0" * 14, b"<html>Not found</html>"
        for answers, code, gone in (([bad, good], 200, False), ([bad, bad], 415, True), ([good], 200, False)):
            with tempfile.TemporaryDirectory() as tmp:
                left, pulls = list(answers), []

                def copy_of(pasted, serial, s):
                    out = Path(tmp) / "phone" / (s["id"] + ".png"); out.parent.mkdir(exist_ok=True)
                    if not out.is_file():
                        pulls.append(1); out.write_bytes(left.pop(0))
                    return out
                ai = types.SimpleNamespace(images=types.SimpleNamespace(PASTED=Path(tmp)))
                with mock.patch.object(webapp, "_phoneshot_device", return_value=S), \
                        mock.patch.object(phoneshots, "look", return_value=("ok", shot)), \
                        mock.patch.object(phoneshots, "copy_of", side_effect=copy_of):
                    got = webapp.phoneshot_take(ai, "100.64.0.12", shot["id"])
                self.assertEqual((got[0], bool(got[1].get("gone")), len(pulls)), (code, gone, len(answers)), answers)
                if code == 200:
                    self.assertEqual(Path(got[1]["picture"]).read_bytes(), good)
                else:  # nothing damaged is left on the Mac to be handed over next time
                    self.assertEqual(list((Path(tmp) / "phone").glob("*")), [])

    def test_a_big_screenshot_is_made_smaller_before_send_would_drop_it(self):
        web = (ROOT / "webapp.py").read_text()
        self.assertIn("if copy.stat().st_size > SHRINK_OVER:", web)
        import webapp
        self.assertLess(webapp.SHRINK_OVER, webapp.PICTURE_BYTES)

    def test_only_a_touch_screen_asks_and_only_from_the_reply_box(self):
        self.assertIn("if (!touch || asking || document.hidden) return;", PAGE)
        self.assertIn('msgEl.addEventListener("focus", () => { ask();', PAGE)

    def test_several_get_a_chip_each_and_one_button_for_all(self):
        self.assertIn('const got = (d.shots || (d.shot ? [d.shot] : [])).filter(s => s && s.id)', PAGE)  # an older Mac's answer too
        self.assertIn('${offers.length === 2 ? "Add both" : `Add all ${offers.length}`}', PAGE)
        self.assertIn("function all(){ offers.slice().sort((a, b) => ageOf(b) - ageOf(a)).forEach(o => add(o.id)); }", PAGE)  # in the order taken
        self.assertIn("if (!d || !d._ok) return;  // the Mac didn't answer: what is shown stays", PAGE)
        web = (ROOT / "webapp.py").read_text()
        self.assertIn("return phoneshots.offer(phoneshots.fresh(serial)) if serial else {}", web)

    def test_never_more_than_four_even_with_the_box_left_open(self):
        # ChatGPT's review, 2026-11-29: four shown, two more taken, and the page said "Add all 6"
        self.assertIn("const newestFew = list => list.slice().sort((a, b) => ageOf(a) - ageOf(b)).slice(0, MOST);", PAGE)
        # every way a file joins the row: a fresh answer, and a failed copy coming back (that one made "Add all 5")
        self.assertEqual(PAGE.count("offers = newestFew("), 2)
        self.assertNotIn("offers.push(", PAGE)
        self.assertIn(".pshot.many .pthumb{width:42px;height:64px;object-fit:contain}", PAGE)
        self.assertIn("const MOST = 4;  // offered at once (phoneshots.MOST)", PAGE)
        self.assertEqual(phoneshots.MOST, 4)
        self.assertNotIn("...keep].slice(0, 6)", PAGE)

    def test_try_again_is_said_only_while_the_chip_is_there(self):
        # ChatGPT's review, round 3: four newer ones had taken the row and it still said "Tap the chip to try again."
        self.assertIn("const back = offers.some(o => o.id === shot.id)", PAGE)
        self.assertIn('(back ? " Tap the chip to try again." : " It wasn\'t added: use + to pick it.")', PAGE)
        self.assertEqual(PAGE.count("Tap the chip to try again."), 1)  # one place decides

    def test_the_keyboard_stays_up_when_the_chip_is_tapped(self):
        self.assertIn('el.addEventListener("pointerdown", e => e.preventDefault());', PAGE)

    def test_the_server_answers_for_the_phone_that_asks(self):
        self.assertIn('if path in ("/api/phoneshot", "/api/phoneshot/thumb"):', REMOTE)
        self.assertIn('if parsed.path == "/api/phoneshot/take":', REMOTE)
        self.assertEqual(REMOTE.count("phoneshots.caller_ip(self.client_address[0], self.headers)"), 2)
        # after the sign-in check, like every other /api call
        self.assertLess(REMOTE.index("if not self._ok():"), REMOTE.index('if path in ("/api/phoneshot"'))


class CopyLocks(unittest.TestCase):
    """One copy per file at a time, however many other files were asked for meanwhile (ChatGPT's review, 2026-11-29:
    past 200 entries the lock table was emptied whole, a file still being copied got a second lock, and it was read
    off the phone twice)."""

    def test_a_file_being_copied_is_never_copied_again_after_200_other_files(self):
        import threading
        shot = phoneshots.parse(listing((5, 10, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        with tempfile.TemporaryDirectory() as tmp:
            reading, go, pulls, got = threading.Event(), threading.Event(), [], []

            def slow(s, p):
                pulls.append(p)
                reading.set()
                go.wait(timeout=10)  # the first request is still copying it
                return b"0123456789"
            first = threading.Thread(target=lambda: got.append(phoneshots.thumb_of(Path(tmp), S, shot, lambda p: b"tiny", slow)))
            first.start()
            self.assertTrue(reading.wait(timeout=5))
            for n in range(250):  # 250 other files' small pictures meanwhile
                other = {**shot, "id": f"{n:020x}", "path": f"/sdcard/Pictures/Screenshots/o{n}.png"}
                self.assertEqual(phoneshots.thumb_of(Path(tmp), S, other, lambda p: b"t", lambda s, p: b"0123456789"), b"t")
            self.assertEqual(list(phoneshots._COPYING), [shot["id"]])  # only the one in use is kept
            second = threading.Thread(target=lambda: got.append(phoneshots.thumb_of(Path(tmp), S, shot, lambda p: b"tiny", slow)))
            second.start()
            second.join(timeout=0.5)
            self.assertTrue(second.is_alive())  # it waits for the first: it isn't reading the file too
            self.assertEqual(pulls, [shot["path"]])
            go.set()
            first.join(timeout=5); second.join(timeout=5)
            self.assertEqual(got, [b"tiny", b"tiny"])
            self.assertEqual(pulls, [shot["path"]])  # read off the phone once
            self.assertEqual(phoneshots._COPYING, {})

    def test_a_copy_that_fails_leaves_no_lock_behind(self):
        shot = phoneshots.parse(listing((5, 10, "/sdcard/Pictures/Screenshots/a.png")), S)[0]
        with tempfile.TemporaryDirectory() as tmp:
            def broken(p):
                raise RuntimeError("no picture")
            with self.assertRaises(RuntimeError):
                phoneshots.thumb_of(Path(tmp), S, shot, broken, fetch=lambda s, p: b"0123456789")
            self.assertEqual(phoneshots._COPYING, {})
            self.assertEqual(phoneshots.thumb_of(Path(tmp), S, shot, lambda p: b"tiny", fetch=lambda s, p: b"0123456789"), b"tiny")


class TwoRecordings(unittest.TestCase):
    """Two recordings added together each keep their own copy on the Mac (ChatGPT's review, 2026-11-29: the name was
    the time to the millisecond alone, so two saved in the same millisecond got one path, holding only the second)."""

    def setUp(self):
        import types
        import webapp
        self.webapp = webapp
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.images = types.SimpleNamespace(
            PASTED=root, VIDEOS=root / "videos", VIDEO_KINDS={"video/mp4": ".mp4"}, VIDEO_BYTES=10**9,
            clear_old_videos=lambda: None, video_info=lambda p: {"seconds": 2.0, "width": 10, "height": 20})
        self.ai = types.SimpleNamespace(images=self.images)
        from unittest import mock
        for target, value in (("time.time", lambda: 1796000000.123), ("time.strftime", lambda *a: "20261129-100409")):
            m = mock.patch(target, value)  # the same second and the same millisecond for every save
            m.start()
            self.addCleanup(m.stop)

    def test_two_uploads_in_the_same_millisecond_keep_both_videos(self):
        import io
        got = [self.webapp.save_video(self.ai, "video/mp4", len(b), io.BytesIO(b).read) for b in (b"first clip", b"the second clip")]
        self.assertEqual([code for code, _ in got], [200, 200])
        paths = [self.images.PASTED / d["video"] for _, d in got]
        self.assertNotEqual(paths[0], paths[1])
        self.assertEqual([p.read_bytes() for p in paths], [b"first clip", b"the second clip"])
        self.assertEqual(len(list(self.images.VIDEOS.glob("*"))), 2)

    def test_two_recordings_off_the_phone_in_the_same_millisecond_keep_both(self):
        from unittest import mock
        rows = ((9, 10, "/sdcard/Movies/ScreenRecordings/one.mp4"), (20, 12, "/sdcard/Movies/ScreenRecordings/two.mp4"))
        shots = phoneshots.parse(listing(*rows), S)
        data = {"one.mp4": b"0123456789", "two.mp4": b"abcdefghijkl"}
        real_pull = phoneshots.pull
        with mock.patch.object(self.webapp, "_phoneshot_device", return_value=S), \
                mock.patch.object(phoneshots, "listing", return_value=listing(*rows)), \
                mock.patch.object(phoneshots, "pull", lambda serial, shot, out: real_pull(serial, shot, out, lambda s, p: data[p.rsplit("/", 1)[1]])):
            got = [self.webapp.phoneshot_take(self.ai, "100.64.0.12", f["id"]) for f in shots]
        self.assertEqual([code for code, _ in got], [200, 200])
        self.assertEqual([Path(d["path"]).read_bytes() for _, d in got], [data[f["name"]] for f in shots])
        self.assertEqual(len({d["path"] for _, d in got}), 2)

    def test_a_name_already_there_is_never_reused(self):
        import types
        import uuid
        from unittest import mock
        ids = iter(["aaaaaa", "aaaaaa", "bbbbbb"])
        with mock.patch.object(uuid, "uuid4", lambda: types.SimpleNamespace(hex=next(ids) + "0" * 26)):
            one, two = self.webapp._new_video(self.images, ".mp4"), self.webapp._new_video(self.images, ".mp4")
        self.assertEqual((one.name, two.name), ("20261129-100409-123-aaaaaa.mp4", "20261129-100409-123-bbbbbb.mp4"))

    def test_a_failed_save_leaves_no_empty_file(self):
        import io
        from unittest import mock
        self.assertEqual(self.webapp.save_video(self.ai, "video/mp4", 50, io.BytesIO(b"cut short").read)[0], 400)
        shot = phoneshots.parse(listing((9, 10, "/sdcard/Movies/ScreenRecordings/one.mp4")), S)[0]
        with mock.patch.object(self.webapp, "_phoneshot_device", return_value=S), \
                mock.patch.object(phoneshots, "listing", return_value=listing((9, 10, "/sdcard/Movies/ScreenRecordings/one.mp4"))), \
                mock.patch.object(phoneshots, "pull", lambda serial, shot, out: False):
            self.assertEqual(self.webapp.phoneshot_take(self.ai, "100.64.0.12", shot["id"])[0], 502)
        self.assertEqual(list(self.images.VIDEOS.glob("*")), [])
        self.assertIsNotNone(__import__("images").video_path)  # the name is checked by its folder only (images.video_path)


if __name__ == "__main__":
    unittest.main()
