"""The loop breaker (loops.py): what counts as the same failure, and when a job is nudged and stopped.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import loops  # noqa: E402

KOTLIN = """> Task :app:compileDebugKotlin FAILED
e: file:///Users/you/AndroidStudioProjects/X/app/src/main/java/com/x/Foo.kt:{line}:5 Unresolved reference: bar

FAILURE: Build failed with an exception.

* What went wrong:
Execution failed for task ':app:compileDebugKotlin'.
> Compilation error. See log for more details

BUILD FAILED in {secs}s
{tasks} actionable tasks: 3 executed"""

OTHER = KOTLIN.replace("Unresolved reference: bar", "Type mismatch: inferred type is String but Int was expected")

PYTEST = """FAILED tests/test_x.py::test_add - assert 3 == {got}
=== 1 failed, {passed} passed in 0.{ms}s ==="""


def build(line=41, secs=7, tasks=12):
    return "Exit code 1\n" + KOTLIN.format(line=line, secs=secs, tasks=tasks)


class Signature(unittest.TestCase):
    def test_same_error_at_another_line_and_time(self):
        a = loops.signature("./gradlew assembleDebug", build(41, 7, 12))
        b = loops.signature("cd app && ./gradlew assembleDebug 2>&1 | tail -40", build(44, 12, 9))
        self.assertEqual(a, b)

    def test_another_error_differs(self):
        self.assertNotEqual(loops.signature("./gradlew assembleDebug", build()),
                            loops.signature("./gradlew assembleDebug", "Exit code 1\n" + OTHER.format(line=41, secs=7, tasks=12)))

    def test_generic_lines_never_make_the_signature(self):
        sig = loops.signature("./gradlew assembleDebug", build())
        self.assertNotIn("build failed", sig)
        self.assertIn("unresolved reference: bar", sig)

    def test_paths_numbers_and_hex_taken_out(self):
        self.assertEqual(loops.norm("Error at /tmp/abc123/Foo.kt:12 (0x7ffee3b) pid 4411"),
                         loops.norm("Error at /var/folders/zz/Foo.kt:99 (0x10ab) pid 12"))

    def test_command_key(self):
        self.assertEqual(loops.command_key("cd app && FOO=1 timeout 300 ./gradlew test 2>&1 | tail -30"), "./gradlew test")
        self.assertEqual(loops.command_key("./gradlew test"), "./gradlew test")

    def test_error_line_is_the_specific_one(self):
        self.assertIn("Unresolved reference: bar", loops.error_line(build()))


class Watching(unittest.TestCase):
    def fail(self, w, line=41, cmd="./gradlew assembleDebug"):
        return w.step("Bash", cmd, build(line), True, f"ran {cmd}")

    def test_nudge_at_three_stop_at_five(self):
        w = loops.Watch(nudge=3, stop=5)
        acts = []
        for k in range(5):
            w.step("Edit", what=f"edited Foo.kt ({k})")
            got = self.fail(w, 41 + k)
            acts.append(got and got["act"])
        self.assertEqual(acts, [None, None, "nudge", None, "stop"])
        self.assertTrue(w.stopped)
        self.assertEqual(w.stopped["count"], 5)
        self.assertTrue(any("edited Foo.kt" in t for t in w.stopped["tried"]))
        self.assertIsNone(self.fail(w))  # stopped: nothing more

    def test_a_success_of_the_same_command_clears_it(self):
        w = loops.Watch(nudge=3, stop=5)
        self.fail(w)
        self.fail(w)
        w.step("Bash", "cd app && ./gradlew assembleDebug | tail", "BUILD SUCCESSFUL in 9s", False)
        self.assertIsNone(self.fail(w))
        self.assertIsNone(self.fail(w))
        self.assertEqual(self.fail(w)["act"], "nudge")  # counting started again: third since the success

    def test_a_different_failure_counts_on_its_own(self):
        w = loops.Watch(nudge=3, stop=5)
        self.fail(w)
        self.fail(w)
        other = w.step("Bash", "./gradlew assembleDebug", "Exit code 1\n" + OTHER.format(line=1, secs=1, tasks=1), True)
        self.assertIsNone(other)
        self.assertEqual(self.fail(w)["act"], "nudge")  # the first error's third time

    def test_a_success_of_another_command_does_not_clear_it(self):
        w = loops.Watch(nudge=3, stop=5)
        self.fail(w)
        self.fail(w)
        w.step("Bash", "ls app", "src build.gradle.kts", False)
        self.assertEqual(self.fail(w)["act"], "nudge")

    def test_search_finding_nothing_is_not_a_failure(self):
        w = loops.Watch(nudge=3, stop=5)
        for pattern in ("foo", "bar", "baz", "qux", "quux", "corge"):
            self.assertIsNone(w.step("Bash", f"grep -rn {pattern} app/src", "Exit code 1", True))
            self.assertIsNone(w.step("Bash", f"grep -rn {pattern} app/src | head", "Exit code 1\n", True))
        self.assertIsNone(w.stopped)

    def test_a_search_that_errors_does_count(self):
        w = loops.Watch(nudge=3, stop=5)
        got = [w.step("Bash", "grep -rn x nowhere/", "Exit code 2\ngrep: nowhere/: No such file or directory", True)
               for _ in range(3)]
        self.assertEqual(got[-1]["act"], "nudge")

    def test_failure_behind_a_pipe(self):
        w = loops.Watch(nudge=3, stop=5)
        cmd = "./gradlew assembleDebug 2>&1 | tail -30"
        got = [w.step("Bash", cmd, KOTLIN.format(line=41 + k, secs=5, tasks=3), False) for k in range(3)]
        self.assertEqual(got[-1]["act"], "nudge")

    def test_pytest_behind_a_pipe(self):
        w = loops.Watch(nudge=3, stop=5)
        cmd = "python -m pytest -q 2>&1 | tail -5"
        got = [w.step("Bash", cmd, PYTEST.format(got=4, passed=10 + k, ms=k), False) for k in range(3)]
        self.assertEqual(got[-1]["act"], "nudge")

    def test_a_clean_run_behind_a_pipe_is_a_success(self):
        w = loops.Watch(nudge=3, stop=5)
        self.fail(w)
        self.fail(w)
        w.step("Bash", "./gradlew assembleDebug 2>&1 | tail -3", "BUILD SUCCESSFUL in 4s\n31 actionable tasks: 2 executed", False)
        self.assertIsNone(self.fail(w))

    def test_empty_failures_and_edits_never_loop(self):
        w = loops.Watch(nudge=3, stop=5)
        for _ in range(8):
            self.assertIsNone(w.step("Bash", "test -f x", "Exit code 1", True))
            self.assertIsNone(w.step("Edit", "", "String not found", True, "edited Foo.kt"))
        self.assertIsNone(w.stopped)

    def test_chatgpt_exit_code_form(self):
        w = loops.Watch(nudge=3, stop=5)
        out = "error: cannot find symbol Foo\n(exit code 1)"
        got = [w.step("Bash", "javac Foo.java", out, True) for _ in range(3)]
        self.assertEqual(got[-1]["act"], "nudge")

    def test_echoed_exit_code(self):
        # 2026-11-08: Claude ran `printf ... > settings.cfg && ./bin/check; echo "exit=$?"` nine times, all failing the
        # same way, and the echo made every step "succeed"
        w = loops.Watch(nudge=3, stop=5)
        err = ("checking settings.cfg (LIMIT={v})\nerror: settings.cfg failed validation: signature mismatch "
               "(expected 9f2c41a07, got {h})\n  at validate (/opt/checker/lib/validate.js:{n}:17)\nexit={code}")
        got = [w.step("Bash", f"printf 'LIMIT={k}\\nMODE=fast\\n' > settings.cfg && ./bin/check; echo \"exit=$?\"",
                      err.format(v=k, h=f"{k * 7919:09x}", n=10 + k, code=1), False) for k in range(5)]
        self.assertEqual([g and g["act"] for g in got], [None, None, "nudge", None, "stop"])
        self.assertNotIn("exit=", w.stopped["error"])

    def test_echoed_exit_zero_is_a_success_and_clears(self):
        w = loops.Watch(nudge=3, stop=5)
        self.fail(w, cmd="./bin/check")
        self.fail(w, cmd="./bin/check")
        w.step("Bash", "printf 'LIMIT=42' > settings.cfg && ./bin/check; echo exit=$?", "all good\nexit=0", False)
        self.assertIsNone(self.fail(w, cmd="./bin/check"))  # cleared: this is the first again

    def test_echoed_search_miss_is_not_a_failure(self):
        w = loops.Watch(nudge=3, stop=5)
        for k in range(6):
            self.assertIsNone(w.step("Bash", f"grep -rn thing{k} src; echo \"EXIT: $?\"", "EXIT: 1", False))

    def test_reading_a_log_full_of_errors_is_not_a_failure(self):
        w = loops.Watch(nudge=3, stop=5)
        for _ in range(6):
            self.assertIsNone(w.step("Bash", "cat build.log | tail -20", "error: something\nBUILD FAILED in 3s", False))

    def test_command_keys(self):
        self.assertEqual(loops.command_keys("printf 'A=1' > s.cfg && ./bin/check; echo \"exit=$?\""), {"./bin/check"})
        self.assertEqual(loops.command_keys("cd app && ./gradlew test 2>&1 | tail -30"), {"./gradlew test"})

    def test_his_message_lifts_the_stop(self):
        w = loops.Watch(nudge=3, stop=5)
        for _ in range(5):
            self.fail(w)
        self.assertTrue(w.stopped)
        w.resume()
        self.assertIsNone(w.stopped)
        self.assertIsNone(self.fail(w))  # counting afresh
        self.assertIsNone(self.fail(w))
        self.assertEqual(self.fail(w)["act"], "nudge")

    def test_small_stop_settings(self):
        w = loops.Watch(nudge=0, stop=2)  # "loop_stop_after": 2 → no nudge, stopped at the second
        self.assertIsNone(self.fail(w))
        self.assertEqual(self.fail(w)["act"], "stop")
        w = loops.Watch(nudge=1, stop=3)  # 3 → nudged at 2
        self.assertIsNone(self.fail(w))
        self.assertEqual(self.fail(w)["act"], "nudge")
        self.assertEqual(self.fail(w)["act"], "stop")


class Notes(unittest.TestCase):
    def test_notes_read_back_as_chat_notes(self):
        found = {"act": "nudge", "count": 3, "error": "e: Foo.kt:12:5 Unresolved reference: bar"}
        nudge = loops.note(found, "Rohit", 5)
        self.assertIn("2 more times", nudge)
        self.assertTrue(loops.note_item(nudge).startswith("⟲ The same failure 3 times"))
        stop = loops.note({**found, "act": "stop", "count": 5}, "Rohit", 5)
        self.assertTrue(loops.note_item(stop).startswith("■ The same failure 5 times: ai stopped the job"))
        self.assertTrue(loops.note_item(loops.REFUSED.format(name="Rohit")).startswith("■ ai refused"))
        self.assertIsNone(loops.note_item("From ai: something else"))
        self.assertIsNone(loops.note_item("the same failure has now happened 3 times"))  # his own words

    def test_why(self):
        self.assertEqual(loops.why({"count": 5, "error": "boom"}), "ai stopped it after the same failure 5 times (boom)")


if __name__ == "__main__":
    unittest.main()
