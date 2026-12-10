"""The finish bar (finishbar.py): his "don't come back until…" holds a job until its own report meets it.
No model is called: the checker's answers are faked."""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import finishbar  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def fake(**verdict):
    async def ask(prompt):
        fake.prompts.append(prompt)
        return json.dumps(verdict)
    return ask


fake.prompts = []


class Detect(unittest.TestCase):
    def test_his_bars(self):
        for t in ["unless each and every one is pixel perfect..dont come to me",
                  "Don't come back until all seven match the references.",
                  "dont come back to me till the animations work",
                  "only come back when every face is done",
                  "come back only once you've tested always-on",
                  "do not return until it's pixel perfect",
                  "keep going until all of them match",
                  "don't stop until every test passes"]:
            self.assertTrue(finishbar.detect(t), t)

    def test_ordinary_messages(self):
        for t in ["come back to me with options", "I'll be away until tomorrow", "wait until I unlock the phone",
                  "make the font bigger", "don't come to the office", "show me the new face",
                  "keep it simple until we know more"]:
            self.assertIsNone(finishbar.detect(t), t)

    def test_a_long_message_keeps_the_sentence(self):
        t = "Lots of context here. " * 30 + "Unless each one is pixel perfect dont come to me. " + "More words. " * 20
        got = finishbar.detect(t)
        self.assertIn("pixel perfect dont come to me", got)
        self.assertLessEqual(len(got), 400)


class Store(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_noted_replaced_and_cleared(self):
        self.assertIsNone(finishbar.note("c1", "make it blue", self.runs))
        finishbar.note("c1", "dont come back until all seven match", self.runs)
        self.assertIn("all seven", finishbar.bar_of("c1", self.runs)["text"])
        finishbar.note("c1", "only come back when the watch shows it", self.runs)
        self.assertIn("watch shows it", finishbar.bar_of("c1", self.runs)["text"])
        self.assertIsNone(finishbar.bar_of("c2", self.runs))
        finishbar.note("c2", "dont come back until the tests pass", self.runs)
        self.assertTrue(finishbar.clear("c1", self.runs))
        self.assertIsNone(finishbar.bar_of("c1", self.runs))
        self.assertIn("tests pass", finishbar.bar_of("c2", self.runs)["text"])  # another chat's bar stays (2026-11-18)
        import json
        self.assertEqual(set(json.loads(finishbar.file(self.runs).read_text())), {"c2"})
        self.assertFalse(finishbar.clear("c1", self.runs))

    def test_the_phone_note_isnt_part_of_it(self):
        import chats
        note = "\n\n(Rohit's default device is his phone, adb -s 1.2.3.4:5555: use it unless the task needs another.)"
        msg = "Don't come back until all three files exist." + note
        if chats.PHONE_NOTE.search("\n\n" + msg):
            finishbar.note("c3", msg, self.runs)
            self.assertEqual(finishbar.bar_of("c3", self.runs)["text"], "Don't come back until all three files exist.")

    def test_the_ledger_notes_it(self):
        import ledger
        ledger.said("c9", "unless every face is pixel perfect dont come to me", self.runs)
        self.assertTrue(finishbar.bar_of("c9", self.runs))
        self.assertEqual(ledger.latest("c9", self.runs), "unless every face is pixel perfect dont come to me")


class AtEnd(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        finishbar.note("c1", "unless each and every one is pixel perfect dont come to me", self.runs)

    def run_end(self, tries=0, report="Not pixel perfect yet: Lime's ring differs.", **verdict):
        return asyncio.run(finishbar.at_end("c1", "make all seven", report, tries, self.runs, ask=fake(**verdict)))

    def test_short_of_the_bar_is_sent_back(self):
        got = self.run_end(applies=True, met=False, blocked=False, gaps=["Lime's ring differs"])
        self.assertEqual(got["action"], "send_back")
        self.assertTrue(got["note"].startswith(finishbar.PREFIX))
        self.assertIn("pixel perfect", got["note"])
        self.assertIn("- Lime's ring differs", got["note"])
        self.assertNotIn("80%", got["note"])  # (the 80% rule it outranked is gone, 2026-11-25)
        self.assertIn("(Sent back 1 of 3.)", got["note"])
        self.assertTrue(finishbar.bar_of("c1", self.runs))

    def test_met_clears_the_bar(self):
        got = self.run_end(report="All seven match, measured.", applies=True, met=True, blocked=False, gaps=[])
        self.assertEqual(got["action"], "met")
        self.assertIsNone(finishbar.bar_of("c1", self.runs))

    def test_blocked_ends(self):
        self.assertEqual(self.run_end(applies=True, met=False, blocked=True, gaps=["needs his pick"])["action"], "blocked")

    def test_three_send_backs_then_short(self):
        got = self.run_end(tries=3, applies=True, met=False, blocked=False, gaps=["x"])
        self.assertEqual(got["action"], "short")

    def test_doesnt_apply_ends(self):
        self.assertEqual(self.run_end(applies=False, met=False, blocked=False, gaps=[])["action"], "end")

    def test_checker_failure_never_holds(self):
        async def broken(prompt):
            raise RuntimeError("down")
        got = asyncio.run(finishbar.at_end("c1", "x", "report", 0, self.runs, ask=broken))
        self.assertEqual(got["action"], "end")

        async def junk(prompt):
            return "no json here"
        self.assertEqual(asyncio.run(finishbar.at_end("c1", "x", "report", 0, self.runs, ask=junk))["action"], "end")

    def test_no_bar_no_check(self):
        fake.prompts.clear()
        got = asyncio.run(finishbar.at_end("other", "x", "report", 0, self.runs, ask=fake(met=False)))
        self.assertEqual(got["action"], "end")
        self.assertEqual(fake.prompts, [])


class Shown(unittest.TestCase):
    def test_the_send_back_is_a_note(self):
        note = finishbar.send_back_note("all seven match", ["Lime differs", "Sage font"], 2)
        self.assertEqual(finishbar.shown(note),
                         "🎯 ai sent it back: your finish bar isn't met yet (2 of 3): Lime differs; Sage font")
        self.assertIsNone(finishbar.shown("make it blue"))
        import ledger
        import lessons
        self.assertTrue(ledger._internal(note) or ledger.his_words(note) == "")
        self.assertEqual(lessons.his_words(note, Path("/tmp/none.jsonl")), "")


class Wiring(unittest.TestCase):
    def test_both_engines_check_the_bar_before_ending(self):
        for f in ("agent.py", "codex_agent.py"):
            src = (ROOT / f).read_text()
            self.assertIn("finishbar.at_end(chat_now()", src, f)
            self.assertIn('bar_state["tries"] += 1', src, f)
        self.assertIn("finishbar.shown(", (ROOT / "chats.py").read_text())
        self.assertIn("barChip(c)", (ROOT / "web" / "app.html").read_text())
        self.assertIn("/api/bar/", (ROOT / "webapp.py").read_text())
        self.assertIn("finishbar.py", (ROOT / "install.sh").read_text())


if __name__ == "__main__":
    unittest.main()
