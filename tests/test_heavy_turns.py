"""Heavy Mac work takes turns across every chat (peers.HEAVY, 2026-12-02: one chat ran an iPhone simulator suite and a
Gradle build at once beside an idle emulator, and another chat's timing tests failed at a Mac load of 355 on 18
cores). CASES.md: "Heavy Mac work takes turns"."""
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
import peers  # noqa: E402


class Fixture(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        (self.runs / "chats").mkdir()
        self.proj = Path(tempfile.mkdtemp())
        self.other = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)})
        self.env.start()
        self.quiet = os.environ.pop("AI_QUIET", None)
        self.slots = mock.patch.object(peers, "HEAVY_SLOTS", 2)
        self.slots.start()

    def tearDown(self):
        self.slots.stop()
        self.env.stop()
        if self.quiet is not None:
            os.environ["AI_QUIET"] = self.quiet

    def take(self, key, step, want=None):
        return peers.try_take(want or [peers.HEAVY], key, key.title(), key, step)


class WhichStepsAreHeavy(Fixture):
    def test_gradle_and_xcode_builds_and_tests(self):
        g = "gradle:" + str(self.proj.resolve())
        H = peers.HEAVY
        for c in ("./gradlew assembleDebug", "./gradlew :mobile:testDebugUnitTest --rerun", "time ./gradlew build",
                  "nice -n 15 ./gradlew --offline --max-workers=1 lint", "zsh -lc './gradlew assembleDebug'",
                  "./gradlew --console plain assembleDebug"):
            self.assertEqual(peers.needs(c, self.proj), [g, H], c)
        for c in ("xcodebuild -project A.xcodeproj -scheme A -destination 'platform=iOS Simulator,name=iPhone 18' test",
                  "xcodebuild build -scheme A", "xcrun xcodebuild test -scheme A",
                  "/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test-without-building -scheme A",
                  "cd ios && xcodebuild -scheme A build-for-testing | tail -5",
                  # (the reviews 2026-12-02: each of these slipped through)
                  "xcodebuild test -scheme A -destination 'platform=iOS Simulator,name=iPhone 16' -showBuildTimingSummary",
                  "xcrun -sdk iphonesimulator xcodebuild test -scheme A", "xcrun --sdk iphonesimulator xcodebuild build",
                  "arch -arm64 xcodebuild test -scheme A", 'bash -lc "xcodebuild test -scheme A"',
                  "xcodebuild -scheme A", "xcodebuild clean build -scheme A"):
            self.assertEqual(peers.needs(c, self.proj), [H], c)

    def test_light_calls_take_no_heavy_turn(self):
        g = "gradle:" + str(self.proj.resolve())
        for c in ("./gradlew --stop", "./gradlew --version", "./gradlew -q --version", "./gradlew", "./gradlew tasks",
                  "./gradlew :app:dependencies", "./gradlew help --task assemble"):
            self.assertEqual(peers.needs(c, self.proj), [g], c)
        for c in ("./gradlew :app:dependencies --configuration releaseRuntimeClasspath", "./gradlew wrapper --gradle-version 8.10",
                  "./gradlew dependencyInsight --dependency okhttp"):
            self.assertEqual(peers.needs(c, self.proj), [g], c)
        for c in ("xcrun -f xcodebuild", "xcrun -find xcodebuild", "xcrun --find xcodebuild",
                  "xcodebuild -list", "xcodebuild -showsdks", "xcodebuild -version", "xcodebuild -showBuildSettings -scheme A",
                  "xcodebuild -h", "xcodebuild clean -scheme A", "xcodebuild -resolvePackageDependencies",
                  "command -v xcodebuild", "command -v gradle && echo ok", "if command -V xcodebuild >/dev/null; then :; fi",
                  "xcrun simctl list devices booted", "swift --version", "npm test", "git status"):
            self.assertEqual(peers.needs(c, self.proj), [], c)

    def test_a_scripts_own_arguments_are_never_read_as_dash_c(self):
        # bash build.sh -scheme A: -scheme has a "c" in it, and was taken for bash's -c (the second reviews 2026-12-02)
        (self.proj / "scripts").mkdir()
        (self.proj / "scripts" / "inst.sh").write_text("adb -s DEV install -r app.apk\n")
        (self.proj / "scripts" / "ui.sh").write_text("xcodebuild -scheme A test\n")
        for c in ("bash scripts/inst.sh -config debug", "bash scripts/inst.sh -clean", "sh scripts/inst.sh -ci"):
            self.assertEqual(peers.needs(c, self.proj), ["device:DEV"], c)
        self.assertEqual(peers.needs("bash scripts/ui.sh -scheme Alarmy", self.proj), [peers.HEAVY])
        self.assertEqual(peers.needs('bash -euc "xcodebuild test -scheme A"', self.proj), [peers.HEAVY])
        self.assertEqual(peers.needs("arch -arm64 bash -lc './gradlew assembleDebug'", self.proj),
                         ["gradle:" + str(self.proj.resolve()), peers.HEAVY])

    def test_a_here_documents_text_is_not_run(self):
        # writing a script (or feeding python) that names xcodebuild or adb runs neither: a shell fed one runs it
        self.assertEqual(peers.needs("cat > /tmp/b.sh <<'E'\nxcodebuild -scheme A test\nadb install x.apk\nE\nchmod +x /tmp/b.sh",
                                     self.proj), [])
        self.assertEqual(peers.needs("python3 - <<'EOF'\nprint('xcodebuild test')\nEOF\nadb -s DEV install a.apk", self.proj),
                         ["device:DEV"])
        self.assertEqual(peers.needs("cat <<-EOF > f\n\tadb -s DEV install a\n\tEOF\necho hi", self.proj), [])
        self.assertEqual(peers.needs("bash <<'E'\nxcodebuild -scheme A test\nE", self.proj), [peers.HEAVY])
        self.assertEqual(peers.needs("bash -s <<E\nadb -s DEV install x\nE", self.proj), ["device:DEV"])
        self.assertEqual(peers.needs('grep x <<< "abc"\nadb -s DEV install a.apk\nabc', self.proj), ["device:DEV"])

    def test_shell_options_with_values_still_find_dash_c(self):
        # bash -o pipefail -c '…' lost its turns in a fix of the second reviews (the third reviews 2026-12-02)
        dev = "device:DEV"
        for c in ("bash -o pipefail -c 'adb -s DEV install app.apk'", "bash -euo pipefail -c 'adb -s DEV install a'",
                  "bash -O extglob -c 'adb -s DEV shell input tap 1 2'", "bash +o pipefail -c 'adb -s DEV install x'",
                  "bash --rcfile x -c 'adb -s DEV install x'", "bash -e -c 'adb -s DEV install x'"):
            self.assertEqual(peers.needs(c, self.proj), [dev], c)
        self.assertEqual(peers.needs("arch -d FOO xcodebuild build -scheme A", self.proj), [peers.HEAVY])

    def test_a_script_that_runs_xcodebuild(self):
        (self.proj / "scripts").mkdir()
        (self.proj / "scripts" / "ui.sh").write_text("#!/bin/sh\nset -e\nxcodebuild -scheme A test\n")
        self.assertEqual(peers.needs("./scripts/ui.sh", self.proj), [peers.HEAVY])
        self.assertEqual(peers.needs("bash scripts/ui.sh", self.proj), [peers.HEAVY])


class Slots(Fixture):
    def test_two_chats_at_once_the_third_waits(self):
        self.assertIsNone(self.take("alarmy", "a1"))
        self.assertIsNone(self.take("reddit", "r1"))
        busy = self.take("glassy", "g1")
        self.assertEqual(busy["owner"], "alarmy")  # the one that has held its slot longest
        self.assertTrue(busy["resource"].startswith("heavy:"))
        self.assertFalse(busy.get("own"))
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertIn("glassy", table["_waiters"][peers.HEAVY])
        peers.step_done("reddit", "r1")
        self.assertIsNone(self.take("glassy", "g1"))  # the slot it freed
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertNotIn("glassy", table["_waiters"].get(peers.HEAVY, {}))

    def test_one_per_chat_refused_at_once(self):
        self.assertIsNone(self.take("alarmy", "suite"))  # a background simulator suite
        busy = self.take("alarmy", "build")  # then a Gradle build of its own
        self.assertTrue(busy.get("own"))
        self.assertEqual(busy["owner"], "alarmy")
        said = peers.refused(busy, True, True)
        self.assertIn("this chat already has heavy Mac work running", said)
        self.assertNotIn("waited 15", said)
        began = time.time()
        got = asyncio.run(peers.take_turn([peers.HEAVY], "alarmy", "Alarmy", "Alarmy", "build", wait_max=5))
        self.assertTrue(got.get("own"))
        self.assertLess(time.time() - began, 1)  # no wait on itself
        self.assertIsNone(self.take("reddit", "r1"))  # the other slot is still free for another chat
        peers.step_done("alarmy", "suite")
        self.assertIsNone(self.take("alarmy", "build"))

    def test_the_same_step_again_keeps_its_slot(self):
        self.assertIsNone(self.take("alarmy", "s1"))
        self.assertIsNone(self.take("alarmy", "s1"))
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertEqual(len([k for k in table if k.startswith("heavy:")]), 1)

    def test_a_build_needs_its_project_turn_and_a_slot_all_or_nothing(self):
        g = "gradle:" + str(self.proj.resolve())
        self.assertIsNone(self.take("proj", "b1", [g, peers.HEAVY]))
        self.assertIsNone(self.take("reddit", "r1"))
        busy = self.take("proj~2", "b2", [g, peers.HEAVY])  # no slot left: waits, and holds no project turn
        self.assertTrue(busy["resource"].startswith("heavy:"))
        peers.step_done("reddit", "r1")
        busy = self.take("proj~2", "b2", [g, peers.HEAVY])  # a slot now, but the project's build turn is held
        self.assertEqual(busy["resource"], g)
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertFalse([k for k, e in table.items() if k.startswith("heavy:") and e.get("owner") == "proj~2"])
        self.assertIn("proj~2", table["_waiters"][g])  # waits for the build turn; keeps its place in the slot queue
        queued = table["_waiters"].get(peers.HEAVY, {}).get("proj~2")  # but isn't counted as ahead of chats that only
        self.assertLess(queued["seen"], time.time() - 10)              # want a slot meanwhile
        peers.step_done("proj", "b1")
        self.assertIsNone(self.take("proj~2", "b2", [g, peers.HEAVY]))

    def test_a_long_suite_keeps_its_slot_past_the_build_hold(self):
        self.assertIsNone(self.take("alarmy", "suite"))
        table = json.loads((self.runs / "turns.json").read_text())
        e = next(v for k, v in table.items() if k.startswith("heavy:"))
        self.assertGreater(e["until"] - time.time(), peers.GRADLE_HOLD + 60)  # a 45-min suite is still held

    def test_a_dead_or_ended_job_frees_its_slot(self):
        self.assertIsNone(peers.try_take([peers.HEAVY], "gone", "Old", "x", "s", pid=99999999))
        self.assertIsNone(self.take("reddit", "r1"))
        self.assertIsNone(self.take("glassy", "g1"))  # the dead job's slot
        peers.release_all("reddit")
        self.assertIsNone(self.take("alarmy", "a1"))

    def test_a_dead_job_of_the_same_lane_leaves_nothing_behind(self):
        # the Mac restarted (or the runner was killed) during a suite: release_all never ran (the xhigh review)
        self.assertIsNone(peers.try_take([peers.HEAVY], "alarmy", "Alarmy", "Alarmy", "old", pid=99999999))
        self.assertIsNone(self.take("alarmy", "new"))  # the lane's next job
        peers.step_done("alarmy", "new")
        self.assertIsNone(self.take("alarmy", "next"))  # not refused as "own" over the dead job's step
        peers.step_done("alarmy", "next")
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertFalse([k for k in table if k.startswith("heavy:")])

    def test_a_turn_from_before_the_mac_started_is_free(self):
        self.assertIsNone(self.take("alarmy", "a1"))
        self.assertIsNone(self.take("reddit", "r1"))
        with mock.patch.object(peers, "boot_time", return_value=time.time() + 305):  # the Mac restarted since; a new
            self.assertIsNone(self.take("glassy", "g1"))  # process may even have the old job's pid

    def test_a_freed_slot_goes_to_the_chat_that_waited_longest(self):
        self.take("alarmy", "a1")
        self.take("reddit", "r1")
        self.assertIsNotNone(self.take("glassy", "g1"))  # waiting since now
        time.sleep(0.05)
        peers.step_done("reddit", "r1")
        busy = self.take("newcomer", "n1")  # asks first, but glassy has waited longer
        self.assertIsNotNone(busy)
        self.assertFalse(busy.get("own"))
        self.assertIsNone(self.take("glassy", "g1"))
        self.assertIsNotNone(self.take("newcomer", "n1"))  # both slots held now
        peers.step_done("glassy", "g1")
        self.assertIsNone(self.take("newcomer", "n1"))

    def test_a_slot_waiter_never_locks_the_phones_owner_out(self):
        # the phone's owner between its steps; a chat that wants the phone and a slot waits for a slot (the second reviews)
        P = "device:PHONE1"
        self.assertIsNone(self.take("owner", "o1", [P]))
        peers.step_done("owner", "o1")  # its few minutes' hold
        self.take("alarmy", "a1")
        self.take("reddit", "r1")
        with mock.patch.object(peers, "HANDOVER", 0.0):
            self.assertIsNotNone(self.take("glassy", "g1", [P, peers.HEAVY]))  # no slot
            table = json.loads((self.runs / "turns.json").read_text())
            self.assertNotIn("glassy", table["_waiters"].get(P, {}))
            self.assertIsNone(self.take("owner", "o2", [P]))  # still its own phone

    def test_turned_down_only_because_others_queued_first_says_so(self):
        busy = {"resource": "heavy:1", "queued": True, "since": time.time()}
        why = peers.refused(busy, True, False)
        self.assertIn("other chats were waiting", why)
        self.assertNotIn("None", why)
        self.assertNotIn("message_other_chat", why)

    def test_a_waiter_kept_off_by_the_phone_keeps_its_place(self):
        # it had a slot ready but the phone was busy: a younger chat must not jump it (the third reviews 2026-12-02)
        P = "device:PHONE1"
        self.take("owner", "o1", [P])  # the phone's owner, mid-step
        self.take("alarmy", "a1")
        self.take("reddit", "r1")
        self.assertIsNotNone(self.take("x", "x1", [P, peers.HEAVY]))  # queued first
        time.sleep(0.05)
        self.assertIsNotNone(self.take("y", "y1"))  # queued second
        peers.step_done("alarmy", "a1")  # a slot frees
        self.assertEqual(self.take("x", "x1", [P, peers.HEAVY])["resource"], P)  # its slot is ready, the phone isn't
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertIn("x", table["_waiters"][peers.HEAVY])  # still in the slot queue, with its first place
        self.assertIsNone(self.take("y", "y1"))  # not counted as ahead while the phone holds it up
        peers.release_all("owner")  # the owner's job ends: the phone is free
        peers.step_done("y", "y1")
        self.assertIsNone(self.take("x", "x1", [P, peers.HEAVY]))

    def test_giving_up_or_being_stopped_leaves_the_queue(self):
        self.take("alarmy", "a1")
        self.take("reddit", "r1")
        asyncio.run(peers.take_turn([peers.HEAVY], "glassy", "Glassy", "Glassy", "g1", wait_max=0.1))
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertNotIn("glassy", table["_waiters"].get(peers.HEAVY, {}))
        flags = iter([False, True])
        asyncio.run(peers.take_turn([peers.HEAVY], "glassy", "Glassy", "Glassy", "g2", wait_max=60,
                                    cancelled=lambda: next(flags, True)))
        table = json.loads((self.runs / "turns.json").read_text())
        self.assertNotIn("glassy", table["_waiters"].get(peers.HEAVY, {}))
        with mock.patch.object(peers, "HEAVY_SLOTS", 1):
            self.assertIn("ai lets 1 chat run", peers.refused({"queued": True}, True, False))

    def test_a_quiet_waiter_holds_nobody_up(self):
        self.take("alarmy", "a1")
        self.take("reddit", "r1")
        self.take("glassy", "g1")
        peers.step_done("reddit", "r1")
        with mock.patch.object(peers.time, "time", return_value=time.time() + 11):  # glassy gave up (no poll for 11 s)
            self.assertIsNone(self.take("newcomer", "n1"))

    def test_waiting_says_heavy_work_and_gives_up_with_why(self):
        self.take("alarmy", "a1")
        self.take("reddit", "r1")
        said = []
        busy = asyncio.run(peers.take_turn([peers.HEAVY], "glassy", "Glassy", "Glassy", "g1", on_wait=said.append,
                                           wait_max=0.1))
        self.assertIn("heavy-work turn", said[0])
        why = peers.refused(busy, True, False)
        self.assertIn("ai lets 2 chats run heavy work at a time", why)
        self.assertIn("its heavy step is still running", why)
        self.assertIn("waited 15 minutes", why)
        with mock.patch.object(peers, "HEAVY_SLOTS", 1), mock.patch.object(peers, "WAIT_MAX", 25):  # the real run's wording
            why = peers.refused(busy, True, False)
        self.assertIn("ai lets 1 chat run heavy work", why)
        self.assertIn("waited 25 seconds", why)

    def test_chatgpt_and_gemini_get_one_full_stop(self):
        import codex_agent
        self.assertIn("{why.rstrip('.')}. Choose another way.", inspect.getsource(codex_agent))


class Wiring(unittest.TestCase):
    def test_both_engines_go_through_take_turn_and_refused(self):
        import agent
        import codex_agent
        for src in (inspect.getsource(agent), inspect.getsource(codex_agent)):
            self.assertIn("peers.needs(", src)
            self.assertIn("busy = await peers.take_turn(", src)
            self.assertIn("peers.refused(busy", src)

    @unittest.skipUnless(sys.platform == "darwin", "macOS pgrep")
    def test_the_rules_pgrep_finds_a_full_path_adb_and_no_chat(self):
        import re
        import subprocess
        import agent
        pattern = re.search(r"pgrep -lf '([^']+)'", agent.DEVICE_RULES.format(name="Rohit")).group(1)
        adb = Path(tempfile.mkdtemp()) / "platform-tools" / "adb"  # an adb run by its full path, as bin/adb runs it
        p = subprocess.Popen(["bash", "-c", f"exec -a {adb} /usr/bin/yes -s emulator-5977 shell"],
                             stdout=subprocess.DEVNULL)
        q = subprocess.Popen(["/bin/sleep", "30", "Rohit's devices: adb -s emulator-5977, online"])  # a chat's prompt
        try:
            time.sleep(0.3)
            out = subprocess.run(["pgrep", "-lf", pattern.replace("NNNN", "5977")], capture_output=True, text=True).stdout
            self.assertIn(str(p.pid), out)
            self.assertNotIn(str(q.pid), out)
        finally:
            p.kill()
            q.kill()

    def test_the_rules_tell_every_chat(self):
        import agent
        rules = agent.DEVICE_RULES.format(name="Rohit")
        self.assertIn("Heavy Mac work", rules)
        self.assertIn("one per chat", rules)
        self.assertIn("idle for 30 minutes", rules)
        self.assertNotIn("(`pgrep -fl emulator-NNNN`)", rules)  # matched every chat whose prompt names the emulator
        self.assertIn("pgrep -lf '^([^ ]*/)?adb .*emulator-NNNN'", rules)


if __name__ == "__main__":
    unittest.main()
