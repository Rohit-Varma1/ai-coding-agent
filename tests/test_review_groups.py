"""A review's points by what the lead does with them (Rohit, 2026-11-25: "so lead will still fix all... even if its
rare?"): fix now, check first (does it really happen? fix only if it does), later (on his Left for later list, not
fixed now), FYI. Only fix now and check first send the work back."""
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

REVIEW = """CHANGES NEEDED
IN SHORT: Result: close · Work: two bugs · Report: one number wrong
- [must fix · sometimes · reproduced · result · fix now] Home close lands on an old picture with two status bars.
- [must fix · every time · read in code · code · fix now] Wi-Fi doesn't reconnect after native off.
- [must fix · sometimes · read in code · code · check first] The kept Home picture goes stale on another Home page.
- [must fix · every time · reproduced · report · fix now] "0 ms" was really 99 ms.
- [should fix · rare · read in code · code · later] Read the log once with logcat -d before guessing.
- [FYI · every time · read in code · result] Android's own 0.3 s exit.
"""
ONLY_LATER = """CHANGES NEEDED
- [should fix · rare · read in code · code · later] a 1-in-10,000 race.
- [FYI · every time · read in code · report] naming."""


class TheReviewerIsTold(unittest.TestCase):
    def test_the_fifth_tag_and_when_to_send_it_back(self):
        a = team.REVIEW_ASK
        self.assertIn("what {lead} does with it: fix now, check first, or later", a)
        self.assertIn("check first: a problem you found by reading the code but did not see happen", a)
        self.assertIn("later: worth doing but small or rare", a)
        self.assertIn("CHANGES NEEDED only if at least one point is fix now or check first", a)


class Groups(unittest.TestCase):
    def test_each_point_in_its_group(self):
        self.assertEqual([p["do"] for p in team.review_points(REVIEW)],
                         ["fix now", "fix now", "check first", "fyi", "later", "fyi"])  # (the report point: FYI)
        self.assertEqual(team.groups(REVIEW), {"now": 2, "check": 1, "later": 1, "fyi": 2})

    def test_only_fix_now_and_check_first_send_it_back(self):
        self.assertEqual(team.review_verdict(REVIEW), "changes")
        self.assertEqual(team.review_verdict(ONLY_LATER), "approved")

    def test_a_guess_never_sends_it_back(self):
        p = team.review_points("CHANGES NEEDED\n- [must fix · every time · suspected · code · fix now] might leak.")[0]
        self.assertEqual((p["do"], p["blocks"]), ("later", False))

    def test_a_report_point_never_sends_it_back(self):  # (Rohit, 2026-11-28: "they should focus on task at hand")
        for do in ("check first", "fix now", "later"):
            p = team.review_points(f"CHANGES NEEDED\n- [must fix · every time · reproduced · report · {do}] 0 ms is 99.")[0]
            self.assertEqual((p["do"], p["blocks"]), ("fyi", False))

    def test_release_notes_and_case_tables_are_the_leads_paperwork(self):
        for words in ("The release notes cite build 698, not 699.", "CASES.md has no line for the Fold.",
                      "Add the 07:17 close to the case table."):
            p = team.review_points(f"CHANGES NEEDED\n- [must fix · every time · read in code · code · fix now] {words}")[0]
            self.assertEqual((p["about"], p["do"], p["blocks"]), ("report", "fyi", False))

    def test_rare_waits_unless_it_could_hurt(self):
        rare = lambda words: team.review_points(f"x\n- [must fix · rare · reproduced · code · fix now] {words}")[0]["do"]
        self.assertEqual(rare("Two taps within 50 ms draw the strip twice."), "later")
        for words in ("A restart mid-save can crash the service.", "Concurrent pushes lose his answered check.",
                      "The token is written to a world-readable file.", "It can delete the wrong alarm."):
            self.assertEqual(rare(words), "fix now", words)
        for words in ("Focus is lost after rotation.", "private fun draw() repaints twice.", "The design token is misnamed.",
                      "the state is lost when the view detaches"):  # (the medium review: these matched "lose", "private", "token")
            self.assertEqual(rare(words), "later", words)
        # a rare should fix waits, whatever its words (real run 2026-11-28: "could crash with OverflowError" on a 100-digit hour)
        p = team.review_points("x\n- [should fix · rare · read in code · code · check first] a huge hour value could crash timedelta")[0]
        self.assertEqual(p["do"], "later")

    def test_a_code_file_with_release_notes_is_the_work(self):  # (the medium review's example)
        p = team.review_points("x\n- [must fix · every time · read in code · code · fix now] UpdateChecker.kt:40 reads the "
                               "release notes URL of 0.39.15, so the updater offers the old APK")[0]
        self.assertEqual((p["about"], p["do"]), ("code", "fix now"))
        p = team.review_points("x\n- [must fix · every time · read in code · code · fix now] release-notes.html says build 698")[0]
        self.assertEqual(p["do"], "fyi")

    def test_only_its_own_test_script_waits(self):
        do = lambda words: team.review_points(f"x\n- [must fix · sometimes · read in code · code · fix now] {words}")[0]["do"]
        self.assertEqual(do("/tmp/t4.sh waits on the wrong log line, so it never ran."), "later")
        self.assertEqual(do("RecorderService.kt:88 and /tmp/t4.sh: the stop races the save."), "fix now")
        self.assertEqual(do("ai.py:3917 gate is wrong; my /tmp/t4.sh test script never covered it"), "fix now")  # a root file
        # the xhigh review: a /tmp output file or the project's own script is the work
        self.assertEqual(do("the recorder writes /tmp/rec.txt, which the cleanup deletes"), "fix now")
        self.assertEqual(do("./scripts/validate-site.sh fails: the test script exits 1"), "fix now")
        p = team.review_points("x\n- [must fix · sometimes · reproduced · code · fix now] The in-app changelog dialog crashes on first launch")[0]
        self.assertEqual(p["do"], "fix now")

    def test_an_older_review_without_the_tag_works_as_before(self):
        old = ("CHANGES NEEDED\n- [must fix · sometimes · read in code · code] a\n- [should fix · rare · read in code] b\n"
               "- [should fix · every time · read in code] c\n- [FYI · rare · read in code] d")
        self.assertEqual([(p["do"], p["blocks"]) for p in team.review_points(old)],
                         [("fix now", True), ("later", False), ("fix now", True), ("fyi", False)])

    def test_tags_read_loosely(self):
        for tag in ("Fix-now", "FIX NOW", "fix it now"):
            self.assertEqual(team.review_points(f"x\n- [must fix · sometimes · reproduced · code · {tag}] y")[0]["do"], "fix now")
        for tag in ("Check first", "check-first", "check it first"):
            self.assertEqual(team.review_points(f"x\n- [must fix · sometimes · read in code · code · {tag}] y")[0]["do"],
                             "check first")
        self.assertEqual(team.review_points("x\n- [should fix · rare · read in code · code · Later] y")[0]["do"], "later")
        self.assertEqual(team.review_points("x\n- [must fix · rare · read in code · code · later] y")[0]["often"], "rare")


class TheLeadGets(unittest.TestCase):
    def test_its_view_in_groups(self):
        lead = team.for_lead(REVIEW)
        i = [lead.index(h) for h in ("FIX NOW:", "CHECK FIRST", "LEFT FOR LATER", "FYI for Rohit")]
        self.assertEqual(i, sorted(i))
        self.assertIn("Wi-Fi doesn't reconnect", lead[i[0]:i[1]])
        self.assertIn("goes stale", lead[i[1]:i[2]])
        self.assertIn("logcat -d", lead[i[2]:i[3]])
        self.assertTrue(team.for_lead(ONLY_LATER).startswith("APPROVED"))

    def test_what_to_do_with_each_group(self):
        note = team.review_note("claude", REVIEW, 1, 5, lead="gemini")
        self.assertIn("Fix the FIX NOW points.", note)
        self.assertIn("first check whether it really happens", note)
        self.assertIn("Fix it only if it does, or if the fix is small and safe", note)
        self.assertIn("LOOSE END: <the point, and how to check it>", note)
        self.assertIn("Don't fix the LEFT FOR LATER points now, even if they look easy", note)
        self.assertIn("one line on what you left for later and why", note)
        self.assertIn("each point you're fixing", note)
        for how in ("working", "after"):
            self.assertIn("Do the points by group", team.review_note("claude", REVIEW, 1, 5, lead="gemini", beside=how))

    def test_each_point_answered_on_the_record(self):  # (the 2026-11-28 review: 4 disagreements in 356 replies)
        note = team.review_note("chatgpt", REVIEW, 1, 3, lead="claude")
        for word in ("FIXED:", "NOT REPRODUCED:", "DISAGREE:", "LATER:"):
            self.assertIn(word, note)
        self.assertIn("never change what you think is right just to end the round", note)
        self.assertNotIn("FIXED:", team.review_note("chatgpt", ONLY_LATER, 1, 3, lead="claude"))  # nothing to answer

    def test_the_reviewer_is_told_its_scope(self):
        ask = team.REVIEW_ASK.format(lead="Claude", owner="Rohit", briefing="")
        self.assertIn("Release notes, the website's release pages, CASES.md, case tables", ask)
        self.assertIn("Report points are always FYI", ask)
        self.assertIn("A\n    rare point is later unless it is a must fix that could crash the app", ask)
        self.assertIn("check only whether Claude fixed your earlier fix now", ask)
        self.assertIn("Test scripts and helpers Claude wrote for itself", ask)
        self.assertNotIn("every report point that is a must fix", ask)
        rules = team.TEAMMATE_RULES.format(me="ChatGPT", lead="Claude", owner="Rohit")
        self.assertIn("are Claude's job,\nnot yours to check", rules)

    def test_an_untagged_review_gets_no_group_steps(self):
        self.assertEqual(team.group_steps("CHANGES NEEDED\n- fix x"), "")
        self.assertIn("Go through each point.", team.review_note("claude", "CHANGES NEEDED\n- fix x", 1, 5, lead="gemini"))


class LeftForLater(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        self.ps = [mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "quiet", lambda: False)]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in self.ps:
            p.stop()
        self.d.cleanup()

    def kept(self):
        import openlist
        return [x["text"] for x in openlist.open_items(self.runs, Path("/proj"))]

    def test_later_points_go_on_his_list_by_themselves(self):
        with mock.patch.object(ai.chats, "load", lambda r, c: {"id": "c1", "topic": "Native recents"}):
            added = ai.park_later(Path("/proj"), {"chat": "c1"}, "claude", REVIEW)
        self.assertEqual(added, ["Read the log once with logcat -d before guessing. (from the review)"])
        self.assertEqual(self.kept(), added)
        with mock.patch.object(ai.chats, "load", lambda r, c: {"id": "c1"}):  # the same again: not twice
            self.assertEqual(ai.park_later(Path("/proj"), {"chat": "c1"}, "claude", REVIEW), [])

    def test_never_for_a_test_chat(self):
        with mock.patch.object(ai.chats, "load", lambda r, c: {"id": "c1", "test": True}):
            self.assertEqual(ai.park_later(Path("/proj"), {"chat": "c1"}, "claude", REVIEW), [])
        self.assertEqual(self.kept(), [])

    def test_every_review_does_it(self):
        self.assertIn("park_later(folder, job, partner, text, out)", inspect.getsource(ai.teammate_turn))


class TheCard(unittest.TestCase):
    def test_counts_and_headings(self):
        g = team.grouped_text(REVIEW)
        for head in ("**Fix now**", "**Check first: does it really happen?**", "**Left for later (on your list, not fixed now)**",
                     "**FYI, no work**"):
            self.assertIn(head, g)
        self.assertIn("- Wi-Fi doesn't reconnect after native off. (from the code or a log, every time)", g)
        self.assertNotIn("[must fix", g)  # plain words, not the tags

    def test_every_card_carries_them(self):
        text = "(From Claude, your teammate in this chat, who reviewed your work, round 1 of 5)\n" + REVIEW
        card = json.loads(chats._team_items(text, Path("/x"))[0][1])
        self.assertEqual(card["groups"], {"now": 2, "check": 1, "later": 1, "fyi": 2})
        self.assertIn("**Fix now**", card["grouped"])
        held = webapp._check_card({"partner": "claude", "verdict": "changes", "held": True, "text": REVIEW})
        self.assertEqual(held["groups"]["check"], 1)
        ok = webapp._check_card({"partner": "claude", "verdict": "approved", "text": ONLY_LATER})
        self.assertEqual(ok["groups"], {"now": 0, "check": 0, "later": 1, "fyi": 1})
        self.assertNotIn("groups", webapp._check_card({"partner": "claude", "verdict": "approved", "text": "APPROVED\nfine"}))

    def test_the_page_draws_them(self):
        html = (Path(ai.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("function groupsHtml(g)", html)
        self.assertEqual(html.count("groupsHtml(t.groups)"), 3)
        self.assertEqual(html.count("groupsHtml(s.groups)"), 2)
        self.assertIn('[g.later, "left for later", "glater"]', html)



class TheGroupWordWhereHowBadGoes(unittest.TestCase):
    """2026-11-25's real runs: ChatGPT and Claude both wrote "[check first · sometimes · read in code · code · check
    first]" and "[later · rare · reproduced · code · later]", with no must/should; those points were read as untagged,
    shown raw, a check first one taken as fix now and later ones never put on the list."""

    def test_read_as_their_group(self):
        r = ("CHANGES NEEDED\n- [check first · sometimes · read in code · code · check first] combining mark becomes a hyphen.\n"
             "- [later · rare · reproduced · code · later] Hindi breaks mid-word.\n"
             "- [check first · rare · suspected · code · check first] NFC order may matter.")
        pts = team.review_points(r)
        self.assertTrue(all(p["tagged"] for p in pts))
        self.assertEqual([(p["bad"], p["do"]) for p in pts],
                         [("must fix", "check first"), ("should fix", "later"), ("must fix", "later")])  # a guess: later
        self.assertEqual(team.later_points(r), ["Hindi breaks mid-word.", "NFC order may matter."])
        self.assertNotIn("[check first", team.grouped_text(r))


class TheLogLine(unittest.TestCase):
    def test_a_point_starting_with_a_file_link_still_shows(self):  # (2026-11-25's real run: "[file](link)" read as markup)
        self.assertIn("rich_escape(one_line('; '.join(later), 160))", inspect.getsource(ai.park_later))
        self.assertEqual(ai.rich_escape("[slug.py](/x)"), "\\[slug.py](/x)")


class ReviewFixes(unittest.TestCase):
    """The two reviews of this change (xhigh and medium, 2026-11-25)."""

    def test_a_sub_point_belongs_to_its_point(self):
        r = ("CHANGES NEEDED\n- [should fix · rare · read in code · code · later] these cases aren't listed:\n"
             "  - only when he clears the list\n  - only on the Fold")
        pts = team.review_points(r)
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["more"], ["- only when he clears the list", "- only on the Fold"])
        self.assertEqual(team.review_verdict(r), "approved")  # a later point with sub-points doesn't send it back
        self.assertIn("only on the Fold", team.later_points(r)[0])

    def test_must_fix_only_setting_holds(self):
        r = "CHANGES NEEDED\n- [should fix · sometimes · read in code · code · check first] x"
        with mock.patch.object(team, "_blocks_setting", lambda: "must"):
            self.assertEqual(team.review_points(r)[0]["do"], "later")
            self.assertEqual(team.review_verdict(r), "approved")
        self.assertEqual(team.review_points(r)[0]["do"], "check first")

    def test_fyi_as_the_fifth_tag(self):
        p = team.review_points("CHANGES NEEDED\n- [should fix · sometimes · read in code · code · FYI] naming.")[0]
        self.assertEqual((p["do"], p["blocks"]), ("fyi", False))

    def test_a_point_missing_one_tag_keeps_its_group(self):
        r = "CHANGES NEEDED\n- [must fix · reproduced · code · fix now] the build fails."
        p = team.review_points(r)[0]
        self.assertTrue(p["tagged"])
        self.assertEqual(p["do"], "fix now")
        self.assertEqual(team.groups(r)["now"], 1)
        self.assertIn("Fix the FIX NOW points.", team.group_steps(r))
        self.assertNotIn("(seen, )", team.grouped_text(r))

    def test_an_older_review_isnt_relabelled_on_the_card(self):
        old = "CHANGES NEEDED\n- [must fix · sometimes · read in code · code] a\n- [should fix · rare · read in code] b"
        self.assertEqual(team.groups(old), {})
        self.assertEqual(team.grouped_text(old), "")
        self.assertIn("LEFT FOR LATER", team.for_lead(old))  # (new reviews like it are parked: the lead's note is true)

    def test_the_card_keeps_its_own_words_and_ais_notes(self):
        r = ("CHANGES NEEDED\nIN SHORT: Result: close\nThe build is fine; two things.\n"
             "- [must fix · every time · reproduced · code · fix now] Wi-Fi stays off.\n"
             "  Fix: rescan after clearing the restriction.\n"
             "- [should fix · rare · read in code · code · later] logcat fallback.\n\n"
             "(ai: files changed while Claude reviewed: a.kt. Claude shouldn't edit; `ai undo gc steps` puts them back.)")
        g = team.grouped_text(r)
        self.assertTrue(g.startswith("The build is fine; two things."))
        self.assertIn("  Fix: rescan after clearing the restriction.", g)
        self.assertTrue(g.rstrip().endswith("puts them back.)"))
        self.assertNotIn("IN SHORT", g)
        self.assertNotIn("CHANGES NEEDED", g)

    def test_the_end_line_only_when_something_is_left(self):
        only_now = "CHANGES NEEDED\n- [must fix · every time · reproduced · code · fix now] x"
        self.assertNotIn("what you left for later", team.group_steps(only_now))

    def test_a_checkpoint_gets_the_steps_and_parks_its_later_points(self):
        note = team.checkpoint_note("claude", REVIEW, 1)
        self.assertIn("Do the points by group", note)
        import agent
        src = inspect.getsource(agent.checkpoint_review)
        self.assertIn("later = team.later_points(text)", src)
        self.assertIn("openlist.from_review(runs, project, later", src)
        self.assertIn('bool(os.environ.get("AI_QUIET"))', src)  # never for a test chat or a quiet run

    def test_the_reviewer_doesnt_repeat_a_later_point(self):
        self.assertIn("A later point you raised in an earlier round is already on his Left for later", team.REVIEW_ASK)

    def test_the_second_changes_test_line_is_back_in_its_block(self):
        src = inspect.getsource(ai.teammate_turn)
        self.assertIn('prompt += SECOND_TEST_ASK\n        out.print("  [dim](test run: AI_TEST_SECOND_CHANGES', src)

    def test_the_setting_says_where_the_rest_goes(self):
        e = next(x for x in webapp.settings_schema(ai) if x.get("key") == "team_blocks")
        self.assertIn("Left for later", e["help"])


class TheLeadsCopyOnTheCard(unittest.TestCase):
    def test_its_group_labels_arent_shown_as_words(self):  # (2026-11-25's page check: "FIX NOW:" atop the card)
        g = team.grouped_text(team.for_lead(REVIEW))
        for label in ("FIX NOW:", "CHECK FIRST (", "LEFT FOR LATER (", "FYI for Rohit, not for you"):
            self.assertNotIn(label, g)
        self.assertTrue(g.startswith("**Fix now**"))
        text = "(From Claude, your teammate in this chat, who reviewed your work, round 1 of 5)\n" + team.for_lead(REVIEW)
        card = json.loads(chats._team_items(text + "\n\n(From ai: x)", Path("/x"))[0][1])
        self.assertNotIn("FIX NOW:", card["grouped"])


class NoDuplicates(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)

    def tearDown(self):
        self.d.cleanup()

    def test_said_again_in_other_words_isnt_added_twice(self):
        import openlist
        a = openlist.from_review(self.runs, "/proj", ["slug.py:7: Devanagari text breaks mid-word because vowel signs aren't \\w"])
        self.assertEqual(len(a), 1)
        b = openlist.from_review(self.runs, "/proj", ["slug.py:5: Devanagari text breaks mid-word, vowel signs aren't \\w. Already on the list."])
        self.assertEqual(b, [])
        c = openlist.from_review(self.runs, "/proj", ["The empty list case returns None"])
        self.assertEqual(len(c), 1)
        self.assertTrue(all(x["text"].endswith("(from the review)") for x in openlist.open_items(self.runs, "/proj")))

    def test_the_log_says_why_nothing_was_added(self):
        src = inspect.getsource(ai.park_later)
        self.assertIn('why = " (already on the list)" if not added', src)
        self.assertIn("(a test chat: not kept)", src)


if __name__ == "__main__":
    unittest.main()
