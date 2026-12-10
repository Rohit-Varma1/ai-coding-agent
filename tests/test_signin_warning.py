"""A warning a day before Claude Code's sign-in ends, and a notice once it's gone (Rohit, 2026-11-29: "Why this alert
message came not signed into claude all of a sudden" / "Yes warn day before"). On 2026-11-28 the sign-in ended at 8:38
PM unannounced; ai's 1:20 AM renewal found it gone and Claude Code cleared itself; he learned at 6:30 AM.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import signin  # noqa: E402

NOW = time.mktime((2026, 11, 28, 9, 0, 0, 0, 0, -1))  # 9 AM local
HOUR = 3600


def login(end=None, refresh="r-token"):
    d = {"accessToken": "a", "refreshToken": refresh, "expiresAt": int((NOW + 8 * HOUR) * 1000)}
    if end is not None:
        d["refreshTokenExpiresAt"] = int(end * 1000)
    return d


class States(unittest.TestCase):
    def test_far_off_is_ok(self):
        self.assertEqual(signin.state_of(login(NOW + 5 * 86400), NOW), ("ok", NOW + 5 * 86400))

    def test_a_day_or_less_is_ending(self):
        self.assertEqual(signin.state_of(login(NOW + 11.6 * HOUR), NOW)[0], "ending")
        self.assertEqual(signin.state_of(login(NOW + 24 * HOUR), NOW)[0], "ending")
        self.assertEqual(signin.state_of(login(NOW + 25 * HOUR), NOW)[0], "ok")

    def test_past_is_ended(self):
        self.assertEqual(signin.state_of(login(NOW - HOUR), NOW)[0], "ended")

    def test_cleared_is_lost(self):  # (what Claude Code left at 1:20 AM: the item there, its tokens empty)
        self.assertEqual(signin.state_of(login(NOW - HOUR, refresh=""), NOW)[0], "lost")
        self.assertEqual(signin.state_of({}, NOW)[0], "lost")  # never signed in, or the item gone

    def test_unreadable_says_nothing(self):  # (a locked keychain: no false alarm)
        self.assertEqual(signin.state_of(None, NOW)[0], "unknown")

    def test_no_end_date_stored_is_ok(self):
        self.assertEqual(signin.state_of(login(), NOW)[0], "ok")


class Words(unittest.TestCase):
    def test_tonight_tomorrow(self):
        self.assertEqual(signin.when_words(NOW + 11.6 * HOUR, NOW), "tonight at 8:36 PM")
        self.assertEqual(signin.when_words(NOW + 3 * HOUR, NOW), "today at 12:00 PM")
        self.assertEqual(signin.when_words(NOW + 23 * HOUR, NOW), "tomorrow at 8:00 AM")

    def test_the_notice_says_what_to_do(self):
        title, body = signin.message("ending", NOW + 11.6 * HOUR, NOW)
        self.assertEqual(title, "Claude sign-in ends tonight at 8:36 PM")
        self.assertIn("claude auth login --claudeai", body)
        title, body = signin.message("lost", None, NOW)
        self.assertEqual(title, "Claude Code on your Mac is signed out")
        self.assertIn("ChatGPT and Gemini still work", body)


class Check(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.told = []
        self.ai = mock.Mock(RUNS=Path(self.d.name))
        p = mock.patch.object(signin, "tell", lambda ai, title, body: self.told.append(title))
        p.start()
        self.addCleanup(p.stop)

    def look(self, lg, now=NOW):
        return signin.check(self.ai, now=now, login=lg)

    def test_warned_once_a_day_before(self):
        end = NOW + 20 * HOUR
        self.assertIsNone(self.look(login(end), now=end - 30 * HOUR))  # (more than a day off: nothing yet)
        self.assertEqual(self.look(login(end), now=end - 23 * HOUR), "ending")
        self.assertIsNone(self.look(login(end), now=end - 10 * HOUR))  # (every 10 min after: told already)
        self.assertEqual(len(self.told), 1)

    def test_then_ended_then_lost_each_once(self):
        end = NOW + 20 * HOUR
        self.look(login(end), now=end - 23 * HOUR)
        self.assertEqual(self.look(login(end), now=end + 60), "ended")
        self.assertIsNone(self.look(login(end), now=end + 600))
        self.assertEqual(self.look(login(end, refresh=""), now=end + 5 * HOUR), "lost")  # (1:20 AM's)
        self.assertIsNone(self.look(login(end, refresh=""), now=end + 6 * HOUR))
        self.assertEqual(len(self.told), 3)

    def test_signed_in_again_starts_over(self):
        self.assertEqual(self.look({}), "lost")
        new_end = NOW + 30 * 86400
        self.assertIsNone(self.look(login(new_end)))  # ok: the loss is forgotten
        self.assertEqual(self.look({}), "lost")  # a later loss is told again
        self.assertEqual(self.look(login(new_end), now=new_end - 12 * HOUR), "ending")  # the new end date warns too
        self.assertEqual(len(self.told), 3)

    def test_a_locked_keychain_tells_nothing(self):
        self.assertIsNone(self.look(None))
        self.assertEqual(self.told, [])



class Quiet(unittest.TestCase):
    def test_quiet_test_runs_send_nothing(self):  # (the real tell, not Check's stand-in)
        ai = mock.Mock()
        with mock.patch.dict(os.environ, {"AI_QUIET": "1"}):
            signin.tell(ai, "t", "b")
        ai.mac_notify.assert_not_called()


class ReadLogin(unittest.TestCase):
    def test_reads_the_keychain_item(self):
        out = mock.Mock(returncode=0, stdout=json.dumps({"claudeAiOauth": login(NOW + HOUR)}))
        with mock.patch.object(signin.subprocess, "run", return_value=out):
            self.assertEqual(signin.read_login()["refreshToken"], "r-token")

    def test_locked_or_refused_is_none(self):
        with mock.patch.object(signin.subprocess, "run", return_value=mock.Mock(returncode=51, stdout="")):
            self.assertIsNone(signin.read_login())

    def test_no_item_falls_back_to_the_file_then_empty(self):
        with mock.patch.object(signin.subprocess, "run", return_value=mock.Mock(returncode=44, stdout="")), \
                mock.patch.object(signin.Path, "home", return_value=Path(tempfile.mkdtemp())):
            self.assertEqual(signin.read_login(), {})


class Wiring(unittest.TestCase):
    def test_the_server_looks_every_ten_minutes(self):
        src = (Path(__file__).resolve().parent.parent / "remote.py").read_text()
        self.assertIn("signin.check(ai)", src)
        self.assertIn("time.time() - signed[0] > 600", src)

    def test_installed(self):
        src = (Path(__file__).resolve().parent.parent / "install.sh").read_text()
        self.assertIn(" signin.py ", src)


if __name__ == "__main__":
    unittest.main()
