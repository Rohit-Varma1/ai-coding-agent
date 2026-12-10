"""A job's process counts as alive when the OS says it exists but won't let ai signal it (2026-11-12: inside ChatGPT's
sandbox every os.kill(pid, 0) fails with "Operation not permitted"; ai read that as gone, marked his two running chats
"stopped unexpectedly", and his next message started a second job on the same conversation, which Codex refused with
"already has an active writer")."""
import os
import unittest
from unittest import mock

import ai
import lessons
import sidebar


class TheAliveCheck(unittest.TestCase):
    def test_not_permitted_means_it_exists(self):
        with mock.patch.object(os, "kill", side_effect=PermissionError(1, "Operation not permitted")):
            self.assertTrue(ai.alive(12345))
            self.assertTrue(sidebar.alive(12345))

    def test_gone_is_gone(self):
        with mock.patch.object(os, "kill", side_effect=ProcessLookupError(3, "No such process")):
            self.assertFalse(ai.alive(12345))
            self.assertFalse(sidebar.alive(12345))
        self.assertFalse(ai.alive(None))

    def test_a_live_job_seen_from_a_sandbox_is_running_not_dead(self):
        job = {"status": "running", "pid": 12345, "started": 4_000_000_000.0, "chat": "x"}
        with mock.patch.object(os, "kill", side_effect=PermissionError(1, "Operation not permitted")):
            self.assertTrue(ai.running(job))
            self.assertFalse(ai.dead_job(job))

    def test_the_rules_scan_lock_too(self):
        with mock.patch.object(lessons, "LOCK") as lock, \
                mock.patch.object(os, "kill", side_effect=PermissionError(1, "Operation not permitted")):
            lock.read_text.return_value = f"12345 {4_000_000_000.0 - 10}"
            with mock.patch("time.time", return_value=4_000_000_000.0):
                self.assertTrue(lessons._running())


if __name__ == "__main__":
    unittest.main()
