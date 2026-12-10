"""Rules from repeated corrections (lessons.py): reading his words only, finding the right message, drafting only
points made twice, and adding a rule to a file with Undo. No model is called: its answers are faked.
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lessons  # noqa: E402

F = Path("/tmp/none.jsonl")
NOTE = "(The phone is Rohit's phone: always use adb -s 1.2.3.4:5555. Other devices may be connected; leave them alone.)"


def ai_notes():
    """The phone notes as ai.py writes them, taken from its source with a stand-in name and address."""
    import re
    src = (Path(__file__).resolve().parent.parent / "ai.py").read_text()
    block = src[src.index('if opts["mode"] == "device" and PHONE'):]
    block = block[:block.index("try:  # the terminal tab")]
    notes = []
    for m in re.finditer(r'prompt \+= \(?((?:f"[^"]*"\s*)+)\)?', block):
        text = "".join(re.findall(r'f"([^"]*)"', m.group(1))).replace("\\n", "\n")
        notes.append(text.replace("{NAME}", "Rohit").replace("{PHONE}", "1.2.3.4:5555").strip())
    assert len(notes) == 2, notes
    return notes


def record(kind, text, at="2026-11-08T10:00:00Z", rid=None, **more):
    d = {"type": kind, "timestamp": at, "message": {"content": [{"type": "text", "text": text}]}, **more}
    if rid:
        d["message"]["id"] = rid
    return json.dumps(d, separators=(",", ":"))  # as Claude Code and ai write them


class HisWords(unittest.TestCase):
    def test_his_words_kept_ai_notes_dropped(self):
        self.assertEqual(lessons.his_words("don't ask me before installing\n\n" + NOTE, F), "don't ask me before installing")
        self.assertEqual(lessons.his_words(NOTE, F), "")
        for note in ai_notes():  # the notes ai.py adds now (2026-11-11: the Pixel by default, any device allowed)
            self.assertEqual(lessons.his_words("install it\n\n" + note, F), "install it")
        self.assertEqual(lessons.his_words("(From ai: Rohit changed the effort to high while you worked, so you were "
                                           "stopped after your last step. Carry on.)", F), "")
        self.assertEqual(lessons.his_words("From ai: the same failure has now happened 3 times:\nboom", F), "")
        self.assertEqual(lessons.his_words("<task-notification>x</task-notification>", F), "")

    def test_team_review_keeps_only_his_words(self):
        review = ("(From ChatGPT, your teammate in this chat, who reviewed your work, round 1 of 4)\nCHANGES NEEDED\n- x"
                  "\n\n(From ai: note.)\n\n" + NOTE)
        self.assertEqual(lessons.his_words(review, F), "")  # the phone note alone after it is not his (2026-11-08)


class Messages(unittest.TestCase):
    def test_messages_with_the_reply_before(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
            fh.write("\n".join([
                record("user", "please build the widget for me today", "2026-11-08T09:00:00Z"),
                record("assistant", "Done, it's ready.", "2026-11-08T09:05:00Z", rid="m1"),
                record("assistant", "Installed too.", "2026-11-08T09:05:01Z", rid="m1"),
                record("user", "ok", "2026-11-08T09:06:00Z"),  # too short to be anything
                record("user", "you said done but you never tested it on my phone", "2026-11-08T09:07:00Z"),
                record("user", "a meta line that is long enough to count", isMeta=True),
            ]))
        got = lessons.messages(Path(fh.name))
        self.assertEqual([m["text"] for m in got], ["please build the widget for me today",
                                                     "you said done but you never tested it on my phone"])
        self.assertEqual(got[1]["before"], "Done, it's ready. Installed too.")
        self.assertNotEqual(got[0]["key"], got[1]["key"])


def batch():
    return [{"key": f"k{i}xxxxxxxxxxxxx", "at": time.time() - 3600 * i, "chat": f"c{i % 2}", "name": f"Chat {i}",
             "project": "X", "folder": "/Users/r/AndroidStudioProjects/X", "before": "", "text": t}
            for i, t in enumerate(["please make the icons bigger", "you said done but never tested it",
                                   "stop asking me things you can answer yourself"])]


class Finding(unittest.TestCase):
    def test_the_message_is_found_by_its_words_not_its_number(self):
        fake = lambda *a: json.dumps({"items": [{"i": 0, "starts": "you said done but never", "lesson": "Test before done"}]})
        got = lessons.find_lessons(batch(), "Rohit", ask_fn=fake)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["quote"], "you said done but never tested it")  # message 1, though it said 0

    def test_unmatched_words_are_dropped(self):
        fake = lambda *a: json.dumps({"items": [{"i": 1, "starts": "something he never wrote", "lesson": "x"}]})
        self.assertEqual(lessons.find_lessons(batch(), "Rohit", ask_fn=fake), [])


def lesson(i, chat, at, text="Test on the phone"):
    return {"id": f"l{i}", "at": at, "chat": chat, "name": f"Chat {chat}", "project": "X",
            "folder": "/Users/r/AndroidStudioProjects/X", "quote": f"words {i}", "lesson": text}


class Drafting(unittest.TestCase):
    def run_draft(self, found, made=(), rule="Test on his real phone, not the emulator."):
        fake = lambda *a: json.dumps({"rules": [{"rule": rule, "scope": "all", "project": "",
                                                  "lessons": [x["id"] for x in found]}]})
        return lessons.draft_rules(found, list(made), "Rohit", Path("/nonexistent"), ask_fn=fake)

    def test_twice_in_different_chats_makes_a_rule(self):
        now = time.time()
        got = self.run_draft([lesson(1, "a", now - 100), lesson(2, "b", now - 50)])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["status"], "open")
        self.assertEqual(got[0]["lessons"], ["l1", "l2"])

    def test_the_same_moment_said_twice_is_not_enough(self):
        now = time.time()
        self.assertEqual(self.run_draft([lesson(1, "a", now - 100), lesson(2, "a", now - 40)]), [])
        self.assertEqual(len(self.run_draft([lesson(1, "a", now - 4000), lesson(2, "a", now - 40)])), 1)

    def test_never_suggested_twice(self):
        now = time.time()
        made = [{"rule": "Test on his real phone, not the emulator.", "status": "dismissed"}]
        self.assertEqual(self.run_draft([lesson(1, "a", now - 100), lesson(2, "b", now - 50)], made), [])

    def test_old_lessons_dont_count(self):
        old = time.time() - (lessons.KEEP_DAYS + 1) * 86400
        self.assertEqual(self.run_draft([lesson(1, "a", old), lesson(2, "b", old)]), [])


class Adding(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        lessons.DIR = self.tmp / "lessons"
        lessons.RULES, lessons.LESSONS = lessons.DIR / "rules.json", lessons.DIR / "lessons.jsonl"
        self.root = self.tmp / "Projects"
        (self.root / "X").mkdir(parents=True)
        (self.root / "AGENTS.md").write_text("# Existing rules\n\n- be nice\n")
        self.ai = SimpleNamespace(settings=SimpleNamespace(load=lambda: {"name": "Rohit", "projects": str(self.root)}),
                                  project_label=lambda f: Path(f).name)
        lessons._write_json(lessons.RULES, [{"id": "abc123", "rule": "Test on his real phone.", "scope": "project",
                                             "project": "X", "folder": str(self.root / "X"), "lessons": ["l1", "l2"],
                                             "status": "open", "at": time.time()}])

    def test_add_for_all_then_undo(self):
        body = (self.root / "AGENTS.md").read_text()
        got = lessons.act(self.ai, "abc123", "add", "Test on his real phone, every time.", "all")
        self.assertTrue(got["ok"], got)
        text = (self.root / "AGENTS.md").read_text()
        self.assertTrue(text.startswith(body.rstrip()))
        self.assertIn("# Rules from Rohit's repeated corrections", text)
        self.assertIn("- Test on his real phone, every time. (added ", text)
        self.assertEqual(lessons.open_rules(self.ai), [])
        lessons.act(self.ai, "abc123", "add", "", "all")  # added already: not twice
        self.assertEqual(text, (self.root / "AGENTS.md").read_text())
        self.assertTrue(lessons.act(self.ai, "abc123", "undo")["ok"])
        self.assertNotIn("Test on his real phone, every time.", (self.root / "AGENTS.md").read_text())
        self.assertEqual(len(lessons.open_rules(self.ai)), 1)

    def test_add_for_the_project_makes_its_agents_md(self):
        got = lessons.act(self.ai, "abc123", "add", "", "project")
        self.assertTrue(got["ok"], got)
        self.assertIn("- Test on his real phone. (added ", (self.root / "X" / "AGENTS.md").read_text())

    def test_a_project_with_only_claude_md_gets_it_there(self):
        (self.root / "X" / "CLAUDE.md").write_text("# X\n")
        lessons.act(self.ai, "abc123", "add", "", "project")
        self.assertIn("Test on his real phone.", (self.root / "X" / "CLAUDE.md").read_text())
        self.assertFalse((self.root / "X" / "AGENTS.md").exists())

    def test_dismiss(self):
        self.assertTrue(lessons.act(self.ai, "abc123", "dismiss")["ok"])
        self.assertEqual(lessons.open_rules(self.ai), [])
        self.assertEqual((self.root / "AGENTS.md").read_text(), "# Existing rules\n\n- be nice\n")


class Standing(unittest.TestCase):
    """His standing instructions, said once (2026-11-18): offered as project rules without a second time."""
    def test_finder_keeps_the_kind_and_only_filters(self):
        fake = lambda *a: json.dumps({"items": [
            {"i": 0, "starts": "please use all my complications", "kind": "standing", "lesson": "Show every complication"},
            {"i": 1, "starts": "you said done but never", "kind": "correction", "lesson": "Test before done"}]})
        b = [{**batch()[0], "text": "please use all my complications on every face", "key": "k0"}] + batch()[1:]
        got = lessons.find_lessons(b, "Rohit", ask_fn=fake)
        self.assertEqual([g["kind"] for g in got], ["standing", "correction"])
        self.assertEqual([g["kind"] for g in lessons.find_lessons(b, "Rohit", ask_fn=fake, only="standing")], ["standing"])

    def test_said_once_is_enough_and_goes_to_its_project(self):
        now = time.time()
        one = {**lesson(1, "a", now - 100, "Show every complication"), "kind": "standing", "project": "Snappy",
               "folder": "/Users/r/AndroidStudioProjects/Snappy"}
        fake = lambda *a: json.dumps({"rules": [{"rule": "Show every complication he set.", "scope": "all", "project": "",
                                                  "lessons": ["l1"]}]})
        got = lessons.draft_rules([one], [], "Rohit", Path("/nonexistent"), ask_fn=fake)
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["scope"], got[0]["project"], got[0]["kind"]), ("project", "Snappy", "standing"))

    def test_a_correction_once_still_isnt_enough(self):
        now = time.time()
        fake = lambda *a: json.dumps({"rules": [{"rule": "Test first.", "scope": "all", "project": "", "lessons": ["l1"]}]})
        self.assertEqual(lessons.draft_rules([lesson(1, "a", now - 100)], [], "Rohit", Path("/nonexistent"), ask_fn=fake), [])

    def test_already_suggested_isnt_offered_again(self):
        now = time.time()
        one = {**lesson(1, "a", now - 100), "kind": "standing"}
        fake = lambda *a: json.dumps({"rules": [{"rule": "Show every complication he set.", "scope": "project",
                                                  "project": "X", "lessons": ["l1"]}]})
        made = [{"rule": "Show every complication he set.", "status": "dismissed"}]
        self.assertEqual(lessons.draft_rules([one], made, "Rohit", Path("/nonexistent"), ask_fn=fake), [])

    def test_the_prompts_ask_for_standing_instructions(self):
        self.assertIn("STANDING INSTRUCTIONS", lessons.FINDER)
        self.assertIn('"kind": "correction" | "standing"', lessons.FINDER)
        self.assertIn("STANDING is a lasting instruction", lessons.DRAFTER)

    def test_added_under_its_own_heading_with_his_instruction(self):
        tmp = Path(tempfile.mkdtemp())
        lessons.DIR = tmp / "lessons"
        lessons.RULES, lessons.LESSONS = lessons.DIR / "rules.json", lessons.DIR / "lessons.jsonl"
        root = tmp / "Projects"
        (root / "X").mkdir(parents=True)
        ai = SimpleNamespace(settings=SimpleNamespace(load=lambda: {"name": "Rohit", "projects": str(root)}),
                             project_label=lambda f: Path(f).name)
        lessons._write_json(lessons.RULES, [{"id": "st1", "rule": "Show every complication.", "scope": "project",
                                             "project": "X", "folder": str(root / "X"), "lessons": ["l1"],
                                             "status": "open", "at": time.time(), "kind": "standing"}])
        self.assertEqual(lessons.open_rules(ai)[0]["kind"], "standing")
        self.assertTrue(lessons.act(ai, "st1", "add", "", "project")["ok"])
        text = (root / "X" / "AGENTS.md").read_text()
        self.assertIn("# Rohit's standing instructions", text)
        self.assertIn("- Show every complication. (added ", text)
        self.assertIn("from his instruction)", text)
        self.assertTrue(lessons.act(ai, "st1", "undo")["ok"])
        self.assertNotIn("Show every complication.", (root / "X" / "AGENTS.md").read_text())

    def test_backfill_reads_older_messages_for_standing_only(self):
        src = (Path(__file__).resolve().parent.parent / "lessons.py").read_text()
        self.assertIn('if not seen.get("standing_backfill")', src)
        self.assertIn('find_lessons(batch, name, only="standing")', src)
        self.assertIn('seen["standing_backfill"] = True', src)


if __name__ == "__main__":
    unittest.main()


class RuleCardFolded(unittest.TestCase):
    """Rohit, 2026-11-25: the Suggested rule card took too much room on the phone; it is folded by default."""
    def test_folded_by_default_and_opens_with_a_tap(self):
        src = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
        card = src[src.index("function ruleCard(r, of){"):src.index("async function ruleAct(")]
        self.assertIn("open = editing || !!S.ruleShow[r.id]", card)  # shut unless he opened it (or is editing)
        self.assertIn('data-ruletoggle="${esc(r.id)}" aria-expanded="${open}"', card)
        self.assertIn('<div class="mrbody">', card)
        self.assertIn(".mrule .mrbody{display:none", src)
        self.assertIn(".mrule.mropen .mrbody{display:block}", src)
        self.assertIn("ruleShow: {}", src)
        click = src[src.index('const rt = t.closest("[data-ruletoggle]")'):][:400]
        self.assertIn("if (S.ruleEdit?.id === id) return;", click)  # editing keeps it open
