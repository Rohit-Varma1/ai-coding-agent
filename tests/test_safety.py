"""Offline checks of ai's safety and bookkeeping rules: no API calls, no devices, only throwaway git repos.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)

Started 2026-11-07, after a helper added to blocks.py shadowed another and crashed the path guard for a few minutes:
every rule here broke once, or was found broken by a review, before it had a test."""

import json
import time
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import blocks  # noqa: E402
import codex_agent  # noqa: E402
import honesty  # noqa: E402
import team  # noqa: E402
import undo  # noqa: E402

PROJECT = str(Path.home() / "AndroidStudioProjects" / "GestureControl")


def repo() -> tuple[Path, callable]:
    root = Path(tempfile.mkdtemp())
    g = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, check=True).stdout
    g("init", "-q")
    (root / "a.txt").write_text("one\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return root, g


class Blocks(unittest.TestCase):
    def setUp(self):
        self.old = os.environ.get("AI_PROJECT")
        os.environ["AI_PROJECT"] = PROJECT

    def tearDown(self):
        if self.old is None:
            os.environ.pop("AI_PROJECT", None)
        else:
            os.environ["AI_PROJECT"] = self.old

    def test_always_refused(self):
        for c in ("adb shell am force-stop com.x", "adb shell monkey -p com.x 1", "adb uninstall com.x", "adb shell pm clear com.x",
                  "adb reboot", "adb kill-server"):
            self.assertTrue(blocks.reason_blocked(c), c)

    def test_path_guard(self):
        self.assertTrue(blocks.reason_blocked("rm -rf ~/Documents"))
        self.assertTrue(blocks.reason_blocked("mv ~/AndroidStudioProjects/Clipboard /tmp/x"))
        for c in ("rm -rf app/build", "rm -rf /tmp/x", "touch /tmp/x && echo ok", "ls -la", "mv a.txt b.txt"):
            self.assertIsNone(blocks.reason_blocked(c), c)

    def test_no_project_is_never_root_or_home(self):
        os.environ.pop("AI_PROJECT", None)
        here = os.getcwd()
        try:
            for d in ("/", str(Path.home())):
                os.chdir(d)
                self.assertEqual(blocks.project_folder(), blocks.NO_PROJECT, d)
                self.assertTrue(blocks.reason_blocked("rm -rf ~/Documents"), d)
        finally:
            os.chdir(here)

    def test_only_reads(self):
        self.assertTrue(blocks.only_reads("ls -la"))
        self.assertFalse(blocks.only_reads("rm x"))

    def test_waits_for_input(self):
        refused = ["sh", "bash", "bash -i", "bash -s", "zsh -l", "adb shell", "adb -s 100.64.0.10:5555 shell", "adb shell sh",
                   "adb shell su", "python3", "python3 -i x.py", "node", "sqlite3 db.sqlite", "ssh host", "docker exec -it c sh",
                   "tmux", "xargs rm", "FOO=1 bash", "sudo -i", "env bash", "ls; sh", "cd app && python3", "less file"]
        allowed = ["bash script.sh", "bash -c 'ls'", "sh -lc 'echo hi'", "adb shell am start -n x/y", "adb shell getprop",
                   "python3 x.py", "python3 -c 'print(1)'", "python3 - <<'PY'\nprint(1)\nPY", "node app.js",
                   "sqlite3 db.sqlite 'select 1'", "ssh host ls", "find . | xargs grep x", "echo cmd | sh", "cat a | python3",
                   "./gradlew assembleDebug && adb install -r app.apk", "sudo ls", "git status", "sh < script.sh",
                   "python3 -m http.server 8000", "npm run dev", "tail -f log.txt", "adb logcat -d | grep x",
                   "command -v node", "pwd; command -v node; ls", "command -V python3", "command -v codexbar"]
        refused += ["command node", "command bash"]
        for c in refused:
            self.assertTrue(blocks.interactive_reason(c), c)
        for c in allowed:
            self.assertIsNone(blocks.interactive_reason(c), c)


class Honesty(unittest.TestCase):
    def test_verdict_never_ticks_an_unreadable_no(self):
        self.assertEqual(honesty._verdict('{"supported": true, "flags": []}'), {"supported": True, "flags": []})
        for bad in ('{"supported": false, "flags": []}', '{"supported": false, "problems": [{"claim": "x"}]}',
                    '{"supported": true, "flags": [{"text": "x"}]}', "nope"):
            self.assertIn("error", honesty._verdict(bad), bad)
        self.assertEqual(honesty._verdict('{"supported": false, "flags": ["installed it"]}')["flags"][0]["claim"], "installed it")

    def test_merge(self):
        m = honesty.merge([{"claim": "Installed it on your phone.", "why": ""}],
                          [{"claim": "installed it on your phone", "why": ""}, {"claim": "Tested on the emulator", "why": ""}], "GPT")
        self.assertEqual([f["by"] for f in m], ["both", "GPT"])


class Undo(unittest.TestCase):
    def test_restore_keeps_committed_ignored_files_and_odd_names(self):
        root, g = repo()
        (root / "gradle").mkdir()
        (root / "gradle/wrapper.jar").write_bytes(b"JAR1")
        g("add", "-f", "gradle/wrapper.jar")
        g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "jar")
        (root / ".gitignore").write_text("*.jar\n")
        (root / "untracked-before.txt").write_text("there all along\n")
        snap = undo.snapshot(root, "before job")
        (root / "gradle/wrapper.jar").write_bytes(b"JAR2")
        (root / "café notes.txt").write_text("made by the job\n")
        (root / "a.txt").write_text("two\n")
        r = undo.restore(root, snap)
        self.assertEqual((root / "gradle/wrapper.jar").read_bytes(), b"JAR1")
        self.assertFalse((root / "café notes.txt").exists())
        self.assertTrue((root / "untracked-before.txt").exists())
        self.assertEqual((root / "a.txt").read_text(), "one\n")
        self.assertNotIn("untracked-before.txt", r["restored"])
        undo.restore(root, r["redo"])
        self.assertEqual((root / "gradle/wrapper.jar").read_bytes(), b"JAR2")
        self.assertTrue((root / "café notes.txt").exists())

    def test_newly_ignored_folder_leaves_snapshots(self):
        root, g = repo()
        (root / "work").mkdir()
        (root / "work/d.png").write_text("draft\n")
        undo.snapshot(root, "kept index has it")
        (root / ".git/info/exclude").write_text("work/\n")
        tree = undo._tree(*undo._where(root))
        self.assertEqual(g("ls-tree", "-r", "--name-only", tree, "--", "work").strip(), "")


class Stop(unittest.TestCase):
    def test_ai_stop_reaches_the_agent_once(self):
        """ai stop signals the job's whole group; the job must not pass the same Ctrl+C on again."""
        here = Path(tempfile.mkdtemp())
        counter = here / "count.py"
        counter.write_text("import signal, sys, time\nn = 0\ndef on(s, f):\n    global n\n    n += 1\n"
                           "signal.signal(signal.SIGINT, on)\nprint('ready', flush=True)\ntime.sleep(1.5)\n"
                           "open(sys.argv[1], 'w').write(str(n))\n")
        job = here / "job.py"
        job.write_text(f"import signal, subprocess, sys\nsys.path.insert(0, {str(Path(__file__).resolve().parent.parent)!r})\n"
                       "import ai\n"
                       f"child = subprocess.Popen([sys.executable, {str(counter)!r}, {str(here / 'n')!r}], stdout=subprocess.PIPE)\n"
                       "child.stdout.readline()\nsignal.signal(signal.SIGINT, ai.stop_passer(child))\n"
                       "print('ready', flush=True)\nchild.wait()\n")
        proc = subprocess.Popen([sys.executable, str(job)], start_new_session=True, stdout=subprocess.PIPE, text=True)
        self.assertEqual(proc.stdout.readline().strip(), "ready")
        os.killpg(proc.pid, signal.SIGINT)  # what ai.stop does to a background job
        proc.wait(20)
        self.assertEqual((here / "n").read_text(), "1")


class MakeUrgent(unittest.TestCase):
    def test_bump_lines_are_taken_out_and_only_unanswered_messages_go_back(self):
        rest, nums = agent.take_bumps(["!bump 3", "hello", "!bump x", "!urgent now", "!bump 5"])
        self.assertEqual((rest, nums), (["hello", "!bump x", "!urgent now"], [3, 5]))
        self.assertEqual(agent.take_bumps(["!bump t:the oppo is"])[1], ["the oppo is"])
        mail = {"sent": {3: "the oppo is at 100.64.0.11:42733", 5: "done?"}, "answers": {5: {"kind": "answer"}}}
        note = agent.bump_note([3, 3, 5, 9], mail)
        self.assertIn("[#3] the oppo is at 100.64.0.11:42733", note)
        self.assertNotIn("#5", note)  # answered already
        self.assertNotIn("#9", note)  # not one of this job's
        self.assertEqual(agent.bump_note([5], mail), "")
        self.assertIn("[#3]", agent.bump_note(["the oppo   is at"], mail))  # by his words, before it had a number
        self.assertEqual(agent.bump_note(["nothing like it"], mail), "")
        self.assertTrue(note.rstrip().endswith("not Rohit refusing it.)"))  # ends as an urgent message does

    def test_the_window_shows_the_note_apart_from_his_words(self):
        import chats
        note = agent.bump_note([1], {"sent": {1: "What is 7 times 6?"}, "answers": {}})
        self.assertEqual(chats.split_bump("What is 7 times 6?\n" + note), ("What is 7 times 6?", "#1"))
        self.assertEqual(chats.split_bump("no note here"), ("no note here", None))
        self.assertEqual(chats.BUMP_RE.match(note).group(1), "#1")


class Cards(unittest.TestCase):
    """A question card never reaches Rohit without an explanation (2026-11-07: a bare "Done the four steps on the
    Oppo?" got through after three holds, because Claude wrote its explanation in its thinking)."""
    OPPO = "Tap Done on the card once you've run the four steps."
    WHY = ("The Oppo's dock look is hidden because its home screen reports a resting wallpaper value of 1.0 where the "
           "Pixel reports 0. I'm recording it now; once you open an app, the drawer, Recents and the shade, I can write "
           "the fix that learns each phone's value. I recommend doing it now while the recorder runs.")

    def test_the_oppo_card_is_held_however_often_it_is_retried(self):
        for held in range(8):
            self.assertTrue(agent.card_hold("Done the four steps on the Oppo?", self.OPPO, held), held)
        self.assertIn("end your turn without calling ask_rohit", agent.card_hold("Q?", self.OPPO, 2))

    def test_the_why_field_explains_it(self):
        self.assertIsNone(agent.card_hold("Ready for the fix?", self.OPPO, 0, self.WHY))
        self.assertIsNone(agent.card_hold("Ready for the fix?", "", 0, self.WHY))
        # its steps written as a list he can see: the why explains the rest
        self.assertIsNone(agent.card_hold("Done the four steps on the Oppo?", self.OPPO + "\n" + self.STEPS, 0, self.WHY))

    STEPS = "1. Open any app\n2. Open the drawer\n3. Open Recents\n4. Pull down the shade"

    def test_the_oppo_card_without_its_steps_shown_is_held_even_with_a_why(self):
        # (2026-11-07 the why let it through; the four steps were never listed)
        hold = agent.card_hold("Done the four steps on the Oppo?", self.OPPO, 0, self.WHY)
        self.assertIn("there's no numbered list of them he can follow", hold)

    def test_a_card_ai_asked_for_is_judged_by_the_answer_before_it(self):
        self.assertTrue(agent.card_hold("Start it?", agent.OFFER_NOTE, 0, ""))
        self.assertIsNone(agent.card_hold("Start it?", agent.OFFER_NOTE, 0, self.WHY))

    def test_an_unreadable_conversation_never_blocks(self):
        self.assertIsNone(agent.card_hold("Q?", None, 0))

    def test_the_card_shows_its_why(self):
        import chats
        card = chats.ask_card({"why": self.WHY, "question": "Done the steps?", "options": [
            {"label": "Done", "description": "I write the fix"}, {"label": "Later", "description": "Tell me when"}]})
        self.assertEqual(card["why"], self.WHY)


class CardSteps(unittest.TestCase):
    """A card that sends the user to steps comes after those steps, written where they can be seen."""
    # two example cards
    Q1 = "Which Demo Album do you keep, and are the Sampler and cleanup steps done?"
    WHY1 = ("All 3 albums are in the media library as byte-identical copies, originals untouched. Two leftovers: Sampler shows "
            "as 4 separate disc entries (step 1 in my message renames its disc folders so the media library merges them), "
            "and you now have two demo albums: the old 120 MB one and the new 480 MB one from the download, neither with "
            "progress. I'd keep the bigger new one (step 2 bins the old). Then Issues \u2192 Remove All in the media library.")
    A1 = [{"label": "Kept new, steps done", "description": "Ran steps 1-3 as written; I check Sampler is one album and one Demo Album is left."},
          {"label": "Kept old one\u2026", "description": "Type it; I give you the command to bin the new one instead."},
          {"label": "Later", "description": "Leave both as they are for now."}]
    SAID1 = ""  # nothing after its last check
    TURN1 = ("Copying the 3 with the same tested copy script the sync tool uses: it checks for identical audio, copies "
             "into a hidden name and renames at the end, and leaves the original copies untouched.\nAll 3 copied with no "
             "temp leftovers. The \"Various Artists\" download is a generically named folder, so checking what's inside.")
    Q2 = "Sampler steps done? And which Demo Album do you want?"
    WHY2 = ("The 3 albums are in the media library, but Sampler shows as 4 disc entries. Step 1 in my message (one Terminal "
            "line) renames its disc folders so it becomes one album; step 2 is Issues \u2192 Remove All in the media library. "
            "Then I check there's one Sampler with all 48 tracks. You also have two demo albums (old: 12 tracks, new: 10, "
            "both 3 h, no progress); ChatGPT says keep both until you choose, I'd keep one.")
    A2 = [{"label": "Done, keep both demo", "description": "Steps 1-2 done; I verify Sampler and leave both demo albums."},
          {"label": "Done, keep only new demo", "description": "Steps 1-2 done; I give you the line to bin the old 12-track one."}]
    TURN2 = ("Before giving you the steps, making sure the rename really makes the media library treat Sampler as one album. "
             "Checking its disc-folder rule in the code.")
    LISTED = ("Two steps for you:\n1. In Terminal on the MacBook Pro:\n```\ncd ~/DemoLibrary/albums/Sampler "
              "&& for d in \"Sampler [Disc \"*; do mv \"$d\" \"Disc ${d##*Disc }\"; done\n```\n2. In the media library, Issues "
              "\u2192 Remove All.")

    def hold(self, q, why, answers, said="", turn="", held=0):
        return agent.card_hold(q, said, held, why, agent.card_answers(answers), turn)

    def test_both_of_his_cards_are_held(self):
        self.assertIn("there's no numbered list of them he can follow", self.hold(self.Q1, self.WHY1, self.A1, self.SAID1, self.TURN1))
        self.assertIn("there's no numbered list of them he can follow", self.hold(self.Q2, self.WHY2, self.A2, "", self.TURN2))

    def test_the_hold_names_what_sent_him_to_steps_and_asks_for_a_numbered_list(self):
        hold = self.hold(self.Q2, self.WHY2, self.A2, "", self.TURN2)
        self.assertIn("\u00abStep 1 in my message\u00bb", hold)
        self.assertIn("numbered list", hold)
        self.assertIn("call ask_rohit again", hold)

    def test_held_twice_it_writes_the_steps_as_its_answer_and_ai_asks_the_card(self):
        hold = self.hold(self.Q2, self.WHY2, self.A2, "", self.TURN2, held=2)
        self.assertIn("end your turn without calling ask_rohit", hold)
        self.assertIn("numbered list", hold)

    def test_steps_written_right_before_the_card_let_it_through(self):
        self.assertIsNone(self.hold(self.Q2, self.WHY2, self.A2, self.LISTED, self.TURN2 + "\n" + self.LISTED))

    def test_steps_written_earlier_this_turn_before_a_last_check_count(self):
        self.assertIsNone(self.hold(self.Q1, self.WHY1, self.A1, "", self.LISTED + "\n" + self.TURN2))

    def test_steps_in_the_why_itself_count(self):
        why = self.WHY2 + " Step 1: run `mv \"Sampler [Disc 1]\" \"Disc 1\"` for each disc."
        self.assertIsNone(self.hold(self.Q2, why, self.A2, "", self.TURN2))

    def test_the_answers_alone_can_send_him_to_steps(self):
        why = "Sampler shows as 4 disc entries and two demo albums are in the library; I recommend keeping the new one now."
        self.assertTrue(self.hold("Which Demo Album do you keep?", why * 2, self.A1, "", self.TURN1))

    def test_cards_that_dont_send_him_to_steps_are_untouched(self):
        why = Cards.WHY
        for q, answers in [("Start it?", ["Start it", "Not now"]), ("Commit and release?", ["Release", "Later"]),
                           ("Run the tests now?", ["Run them", "Skip"]), ("Start step 2 (the database move)?", ["Go", "Wait"]),
                           ("Which step first?", ["The shade", "Recents"])]:
            self.assertIsNone(agent.card_hold(q, "", 0, why, agent.card_answers(answers), ""), q)

    def test_a_card_ai_asked_for_is_judged_with_the_answer_before_it(self):
        # held twice, it wrote the steps as its answer; ai's CARD_NOTE turn passes that answer in with the why
        self.assertIsNone(agent.card_hold(self.Q2, agent.OFFER_NOTE, 0, self.LISTED + "\n" + self.WHY2,
                                          agent.card_answers(self.A2), agent.OFFER_NOTE))

    def test_plain_labels_are_read_too(self):
        self.assertEqual(agent.card_answers(["Done", {"label": "Later", "description": "Tell me"}, 3]), "Done\nLater\tTell me\n3")

    def test_whole_turn_reads_past_its_steps(self):
        import json, tempfile, os
        rows = [{"type": "user", "message": {"content": "Yes, add all 5"}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": self.LISTED}]}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "Checked the rule."}]}}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(r) for r in rows))
        try:
            self.assertEqual(agent.text_before_card(f.name), "Checked the rule.")
            self.assertIn("1. In Terminal", agent.text_before_card(f.name, True))
            self.assertNotIn("Yes, add all 5", agent.text_before_card(f.name, True))
        finally:
            os.unlink(f.name)

    # a third example card: "the one Terminal line from my message"
    Q3 = "Old Demo Album binned, scan run and Issues removed?"
    WHY3 = ("I renamed Sampler's disc folders myself (library copy only), but the media library only fully merges them on a "
            "library scan, which needs your login. The guard also blocked me from binning the old Demo Album. On this "
            "Mac: 1) run the one Terminal line from my message to bin the old Demo Album, 2) in the media library, Settings "
            "\u2192 Libraries \u2192 Scan, 3) Issues \u2192 Remove All. Then I check there's one Sampler with all 48 tracks "
            "and only the new Demo Album.")
    A3 = [{"label": "Done, all 3", "description": "I check Sampler is one album with 48 tracks and one Demo Album is left."},
          {"label": "Stuck\u2026", "description": "Type which step and what you see."}]
    TURN3 = ("You've asked me to do it, so I'll try running both myself.\nThat worked. With your OK the guard let it "
             "through, and the 4 disc folders are now `Disc 1`\u2026`Disc 4`. Now moving the old 12-track Demo Album to "
             "the Bin.\nNot merged yet. The watcher is treating each rename as a disc entry that moved.")

    def test_his_third_card_is_held_though_its_why_numbers_the_steps(self):
        hold = agent.card_hold(self.Q3, "", 0, self.WHY3, agent.card_answers(self.A3), self.TURN3, self.WHY3)
        self.assertIn("\u00abline from my message\u00bb", hold)
        line = "\n```\nmv ~/DemoLibrary/albums/\"Demo Album - Various Artists\" ~/.Trash/\n```"
        self.assertIsNone(agent.card_hold(self.Q3, line, 0, self.WHY3, agent.card_answers(self.A3), self.TURN3 + line,
                                          self.WHY3))

    def test_a_numbered_list_inside_the_why_counts_for_a_card_that_asks_if_he_did_them(self):
        why = ("Sampler shows as 4 entries. On this Mac: 1) open the media library, Settings, Libraries, Scan; 2) open Issues "
               "and tap Remove All. Then I check it's one album with all 48 tracks, and I recommend doing it now while "
               "nothing else is scanning.")
        self.assertIsNone(agent.card_hold("Steps 1-2 done?", "", 0, why, "Done\nLater", "", why))

    def test_its_own_progress_or_offers_are_not_held(self):
        why = Cards.WHY
        for q in ["All steps are done and verified on the emulator. Release 0.3.81?",
                  "Step 3 is done: the server restarted. Continue to step 4?", "I did the first steps of the migration. Keep going?",
                  "I've done the steps from the plan; push and release?", "Shall I do these steps for you, or will you?",
                  "Do you want me to run those commands?", "Shall I follow your instructions as written?",
                  "Every step is complete; commit?", "Complete the remaining steps tonight?", "Keep the code below as is?",
                  "Is the line in the chart above right?", "As I said in my message, release now?"]:
            self.assertIsNone(agent.card_hold(q, "", 0, why, "Yes\nNo", "", why), q)
        self.assertIsNone(agent.card_hold("Did the reboot fix the stuck tile?", "", 0, why,
                                          "Done the reboot, fixed\nStill stuck", "", why))
        self.assertIsNone(agent.card_hold("Release now?", "", 0, why, "Do the steps for me\nLater", "", why))

    def test_more_ways_of_sending_him_to_steps(self):
        why = Cards.WHY
        for q in ["Have you done the steps?", "Follow the commands below?", "Ran the command I gave you?",
                  "Did you run the lines above?", "Once you've run the script below, does it show one album?"]:
            self.assertTrue(agent.card_hold(q, "", 0, why, "Yes\nNo", "", why), q)

    def test_more_ways_of_writing_steps(self):
        for shown in ["**1.** Open Settings", "\u2460 Open Settings", "1.Open Settings", "1 - Open settings",
                      "### Step 1\nOpen Settings", "    mv a b", "`ls -la`"]:
            self.assertIsNone(agent.card_hold("Have you done the steps?", shown, 0, Cards.WHY, "Yes\nNo", shown,
                                              Cards.WHY), shown)
        for not_steps in ["`agent.py`", "`Books/Harry Potter`", "see `CASES.md` for it"]:
            self.assertTrue(agent.card_hold("Have you done the steps?", not_steps, 0, Cards.WHY, "Yes\nNo", not_steps,
                                            Cards.WHY), not_steps)

    def test_ais_own_card_turn_after_two_holds_always_shows(self):
        # CARD_NOTE promised "It will show" and is asked once a job; a send-back may have replaced the steps answer
        kept = "Release build installed and compiled on your Pixel."
        self.assertIsNone(agent.card_hold(self.Q2, agent.OFFER_NOTE, 2, kept + "\n" + self.WHY2,
                                          agent.card_answers(self.A2), "", self.WHY2))
        self.assertIsNone(agent.card_hold(self.Q2, "", 2, kept + "\n" + self.WHY2, agent.card_answers(self.A2), "",
                                          self.WHY2, ai_turn=True))
        # before that, in such a turn, it is still judged
        self.assertTrue(agent.card_hold(self.Q2, agent.OFFER_NOTE, 0, kept + "\n" + self.WHY2,
                                        agent.card_answers(self.A2), "", self.WHY2))

    def test_whole_turn_counts_what_it_wrote_in_a_turn_ai_started(self):
        import json, tempfile, os
        rows = [{"type": "user", "message": {"content": agent.AI_CARD_NOTES[0] + " ..."}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": self.LISTED}]}}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(r) for r in rows))
        try:
            self.assertEqual(agent.text_before_card(f.name), agent.OFFER_NOTE)
            self.assertIn("1. In Terminal", agent.text_before_card(f.name, True))
        finally:
            os.unlink(f.name)

    def test_long_blank_runs_stay_fast(self):
        t = time.time()
        agent.card_hold("Have you done the steps?", "\n" * 8000 + "x", 0, Cards.WHY, "\n" * 8000, "\n" * 8000, Cards.WHY)
        self.assertLess(time.time() - t, 0.5)

    # the fourth gap (2026-12-05, Rohit: "Yes, fix it here"): a card asking him to act with no step wording at all
    WHY_BARE = ("I renamed the disc folders myself, but the library only merges them on a scan, which needs your "
                "login, and the guard blocked me from binning the old copy, so that one is yours. Then I check there's "
                "one album with all its tracks and only the new copy left; I recommend doing it now.")

    def test_a_done_answer_needs_the_steps_written_first(self):
        hold = agent.card_hold("Old copy binned and the scan run?", "", 0, self.WHY_BARE, "Done, both\nStuck\u2026", "",
                               self.WHY_BARE)
        self.assertIn("\u00abDone\u00bb", hold)
        listed = "1. Bin the old copy:\n```\nmv ~/Albums/\"Old Copy\" ~/.Trash/\n```\n2. In the media library, Settings, Scan."
        self.assertIsNone(agent.card_hold("Old copy binned and the scan run?", listed, 0, self.WHY_BARE,
                                          "Done, both\nStuck\u2026", listed, self.WHY_BARE))

    def test_done_that_isnt_about_steps_is_left_alone(self):
        for answers in ["Done for now\nMore ideas", "Done, thanks\nOne more", "Done, nothing else\nAnother change",
                        "Release it\nDone reviewing"]:
            self.assertIsNone(agent.card_hold("Anything else on this?", "", 0, Cards.WHY, answers, "", Cards.WHY), answers)

    def test_a_terminal_step_needs_the_command_itself(self):
        why = ("I renamed the folders, but the guard blocked me from binning the old copy. On this Mac: 1) bin the old "
               "copy in Terminal, 2) in the media library, Settings, Libraries, Scan, 3) Issues, Remove All. Then I check "
               "it's one album with all tracks and recommend doing it now.")
        q = "Old copy binned, scan run and Issues removed?"
        self.assertIn("Terminal", agent.card_hold(q, "", 0, why, "Done, all 3\nStuck\u2026", "", why))
        # Claude's real retry in the test run: the command itself in the why, after "run:"
        why2 = why.replace("bin the old copy in Terminal", 'in Terminal run: mv ~/Albums/"Old Copy" ~/.Trash/')
        self.assertIsNone(agent.card_hold(q, "", 0, why2, "Done, all 3\nStuck\u2026", "", why2))
        fenced = "```\nmv ~/Albums/\"Old Copy\" ~/.Trash/\n```"
        self.assertIsNone(agent.card_hold(q, fenced, 0, why, "Done, all 3\nStuck\u2026", fenced, why))

    def test_terminal_words_that_dont_ask_him_are_left_alone(self):
        for q, why in [("Does the printed test line look right?", "I ran the echo command. It printed one line. " * 6),
                       ("Should gift card balances be saved between command runs?", Cards.WHY),
                       ("Accept the test as done without the wait?", "I'll run the command again later in Terminal. " * 5)]:
            self.assertIsNone(agent.card_hold(q, "", 0, why, "Yes\nNo", "", why), q)

    LONG = (" Then I check it's one album with all its tracks, and I recommend doing it now while nothing else runs on "
            "the Mac at all, because a scan that overlaps another one can leave stale entries behind for a while.")

    def steps_hold(self, q, why, answers, turn=""):
        r = agent.card_hold(q, "", 0, why + self.LONG, agent.card_answers(answers), turn, why + self.LONG)
        return r if r and "to do steps" in r else None

    def test_the_medium_reviews_false_holds_go_through(self):
        for q, why, a in [
                ("Ready?", "I've run the new command in Terminal twice and it passes.", ["Yes", "No"]),
                ("Ready?", "I can run the command in Terminal again if you want more proof.", ["Yes", "No"]),
                ("Ready?", "Codex will run the script in Terminal after you pick.", ["Yes", "No"]),
                ("Want me to run the script in Terminal now?", "It resets the cache.", ["Run it", "Not now"]),
                ("Run the test in Terminal or the app?", "Both work.", ["Terminal", "App"]),
                ("Which task?", "Two choices.", [{"label": "Run the backup line in Terminal", "description": "x"},
                                                 {"label": "Skip", "description": "y"}]),
                ("Ready?", "Either works; I can paste the command into Terminal myself via the runner.", ["Yes", "No"]),
                ("Ready?", "He told me to run the new script line by line; I did and it passed.", ["Yes", "No"]),
                ("Ready?", "I'll stop and run the command in Terminal later.", ["Yes", "No"]),
                ("Are you done with the phone?", "I need the Pixel for the install.", ["Done, go ahead", "Still using it"]),
                ("Finished looking at the drafts?", "Drafts at http://x/y.", ["Done", "Still looking"]),
                ("Happy with the drafts?", "Drafts at http://x/y.", [{"label": "Done", "description": "Ship the teal one"},
                                                                     {"label": "More", "description": "z"}]),
                ("Is the review finished?", "The review ran.", ["Finished", "Needs another look"]),
                ("Mark the task done?", "All verified.", ["Done", "Not yet"]),
                ("Okay to finish?", "All verified.", ["Finished", "Wait"]),
                ("Release now?", "All tests pass.", ["Release", "Later"])]:
            self.assertIsNone(self.steps_hold(q, why, a), (q, why))

    def test_cards_asking_him_to_act_are_held(self):
        for q, why, a in [
                ("Old copy binned and the scan run?", "The guard blocked me from binning the old copy, so it's yours.",
                 ["Done, both", "Stuck\u2026"]),
                ("Ready?", "In Terminal, run the update script first.", ["Done", "Not yet"]),
                ("Ready?", "You need to paste it into Terminal and press Return.", ["Done", "Not yet"]),
                ("Installed the profile?", "Install the profile on the Mac.", ["Done \u2713", "Not yet"]),
                ("Added the key?", "The Air needs the Pro's key.", ["Yep, done", "Not yet"]),
                ("Added the Pro's key on the Air?", "SSH says Permission denied, so the Air needs the key.",
                 ["Done, key added", "Use password\u2026"])]:
            self.assertTrue(self.steps_hold(q, why, a), (q, why))

    def test_the_xhigh_reviews_cases(self):
        lst = "1. Run the one Terminal line from my message.\n2. Scan."
        why = "1) run the one Terminal line from my message, 2) scan."
        self.assertTrue(self.steps_hold("Done?", why, ["Done", "No"], lst))  # a list saying to run it isn't the command
        self.assertIsNone(self.steps_hold("Done?", why, ["Done", "No"], lst + "\n```\nmv a b\n```"))
        for w in ["On this Mac, bin the old copy in Terminal.", "Then paste the line into Terminal.", "Next, run it in Terminal.",
                  "Everything is ready, so run the one Terminal line.", "Fix: run the new command first.",
                  "Once it finishes, run the cleanup script in Terminal.", "I renamed it. Bin the old copy in Terminal."]:
            self.assertTrue(self.steps_hold("Done?", w, ["Done", "No"]), w)
        for q, w in [("Done?", "You can delete it from Terminal later."),
                     ("Done?", "Copy what it printed in Terminal and paste it here."),
                     ("Ready?", "If you run the release script again later it skips the upload."),
                     ("Done?", "I'll check, then run it in Terminal."),
                     ("Changes saved; anything else, or are we done?", "All verified.")]:
            self.assertIsNone(self.steps_hold(q, w, ["Done", "More"]), (q, w))
        self.assertIsNone(self.steps_hold("Release now that it's installed on your Pixel?", "All verified.",
                                          ["All set, release", "Wait"]))
        for shown in ["`trash ~/Albums/Old`", "`xattr -c x`", "`gh pr list`", "`~/bin/x.sh`", '"mv ~/a ~/.Trash/"',
                      "In Terminal run mv ~/x ~/.Trash/"]:
            self.assertIsNone(self.steps_hold("Done?", "On this Mac, bin the old copy in Terminal.", ["Done", "No"], shown),
                              shown)

    def test_other_chats_notes_wait_during_and_after_a_card(self):
        # (a note taken in at the card's step started a turn whose reply replaced the answer with his steps)
        a = (Path(agent.__file__).parent / "agent.py").read_text()
        c = (Path(agent.__file__).parent / "codex_agent.py").read_text()
        self.assertIn('final is None and not paused and not asked\n', a)
        self.assertIn('.get("tool") or "").endswith("ask_rohit")):', a)
        self.assertIn('st["active"] and not st["paused"] and not asked\n', c)
        self.assertIn('.get("tool") or "").endswith(ASK_TOOL)):', c)

    def test_both_runners_pass_the_answers_and_the_turn(self):
        a = (Path(agent.__file__).parent / "agent.py").read_text()
        c = (Path(agent.__file__).parent / "codex_agent.py").read_text()
        self.assertEqual(a.count("answers, turn, why_field)"), 2)
        self.assertIn('text_before_card, path, True', a)
        self.assertIn('agent.card_answers(data.get("options")), st.get("turn_said", ""),', c)
        self.assertEqual(c.count('turn_said="", said_since_step=""'), 2)  # reset at each turn's start, as said_since_step


class Replies(unittest.TestCase):
    def test_an_answered_message_keeps_its_answer(self):
        mail = {"answers": {2: {"kind": "promise"}}, "done": {1}}
        self.assertIsNone(agent.already_answered(2, "answer", mail))  # a promise can still be answered
        self.assertIn("already has your answer", agent.already_answered(1, "answer", mail))  # an earlier job's answer
        mail["answers"][2] = {"kind": "answer"}
        self.assertTrue(agent.already_answered(2, "answer", mail))  # this job's

    def test_answers_are_read_from_the_conversation(self):
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        use = lambda n, kind: json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use",
                                          "name": "mcp__ai__answer_rohit", "input": {"message": n, "kind": kind, "reply": "x"}}]}})
        f.write_text("\n".join([use(1, "promise"), use(2, "answer"), use("#3", "promise"), use(3, "answer")]) + "\n")
        self.assertEqual(agent.answered_before(str(f)), {2, 3})
        # one ai turned down (is_error) answered nothing, so a real answer to that number is still allowed later
        g = Path(tempfile.mkdtemp()) / "s.jsonl"
        call = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "mcp__ai__answer_rohit",
                                                                "input": {"message": 7, "kind": "answer", "reply": "x"}}]}}
        res = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "no"}]}}
        g.write_text(json.dumps(call) + "\n" + json.dumps(res) + "\n")
        self.assertEqual(agent.answered_before(str(g)), set())


class Settings(unittest.TestCase):
    def test_save_keeps_other_keys_and_none_removes(self):
        import settings
        old_file, old_state = settings.CONFIG_FILE, settings.STATE
        d = Path(tempfile.mkdtemp())
        settings.STATE, settings.CONFIG_FILE = d, d / "config.json"
        try:
            settings.CONFIG_FILE.write_text(json.dumps({"name": "Rohit", "phone": "1.2.3.4", "team_rounds": 3}))
            c = settings.save({"team_rounds": 5, "honesty_checker": "off"})
            saved = json.loads(settings.CONFIG_FILE.read_text())
            self.assertEqual((saved["name"], saved["phone"], saved["team_rounds"], saved["honesty_checker"]),
                             ("Rohit", "1.2.3.4", 5, "off"))
            self.assertEqual(c["team_rounds"], 5)
            settings.save({"honesty_checker": None})
            self.assertNotIn("honesty_checker", json.loads(settings.CONFIG_FILE.read_text()))
        finally:
            settings.CONFIG_FILE, settings.STATE = old_file, old_state


class ChatGPT(unittest.TestCase):
    def test_repeated_token_reports_count_once(self):
        st = {}
        one = {"last": {"inputTokens": 1000, "outputTokens": 10}, "total": {"totalTokens": 1010}}
        self.assertTrue(codex_agent.fresh_usage(st, one))
        self.assertEqual(codex_agent.fresh_usage(st, one), {})
        two = {"last": {"inputTokens": 1200, "outputTokens": 20}, "total": {"totalTokens": 2230}}
        self.assertEqual(codex_agent.fresh_usage(st, two)["outputTokens"], 20)

    def test_fast_is_priced_at_fast_rates(self):
        u = {"inputTokens": 1_000_000, "cachedInputTokens": 0, "outputTokens": 0}
        self.assertAlmostEqual(codex_agent.cost_of("gpt-6.1-sol", u), 2.0)
        self.assertAlmostEqual(codex_agent.cost_of("gpt-6.1-sol", u, fast=True), 4.0)
        self.assertAlmostEqual(codex_agent.cost_of("gpt-5.5", u, fast=True), 12.5)

    def test_tools_a_conversation_began_with(self):
        home = Path(tempfile.mkdtemp())
        day = home / "sessions/2026/11/07"
        day.mkdir(parents=True)
        (day / "rollout-2026-11-07T07-44-14-abc-123.jsonl").write_text(
            json.dumps({"type": "session_meta", "payload": {"dynamic_tools": [{"name": "ask_rohit"}]}}) + "\n")
        old = os.environ.get("AI_CODEX_HOME")
        os.environ["AI_CODEX_HOME"] = str(home)
        try:
            self.assertEqual(codex_agent.thread_tools("abc-123"), {"ask_rohit"})
            self.assertIsNone(codex_agent.thread_tools("nope"))
        finally:
            if old is None:
                os.environ.pop("AI_CODEX_HOME", None)
            else:
                os.environ["AI_CODEX_HOME"] = old

    def test_new_conversations_get_ask_teammate_and_are_told_when_team_is_off(self):
        self.assertIn("ask_teammate", [t["name"] for t in codex_agent.tool_specs(False, True)])
        folder = Path(tempfile.mkdtemp())
        self.assertIn("Team mode is off", codex_agent.instructions(folder, "Rohit", False, None, None))
        self.assertIn("call ask_teammate", codex_agent.instructions(folder, "Rohit", False, None, "claude"))
        old = codex_agent.instructions(folder, "Rohit", False, None, "claude", no_team_tool=True)
        self.assertIn("no ask_teammate tool", old)

    def test_sign_in_never_signals_a_stranger(self):
        self.assertFalse(codex_agent._is_login(os.getpid()))


class Team(unittest.TestCase):
    def test_review_diff_ignores_untracked_files_that_were_there(self):
        root, g = repo()
        (root / "notes.txt").write_text("already here\n")
        snap = undo.snapshot(root, "before job")
        (root / "a.txt").write_text("two\n")
        (root / "new.txt").write_text("by the job\n")
        out = team.changes(root, snap)
        self.assertIn("new.txt", out)
        self.assertNotIn("notes.txt", out)

    def test_teammate_pick_per_chat_then_last_pick_then_settings(self):
        runs = Path(tempfile.mkdtemp())
        import chats; self.assertEqual(team.partner_choice(runs, "a", "chatgpt", {})["model"], chats.gpt_default())  # the newest Astra
        team.pick_partner(runs, "a", "chatgpt", "gpt-6.1-sol", "xhigh")
        self.assertEqual(team.partner_choice(runs, "a", "chatgpt", {}), {"model": "gpt-6.1-sol", "effort": "xhigh", "picked": "chat"})
        self.assertEqual(team.partner_choice(runs, "b", "chatgpt", {})["picked"], "last")  # another chat: the last pick
        team.pick_partner(runs, None, "chatgpt", "gpt-6-luna", None)  # a new chat's pick: the default, "a" keeps its own
        self.assertEqual(team.partner_choice(runs, "a", "chatgpt", {})["model"], "gpt-6.1-sol")
        self.assertEqual(team.partner_choice(runs, "b", "chatgpt", {})["effort"], None)
        self.assertEqual(team.partner_choice(runs, "a", "claude", {"team_effort": "max"}),
                         {"model": "claude-opus-5-5", "effort": "max", "picked": ""})

    def test_reviewer_gets_every_message_of_rohits(self):
        hist = [("you", "Fix the widgets. Wait for my approval before installing.")]
        for n in range(60):
            hist += [("claude", f"reply {n}"), ("step", "ran x")]
        hist += [("ask", json.dumps({"question": "Fix both?", "options": ["Fix both", "Not now"]})), ("you", "Fix both")]
        out = team.history_part(hist)
        self.assertIn("Wait for my approval", out)
        self.assertIn("Rohit: Fix both", out)
        self.assertIn("asked Rohit: Fix both? [Fix both / Not now]", out)
        self.assertNotIn("reply 10\n", out + "\n")  # old lead replies drop out, his messages don't
        self.assertIn("reply 59", out)
        self.assertNotIn("ran x", out)
        long = team.history_part([("you", "first " + "x" * 1400)] + [("you", f"msg {n} " + "y" * 1400) for n in range(40)])
        self.assertTrue(long.split("\n")[1].startswith("Rohit: first"))  # cut to size: his first request stays
        self.assertLessEqual(len(long), 24_200)

    def test_review_pictures_latest_unique_existing(self):
        d = Path(tempfile.mkdtemp())
        files = [d / f"{n}.png" for n in range(12)]
        for f in files:
            f.write_bytes(b"x")
        shots = [str(f) for f in files] + [str(files[11]), str(d / "gone.png")]
        self.assertEqual(team.review_pictures(shots), files[4:])

    def test_a_held_review_and_his_reply_show_as_two_messages(self):
        import chats
        note = team.review_note("chatgpt", "CHANGES NEEDED\n- Don't claim verified.", 1, 3, held=True)
        self.assertIn("waited for Rohit's reply", note)
        sent = note + "\n\nNo second line, thanks.\n\n(The phone is Rohit's phone: always use adb -s 1.2.3.4:5555.)"
        items = chats._team_items(sent, Path("/nonexistent"))
        self.assertEqual(items[0][0], "partner")
        self.assertEqual(items[1], ("you", "No second line, thanks."))
        self.assertEqual(len(chats._team_items(team.review_note("chatgpt", "APPROVED", 1, 3), Path("/x"))), 1)

    def test_a_held_review_never_says_it_was_the_last_round(self):
        self.assertIn("last review round", team.review_note("chatgpt", "CHANGES NEEDED\n- x", 3, 3))
        self.assertNotIn("last review round", team.review_note("chatgpt", "CHANGES NEEDED\n- x", 3, 3, held=True))

    def test_the_reviewer_is_told_the_lead_waits_on_him(self):
        out = team.briefing("Fix it", "Done. Install it?", None, Path("/tmp"), None,
                            asked={"question": "Install it?", "options": ["Yes", "Not now"]})
        self.assertIn("THE LEAD ENDED BY ASKING ROHIT", out)
        self.assertIn("Install it?\nIts answers: Yes / Not now.", out)

    def test_only_confirmed_points_he_would_hit_block(self):
        r = ("CHANGES NEEDED\n"
             "- [must fix · sometimes · reproduced] DockBackground.kt:1149: drawer state lost; keep it until Home.\n"
             "- [should fix · rare · read in code] a race if two launchers swap within 5 ms.\n"
             "- [must fix · every time · suspected] might leak a bitmap.\n"
             "- [FYI · sometimes · read in code] the gap is twice the Pixel's.")
        pts = team.review_points(r)
        self.assertEqual([p["blocks"] for p in pts], [True, False, False, False])
        self.assertEqual(team.review_verdict(r), "changes")
        lead = team.for_lead(r)
        self.assertIn("DockBackground.kt:1149", lead.split("LEFT FOR LATER")[0])
        # the rare one and the suspicion: left for later (on his list), not work (2026-11-25: before, FYI)
        self.assertIn("race if two launchers", lead.split("LEFT FOR LATER")[1].split("FYI for Rohit")[0])
        self.assertIn("might leak", lead.split("LEFT FOR LATER")[1].split("FYI for Rohit")[0])
        self.assertIn("the gap is twice", lead.split("FYI for Rohit")[1])

    def test_approved_with_bulleted_checks_stays_approved(self):
        r = "APPROVED\n- [FYI · rare · read in code] naming.\n- Ran ./gradlew test: 212 pass.\n  - lint clean"
        self.assertEqual(team.review_verdict(r), "approved")
        self.assertEqual(team.review_points("x\n- [should fix · how often: rare · reproduced] y")[0]["often"], "rare")

    def test_changes_needed_with_nothing_blocking_counts_as_approved(self):
        r = "CHANGES NEEDED\n- [should fix · rare · reproduced] a 1-in-10,000 race.\n- [FYI · every time · read in code] naming."
        self.assertEqual(team.review_verdict(r), "approved")
        self.assertTrue(team.for_lead(r).startswith("APPROVED"))
        self.assertEqual(team.review_verdict("CHANGES NEEDED\n- [Should Fix | Often | Read in the code] x"), "changes")

    def test_no_point_is_lost_to_its_formatting(self):
        r = ("CHANGES NEEDED\n- [must fix · every time · reproduced] stats.py:4: stray - 1.\n"
             "- [must fix · every time · read in code (or a log)] the report says tested; it wasn't.\n"
             "- [Should-fix / Often / Unverified] maybe slow.\n- a bullet with no tags at all.")
        pts = team.review_points(r)
        self.assertEqual(len(pts), 4)
        self.assertEqual([p["blocks"] for p in pts], [True, True, False, True])  # untagged: kept as work
        lead = team.for_lead(r)
        for words in ("stray - 1", "says tested", "a bullet with no tags"):
            self.assertIn(words, lead.split("LEFT FOR LATER")[0])
        self.assertIn("maybe slow", lead.split("LEFT FOR LATER")[1])

    def test_an_untagged_review_goes_by_its_first_line(self):
        self.assertEqual(team.review_verdict("CHANGES NEEDED\n- fix x"), "changes")
        self.assertEqual(team.review_verdict("APPROVED\n- checked x"), "approved")
        self.assertEqual(team.for_lead("CHANGES NEEDED\n- fix x"), "CHANGES NEEDED\n- fix x")

    def test_the_reviewer_knows_these_are_his_own_apps(self):
        self.assertIn("not a product for", team.TEAMMATE_RULES)
        self.assertIn("A suspicion alone never blocks", team.REVIEW_ASK)
        self.assertIn("don't raise the same point again", team.REVIEW_ASK)

    def test_plan_first_notes(self):
        import chats
        mid = team.plan_note("chatgpt", "SUGGESTIONS\n- use a shader", 1, 2)
        self.assertIn("revised plan", mid)
        self.assertNotIn("Build it", mid)
        last = team.plan_note("chatgpt", "SUGGESTIONS\n- x", 2, 2)
        self.assertIn("final joint plan", last); self.assertIn("Build it", last)  # (Plan together's card since 2026-11-09)
        self.assertIn("final joint plan", team.plan_note("chatgpt", "AGREED\n- fine", 1, 2))  # agreeing ends it early
        items = chats._team_items(mid, Path("/x"))
        self.assertEqual(json.loads(items[0][1])["kind"], "plan")
        self.assertEqual(json.loads(items[0][1])["verdict"], "suggestions")
        start = team.PLAN_START.format(owner="Rohit", partner="ChatGPT") + "\n\nMake a cloud wallpaper."
        self.assertTrue(chats.team_plan_start(start))
        self.assertEqual(chats.team_plan_strip(start).strip(), "Make a cloud wallpaper.")
        more = team.PLAN_MORE.format(next="carry on with the plan") + "\n\nUse the GPU."
        self.assertEqual(chats.team_plan_strip(more).strip(), "Use the GPU.")

    def test_a_review_round_is_not_labelled_as_rohits_request(self):
        note = team.REVIEW_HEAD.format(partner="ChatGPT") + ", round 1 of 2)\nFix the test."
        self.assertNotIn("ROHIT'S REQUEST", team.briefing(note, "", None, Path("/tmp"), None))
        self.assertNotIn("ROHIT'S REQUEST", team.briefing("Fix it", "", None, Path("/tmp"), None, round_no=2))
        self.assertIn("ROHIT'S REQUEST", team.briefing("Make the button blue", "", None, Path("/tmp"), None))


class ChatsLockTest(unittest.TestCase):
    """2026-11-08: start() called chats.update while holding chats.locked; the second flock waited on the first
    forever and froze every chat opening on the phone for 8 hours."""
    def test_taking_the_lock_again_in_the_same_thread_does_not_hang(self):
        import tempfile, threading
        import chats
        runs = Path(tempfile.mkdtemp())
        chats.folder_of(runs).mkdir(parents=True, exist_ok=True)
        rec = chats.new(runs, Path("/tmp/x"), "t")
        done = []
        def nested():
            with chats.locked(runs):
                chats.update(runs, rec["id"], seen=1.0)
                with chats.locked(runs):
                    pass
            done.append(True)
        t = threading.Thread(target=nested, daemon=True); t.start(); t.join(5)
        self.assertEqual(done, [True], "nested chats.locked hung")
        self.assertEqual(chats.load(runs, rec["id"])["seen"], 1.0)

    def test_another_thread_still_waits_its_turn(self):
        import tempfile, threading, time
        import chats
        runs = Path(tempfile.mkdtemp())
        chats.folder_of(runs).mkdir(parents=True, exist_ok=True)
        order = []
        inside = threading.Event()
        def holder():
            with chats.locked(runs):
                inside.set(); time.sleep(0.4); order.append("holder out")
        def waiter():
            inside.wait()
            with chats.locked(runs):
                order.append("waiter in")
        a = threading.Thread(target=holder); b = threading.Thread(target=waiter)
        a.start(); b.start(); a.join(5); b.join(5)
        self.assertEqual(order, ["holder out", "waiter in"])


class ListPreviewTest(unittest.TestCase):
    def test_a_second_chat_in_a_project_shows_its_own_step(self):
        """2026-11-08: the chats list read every running chat's step from the project's first lane."""
        import types
        import webapp
        sys_path_ai = __import__("ai")
        fake = types.SimpleNamespace(job_folder=sys_path_ai.job_folder,
                                     job_status=lambda f: {"what": f"lane {getattr(f, 'lane', 1)} step"})
        v = {"kind": "ai", "live": True, "folder": "/tmp/Proj", "lane": 2}
        self.assertEqual(webapp._preview(fake, v, "running"), "lane 2 step")
        self.assertEqual(webapp._preview(fake, {**v, "lane": 1}, "running"), "lane 1 step")


class PeersTest(unittest.TestCase):
    """Two chats working in one project at the same time (peers.py, 2026-11-08)."""
    PHONE = "device:PHONE1"

    def setUp(self):
        import tempfile, os, json
        self.runs = Path(tempfile.mkdtemp())
        (self.runs / "chats").mkdir()
        self.proj = Path(tempfile.mkdtemp())
        os.environ["AI_RUNS"] = str(self.runs)
        # the chats below are real chats, not test runs, so this process must look like a real one too: with AI_QUIET
        # set (as test jobs run) it saw none of them, and 6 of these tests failed (2026-11-09)
        self.quiet = os.environ.pop("AI_QUIET", None)
        me = os.getpid()
        for key, chat, title, task in (("proj", "c1", "Skin work", "Make a new skin"), ("proj~2", "c2", "Late skin", "Why is the skin late?")):
            (self.runs / f"{key}.json").write_text(json.dumps({"folder": str(self.proj), "status": "running", "pid": me,
                                                                "chat": chat, "task": task, "started": 100 if key == "proj" else 200}))
            (self.runs / f"{key}.agent").write_text(str(me))  # its agent is working
            (self.runs / "chats" / f"{chat}.json").write_text(json.dumps({"id": chat, "title": title}))

    def tearDown(self):
        import os
        os.environ.pop("AI_RUNS", None)
        if self.quiet is not None:
            os.environ["AI_QUIET"] = self.quiet

    def test_each_sees_the_other(self):
        import peers
        self.assertEqual([p["name"] for p in peers.others(self.proj, "proj")], ["Late skin"])
        self.assertEqual([p["name"] for p in peers.others(self.proj, "proj~2")], ["Skin work"])
        peers.note_touched("proj~2", [str(self.proj / "app/Skin.kt")])
        self.assertIn("app/Skin.kt", peers.describe(peers.others(self.proj, "proj")[0], self.proj))
        self.assertIn("Late skin", peers.start_note(self.proj, "proj"))

    def test_a_dead_finished_or_reviewing_job_is_not_a_peer(self):
        import json, peers
        (self.runs / "proj~2.agent").unlink()  # its agent has finished (an honesty check or Team review may still run)
        self.assertEqual(peers.others(self.proj, "proj"), [])
        self.assertFalse(peers.send(self.proj, "proj", "Skin work", "hello")[0])
        (self.runs / "proj~2.agent").write_text("99999999")
        self.assertEqual(peers.others(self.proj, "proj"), [])
        (self.runs / "proj~2.json").write_text(json.dumps({"folder": str(self.proj), "status": "running", "pid": 99999999}))
        self.assertEqual(peers.others(self.proj, "proj"), [])

    def test_a_message_arrives_as_the_other_chat_never_as_rohit(self):
        import chats, peers
        ok, said = peers.send(self.proj, "proj", "Skin work", "I'm rebuilding, hold off 5 minutes")
        self.assertTrue(ok, said)
        lines = [line.strip() for line in (self.runs / "proj~2.inbox").read_text().splitlines()]
        rest, got = peers.take(lines + ["a message from Rohit"])
        self.assertEqual(rest, ["a message from Rohit"])
        items = chats._peer_items(peers.message_note(got))
        self.assertEqual(json.loads(items[0][1]), {"dir": "from", "name": "Skin work", "text": "I'm rebuilding, hold off 5 minutes"})
        self.assertEqual(chats._peer_items("an ordinary message"), [])
        both = peers.joined_note(peers.others(self.proj, "proj")[0], self.proj) + "\n\n" + peers.message_note(got)
        self.assertEqual([w for w, _ in chats._peer_items(both)], ["note", "peer"])  # passed on together: both shown

    def test_a_stray_peer_line_is_never_his_words(self):
        import types, ai, webapp
        box = self.runs / "x.inbox"
        box.write_text('!peer {"from": "A", "text": "hi"}\nhis words\n')
        orig = ai.inbox_file
        ai.inbox_file = lambda folder: box
        try:
            self.assertEqual([q["text"] for q in webapp._queued(ai, self.proj)], ["his words"])
            self.assertEqual(ai.leftover_messages(self.proj), ["his words"])
        finally:
            ai.inbox_file = orig

    def test_which_commands_take_turns(self):
        import peers
        dev = "device:" + peers.default_serial()
        self.assertEqual(peers.needs("adb -s 100.64.0.10:5555 install -r a.apk", self.proj), ["device:100.64.0.10:5555"])
        self.assertEqual(peers.needs("adb -s 100.64.0.10:5556 shell ls", self.proj), ["device:100.64.0.10:5556"])  # the watch
        self.assertEqual(peers.needs("adb devices", self.proj), [])
        self.assertEqual(peers.needs("adb -s emulator-5554 shell input tap 1 1", self.proj), [])
        self.assertEqual(peers.needs("ANDROID_SERIAL=emulator-5554 adb shell ls", self.proj), [])
        for c in ("timeout 60 adb shell ls", "env adb logcat -d", "nohup adb logcat > f &", 'bash -c "adb install x.apk"',
                  "xargs -n1 adb install < l", "adb shell dumpsys window | grep x"):
            self.assertEqual(peers.needs(c, self.proj), [dev], c)
        g, H = "gradle:" + str(self.proj.resolve()), peers.HEAVY  # every build is heavy Mac work too (test_heavy_turns)
        self.assertEqual(peers.needs("./gradlew assembleDebug", self.proj), [g, H])
        self.assertEqual(peers.needs("sh ./gradlew installDebug", self.proj), [g, H, dev])
        self.assertEqual(peers.needs("./gradlew installDist", self.proj), [g, H])
        self.assertEqual(peers.needs("./gradlew test --tests '*Install*'", self.proj), [g, H])
        self.assertEqual(peers.needs("git status && ls", self.proj), [])

    def test_one_chat_at_a_time_with_a_device(self):
        import peers
        P = self.PHONE
        self.assertIsNone(peers.try_take([P], "proj", "Skin work", "proj", "s1"))
        self.assertEqual(peers.try_take([P], "proj~2", "Late skin", "proj", "t1")["owner"], "proj")
        self.assertIsNone(peers.try_take(["device:WATCH"], "proj~2", "Late skin", "proj", "t1"))  # another device is free
        self.assertIsNone(peers.try_take([P], "proj", "Skin work", "proj", "s2"))  # its own turn never blocks it
        peers.step_done("proj", "s1")
        peers.step_done("proj", "s2")
        self.assertIsNotNone(peers.try_take([P], "proj~2", "Late skin", "proj", "t1"))  # kept a few minutes after
        peers.release_all("proj")
        self.assertIsNone(peers.try_take([P], "proj~2", "Late skin", "proj", "t1"))

    def test_a_long_device_step_keeps_its_turn_and_a_build_never_extends_it(self):
        import peers
        P, g = self.PHONE, "gradle:" + str(self.proj.resolve())
        old = peers.PHONE_HOLD
        peers.PHONE_HOLD = 0.2
        try:
            peers.try_take([P], "proj", "Skin work", "proj", "install")
            time.sleep(0.3)  # past the hold, still installing
            self.assertIsNotNone(peers.try_take([P], "proj~2", "Late skin", "proj", "t1"))
            peers.step_done("proj", "install")
            peers.try_take([g], "proj", "Skin work", "proj", "build")
            peers.step_done("proj", "build")  # a build step: the device's hold isn't renewed
            time.sleep(0.3)
            self.assertIsNone(peers.try_take([P], "proj~2", "Late skin", "proj", "t1"))
        finally:
            peers.PHONE_HOLD = old

    def test_a_build_turn_ends_with_its_step_and_all_or_nothing(self):
        import peers
        g = "gradle:" + str(self.proj.resolve())
        self.assertIsNone(peers.try_take([g], "proj", "Skin work", "proj", "s1"))
        busy = peers.try_take([self.PHONE, g], "proj~2", "Late skin", "proj", "t1")
        self.assertEqual(busy["resource"], g)
        self.assertIsNone(peers.holder(self.PHONE, "proj"))  # all or nothing: it didn't keep the device while waiting
        peers.step_done("proj", "s1")
        self.assertIsNone(peers.try_take([self.PHONE, g], "proj~2", "Late skin", "proj", "t1"))

    def test_a_dead_owner_frees_its_turn(self):
        import peers
        self.assertIsNone(peers.try_take([self.PHONE], "gone", "Old", "x", "s", pid=99999999))
        self.assertIsNone(peers.try_take([self.PHONE], "proj", "Skin work", "proj", "s1"))

    def test_waiting_gives_up_says_why_and_stops_when_cancelled(self):
        import asyncio, peers
        peers.try_take([self.PHONE], "proj", "Skin work", "proj", "s1")
        busy = asyncio.run(peers.take_turn([self.PHONE], "proj~2", "Late skin", "proj", "t1", None, wait_max=0.1))
        self.assertEqual(busy["owner"], "proj")
        self.assertIn("Not run", peers.refused(busy, True, True))
        self.assertIn("message_other_chat", peers.refused(busy, True, True))
        gone = asyncio.run(peers.take_turn([self.PHONE], "proj~2", "Late skin", "proj", "t2", None, wait_max=5,
                                           cancelled=lambda: True))
        self.assertEqual(gone, {"cancelled": True})
        peers.release_all("proj")
        self.assertIsNone(peers.holder(self.PHONE, "proj~2"))  # the cancelled wait took nothing

    def test_a_device_passes_to_a_chat_that_has_waited(self):
        import peers
        P = self.PHONE
        old = peers.HANDOVER
        peers.HANDOVER = 0.2
        try:
            peers.try_take([P], "proj", "Skin work", "proj", "s1")
            peers.step_done("proj", "s1")  # between its steps, inside its hold
            self.assertIsNotNone(peers.try_take([P], "proj~2", "Late skin", "proj", "t1"))  # starts waiting
            time.sleep(0.3)
            self.assertIsNotNone(peers.try_take([P], "proj", "Skin work", "proj", "s2"))  # the owner waits now
            self.assertIsNone(peers.try_take([P], "proj~2", "Late skin", "proj", "t1"))  # the waiter has it
        finally:
            peers.HANDOVER = old

    def test_an_old_jobs_clean_up_never_frees_the_next_jobs_turns(self):
        import os, peers
        peers.try_take([self.PHONE], "proj", "Skin work", "proj", "s1", pid=os.getpid())
        peers.release_all("proj", pid=99999998)  # the previous agent in this lane, ending late
        self.assertIsNotNone(peers.holder(self.PHONE, "proj~2"))
        peers.release_all("proj", pid=os.getpid())
        self.assertIsNone(peers.holder(self.PHONE, "proj~2"))

    def test_a_job_alone_gets_one_short_line(self):
        import peers
        self.assertLess(len(peers.SHORT_RULE), 300)
        note = peers.joined_note(peers.others(self.proj, "proj")[0], self.proj)
        self.assertIn("message_other_chat for", note)  # the rules come with the first chat that joins
        self.assertNotIn("message_other_chat for", peers.joined_note(peers.others(self.proj, "proj")[0], self.proj, rules=False))

    def test_scripts_loops_and_wrappers_take_turns(self):
        import peers
        (self.proj / "scripts").mkdir()
        (self.proj / "scripts" / "deploy.sh").write_text("#!/bin/sh\n# adb in a comment\nadb -s DEV install a.apk\n")
        self.assertEqual(peers.needs("./scripts/deploy.sh", self.proj), ["device:DEV"])
        dev = "device:" + peers.default_serial()
        self.assertEqual(peers.needs("for i in 1 2; do adb shell input tap 1 1; done", self.proj), [dev])
        self.assertEqual(peers.needs("(adb shell ls)", self.proj), [dev])
        self.assertEqual(peers.needs("time ./gradlew build", self.proj), ["gradle:" + str(self.proj.resolve()), peers.HEAVY])

    def test_a_chat_in_another_project_can_be_told(self):
        import json, os, tempfile, chats, peers
        other = Path(tempfile.mkdtemp()) / "GestureControl"
        other.mkdir()
        (self.runs / "gesturecontrol.json").write_text(json.dumps({"folder": str(other), "status": "running", "pid": os.getpid(),
                                                                    "chat": "c3", "task": "Keyboard lights", "started": 300}))
        (self.runs / "gesturecontrol.agent").write_text(str(os.getpid()))
        (self.runs / "chats" / "c3.json").write_text(json.dumps({"id": "c3", "title": "Keyboard lights"}))
        away = peers.others(self.proj, "proj", elsewhere=True)
        self.assertEqual([(p["name"], p["project"]) for p in away], [("Keyboard lights", "GestureControl")])
        self.assertEqual([p["name"] for p in peers.others(self.proj, "proj")], ["Late skin"])  # this project's unchanged
        self.assertIn("«Keyboard lights» in GestureControl", peers.start_note(self.proj, "proj"))
        ok, said = peers.send(self.proj, "proj", "Skin work", "My panel needs a hook from you", to="gesturecontrol")
        self.assertTrue(ok, said)
        self.assertIn("in GestureControl", said)
        rest, got = peers.take([line.strip() for line in (self.runs / "gesturecontrol.inbox").read_text().splitlines()])
        self.assertEqual(got[0]["from_project"], self.proj.name)
        item = json.loads(chats._peer_items(peers.message_note(got))[0][1])
        self.assertEqual((item["name"], item.get("project"), item["text"]), ("Skin work", self.proj.name, "My panel needs a hook from you"))
        ok, said = peers.send(self.proj, "proj", "Skin work", "hi")  # no `to`: this project's other chat, as before
        self.assertTrue(ok)
        self.assertNotIn(" in ", said.split(".")[0])
        (self.runs / "proj~2.agent").unlink()  # alone in this project: another project's chat only by name
        ok, said = peers.send(self.proj, "proj", "Skin work", "hi")
        self.assertFalse(ok)
        self.assertIn("«Keyboard lights» in GestureControl", said)

    def test_test_runs_and_real_chats_never_see_each_other(self):
        import json, os, peers
        rec = self.runs / "chats" / "c2.json"
        rec.write_text(json.dumps({"id": "c2", "title": "Late skin", "test": True}))  # proj~2 is a test run's chat
        self.assertEqual(peers.others(self.proj, "proj"), [])  # a real chat doesn't see it
        self.assertFalse(peers.send(self.proj, "proj", "Skin work", "hi")[0])
        os.environ["AI_QUIET"] = "1"
        try:
            self.assertEqual([p["name"] for p in peers.others(self.proj, "proj")], ["Late skin"])  # a test run does
            self.assertEqual(peers.others(self.proj, "proj~2"), [])  # and never sees the real one
        finally:
            os.environ.pop("AI_QUIET", None)

    def test_a_waiting_message_from_another_chat_can_be_made_urgent(self):
        import chats, peers
        peers.write_waiting("proj", [{"from": "Late skin", "text": "hold off", "at": 1}, {"note": "joined"}])
        self.assertEqual([w["text"] for w in peers.waiting("proj")], ["hold off"])  # only messages, not notes
        rest, got, urgent = peers.take_all([peers.URGENT_LINE, "his words"])
        self.assertEqual((rest, got, urgent), (["his words"], [], True))
        note = peers.message_note([{"from": "Late skin", "text": "hold off"}]) + peers.URGENT_TAIL
        items = chats._peer_items(note)
        self.assertEqual(json.loads(items[0][1])["text"], "hold off")  # ai's urgent note isn't the chat's words
        self.assertEqual(items[1][0], "note")
        peers.write_waiting("proj", [])
        self.assertEqual(peers.waiting("proj"), [])

    def test_a_waiting_chat_is_left_the_message_for_its_next_run(self):
        import json, os, time, peers
        (self.runs / "chats" / "c9.json").write_text(json.dumps({"id": "c9", "kind": "ai", "title": "Keyboard skin startup delay",
                                                                 "folder": "/tmp/GestureControl", "updated": time.time()}))
        ok, said = peers.send(self.proj, "proj", "Skin work", "Now you can go ahead", to="Keyboard skin startup delay")
        self.assertTrue(ok, said)
        self.assertIn("Saved for «Keyboard skin startup delay»", said)
        self.assertEqual([m["text"] for m in peers.saved("c9")], ["Now you can go ahead"])
        notes = peers.queued(peers.take_saved("c9"), Path("/tmp/GestureControl"))
        self.assertIn("Now you can go ahead", notes[0]["note"])
        self.assertEqual(peers.saved("c9"), [])  # taken by its run
        peers.keep_unread("c9", notes)  # the run ended before passing it on: kept for the next
        self.assertEqual([m["text"] for m in peers.saved("c9")], ["Now you can go ahead"])
        old = {"id": "c8", "kind": "ai", "title": "Old chat", "folder": "/tmp/X", "updated": time.time() - 10 * 86400}
        (self.runs / "chats" / "c8.json").write_text(json.dumps(old))
        self.assertFalse(peers.send(self.proj, "proj", "Skin work", "hi", to="Old chat")[0])  # weeks idle: not offered

    def test_the_phone_ledger_says_whose_build_is_on_a_device(self):
        import peers
        self.assertEqual(peers.note_install("adb -s DEV install -r out/App-1.2.apk", self.proj, "proj", "Skin work", "Proj", True), ["DEV"])
        self.assertEqual(peers.note_install("adb -s DEV shell ls", self.proj, "proj", "Skin work", "Proj"), [])
        self.assertEqual(peers.note_install("./gradlew installDist", self.proj, "proj", "Skin work", "Proj"), [])
        note = peers.device_note("DEV")
        self.assertIn("App-1.2.apk", note)
        self.assertIn("Skin work", note)
        self.assertIn("own copy", note)
        self.assertEqual(peers.device_note("OTHER"), "")

    def test_the_reviewer_is_told_whose_edits_are_whose(self):
        import peers
        peers.note_touched("proj~2", [str(self.proj / "app/Late.kt")])
        note = peers.review_note(self.proj, "proj", 0)
        self.assertIn("Late skin", note)
        self.assertIn("app/Late.kt", note)

class QuietTest(unittest.TestCase):
    def test_a_quiet_test_run_notifies_nobody(self):
        """AI_QUIET=1 (2026-11-08): test jobs never reach Rohit's Mac or phone."""
        import os, subprocess, ai, remote
        calls = []
        old_run, old_post = subprocess.run, getattr(remote, "_post", None)
        subprocess.run = lambda *a, **k: calls.append(a)
        os.environ["AI_QUIET"] = "1"
        try:
            ai.notify(Path("/tmp/x"), {"status": "done", "chat": "c1", "result": "ok"})
            ai.mac_notify("t", "b")
            ai.tell_stuck(Path("/tmp/x"), {"chat": "c1"}, {"what": "x"})
            sent = []
            orig = remote.push
            remote.notify_phone(ai, Path("/tmp/x"), {"status": "done", "chat": "c1"})
        finally:
            os.environ.pop("AI_QUIET", None)
            subprocess.run = old_run
        self.assertEqual(calls, [])

    def test_a_quiet_test_runs_chat_is_marked_to_stay_off_his_lists(self):
        import os, tempfile, chats
        runs = Path(tempfile.mkdtemp())
        chats.folder_of(runs).mkdir(parents=True, exist_ok=True)
        os.environ["AI_QUIET"] = "1"
        try:
            self.assertTrue(chats.new(runs, Path("/tmp/x"), "t").get("test"))
        finally:
            os.environ.pop("AI_QUIET", None)
        self.assertNotIn("test", chats.new(runs, Path("/tmp/x"), "t"))


class CopiesTest(unittest.TestCase):
    """A separate copy for a chat working alongside another (copies.py, 2026-11-08): never overwrites his files.
    Reworked after the xhigh review: file-by-file three-way merges, ignored files, his uncommitted work visible."""
    def setUp(self):
        import subprocess, tempfile
        import copies, undo
        self.copies, self.undo = copies, undo
        self.root = Path(tempfile.mkdtemp())
        self.proj = self.root / "Proj"
        self.proj.mkdir()
        copies.COPIES = self.root / "copies"
        g = lambda *a, cwd=None: subprocess.run(["git", "-C", str(cwd or self.proj), *a], check=True, capture_output=True)
        self.g = g
        g("init", "-q")
        (self.proj / "a.txt").write_text("one\ntwo\nthree\n")
        (self.proj / "b.txt").write_text("bee\n")
        (self.proj / "gone.txt").write_text("to be deleted\n")
        rows = "".join(f"Row {{\n  Icon(x)\n  Spacer()\n  Text(\"label\")\n  Spacer()\n  Switch()\n}}\n" for _ in range(3))
        (self.proj / "Settings.kt").write_text(rows)
        (self.proj / ".gitignore").write_text("local.properties\nbuild/\nwork/\n")
        g("add", "-A")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        (self.proj / "a.txt").write_text("one\ntwo\nthree\nfour (uncommitted)\n")  # his work in progress
        (self.proj / "notes.md").write_text("new, untracked\n")
        (self.proj / "local.properties").write_text("sdk.dir=/x\n")  # ignored, but a build needs it
        self.base = undo.snapshot(self.proj, "before: test")
        self.work = copies.make(self.proj, self.base, "c1")

    def merge(self):
        return self.copies.merge_back(self.proj, self.work, self.base)

    def test_the_copy_shows_his_work_in_progress_as_uncommitted(self):
        import subprocess
        self.assertIn("four (uncommitted)", (self.work / "a.txt").read_text())
        self.assertEqual((self.work / "local.properties").read_text(), "sdk.dir=/x\n")
        st = subprocess.run(["git", "-C", str(self.work), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertIn(" M a.txt", st)  # his edit shows as a change, as in the project, not hidden in HEAD
        self.assertIn("?? notes.md", st)

    def test_clean_changes_merge_and_the_other_chats_edits_stay(self):
        (self.work / "b.txt").write_text("bee\nbuzz\n")
        (self.work / "new.kt").write_text("fun x() = 1\n")
        (self.work / "gone.txt").unlink()
        (self.proj / "a.txt").write_text("ONE\ntwo\nthree\nfour (uncommitted)\n")  # the other chat, meanwhile
        res = self.merge()
        self.assertEqual(res["status"], "merged", res)
        self.assertEqual((self.proj / "b.txt").read_text(), "bee\nbuzz\n")
        self.assertEqual((self.proj / "new.kt").read_text(), "fun x() = 1\n")
        self.assertFalse((self.proj / "gone.txt").exists())
        self.assertTrue((self.proj / "a.txt").read_text().startswith("ONE"))
        self.copies.remove(self.work)
        self.assertFalse(self.work.exists())

    def test_both_changing_one_file_merges_three_ways_when_clean(self):
        (self.work / "a.txt").write_text("one\ntwo\nthree\nfour (uncommitted)\nfive from the copy\n")
        (self.proj / "a.txt").write_text("ONE\ntwo\nthree\nfour (uncommitted)\n")
        self.assertEqual(self.merge()["status"], "merged")
        self.assertEqual((self.proj / "a.txt").read_text(), "ONE\ntwo\nthree\nfour (uncommitted)\nfive from the copy\n")

    def test_a_change_to_a_repeated_block_lands_in_the_right_one(self):
        rows = (self.work / "Settings.kt").read_text().split("Row {")
        rows[3] = rows[3].replace('Text("label")', 'Text("third")')  # the copy changes the third row's text
        (self.work / "Settings.kt").write_text("Row {".join(rows))
        prow = (self.proj / "Settings.kt").read_text().split("Row {")
        prow[3] = prow[3].replace("Icon(x)", "Icon(y)")  # the other chat changes the third row's icon
        (self.proj / "Settings.kt").write_text("Row {".join(prow))
        res = self.merge()
        out = (self.proj / "Settings.kt").read_text().split("Row {")
        if res["status"] == "merged":
            self.assertIn('Text("third")', out[3])  # the third row, never the second (git apply's slide)
            self.assertNotIn('Text("third")', out[2])
            self.assertIn("Icon(y)", out[3])
        else:  # held back is fine too: never in the wrong place
            self.assertNotIn('Text("third")', "".join(out))

    def test_one_clash_holds_back_all_tracked_files(self):
        """All or nothing for tracked files: half a change in the project would break the other chat's build."""
        (self.work / "a.txt").write_text("one\nTWO from the copy\nthree\nfour (uncommitted)\n")
        (self.work / "b.txt").write_text("bee\nbuzz\n")
        (self.proj / "a.txt").write_text("one\ntwo changed by the other chat\nthree\nfour (uncommitted)\n")
        res = self.merge()
        self.assertEqual(res["status"], "conflict", res)
        self.assertEqual(sorted(res["kept"]), ["a.txt", "b.txt"])
        self.assertEqual((self.proj / "b.txt").read_text(), "bee\n")  # untouched
        self.assertEqual((self.proj / "a.txt").read_text(), "one\ntwo changed by the other chat\nthree\nfour (uncommitted)\n")
        self.assertIn("TWO from the copy", (self.work / "a.txt").read_text())
        self.assertFalse(self.copies.holds(self.work, self.proj, ["a.txt"]))
        (self.proj / "a.txt").write_text((self.work / "a.txt").read_text())  # redone by its next run
        self.assertTrue(self.copies.holds(self.work, self.proj, ["a.txt"]))

    def test_a_case_only_rename_is_never_applied(self):
        import subprocess
        subprocess.run(["git", "-C", str(self.work), "mv", "b.txt", "tmp.txt"], check=True)
        subprocess.run(["git", "-C", str(self.work), "mv", "tmp.txt", "B.txt"], check=True)
        res = self.merge()
        self.assertTrue((self.proj / "b.txt").exists() or (self.proj / "B.txt").exists())  # never deleted
        self.assertEqual(((self.proj / "b.txt") if (self.proj / "b.txt").exists() else (self.proj / "B.txt")).read_text(), "bee\n")

    def test_new_drafts_in_a_big_ignored_folder_and_big_files_come_back(self):
        drafts = self.proj / "work"
        drafts.mkdir()
        for i in range(2100):  # his existing drafts: not copied in, never in the way
            (drafts / f"d{i}.html").write_text("x")
        (self.work / "work" / "out").mkdir(parents=True)
        (self.work / "work" / "out" / "render.png").write_bytes(b"\x89PNG" + b"0" * 100)
        (self.work / "demo.mp4").write_bytes(b"0" * 6_000_000)  # a 6 MB screen recording at the top
        res = self.merge()
        self.assertEqual(res["status"], "merged", res)
        self.assertTrue((self.proj / "work" / "out" / "render.png").exists())
        self.assertEqual((self.proj / "demo.mp4").stat().st_size, 6_000_000)
        self.assertFalse((self.work / "work" / "d5.html").exists())  # drafts were never copied into the copy

    def test_crlf_files_merge(self):
        import subprocess, tempfile, undo
        (self.proj / ".gitattributes").write_text("*.bat eol=crlf\n")
        (self.proj / "gradlew.bat").write_bytes(b"@echo off\r\nrem one\r\n")
        self.g("add", "-A")
        self.g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "bat")
        base = undo.snapshot(self.proj, "before: bat")
        work = self.copies.make(self.proj, base, "c2")
        (work / "gradlew.bat").write_bytes(b"@echo off\r\nrem two\r\n")
        res = self.copies.merge_back(self.proj, work, base)
        self.assertEqual(res["status"], "merged", res)
        self.assertEqual((self.proj / "gradlew.bat").read_bytes(), b"@echo off\r\nrem two\r\n")

    def test_deleted_on_one_side_changed_on_the_other_is_held_back(self):
        (self.work / "gone.txt").unlink()
        (self.proj / "gone.txt").write_text("changed by the other chat\n")
        res = self.merge()
        self.assertEqual(res["kept"], ["gone.txt"])
        self.assertEqual((self.proj / "gone.txt").read_text(), "changed by the other chat\n")

    def test_work_in_ignored_files_comes_back(self):
        (self.work / "work").mkdir()
        (self.work / "work" / "draft.md").write_text("a draft\n")
        (self.work / "local.properties").write_text("sdk.dir=/y\n")
        (self.work / "build").mkdir()
        (self.work / "build" / "out.class").write_text("never merged")
        res = self.merge()
        self.assertEqual(res["status"], "merged", res)
        self.assertEqual((self.proj / "work" / "draft.md").read_text(), "a draft\n")
        self.assertEqual((self.proj / "local.properties").read_text(), "sdk.dir=/y\n")
        self.assertFalse((self.proj / "build").exists())

    def test_a_folder_where_the_copy_made_a_file_holds_everything_back(self):
        (self.work / "a.txt").write_text("one\ntwo\nthree\nfour (uncommitted)\nmore\n")
        (self.work / "docs").write_text("a file")
        (self.proj / "docs").mkdir()  # the other chat made a folder of that name
        res = self.merge()
        self.assertEqual(res["status"], "conflict", res)
        self.assertNotIn("more", (self.proj / "a.txt").read_text())  # all or nothing: nothing applied
        self.assertEqual([p.name for p in self.proj.iterdir() if ".ai-merge-" in p.name], [])  # no stray temp file

    def test_build_output_and_junk_never_come_back(self):
        for rel in ("dist/app.js", ".wrangler/state.json", "java_pid1.hprof", "build/x.class", "work/out/keep.png"):
            (self.work / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.work / rel).write_text("x")
        (self.proj / ".gitignore").write_text("local.properties\nbuild/\nwork/\ndist/\n.wrangler/\n*.hprof\n")
        (self.work / ".gitignore").write_text((self.proj / ".gitignore").read_text())
        self.g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "ignore more")
        res = self.merge()
        self.assertTrue((self.proj / "work" / "out" / "keep.png").exists())  # a draft's own out/ is a draft
        for rel in ("dist/app.js", ".wrangler/state.json", "java_pid1.hprof", "build/x.class"):
            self.assertFalse((self.proj / rel).exists(), rel)
            self.assertNotIn(rel, res["kept"])

    def test_nothing_to_merge(self):
        self.assertEqual(self.merge()["status"], "nothing")

    def test_when_a_run_gets_a_copy(self):
        self.assertTrue(self.copies.should_copy(self.proj, "device", "fix the skin", 1))
        self.assertFalse(self.copies.should_copy(self.proj, "device", "fix the skin", 0))  # alone: the project itself
        self.assertFalse(self.copies.should_copy(self.proj, "read only", "look", 1))
        for t in ("commit and push this", "go ahead and release it", "make a PR", "deploy the site", "upload the APK to R2"):
            self.assertFalse(self.copies.should_copy(self.proj, "device", t, 1), t)
        sub = self.proj / "sub"
        sub.mkdir()
        self.assertFalse(self.copies.should_copy(sub, "device", "fix it", 1))  # a folder inside a bigger repository

    def test_a_copy_keeps_to_itself(self):
        import agent
        for c in ("git commit -am x", "git push origin main", "cd app && git push", "git checkout main", "git stash",
                  "git restore --source=HEAD~1 .", "git revert HEAD"):
            self.assertTrue(agent.COPY_GIT.search(c), c)
        for c in ("git status", "git diff", "git log --oneline -3", "./gradlew build"):
            self.assertFalse(agent.COPY_GIT.search(c), c)
        self.assertTrue(self.copies.aims_at_project(f"cd {self.proj} && ./gradlew installDebug", self.proj))
        self.assertTrue(self.copies.aims_at_project(str(self.proj / "a.txt"), self.proj))
        self.assertFalse(self.copies.aims_at_project(str(self.proj) + "2/x.txt", self.proj))  # a sibling folder
        self.assertFalse(self.copies.aims_at_project(str(self.work / "a.txt"), self.proj))


class BackgroundCompactTest(unittest.TestCase):
    """Idle compaction before the prompt cache runs out (2026-11-24; first built 2026-11-08 on 15 minutes and 70%): a
    Claude chat on the 1-hour cache, big enough, is compacted in the ten minutes before that hour ends."""
    def setUp(self):
        import ai, chats, settings
        self.ai, self.chats = ai, chats
        self.runs = Path(tempfile.mkdtemp())
        chats.folder_of(self.runs).mkdir(parents=True, exist_ok=True)
        self.proj = Path(tempfile.mkdtemp())
        self.saved = (ai.RUNS, chats.session_facts, chats.turn_costs, dict(chats._TTL), ai.start, ai.all_jobs,
                      settings.load, ai.running_lane_of_chat, chats.mark_idle_compact, dict(ai.WATCHED))
        ai.RUNS = self.runs
        self.facts, self.ttl = {}, {}
        chats.session_facts = lambda sid: dict(self.facts.get(sid) or {})
        chats.turn_costs = lambda sid: chats._TTL.update({sid: self.ttl[sid]}) if sid in self.ttl else None
        self.started, self.marked = [], []
        ai.start = lambda folder, task, keep, opts, **k: self.started.append((k.get("chat"), task, opts, k))
        ai.all_jobs = lambda: []
        ai.running_lane_of_chat = lambda folder, chat: None
        chats.mark_idle_compact = lambda sessions, start, end=None, path=None: self.marked.append((sessions, start, end))
        settings.load = lambda: {"background_compact": True, "background_compact_tokens": 150000,
                                 "background_compact_before_minutes": 10}
        self.now = time.time()

    def tearDown(self):
        import settings
        (self.ai.RUNS, self.chats.session_facts, self.chats.turn_costs, ttl, self.ai.start, self.ai.all_jobs,
         settings.load, self.ai.running_lane_of_chat, self.chats.mark_idle_compact, watched) = self.saved
        self.ai.WATCHED.clear()
        self.ai.WATCHED.update(watched)
        self.chats._TTL.clear()
        self.chats._TTL.update(ttl)

    def chat(self, tokens=234000, idle_min=52, ttl=3600, **extra):
        c = self.chats.new(self.runs, self.proj, "t")
        c.pop("test", None)
        sid = "s-" + c["id"]
        c.update(session=sid, last={"ended": self.now - idle_min * 60, "model": "claude-opus-5-5"}, **extra)
        self.chats.save(self.runs, c)
        self.facts[sid] = {"tokens": tokens, "last_request": self.now - idle_min * 60, "last_message": self.now - idle_min * 60}
        if ttl:
            self.ttl[sid] = ttl
        return c["id"]

    def test_a_big_chat_on_the_hour_cache_is_compacted_before_the_hour_ends_once(self):
        cid = self.chat()
        self.assertEqual(self.ai.compact_idle(self.now), cid)
        who, task, opts, k = self.started[0]
        self.assertTrue(task.startswith("/compact ") and k.get("background") and k.get("internal"))
        self.assertEqual((opts["model"], opts["mode"], opts["effort"]), ("claude-opus-5-5", "read only", "low"))
        self.assertEqual(self.marked[0][0], ["s-" + cid])  # its line will say "while idle"
        self.assertIsNone(self.ai.compact_idle(self.now + 60))  # tried now: not again until the chat works on

    def test_only_inside_the_window_before_the_cache_runs_out(self):
        for idle in (5, 30, 49.5):  # inside the hour, too early: his next message is cheap and keeps every detail
            self.chat(idle_min=idle)
        self.chat(idle_min=59.5)  # less than a minute left: too late to be sure it reads the cache
        self.chat(idle_min=75)  # the window passed (the Mac slept): would pay full price
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.assertEqual(self.started, [])
        cid = self.chat(idle_min=50.5)
        self.assertEqual(self.ai.compact_idle(self.now), cid)

    def test_leaves_small_five_minute_busy_and_other_chats(self):
        self.chat(tokens=120000)               # under 150k
        self.chat(ttl=300)                     # the 5-minute cache: it would fire as he reads the answer
        self.chat(ttl=None)                    # cache not known
        self.chat(engine="chatgpt")            # ChatGPT compacts on its own
        self.chat(engine="gemini")
        self.chat(archived=True)
        self.chat(compact_failed_at=self.now)  # failed today
        self.chat(test=True)                   # a test run's
        self.chat(compacted_at=self.now)       # already compacted after its last message
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.assertEqual(self.started, [])

    def test_a_chat_that_is_running_waits(self):
        cid = self.chat()
        self.ai.running_lane_of_chat = lambda folder, chat: folder
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.ai.running_lane_of_chat = lambda folder, chat: None
        self.assertEqual(self.ai.compact_idle(self.now), cid)

    def test_one_at_a_time_and_can_be_switched_off(self):
        import settings
        self.chat()
        self.ai.all_jobs = lambda: [{"background_compact": True, "status": "running", "pid": os.getpid(), "started": time.time()}]
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.ai.all_jobs = lambda: []
        settings.load = lambda: {"background_compact": False}
        self.assertIsNone(self.ai.compact_idle(self.now))

    def test_the_settings_move_the_size_and_the_window(self):
        import settings
        cid = self.chat(tokens=110000, idle_min=40)
        settings.load = lambda: {"background_compact": True, "background_compact_tokens": 100000,
                                 "background_compact_before_minutes": 25}
        self.assertEqual(self.ai.compact_idle(self.now), cid)

    def test_the_clock_is_the_last_real_request_not_a_later_note(self):
        # the xhigh review: a run he stopped writes an interrupt line 20 minutes after Claude's last request; the cache's
        # hour runs from the request, so the window must too
        cid = self.chat(idle_min=55)
        sid = "s-" + cid
        self.facts[sid]["last_message"] = self.now - 35 * 60  # the interrupt note
        self.assertEqual(self.ai.compact_idle(self.now), cid)  # 55 min after the request: inside the window
        cid2 = self.chat(idle_min=75)
        self.facts["s-" + cid2]["last_message"] = self.now - 52 * 60  # by the note it would look due: it isn't
        self.started.clear()
        self.assertIsNone(self.ai.compact_idle(self.now + 1))
        no_req = self.chat()
        self.facts["s-" + no_req].pop("last_request")
        self.assertIsNone(self.ai.compact_idle(self.now + 2))

    def test_last_request_from_the_conversation_lines(self):
        import chats as c
        facts = {}
        line = lambda **d: json.dumps(d, separators=(",", ":")).encode()  # as Claude Code writes them
        c._fact_line(line(type="user", timestamp="2026-11-24T10:00:00Z", message={"content": "go"}), facts)
        c._fact_line(line(type="assistant", timestamp="2026-11-24T10:02:30Z",
                          message={"model": "claude-opus-5-5", "usage": {"input_tokens": 5, "cache_read_input_tokens": 200000}}), facts)
        start = c._when("2026-11-24T10:00:00Z")
        self.assertEqual(facts["last_request"], start)  # timed from the line it answered, not its long reply
        c._fact_line(line(type="user", timestamp="2026-11-24T10:20:00Z",
                          message={"content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}), facts)
        c._fact_line(line(type="assistant", timestamp="2026-11-24T10:20:01Z",
                          message={"model": "<synthetic>", "usage": {"input_tokens": 0}}), facts)
        self.assertEqual(facts["last_request"], start)  # neither the note nor a synthetic line moves it
        self.assertEqual(facts["last_message"], c._when("2026-11-24T10:20:01Z"))

    def test_not_while_he_is_in_it_or_it_waits_for_a_wake(self):
        cid = self.chat()
        self.ai.note_watched(cid)  # the page asked for it a moment ago
        self.assertIsNone(self.ai.compact_idle(self.now + 5))
        self.ai.WATCHED.clear()
        self.chats.update(self.runs, cid, seen=self.now - 120)  # he opened it after its run two minutes ago
        self.assertIsNone(self.ai.compact_idle(self.now + 5))
        self.chats.update(self.runs, cid, seen=self.now - 3000)
        import phonequeue
        (self.runs / "phonequeue.json").write_text(json.dumps({"parked": {cid: {"since": self.now}}}))
        self.assertIsNone(self.ai.compact_idle(self.now + 5))  # parked in away mode: it wakes with every detail
        (self.runs / "phonequeue.json").unlink()
        self.assertEqual(self.ai.compact_idle(self.now + 5), cid)

    def test_not_while_it_waits_out_a_claude_plan_limit(self):
        # the medium review of "Carry on after a plan limit resets": a compaction then hits the same limit, fails, and
        # can be running when the reset's wake comes (limitwait.py)
        w = {"engine": "claude", "name": "5-hour", "resets": self.now + 3600, "tries": 1, "set": self.now - 3000}
        cid = self.chat(limit_wait={**w, "state": "waiting"})
        self.chat(limit_wait={**w, "state": "woke", "how": "reset", "woke": self.now - 30})
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.assertEqual(self.started, [])
        self.chats.update(self.runs, cid, limit_wait={**w, "state": "gave_up"})  # no wake to come: compacted as any
        self.assertEqual(self.ai.compact_idle(self.now), cid)

    def wake_in(self, cid, minutes, **extra):
        """Its own wake-up (wake_me, wakeups.py) due this many minutes from self.now."""
        self.chats.update(self.runs, cid, wakeups=[{"id": "w1", "at": self.now + minutes * 60, "note": "check the drain",
                                                     "set": self.now - 3000, **extra}])

    def test_not_while_its_own_wake_up_comes_before_the_cache_runs_out(self):
        """The wake-ups review [1]: compacted at ~50 min, a wake_me(55) woke into a summary and lost its details, and the
        compaction was paid for nothing (the woken run reads the warm cache)."""
        cid = self.chat(idle_min=52)  # its cache runs out 8 minutes from now
        self.wake_in(cid, 3)
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.assertEqual(self.started, [])
        self.wake_in(cid, 7.9)  # (still before the end)
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.wake_in(cid, -2)  # due a moment ago, waiting for a lane or the run to end: it comes on the warm cache
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.assertEqual(self.started, [])

    def test_compacted_when_its_wake_up_comes_after_the_cache_would_run_out(self):
        cid = self.chat(idle_min=52)
        self.wake_in(cid, 20)  # the wake would write the whole chat again at full price: compacting first is cheaper
        self.assertEqual(self.ai.compact_idle(self.now), cid)

    def test_a_wake_up_that_waits_for_him_doesnt_stop_it(self):
        for waits in ("asks", "held:hit cap"):  # his reply starts the next run, not the wake-up
            cid = self.chat(idle_min=52)
            self.wake_in(cid, -2, waits=waits)
            self.assertEqual(self.ai.compact_idle(self.now), cid, waits)
            self.started.clear()

    def test_a_start_that_fails_is_tried_again_inside_the_window(self):
        cid = self.chat()
        def refuse(*a, **k):
            raise SystemExit("lanes busy")
        self.ai.start = refuse
        self.assertIsNone(self.ai.compact_idle(self.now))
        self.assertFalse(self.chats.load(self.runs, cid).get("compacted_at"))
        self.ai.start = lambda folder, task, keep, opts, **k: self.started.append((k.get("chat"), task, opts, k))
        self.assertEqual(self.ai.compact_idle(self.now + 60), cid)

    def test_the_window_that_ends_first_goes_first(self):
        later = self.chat(idle_min=51)
        sooner = self.chat(idle_min=57)
        self.assertEqual(self.ai.compact_idle(self.now), sooner)

    def test_settings_are_kept_in_bounds(self):
        import settings
        cid = self.chat(idle_min=50.5)
        settings.load = lambda: {"background_compact": True, "background_compact_tokens": 10,  # at least 50k
                                 "background_compact_before_minutes": 0.5}  # at least 2 minutes: 50.5 is outside
        self.assertIsNone(self.ai.compact_idle(self.now))
        settings.load = lambda: {"background_compact": True, "background_compact_tokens": 10,
                                 "background_compact_before_minutes": 600}  # at most 30: 50.5 is inside
        self.assertEqual(self.ai.compact_idle(self.now), cid)

    def test_its_line_says_it_was_idle(self):
        import chats as c
        path = Path(tempfile.mkdtemp()) / "idle.json"
        self.saved[8](["s1"], 1000.0, None, path=path)  # the real mark_idle_compact: compact_idle opens it
        self.saved[8](["s1", "s2"], 1001.0, 1030.0, path=path)  # the job ends: it takes the open span's place
        self.assertEqual(c.idle_spans("s1", path=path), [[1001.0, 1030.0]])
        self.assertTrue(c.was_idle_compact("s1", 1020.0, path=path))
        self.assertTrue(c.was_idle_compact("s2", 1100.0, path=path))  # a little after its end
        self.assertFalse(c.was_idle_compact("s1", 5000.0, path=path))  # a later compaction of his own
        self.assertFalse(c.was_idle_compact("s1", 1500.0, path=path))  # ten minutes on: not the idle one
        self.assertFalse(c.was_idle_compact("s3", 1020.0, path=path))
        idle = json.loads(c.compacted_line({"preTokens": 234000, "postTokens": 4000}, idle=True))
        self.assertEqual(idle["text"], "Compacted while idle, before the prompt cache expired · saved 230.0k tokens")
        self.assertTrue(idle["idle"])
        plain = json.loads(c.compacted_line({"preTokens": 234000, "postTokens": 4000}))
        self.assertEqual(plain["text"], "Compacted chat · saved 230.0k tokens")
        self.assertIn('compacted_line(shrunk.pop("meta", None), was_idle_compact(session_id, shrunk.pop("at", None)))',
                      (Path(__file__).resolve().parent.parent / "chats.py").read_text())

    def test_memory_card_drops_the_boilerplate(self):
        import chats
        s = ("This session is being continued from a previous conversation that ran out of context. The summary below "
             "covers it.\n\n<tools-used-before-summary>Bash, Edit</tools-used-before-summary>\nSummary:\n1. He asked for X."
             "\n\nIf you need specific details from before compaction (like exact code), read the transcript at: /x.jsonl")
        self.assertEqual(chats.memory_text(s), "1. He asked for X.")


class PeerAckTest(unittest.TestCase):
    """Every message from another chat gets a reply (2026-11-08: "done, the phone is yours" went unanswered)."""
    def test_a_message_never_answered_is_owed_and_an_ack_is_not(self):
        import peers
        got = [{"from": "Keyboard skin startup delay", "from_key": "gc~2", "text": "Done: phone is yours", "at": 100},
               {"from": "Keyboard skin startup delay", "from_key": "gc~2", "text": "Got it", "at": 110, "ack": True}]
        self.assertEqual([g["text"] for g in peers.owed_acks(got, [])], ["Done: phone is yours"])
        self.assertEqual(peers.owed_acks(got, [{"key": "gc~2", "name": "x", "at": 120}]), [])
        self.assertEqual(peers.owed_acks(got, [{"key": None, "name": "keyboard skin startup delay", "at": 120}]), [])
        self.assertEqual(len(peers.owed_acks(got, [{"key": "gc~2", "at": 50}])), 1)  # sent before it came: still owed

    def test_the_note_asks_for_an_ack_but_an_ack_asks_for_nothing(self):
        import peers
        self.assertIn("ack true", peers.message_note([{"from": "A", "text": "FYI"}]))
        note = peers.message_note([{"from": "A", "text": "Got it", "ack": True}])
        self.assertIn("don't reply", note)
        self.assertNotIn("Acknowledge", note)
        self.assertTrue(peers.ack_note([{"from": "A", "text": "x"}]).startswith("(Before you finish, from ai"))

    def test_an_ack_travels_with_the_message(self):
        import peers
        runs = Path(tempfile.mkdtemp())
        saved = peers.others
        peers.others = lambda folder, me, runs=None, elsewhere=False: [] if elsewhere else [
            {"key": "proj~2", "name": "Other", "project": "proj", "started": 1}]
        try:
            told = {}
            ok, _ = peers.send(Path("/tmp/proj"), "proj", "Me", "Got it", runs=runs, ack=True, told=told)
        finally:
            peers.others = saved
        self.assertTrue(ok)
        self.assertEqual((told["key"], told["name"]), ("proj~2", "Other"))
        _, msgs, _ = peers.take_all((runs / "proj~2.inbox").read_text().splitlines())
        self.assertTrue(msgs[0]["ack"])
        self.assertTrue(peers.pending_entry(msgs[0])["ack"])

if __name__ == "__main__":
    unittest.main()
