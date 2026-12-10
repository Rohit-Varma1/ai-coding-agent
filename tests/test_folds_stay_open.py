"""A fold you open in a chat stays open while the chat is redrawn (Rohit, 2026-11-12: reading one chat's full answer
to another, "tap to read", it closed by itself every few seconds of a running job and he had to keep opening it).
The page rewrites the chat every 2 s while a job runs; folds were reopened from a fixed list of kinds, and that card
had joined after the list was written. Now every fold in the chat is remembered, so a new kind of card can't miss it.
Reproduced on a copy of the page with a real run: closed after 3.9 s and the view jumped 532 -> 258 px; with this,
open through 9 redraws and the job's end, 0 px of movement."""
import re
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class EveryFoldIsRemembered(unittest.TestCase):
    def test_reopened_after_a_redraw_whatever_its_kind(self):
        self.assertIn('col.querySelectorAll("details").forEach(d => { if (MEM_OPEN.has(foldKey(d))) d.open = true; });', PAGE)

    def test_opening_or_closing_any_fold_in_the_chat_is_noted(self):
        self.assertIn('if (d.closest?.("#col")) MEM_OPEN[d.open ? "add" : "delete"](foldKey(d)); }, true);', PAGE)

    def test_no_fixed_list_of_kinds_left(self):
        self.assertNotIn('details.memory, details.pcheck, details.askq, details.hfold', PAGE)

    def test_the_full_answer_card_is_a_fold_the_rule_covers(self):
        self.assertIn('<details class="lans"><summary>', PAGE)

    def test_every_fold_has_a_key_that_holds_across_redraws(self):
        a = PAGE.index("function foldKey(d){")
        key = PAGE[a:PAGE.index('document.addEventListener("toggle"', a)]  # (the sheet has a toggle listener of its own earlier)
        self.assertIn("d.dataset.mk ||", key)  # its own mark, or
        self.assertIn(':scope>summary', key)  # its heading and size (no fade-in class, no position)
        self.assertNotIn("enter", key)

    def test_folds_outside_the_chat_keep_their_own_memory(self):
        # the lessons list remembers its own ("What you said"); only folds in the chat column use MEM_OPEN
        self.assertIn('S.ruleOpen?.[r.id] ? " open" : ""', PAGE)
        folds = re.findall(r'<details class="([a-z]+)', PAGE)
        self.assertTrue({"lans", "pcheck", "askq", "memory", "hfold"} <= set(folds), folds)


if __name__ == "__main__":
    unittest.main()
