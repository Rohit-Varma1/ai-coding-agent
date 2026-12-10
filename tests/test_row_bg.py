"""webapp._row_bg: a working chat's background commands, for the indented lines under its row (2026-12-07)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import webapp  # noqa: E402


def fake_ai(status):
    return SimpleNamespace(job_status=lambda folder: status, job_folder=lambda v: Path("/p"))


class RowBg(unittest.TestCase):
    V = {"kind": "ai", "live": True, "folder": "/p", "chat": "c1"}

    def test_a_working_chat_lists_its_background_commands(self):
        ai = fake_ai({"what": "Thinking", "bg": [{"what": "Run the full test suite", "since": 100.0},
                                                 {"what": "Gradle build", "since": 200}]})
        self.assertEqual(webapp._row_bg(ai, self.V, "running"),
                         [{"what": "Run the full test suite", "since": 100.0}, {"what": "Gradle build", "since": 200.0}])

    def test_none_unless_working_live_and_ais_own(self):
        ai = fake_ai({"bg": [{"what": "x", "since": 1}]})
        self.assertEqual(webapp._row_bg(ai, self.V, "done"), [])                      # its run ended: stale entries
        self.assertEqual(webapp._row_bg(ai, {**self.V, "live": False}, "running"), [])
        self.assertEqual(webapp._row_bg(ai, {**self.V, "kind": "app"}, "running"), [])  # a Claude app chat

    def test_bad_entries_never_break_the_list(self):
        self.assertEqual(webapp._row_bg(fake_ai({"bg": "nonsense"}), self.V, "running"), [])
        self.assertEqual(webapp._row_bg(fake_ai({"bg": [1, None, {"what": "bad", "since": "x"}, {"what": "ok", "since": 5}]}),
                                        self.V, "running"), [{"what": "ok", "since": 5.0}])
        self.assertEqual(webapp._row_bg(fake_ai({}), self.V, "running"), [])
        self.assertEqual(len(webapp._row_bg(fake_ai({"bg": [{"what": "y" * 300, "since": 1}] * 20}), self.V, "running")), 8)


class Behind(unittest.TestCase):  # agent.bg_list (Rohit, 2026-12-09: the row's own step repeated as a line under it)
    BG = {"t1": ("Find old filenames", 100.0), "t2": ("Run the full test suite", 50.0)}

    def test_a_command_the_run_waits_on_is_not_a_line(self):
        got = agent.bg_list(self.BG, {"t1": "step1", "t2": "step2"}, {"step1": "Bash"})  # step1 still under way
        self.assertEqual(got, [{"what": "Run the full test suite", "since": 50.0}])

    def test_once_its_step_handed_back_it_is(self):  # run_in_background: its result comes at once, the task runs on
        got = agent.bg_list(self.BG, {"t1": "step1", "t2": "step2"}, {})
        self.assertEqual([b["what"] for b in got], ["Run the full test suite", "Find old filenames"])

    def test_a_task_with_no_known_step_shows(self):
        self.assertEqual(len(agent.bg_list(self.BG, {}, {"step1": "Bash"})), 2)

    def test_none_and_at_most_eight(self):
        self.assertEqual(agent.bg_list({}, {}, {}), [])
        many = {f"t{i}": (f"c{i}", float(i)) for i in range(20)}
        self.assertEqual(len(agent.bg_list(many, {}, {})), 8)

    def test_the_run_asks_again_when_a_step_hands_back_or_the_turn_ends(self):
        src = Path(agent.__file__).read_text()
        self.assertIn("open_tools.pop(block.tool_use_id, None)\n                                bg_shown()", src)
        self.assertIn("open_tools.clear()\n                            bg_shown()", src)


if __name__ == "__main__":
    unittest.main()
