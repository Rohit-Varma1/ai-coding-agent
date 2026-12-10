"""Team mode: the teammate ends every review and plan critique with what it checked (team.CHECKED_SHAPE), and that part
is never read as a review point (2026-11-09).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import team  # noqa: E402

CHECKED = ("\n\n{head}\nRead in full: Keys.kt\n- Only searched or skimmed: Theme.kt\nRan: ./gradlew test, 212 passed\n"
           "Not looked at: nothing")


class Checked(unittest.TestCase):
    def test_prompts_ask_for_it_and_for_a_thorough_look(self):
        for p in (team.REVIEW_ASK, team.PLAN_ASK):
            self.assertIn("a line with only the word CHECKED", p)
            self.assertIn("as thorough", p)
        self.assertIn("Read every changed file in full", team.REVIEW_ASK)
        self.assertNotIn("at most 8", team.REVIEW_ASK)
        self.assertNotIn("at most 6", team.PLAN_ASK)
        self.assertNotIn("over-engineering", team.TEAMMATE_RULES)
        team.PLAN_ASK.format(lead="Claude", owner="Rohit", briefing="b")  # no stray placeholders
        team.REVIEW_ASK.format(lead="Claude", owner="Rohit", briefing="b")

    def test_split_in_any_heading_style(self):
        for head in ("CHECKED", "**CHECKED**", "CHECKED:", "## CHECKED", "`CHECKED`"):
            body, checked = team.split_checked("APPROVED\n- [FYI · rare · read in code] a.kt:3: x" + CHECKED.format(head=head))
            self.assertEqual(body, "APPROVED\n- [FYI · rare · read in code] a.kt:3: x", head)
            self.assertTrue(checked.startswith("Read in full: Keys.kt"), head)
            self.assertIn("212 passed", checked)
        self.assertEqual(team.split_checked("APPROVED\n- checked it"), ("APPROVED\n- checked it", ""))
        self.assertEqual(team.split_checked(""), ("", ""))
        # the word inside a sentence is not the heading
        self.assertEqual(team.split_checked("APPROVED\nI CHECKED the keys")[1], "")

    def test_never_a_point_and_never_blocks(self):
        r = "APPROVED\n- [FYI · rare · read in code] a.kt:3: x" + CHECKED.format(head="CHECKED")
        self.assertEqual(len(team.review_points(r)), 1)
        self.assertEqual(team.review_verdict(r), "approved")
        self.assertNotIn("Keys.kt", team.for_lead(r))
        old = "CHANGES NEEDED\n- fix x" + CHECKED.format(head="CHECKED")  # untagged, older shape
        self.assertEqual([p["text"] for p in team.review_points(old)], ["fix x"])
        self.assertEqual(team.for_lead(old), "CHANGES NEEDED\n- fix x")

    def test_the_card_gets_it_folded(self):
        import chats
        crit = ("SUGGESTIONS\n- use a shader" + CHECKED.format(head="CHECKED"))
        msg = team.plan_note("chatgpt", crit, 1, 3)
        items = chats._team_items(msg, Path("/x"))
        card = json.loads(items[0][1])
        self.assertEqual(card["text"], "SUGGESTIONS\n- use a shader")
        self.assertIn("212 passed", card["checked"])
        review = "CHANGES NEEDED\n- [must fix · every time · reproduced] a.kt:1: y" + CHECKED.format(head="CHECKED")
        card = json.loads(chats._team_items(team.review_note("chatgpt", review, 1, 3), Path("/x"))[0][1])
        self.assertNotIn("Read in full", card["text"])
        self.assertIn("Keys.kt", card["checked"])

    def test_extra_high_by_default(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(team.partner_choice(Path(d), "c", "chatgpt", {})["effort"], "xhigh")


if __name__ == "__main__":
    unittest.main()


class InShort(unittest.TestCase):
    R = ("CHANGES NEEDED\nIN SHORT: Code: no problems you'd hit (1 rare one, FYI) · Report: one timing number was wrong\n"
         "- [must fix · every time · read in code · report] f3.txt:7: the report says 34-61 ms; it was 34-171 ms.\n"
         "- [FYI · rare · reproduced · code] server.mjs:317: a restart can undo the pause.\n\nCHECKED\nRead in full: server.mjs")

    def test_the_plain_line_and_a_fair_label(self):
        self.assertEqual(team.in_short(self.R), "Code: no problems you'd hit (1 rare one, FYI) · Report: one timing number was wrong")
        self.assertEqual(team.review_verdict(self.R), "approved")  # a report point is FYI (Rohit, 2026-11-28)
        self.assertEqual(team.review_label(self.R), "approved")
        self.assertEqual(team.review_label(self.R.replace("read in code · report", "read in code · code")), "changes")
        self.assertEqual(team.review_label("CHANGES NEEDED\n- [must fix · every time · reproduced] a.kt: x"), "changes")
        self.assertEqual([p["about"] for p in team.review_points(self.R)], ["report", "code"])
        self.assertIn("IN SHORT:", team.REVIEW_ASK)

    def test_the_card_gets_them(self):
        import chats
        card = json.loads(chats._team_items(team.review_note("chatgpt", self.R, 1, 3), Path("/x"))[0][1])
        self.assertEqual(card["label"], "approved")  # a report point is FYI now (2026-11-28)
        old = "(From ChatGPT, your teammate in this chat, who reviewed your work, round 1 of 3)\n" + self.R
        was = json.loads(chats._team_items(old, Path("/x"))[0][1])  # sent back under the older rules: kept as it was
        self.assertEqual((was["verdict"], was["label"]), ("changes", "report"))  # its old "report fix" pill (xhigh review)
        self.assertTrue(card["short"].startswith("Code: no problems"))
        self.assertIn("server.mjs", card["checked"])
