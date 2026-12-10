"""A new run's first seconds never show the last run's final step in the working line (Rohit, 2026-12-09: after a
chat's end message he typed, and "Install the release on the Pixel" showed for a moment, then "Thinking…"). The job
hasn't written what it's doing yet and his message isn't in the conversation yet, so the page fell back to the
conversation's latest step, which was the last run's. CASES.md, "The working line: a new run's first seconds".
Run: .venv/bin/python -m unittest tests.test_stale_step -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import webapp  # noqa: E402

T0 = "2026-12-09T10:00:00Z"
INSTALL = {"command": "adb install -r app.apk", "description": "Install the release on the Pixel"}


def user(content, ts):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}


def said(text, ts):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-fable-5-2", "content": [{"type": "text", "text": text}]}}


def step(tid, ts, name="Bash", inp=None):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-fable-5-2",
                        "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp or INSTALL}]}}


def result(tid, ts):
    return user([{"type": "tool_result", "tool_use_id": tid, "content": "ok"}], ts)


LAST_RUN = [user("Build it and release it", T0), step("s1", "2026-12-09T10:05:00Z"),
            result("s1", "2026-12-09T10:05:30Z"), said("Released. | case | result |", "2026-12-09T10:06:00Z")]


class TheLine(unittest.TestCase):
    def live(self, lines):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            live = {}
            with mock.patch.object(chats, "session_file", return_value=f):
                chats.transcript("s", live=live, rich=True)
            return live

    def at(self, ts):
        return chats._when(ts)

    def test_a_new_run_before_its_message_is_written_shows_nothing_of_the_last_run(self):  # what he saw
        live = self.live(LAST_RUN)
        self.assertIn("Install the release on the Pixel", live["now"])  # the last run's final step, as the log has it
        self.assertEqual(live["now_at"], self.at("2026-12-09T10:05:00Z"))
        job = {"started": self.at("2026-12-09T10:20:00Z")}  # he typed 14 minutes after its end message
        self.assertEqual(webapp.now_line(live, True, job), "")

    def test_the_chat_while_it_isnt_running_keeps_its_last_step(self):
        live = self.live(LAST_RUN)
        self.assertIn("Install the release", webapp.now_line(live, False, {"started": self.at("2026-12-09T10:20:00Z")}))

    def test_once_his_message_is_written_nothing_is_left_either(self):
        live = self.live(LAST_RUN + [user("Now the tablet too", "2026-12-09T10:20:02Z")])
        self.assertEqual((live["now"], live["now_at"]), ("", None))
        self.assertEqual(webapp.now_line(live, True, {"started": self.at("2026-12-09T10:20:00Z")}), "")

    def test_this_runs_own_step_shows(self):
        live = self.live(LAST_RUN + [user("Now the tablet too", "2026-12-09T10:20:02Z"),
                                     step("s2", "2026-12-09T10:20:30Z", inp={"command": "ls", "description": "List the builds"})])
        self.assertIn("List the builds", webapp.now_line(live, True, {"started": self.at("2026-12-09T10:20:00Z")}))

    def test_a_step_given_right_as_the_job_began_still_shows(self):  # the clocks of the job and the log can differ a little
        live = self.live([user("Go", T0), step("s1", "2026-12-09T10:00:01Z")])
        self.assertIn("Install", webapp.now_line(live, True, {"started": self.at("2026-12-09T10:00:03Z")}))

    def test_a_log_without_times_or_a_job_without_a_start_is_left_as_it_was(self):
        self.assertEqual(webapp.now_line({"now": "Ran: ls"}, True, {"started": 5e9}), "Ran: ls")
        self.assertEqual(webapp.now_line({"now": "Ran: ls", "now_at": 10.0}, True, {}), "Ran: ls")
        self.assertEqual(webapp.now_line({}, True, {"started": 5e9}), "")

    def test_the_page_gets_it_through_now_line(self):
        src = Path(webapp.__file__).read_text()
        self.assertIn('"now": now_line(live, live_run, job)', src)
        self.assertNotIn('"now": live.get("now")', src)


class TheRunsLastSeconds(unittest.TestCase):
    """As a run ends, the line says "Finishing…" until the answer lands, never the run's own last step again (the
    loose end of 2026-12-09: the job's line is empty for about 3 s after its checks, the run not yet marked ended)."""

    def test_done_and_not_yet_ended_says_finishing(self):
        self.assertEqual(webapp.job_line({"what": "", "done": True}, True), "Finishing…")

    def test_what_the_job_says_is_shown_as_it_is(self):
        self.assertEqual(webapp.job_line({"what": "Thinking…"}, True), "Thinking…")
        self.assertEqual(webapp.job_line({"what": "Gemini reviews…", "done": True}, True), "Gemini reviews…")

    def test_a_run_that_hasnt_said_anything_yet_is_left_to_now_line(self):
        self.assertEqual(webapp.job_line({}, True), "")
        self.assertEqual(webapp.job_line({"what": ""}, True), "")
        self.assertEqual(webapp.job_line(None, True), "")

    def test_a_chat_that_isnt_running_gets_nothing(self):
        self.assertEqual(webapp.job_line({"what": "", "done": True}, False), "")

    def test_the_job_writes_done_with_an_empty_line_and_a_fresh_clock(self):
        import time
        import agent
        with tempfile.TemporaryDirectory() as d:
            out = agent.Out(log_path=str(Path(d) / "x.log"))
            out.working("Checking the report…")
            out.since = 5.0
            out.meta["stream"] = "Writing · 2k tokens"
            before = time.time()
            out.finished()
            st = json.loads((Path(d) / "x.status").read_text())
            self.assertEqual((st["what"], st["done"], st.get("stream")), ("", True, None))
            self.assertGreaterEqual(st["since"], before)  # "Finishing…" counts from here
            self.assertEqual(webapp.job_line(st, True), "Finishing…")
            out.working("Gemini reviews Claude's work…")  # a review after it: its own line, no "done" left over
            st = json.loads((Path(d) / "x.status").read_text())
            self.assertEqual(webapp.job_line(st, True), "Gemini reviews Claude's work…")
            self.assertNotIn("done", st)
            out.log.file.close()

    def test_the_moment_between_the_jobs_file_ending_and_the_chat_knowing(self):  # said "Working" for 0.35 s
        view, done = {"kind": "ai", "chat": "c1"}, {"status": "done", "ended": 5.0, "chat": "c1"}
        self.assertEqual(webapp.end_line(view, done, "running", False, {}), "Finishing…")
        self.assertEqual(webapp.end_line(view, {**done, "chat": "other"}, "running", False, {}), "")  # the lane's next chat
        self.assertEqual(webapp.end_line(view, {"status": "running", "chat": "c1"}, "running", False, {}), "")
        self.assertEqual(webapp.end_line(view, done, "done", False, {}), "")            # ended and known: no line at all
        self.assertEqual(webapp.end_line({"kind": "app", "chat": "c1"}, done, "running", False, {}), "")  # a Claude app chat
        self.assertEqual(webapp.end_line(view, {}, "running", True, {"what": "Thinking…"}), "Thinking…")
        self.assertEqual(webapp.end_line(view, {}, "running", True, {"what": "", "done": True}), "Finishing…")
        self.assertEqual(webapp.end_line(view, {}, "running", True, {}), "")           # a run's first second: now_line's

    def test_the_page_the_list_and_the_stamp_all_use_it(self):
        src = Path(webapp.__file__).read_text()
        self.assertIn('"activity": end_line(view, job, state, live_run, status)', src)
        self.assertIn("job_line(ai.job_status(ai.job_folder(v)), True)", src)
        self.assertEqual(src.count("end_line(view, job, state, live_run, status)"), 2)  # the payload and its stamp
        page = (Path(webapp.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("if (c.activity) return c.activity;\n  if (c.now)", page)  # the job's line wins over the last step


if __name__ == "__main__":
    unittest.main()
