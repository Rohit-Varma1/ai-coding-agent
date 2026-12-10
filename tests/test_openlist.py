"""Loose ends kept per project (openlist.py) and Catch me up (catchup.py), 2026-11-20."""

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import catchup  # noqa: E402
import openlist  # noqa: E402

ANSWER = """Fixed the dock glass edge.

LOOSE END: The Oppo's dock is 4 px lower than the Pixel's: a separate bug.
- LOOSE END: **Trackpad gestures, if you want them, as their own task**
"""


class Loose(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.p = "/p/GestureControl"

    def test_lines_are_kept_once(self):
        added = openlist.collect(self.runs, self.p, ANSWER, "c1", "Dock round 12")
        self.assertEqual(len(added), 2)
        self.assertEqual(openlist.collect(self.runs, self.p, ANSWER, "c2", "Dock round 13"), [])
        items = openlist.open_items(self.runs, self.p)
        self.assertEqual(items[1]["text"], "Trackpad gestures, if you want them, as their own task")
        self.assertEqual(items[0]["chat_name"], "Dock round 12")

    def test_no_lines_no_items(self):
        self.assertEqual(openlist.collect(self.runs, self.p, "All done, nothing left.", "c1"), [])

    def test_done_and_drop(self):
        openlist.collect(self.runs, self.p, ANSWER, "c1")
        a, b = openlist.open_items(self.runs, self.p)
        openlist.act(self.runs, self.p, a["id"], "done")
        openlist.act(self.runs, self.p, b["id"], "drop")
        self.assertEqual(openlist.open_items(self.runs, self.p), [])
        # a ticked item isn't added again right away; nor, since 2026-11-22, a dropped one (the xhigh review: a card he
        # dropped came back as soon as the chat wrote the same words again)
        self.assertEqual(openlist.collect(self.runs, self.p, ANSWER, "c3"), [])
        openlist.act(self.runs, self.p, b["id"], "reopen")  # his Undo puts it back
        self.assertEqual([x["id"] for x in openlist.open_items(self.runs, self.p)], [b["id"]])

    def test_projects_are_apart(self):
        openlist.collect(self.runs, self.p, ANSWER, "c1")
        self.assertEqual(openlist.open_items(self.runs, "/p/Alarmy"), [])

    def test_start_prompt_points_to_the_chat(self):
        openlist.collect(self.runs, self.p, ANSWER, "c1", "Dock round 12")
        text = openlist.start_prompt(openlist.open_items(self.runs, self.p)[0])
        self.assertIn("«Dock round 12», chat c1", text)
        self.assertTrue(text.startswith("The Oppo's dock"))

    def test_every_job_is_told(self):
        self.assertIn("LOOSE END:", openlist.RULE)
        src = (Path(openlist.__file__).parent / "agent.py").read_text()
        self.assertIn("openlist.RULE.format(name=owner)", src)
        src = (Path(openlist.__file__).parent / "codex_agent.py").read_text()
        self.assertIn("openlist.RULE.format(name=owner)", src)

    def test_the_page_shows_them_as_loose_ends(self):
        page = (Path(openlist.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("Loose end, on the project's list", page)
        self.assertIn("Loose end fixed, ticked off the list", page)  # a LOOSE END FIXED: line
        for bit in ("▶ New chat", "✓ Done", "✕ Drop", "data-ldo", "▶ New chat for these", 'action: "reopen"', "being done in a chat"):
            self.assertIn(bit, page)

    def test_toasts_show_over_the_sheets(self):
        import re
        page = (Path(openlist.__file__).parent / "web" / "app.html").read_text()
        toast = int(re.search(r"\.toast\{[^}]*z-index:(\d+)", page).group(1))
        sheet = int(re.search(r"\.usage\{[^}]*z-index:(\d+)", page).group(1))
        self.assertGreater(toast, sheet)  # under it, "Ticked off" and its Undo never showed on the project sheet
        self.assertIn("animation:toastpop", page)  # keeps its centring (the shared pop ended at transform:none)


class TheyKeepThemselves(unittest.TestCase):
    """2026-11-21: no job saw the list (none of 34 ever ticked, one written twice in other words); ▶ ticked an item off
    before its chat did anything, and two taps meant for ▶ landed on ✓."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.p = "/p/GestureControl"
        openlist.collect(self.runs, self.p, ANSWER, "c1", "Dock round 12")
        self.a, self.b = openlist.open_items(self.runs, self.p)

    def test_a_job_is_told_the_open_ones_with_their_ids(self):
        text = openlist.brief(self.runs, self.p, "Rohit")
        self.assertIn(f"[{self.a['id']}] The Oppo's dock", text)
        self.assertIn("(from «Dock round 12»)", text)
        self.assertIn("LOOSE END FIXED: [<id>]", text)
        self.assertIn("already on this list, even in other words", text)
        self.assertEqual(openlist.brief(self.runs, "/p/Alarmy", "Rohit"), "")  # nothing open: nothing said

    def test_only_the_newest_are_told(self):
        many = "\n".join(f"LOOSE END: thing number {n}" for n in range(30))
        openlist.collect(self.runs, self.p, many, "c2")
        text = openlist.brief(self.runs, self.p, "Rohit")
        self.assertEqual(text.count("\n- ["), openlist.MAX_BRIEF)
        self.assertIn("thing number 29", text)

    def test_a_fixed_line_ticks_it_off(self):
        answer = (f"Hid Keel's dial.\n\n- **LOOSE END FIXED:** [{self.a['id']}] Oppo dock lined up\n"
                  f"LOOSE END FIXED: {self.a['id']} said twice\nLOOSE END FIXED: [0123456789] not on this list")
        ticked = openlist.tick_fixed(self.runs, self.p, answer, "c9")
        self.assertEqual([x["id"] for x in ticked], [self.a["id"]])
        self.assertEqual([x["id"] for x in openlist.open_items(self.runs, self.p)], [self.b["id"]])
        self.assertEqual(openlist.item(self.runs, self.p, self.a["id"])["done_by"], "c9")
        self.assertEqual(openlist.tick_fixed(self.runs, self.p, answer, "c9"), [])  # already ticked
        self.assertEqual(openlist.found(answer), [])  # a fixed line is never a new loose end

    def test_only_its_own_project(self):
        openlist.tick_fixed(self.runs, "/p/Alarmy", f"LOOSE END FIXED: [{self.a['id']}] x", "c9")
        self.assertEqual(len(openlist.open_items(self.runs, self.p)), 2)

    def test_start_prompts_carry_the_ids(self):
        one = openlist.start_prompt(self.a)
        self.assertTrue(one.startswith("The Oppo's dock"))
        self.assertIn(f"id {self.a['id']}", one)
        self.assertIn("LOOSE END FIXED: [<id>]", one)
        both = openlist.start_prompt([self.a, self.b])
        self.assertIn(f"1. [{self.a['id']}] The Oppo's dock", both)
        self.assertIn(f"2. [{self.b['id']}] Trackpad gestures", both)
        self.assertIn("One you can't do stays open", both)

    def test_undo_a_tick_and_a_drop(self):
        openlist.act(self.runs, self.p, self.a["id"], "done")
        openlist.act(self.runs, self.p, self.b["id"], "drop")
        self.assertEqual(openlist.open_items(self.runs, self.p), [])
        self.assertTrue(openlist.act(self.runs, self.p, self.a["id"], "reopen"))
        self.assertTrue(openlist.act(self.runs, self.p, self.b["id"], "reopen"))
        self.assertEqual(sorted(x["id"] for x in openlist.open_items(self.runs, self.p)), sorted([self.a["id"], self.b["id"]]))
        self.assertIsNone(openlist.act(self.runs, self.p, "ffffffffff", "reopen"))

    def test_the_sheet_starts_one_chat_and_leaves_them_open(self):
        import projectsheet
        ai = mock.Mock(RUNS=self.runs, DEFAULTS={}, _VIEWS={})
        ai.start.return_value = {"chat": "new1"}
        code, reply = projectsheet.loose(ai, Path(self.p), [self.a["id"], self.b["id"]], "start")
        self.assertEqual((code, reply["go"], reply["msg"]), (200, "new1", "Started one chat for 2."))
        prompt = ai.start.call_args[0][1]
        self.assertIn(self.a["id"], prompt); self.assertIn(self.b["id"], prompt)
        still = openlist.open_items(self.runs, self.p)
        self.assertEqual([x["started"]["chat"] for x in still], ["new1", "new1"])  # open until the chat ticks them
        code, reply = projectsheet.loose(ai, Path(self.p), self.a["id"], "start")  # ▶ on one
        self.assertEqual(len(openlist.open_items(self.runs, self.p)), 2)
        code, _ = projectsheet.loose(ai, Path(self.p), [self.a["id"], "gone000000"], "start")
        self.assertEqual(code, 404)
        code, _ = projectsheet.loose(ai, Path(self.p), [self.a["id"]], "done")  # ✓ is one at a time
        self.assertEqual(code, 400)
        code, reply = projectsheet.loose(ai, Path(self.p), self.a["id"], "done")
        self.assertEqual((code, reply["undo"]), (200, True))
        code, reply = projectsheet.loose(ai, Path(self.p), self.a["id"], "reopen")
        self.assertEqual((code, reply["msg"]), (200, "Back on the list."))

    def test_both_engines_are_told_and_ai_ticks(self):
        root = Path(openlist.__file__).parent
        self.assertIn("openlist.brief(peers.runs_dir(), project, owner,", (root / "agent.py").read_text())
        self.assertIn("openlist.tick_fixed(RUNS, folder", (root / "ai.py").read_text())
        import codex_agent
        with mock.patch("peers.runs_dir", return_value=self.runs):
            text = codex_agent.instructions(Path(self.p), "Rohit", False, None)
        self.assertIn(f"[{self.a['id']}] The Oppo's dock", text)


class DoItHere(unittest.TestCase):
    """2026-11-22, Rohit: "maybe we should also give do it here in same chat" and "show at end the card which asks in
    this chat or new chat": a loose end can go back into the chat that left it, which has the context."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.p = "/p/GestureControl"
        openlist.collect(self.runs, self.p, ANSWER, "c1", "Dock round 12")
        openlist.collect(self.runs, self.p, "LOOSE END: another chat's thing", "c2", "Other")
        self.a, self.b, self.other = openlist.open_items(self.runs, self.p)
        self.ai = mock.Mock(RUNS=self.runs, DEFAULTS={}, _VIEWS={})
        self.ai.find_view.side_effect = lambda c: {"chat": c, "kind": "ai", "folder": self.p} if c in ("c1", "c2") else None

    def test_the_card_lists_what_this_chat_left_and_nothing_is_doing(self):
        self.assertEqual([x["id"] for x in openlist.from_chat(self.runs, self.p, "c1")], [self.a["id"], self.b["id"]])
        openlist.mark_started(self.runs, self.p, [self.a["id"]], "new1")
        self.assertEqual([x["id"] for x in openlist.from_chat(self.runs, self.p, "c1")], [self.b["id"]])
        openlist.act(self.runs, self.p, self.b["id"], "done")
        self.assertEqual(openlist.from_chat(self.runs, self.p, "c1"), [])

    def test_the_message_it_becomes(self):
        text = openlist.here_prompt(self.a)
        self.assertTrue(text.startswith("The Oppo's dock"))
        self.assertIn(f"id {self.a['id']}", text)
        self.assertIn(f"LOOSE END FIXED: [{self.a['id']}]", text)

    def test_do_it_here_sends_it_like_a_typed_message(self):
        import projectsheet
        with mock.patch("webapp.send", return_value=(200, {"msg": "Started.", "go": "c1"})) as send:
            code, reply = projectsheet.loose(self.ai, Path(self.p), self.a["id"], "here")
        self.assertEqual((code, reply["go"]), (200, "c1"))
        view, body = send.call_args[0][1], send.call_args[0][2]
        self.assertEqual(view["chat"], "c1")  # the chat that left it, not a new one
        self.assertIn(self.a["id"], body["text"])
        self.assertEqual(openlist.item(self.runs, self.p, self.a["id"])["started"]["chat"], "c1")
        self.assertIsNone(openlist.item(self.runs, self.p, self.a["id"])["done"])  # open until that chat ticks it

    def test_a_refused_send_changes_nothing(self):
        import projectsheet
        with mock.patch("webapp.send", return_value=(409, {"msg": "Pricey message…", "confirm": {}})):
            code, reply = projectsheet.loose(self.ai, Path(self.p), self.a["id"], "here")
        self.assertEqual((code, reply["msg"]), (409, "Pricey message…"))
        self.assertNotIn("started", openlist.item(self.runs, self.p, self.a["id"]))
        with mock.patch("webapp.send", side_effect=SystemExit("That chat is gone. Watch it: x")):
            code, reply = projectsheet.loose(self.ai, Path(self.p), self.a["id"], "here")
        self.assertEqual((code, reply["msg"]), (409, "That chat is gone."))

    def test_its_chat_is_gone(self):
        import projectsheet
        openlist.collect(self.runs, self.p, "LOOSE END: from a deleted chat", "gone", "Gone")
        it = [x for x in openlist.open_items(self.runs, self.p) if x["chat"] == "gone"][0]
        code, reply = projectsheet.loose(self.ai, Path(self.p), it["id"], "here")
        self.assertEqual(code, 404)
        self.assertIn("New chat", reply["msg"])

    def test_the_chat_carries_its_list(self):
        import webapp
        ai = mock.Mock(RUNS=self.runs)
        view = {"kind": "ai", "chat": "c1", "folder": self.p}
        self.assertEqual([x["id"] for x in webapp._loose_here(ai, view)], [self.a["id"], self.b["id"]])
        self.assertEqual(webapp._loose_here(ai, {**view, "test": True}), [])  # never a test chat's
        self.assertEqual(webapp._loose_here(ai, {**view, "kind": "app"}), [])
        src = Path(webapp.__file__).read_text()
        self.assertIn('",".join(x["id"] + str((x.get("checked") or {}).get("at") or "") for x in loose_here)', src)  # handled or checked: redraws

    def test_the_page_has_the_card_and_the_sheet_button(self):
        page = (Path(openlist.__file__).parent / "web" / "app.html").read_text()
        for bit in ("function looseCardHtml", "↩ Do it here", "▶ New chat", 'data-lact="here"', "↩ Do it in its chat",
                    "+ looseCardHtml(c)"):
            self.assertIn(bit, page)

    def test_the_card_is_folded_until_tapped(self):
        """Rohit, 2026-11-22: "make this toggleable so that all of them are not at face". One line with the count, shut
        when drawn (no open attribute); a fixed data-mk keeps it open through redraws as items drop off it."""
        page = (Path(openlist.__file__).parent / "web" / "app.html").read_text()
        body = page[page.index("function looseCardHtml"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('<details class="lcard" data-mk="loose${Number(c.loose_key) || 0}"><summary class="lch">', body)
        self.assertNotIn(" open", body.split("<summary")[0])
        self.assertIn('<b class="lcn">${lo.length}</b>', body)
        self.assertIn("tap to see", body)
        self.assertTrue(body.rstrip().endswith('`</details>`;'))
        self.assertIn('.lcard[open] .lch .hc,.lcard:not([open]) .lch .ho{display:none}', page)


class GoneOutOfDate(unittest.TestCase):
    """2026-11-22, Rohit: "how do we make sure old ones are not shown". A chat's card kept a fix it had since built and a
    test build replaced by a newer one, which the chat itself called out of date: FIXED was the only way off. Now each
    chat settles its own (brief) and LOOSE END GONE: [id] <why> takes one of its own off (retire); his ✕ on the card and
    the sheet's ↺ Put back are the hands-on side."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.p = "/p/GestureControl"
        openlist.collect(self.runs, self.p, "LOOSE END: Find a way to keep Circle to Search working\n"
                                            "LOOSE END: Test build vc 626 is on the Pixel uncommitted", "c1", "Pill designs")
        openlist.collect(self.runs, self.p, "LOOSE END: another chat's thing", "c2", "Other")
        self.cts, self.v626, self.other = openlist.open_items(self.runs, self.p)

    def test_its_own_are_shown_apart_to_settle(self):
        text = openlist.brief(self.runs, self.p, "Rohit", "c1")
        mine, rest = text.split("The project's open loose ends")
        self.assertIn(f"[{self.cts['id']}] Find a way", mine)
        self.assertIn(f"[{self.v626['id']}] Test build vc 626", mine)
        self.assertNotIn(self.other["id"], mine)
        self.assertIn("LOOSE END GONE: [<id>] <why", mine)
        self.assertIn("about a build or change waiting for Rohit's verdict", mine)
        self.assertIn("replaces one of these, take the old one off with LOOSE END GONE", mine)
        self.assertIn(f"[{self.other['id']}] another chat's thing (from «Other»)", rest)
        self.assertIn("Taking one off as out of date (LOOSE END GONE) is for the chat it belongs to", rest)
        self.assertNotIn("Never LOOSE END GONE", rest)  # a frozen first turn would carry a ban into later ones
        self.assertIn("already on this list, even in other words", rest)

    def test_one_it_was_started_on_is_its_own(self):
        openlist.mark_started(self.runs, self.p, [self.other["id"]], "c1")  # Do it here / ▶ sent it to c1
        mine = openlist.brief(self.runs, self.p, "Rohit", "c1").split("The project's open loose ends")[0]
        self.assertIn(self.other["id"], mine)

    def test_no_chat_no_mine_section(self):
        text = openlist.brief(self.runs, self.p, "Rohit")
        self.assertTrue(text.startswith("The project's open loose ends"))
        self.assertIn(self.cts["id"], text)
        self.assertEqual(openlist.brief(self.runs, "/p/empty", "Rohit", "c1"), "")

    def test_only_mine_and_nothing_else(self):
        openlist.act(self.runs, self.p, self.other["id"], "done")
        text = openlist.brief(self.runs, self.p, "Rohit", "c1")
        self.assertNotIn("The project's open loose ends", text)
        self.assertIn("already on this list", text)

    def test_the_lines_are_read(self):
        text = (f"Done.\n\nLOOSE END GONE: [{self.cts['id']}] fix built, waiting for his thumb\n"
                f"- **LOOSE END GONE:** {self.v626['id']} replaced by vc 627\n"
                f"LOOSE END GONE: [{self.cts['id']}] again\n")
        self.assertEqual(openlist.gone_lines(text), [(self.cts["id"], "fix built, waiting for his thumb"),
                                                     (self.v626["id"], "replaced by vc 627")])
        self.assertEqual(openlist.found(text), [])  # not new loose ends
        self.assertEqual(openlist.fixed_ids(text), [])  # nor fixed ones

    def test_its_own_are_taken_off_with_the_why(self):
        text = (f"LOOSE END GONE: [{self.cts['id']}] fix built, waiting for his thumb\n"
                f"LOOSE END GONE: [{self.v626['id']}] replaced by vc 627")
        now = time.time()
        gone = openlist.retire(self.runs, self.p, text, "c1", now=now)
        self.assertEqual({x["id"] for x in gone}, {self.cts["id"], self.v626["id"]})
        self.assertEqual(openlist.from_chat(self.runs, self.p, "c1"), [])  # off the card
        it = openlist.item(self.runs, self.p, self.v626["id"])
        self.assertEqual(it["gone"], {"why": "replaced by vc 627", "by": "c1", "at": now})
        self.assertEqual(openlist.retire(self.runs, self.p, text, "c1"), [])  # already off: nothing again
        # the same words written again aren't put back on (kept as done)
        self.assertEqual(openlist.collect(self.runs, self.p, "LOOSE END: Test build vc 626 is on the Pixel uncommitted",
                                          "c1"), [])

    def test_never_another_chats(self):
        text = f"LOOSE END GONE: [{self.other['id']}] looks old"
        self.assertEqual(openlist.retire(self.runs, self.p, text, "c1"), [])
        self.assertFalse(openlist.item(self.runs, self.p, self.other["id"]).get("done"))
        self.assertEqual(openlist.retire(self.runs, self.p, text, ""), [])  # no chat known: nothing
        self.assertEqual(openlist.retire(self.runs, "/p/Other", f"LOOSE END GONE: [{self.cts['id']}] x", "c1"), [])

    def test_put_back(self):
        openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] built", "c1", now=time.time())
        lately = openlist.gone_lately(self.runs, self.p)
        self.assertEqual([(x["id"], x["gone"]["why"]) for x in lately], [(self.cts["id"], "built")])
        self.assertTrue(openlist.act(self.runs, self.p, self.cts["id"], "reopen"))
        it = openlist.item(self.runs, self.p, self.cts["id"])
        self.assertFalse(it.get("done"))
        self.assertNotIn("gone", it)
        self.assertEqual(openlist.gone_lately(self.runs, self.p), [])
        self.assertIn(self.cts["id"], [x["id"] for x in openlist.from_chat(self.runs, self.p, "c1")])

    def test_put_back_for_as_long_as_the_words_are_kept(self):
        """The medium review: Put back lasted a week while the same words stayed blocked for 30 days (KEEP_DONE)."""
        openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] built", "c1", now=1000.0)
        self.assertEqual(len(openlist.gone_lately(self.runs, self.p, now=1000.0 + 29 * 86400)), 1)
        self.assertEqual(openlist.gone_lately(self.runs, self.p, now=1000.0 + 31 * 86400), [])
        openlist.act(self.runs, self.p, self.v626["id"], "done")  # his own ✓ isn't a chat's taking off
        self.assertEqual([x["id"] for x in openlist.gone_lately(self.runs, self.p, now=1001.0)], [self.cts["id"]])

    def test_the_rule_and_prompts_say_so(self):
        self.assertIn("a build or change waiting for his verdict", openlist.RULE)
        self.assertIn(f"LOOSE END GONE: [{self.cts['id']}]", openlist.here_prompt(self.cts))
        self.assertIn("LOOSE END GONE: [<id>]", openlist.start_prompt(self.cts))

    def test_wired_in(self):
        root = Path(openlist.__file__).parent
        self.assertIn("    loose_ends_at_end(folder, job, record)\n", (root / "ai.py").read_text())
        self.assertIn('openlist.retire(RUNS, folder, job["result"], chat, chat_name=name,', (root / "ai.py").read_text())
        self.assertIn('/ f"{me_key}.json") or {}).get("chat") or "")', (root / "agent.py").read_text().split(
            "openlist.brief(peers.runs_dir(), project, owner,")[1][:200])
        self.assertIn("loop_on=loop is not None, chat=chat_now(), project=project)", (root / "codex_agent.py").read_text())
        import codex_agent
        with mock.patch("peers.runs_dir", return_value=self.runs):
            text = codex_agent.instructions(Path(self.p), "Rohit", False, None, chat="c1")
        self.assertIn(f"Loose ends this chat left earlier (or was asked to do), still open on ai's list", text)
        self.assertIn(f"[{self.v626['id']}] Test build vc 626", text)

    def test_each_turn_brings_its_own(self):
        """2026-11-22, real runs: a carried-on chat keeps its first turn's instructions (Claude and ChatGPT), so a
        loose end left after that was never seen by the chat that left it. Its own come with each message instead."""
        note = openlist.turn_note(self.runs, self.p, "c1", "Rohit")
        self.assertTrue(note.startswith("(ai: this chat's open loose ends on ai's list (most show on the card under your answer):"))
        self.assertIn(f"- [{self.cts['id']}] Find a way", note)
        self.assertIn(f"- [{self.v626['id']}] Test build vc 626", note)
        self.assertNotIn(self.other["id"], note)
        self.assertIn("LOOSE END GONE: [<id>] <why", note)
        self.assertIn("If unsure, leave it: don't take one off just to clear the card.", note)
        self.assertTrue(note.endswith(")"))
        self.assertEqual(openlist.turn_note(self.runs, self.p, "c9", "Rohit"), "")  # none of its own: nothing added
        self.assertEqual(openlist.turn_note(self.runs, self.p, "", "Rohit"), "")

    def test_the_note_never_shows_as_his_words(self):
        import chats
        import ledger
        msg = "add subtract too\n\n" + openlist.turn_note(self.runs, self.p, "c1", "Rohit")
        self.assertEqual(chats.PHONE_NOTE.sub("", msg), "add subtract too")
        self.assertEqual(ledger.his_words(msg + "\n\n(Rohit's default device is his phone, adb -s X: use it.)"),
                         "add subtract too")
        self.assertEqual(ledger.his_words("plain words\n\n(my own aside)"), "plain words\n\n(my own aside)")

    def test_ai_adds_it_to_a_carried_on_chats_message(self):
        src = (Path(openlist.__file__).parent / "ai.py").read_text()
        block = src[src.index("this chat's own open loose ends, to settle (openlist.turn_note)"):][:500]
        self.assertIn("if keep and not is_ask(folder):", block)
        self.assertIn("mine = openlist.turn_note(RUNS, folder, chat, NAME,", block)
        self.assertIn('also=[(chats.load(RUNS, chat) or {}).get("continued_from") or ""])', block)
        self.assertIn('prompt += "\\n\\n" + mine', block)

    def test_one_started_in_another_chat_is_that_chats(self):
        """The medium review: after ▶ New chat, the chat that left it could take it off while the new chat worked."""
        openlist.mark_started(self.runs, self.p, [self.cts["id"]], "new1")
        self.assertNotIn(self.cts["id"], openlist.turn_note(self.runs, self.p, "c1", "Rohit"))
        self.assertIn(self.cts["id"], openlist.turn_note(self.runs, self.p, "new1", "Rohit"))
        self.assertEqual(openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] x", "c1"), [])
        self.assertEqual(len(openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] x", "new1")), 1)
        openlist.mark_started(self.runs, self.p, [self.v626["id"]], "c1")  # Do it here: the same chat
        self.assertIn(self.v626["id"], openlist.turn_note(self.runs, self.p, "c1", "Rohit"))

    def test_a_line_break_never_joins_two_lines(self):
        """The medium review: GONE:/FIXED: at a line's end with the id on the next line isn't one line."""
        self.assertEqual(openlist.gone_lines(f"LOOSE END GONE:\n[{self.cts['id']}] x"), [])
        self.assertEqual(openlist.fixed_ids(f"LOOSE END FIXED:\n[{self.cts['id']}] x"), [])

    def test_who_took_it_off_is_kept(self):
        gone = openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] built", "c1", chat_name="Pill designs")
        self.assertEqual(gone[0]["gone"]["by_name"], "Pill designs")

    def test_one_he_put_back_stays(self):
        """The xhigh review: Put back was undone on the chat's next turn (it saw the same item and took it off again)."""
        openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] built", "c1")
        openlist.act(self.runs, self.p, self.cts["id"], "reopen")
        self.assertTrue(openlist.item(self.runs, self.p, self.cts["id"])["kept"])
        self.assertIn(f"[{self.cts['id']}] Find a way to keep Circle to Search working (Rohit put this back on the list: "
                      "leave it unless you fix it)", openlist.turn_note(self.runs, self.p, "c1", "Rohit"))
        self.assertEqual(openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] built", "c1"), [])
        self.assertEqual(openlist.tick_fixed(self.runs, self.p, f"LOOSE END FIXED: [{self.cts['id']}] done")[0]["id"],
                         self.cts["id"])  # fixing it still ticks it off

    def test_restated_and_gone_in_one_answer_keeps_it(self):
        """The xhigh review: the same words written again and the old one taken off in one answer lost both."""
        text = f"LOOSE END: Find a way to keep Circle to Search working\nLOOSE END GONE: [{self.cts['id']}] restated"
        openlist.collect(self.runs, self.p, text, "c1")
        self.assertEqual(openlist.retire(self.runs, self.p, text, "c1"), [])
        self.assertFalse(openlist.item(self.runs, self.p, self.cts["id"]).get("done"))

    def test_the_chat_it_carried_on_is_its_own_too(self):
        """The xhigh review: after the pricey warning's New chat, the old chat never runs again and its stale ones stayed."""
        note = openlist.turn_note(self.runs, self.p, "c5", "Rohit", also=["c1"])
        self.assertIn(self.cts["id"], note)
        self.assertNotIn(self.other["id"], note)
        self.assertEqual(len(openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.v626['id']}] old", "c5",
                                             also=["c1"])), 1)
        self.assertEqual(openlist.turn_note(self.runs, self.p, "c5", "Rohit", also=[""]), "")

    def test_settling_is_from_what_it_knows(self):
        note = openlist.turn_note(self.runs, self.p, "c1", "Rohit")
        self.assertIn("from what you already know or did in this turn (no extra builds, phone steps or checks", note)
        self.assertIn("never write it as a new LOOSE END: line, not even an updated one", note)

    def test_the_job_end_keeps_ticks_and_takes_off(self):
        """The job's end as a real chat's runs it (test chats skip it): ai.loose_ends_at_end."""
        import ai
        res = (f"Done.\nLOOSE END: Add a LICENSE\nLOOSE END FIXED: [{self.cts['id']}] fixed\n"
               f"LOOSE END GONE: [{self.v626['id']}] replaced by vc 627\nLOOSE END GONE: [{self.other['id']}] not mine")
        job = {"result": res, "chat": "c1"}
        with mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "quiet", return_value=False), \
                mock.patch.object(ai, "is_ask", return_value=False), mock.patch.object(ai, "job_name", return_value="Pill"):
            ai.loose_ends_at_end(Path(self.p), job, {"id": "c1"})
            self.assertEqual(openlist.item(self.runs, self.p, self.cts["id"])["done"] > 0, True)
            self.assertEqual(openlist.item(self.runs, self.p, self.v626["id"])["gone"]["by_name"], "Pill")
            self.assertFalse(openlist.item(self.runs, self.p, self.other["id"]).get("done"))
            self.assertEqual([x["text"] for x in openlist.open_items(self.runs, self.p)], ["another chat's thing", "Add a LICENSE"])
            ai.loose_ends_at_end(Path(self.p), {"result": "LOOSE END: from a test chat", "chat": "t1"}, {"id": "t1", "test": True})
            self.assertNotIn("from a test chat", [x["text"] for x in openlist.open_items(self.runs, self.p)])
            # the chat it carried on from, through its record
            openlist.collect(self.runs, self.p, "LOOSE END: old chat's stale one", "c1")
            old = [x for x in openlist.open_items(self.runs, self.p) if x["text"] == "old chat's stale one"][0]
            ai.loose_ends_at_end(Path(self.p), {"result": f"LOOSE END GONE: [{old['id']}] stale", "chat": "c7"},
                                 {"id": "c7", "continued_from": "c1"})
            self.assertTrue(openlist.item(self.runs, self.p, old["id"]).get("done"))

    def test_a_copy_run_is_told_the_projects_list(self):
        """The xhigh review: a run in a separate copy was told the copy's list, which is always empty."""
        root = Path(openlist.__file__).parent
        self.assertIn("openlist.brief(peers.runs_dir(), project, owner,", (root / "agent.py").read_text())
        self.assertIn("openlist.brief(peers.runs_dir(), project or folder, owner, chat)", (root / "codex_agent.py").read_text())
        self.assertIn("chat=chat_now(), project=project)", (root / "codex_agent.py").read_text())
        import codex_agent
        with mock.patch("peers.runs_dir", return_value=self.runs):
            text = codex_agent.instructions(Path("/copies/x"), "Rohit", False, None, chat="c1", project=Path(self.p))
        self.assertIn(self.v626["id"], text)

    def test_the_card_has_up_to_20_and_its_answers_key(self):
        root = Path(openlist.__file__).parent
        src = (root / "webapp.py").read_text()
        self.assertIn('openlist.from_chat(ai.RUNS, view["folder"], view["chat"])][-20:]', src)
        self.assertIn('"loose_key": int(float(view.get("ended") or 0)) if loose_here else 0', src)

    def test_dropped_words_are_kept_off_for_30_days(self):
        """The medium check: dropped words were blocked until 20 newer drops, with no time limit."""
        openlist.act(self.runs, self.p, self.other["id"], "drop", now=1000.0)
        self.assertEqual(openlist.collect(self.runs, self.p, "LOOSE END: another chat's thing", "c2", now=1000.0 + 29 * 86400), [])
        self.assertEqual(openlist.collect(self.runs, self.p, "LOOSE END: another chat's thing", "c2", now=1000.0 + 31 * 86400),
                         ["another chat's thing"])

    def test_his_bracketed_words_stay_his(self):
        """The medium check: the task ledger cut a paragraph of his that mentioned adb -s in brackets."""
        import ledger
        self.assertEqual(ledger.his_words("fix it\n\n(I ran adb -s 1.2.3.4 logcat and saw X)"),
                         "fix it\n\n(I ran adb -s 1.2.3.4 logcat and saw X)")
        self.assertEqual(ledger.his_words("fix it\n\n(Rohit's default device is his phone, adb -s X: use it.)\n\n"
                                          "Rohit's devices (ai's devices list):\n- a"), "fix it")
        self.assertEqual(ledger.his_words("fix it\n\n(ai: this sounds like something seen before. x)"), "fix it")

    def test_the_sheet_lists_them_with_put_back(self):
        import projectsheet
        openlist.retire(self.runs, self.p, f"LOOSE END GONE: [{self.cts['id']}] built", "c1", now=time.time())
        ai = mock.Mock(RUNS=self.runs, ROOT="/p")
        with mock.patch("projectsheet.ship", return_value={}), mock.patch("rulefile.check", return_value=None), \
                mock.patch("rulefile.status", return_value=None):
            d = projectsheet.payload(ai, Path(self.p))
        self.assertEqual([x["id"] for x in d["gone"]], [self.cts["id"]])
        code, reply = projectsheet.loose(ai, Path(self.p), self.cts["id"], "reopen")
        self.assertEqual((code, reply["msg"]), (200, "Back on the list."))


@unittest.skipUnless(shutil.which("node"), "needs node")
class GoneOnThePage(unittest.TestCase):
    PAGE = (Path(openlist.__file__).parent / "web" / "app.html").read_text()
    ESC = 'const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'

    def _node(self, js: str) -> str:
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout

    def test_an_answers_lines_read_as_what_ai_did(self):
        a = self.PAGE.index("  // a LOOSE END: line is something the job left for later")
        b = self.PAGE.index("  // Code spans and links are found in the raw text first", a)
        text = ("Built.\nLOOSE END: Add a LICENSE\nLOOSE END FIXED: [0123456789] urgent fixed\n"
                "LOOSE END GONE: [abcdef0123] replaced by vc 627\n**LOOSE END GONE:** [abcdef0124]\n")
        out = self._node(f"let s = {json.dumps(text)};\n" + self.PAGE[a:b] + "\nprocess.stdout.write(s);")
        self.assertIn("> 📌 Loose end, on the project's list: Add a LICENSE", out)
        self.assertIn("> ✓ Loose end fixed, ticked off the list: urgent fixed", out)
        self.assertIn("> ✕ Loose end marked out of date: replaced by vc 627", out)
        self.assertTrue(out.rstrip().endswith("> ✕ Loose end marked out of date"))
        self.assertNotIn("GONE", out)
        self.assertNotIn("abcdef", out)
        two = "LOOSE END GONE: [abcdef0123]\nLOOSE END GONE: [abcdef4567] replaced\nAfter it.\n\nNext.\nLOOSE END FIXED: [0123456789]\nTail."
        out = self._node(f"let s = {json.dumps(two)};\n" + self.PAGE[a:b] + "\nprocess.stdout.write(s);")
        self.assertEqual(out.split("\n"), ["> ✕ Loose end marked out of date",
                                           "> ✕ Loose end marked out of date: replaced", "After it.", "",
                                           "Next.", "> ✓ Loose end fixed, ticked off the list", "Tail."])

    def card_js(self) -> str:
        """The card's functions as the page has them (with ago and the ticks' state), to run in node."""
        a = self.PAGE.index("const LC = {pick: {}};")
        fns = self.PAGE[a:self.PAGE.index("function lcSync(card){", a)]
        g = self.PAGE.index("function ago(ts){")
        return self.PAGE[g:self.PAGE.index("\n}\n", g) + 3] + fns

    def test_the_card_has_drop_and_stays_folded(self):
        fn = self.card_js()
        c = {"loose": [{"id": "0123456789", "text": "Old <one>"}], "running": False, "proj": {"slug": "g"}}
        html = self._node(self.ESC + fn + f"\nprocess.stdout.write(looseCardHtml({json.dumps(c)}));")
        self.assertTrue(html.startswith('<details class="lcard" data-mk="loose0">'))
        self.assertIn('data-lc="drop" data-lcid="0123456789"', html)
        self.assertIn('data-lc="here"', html)
        self.assertIn("Old &lt;one&gt;", html)
        self.assertIn('<em class="ho">do it here or in a new chat?</em>', html)
        self.assertEqual(self._node(self.ESC + fn + "\nprocess.stdout.write(looseCardHtml({loose: [{id: 'x', text: 'y'}], "
                                    "running: true, proj: {slug: 'g'}}));"), "")

    def test_the_card_drop_has_undo_and_the_sheet_put_back(self):
        a = self.PAGE.index('const b = ev.target.closest("[data-lc],[data-lcm]")')
        handler = self.PAGE[a:self.PAGE.index("\n});\n", a)]
        self.assertIn('if (d.undo) toast(d.msg, "Undo"', handler)
        self.assertIn('action: "reopen"', handler)
        self.assertIn('<details class="lgone"${PJ.goneOpen ? " open" : ""}><summary>Taken off by chats as out of date', self.PAGE)
        self.assertIn('if (e.target.classList?.contains("lgone")) PJ.goneOpen = e.target.open;', self.PAGE)
        self.assertIn('data-lact="reopen"', self.PAGE)


class PicksAndStillCurrent(unittest.TestCase):
    """2026-12-06, Rohit on his MediaServer card of 7: "Lets add timestamp against each... and do i know if all of them
    are current as e.g. and option to select multiple and askign to do". Each item says when it was left; ticks pick
    several for ↩ Do these here (one message to this chat) or ▶ New chat for these; 🔍 Still current? has the chat
    check them against the project now: done or out of date ones come off, the rest show when they were checked."""
    PAGE = GoneOnThePage.PAGE
    ESC = GoneOnThePage.ESC
    ENV = {"TZ": "UTC", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}

    @staticmethod
    def clock(now: float) -> str:  # node's Date at a fixed moment (new Date() and Date.now())
        return (f"const NOW = {now * 1000}, RD = Date; Date = class extends RD {{ constructor(...a) {{ super(...(a.length ? a : [NOW])); }}"
                " static now() { return NOW; } };\n")

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.p = "/p/MediaServer"
        openlist.collect(self.runs, self.p, "LOOSE END: Reserve the copy destination (from the review)\n"
                                            "LOOSE END: Reseed waits only 30 minutes (from the review)\n"
                                            "LOOSE END: Installer ignores a failed Swift build", "c1", "the media library", now=1765000000)
        openlist.collect(self.runs, self.p, "LOOSE END: another chat's thing", "c2", "Other")
        self.a, self.b, self.c, self.other = openlist.open_items(self.runs, self.p)
        self.ai = mock.Mock(RUNS=self.runs, DEFAULTS={}, _VIEWS={})
        self.ai.find_view.side_effect = lambda c: {"chat": c, "kind": "ai", "folder": self.p} if c in ("c1", "c2") else None

    def loose(self, ids, action, reply=(200, {"msg": "Started.", "go": "c1"})):
        import projectsheet
        with mock.patch("webapp.send", return_value=reply) as send:
            code, out = projectsheet.loose(self.ai, Path(self.p), ids, action)
        return code, out, send

    def test_do_these_here_is_one_message_and_they_leave_the_card(self):
        code, out, send = self.loose([self.a["id"], self.c["id"]], "here")
        self.assertEqual((code, out["go"]), (200, "c1"))
        self.assertEqual(send.call_count, 1)
        view, text = send.call_args[0][1], send.call_args[0][2]["text"]
        self.assertEqual(view["chat"], "c1")
        self.assertIn(f"1. [{self.a['id']}] Reserve the copy destination", text)
        self.assertIn(f"2. [{self.c['id']}] Installer ignores", text)
        self.assertNotIn(self.b["id"], text)
        self.assertIn("LOOSE END FIXED: [<id>]", text)
        self.assertEqual([x["id"] for x in openlist.from_chat(self.runs, self.p, "c1")], [self.b["id"]])
        self.assertIsNone(openlist.item(self.runs, self.p, self.a["id"])["done"])  # open until the chat ticks it

    def test_one_tick_is_the_old_single_message(self):
        _, _, send = self.loose([self.a["id"]], "here")
        self.assertTrue(send.call_args[0][2]["text"].startswith("Reserve the copy destination"))

    def test_several_chats_or_a_gone_one_are_refused(self):
        code, out, send = self.loose([self.a["id"], self.other["id"]], "here")
        self.assertEqual(code, 400)
        self.assertIn("different chats", out["msg"])
        send.assert_not_called()
        openlist.act(self.runs, self.p, self.b["id"], "done")
        code, out, send = self.loose([self.a["id"], self.b["id"]], "check")
        self.assertEqual(code, 404)
        send.assert_not_called()
        self.assertNotIn("started", openlist.item(self.runs, self.p, self.a["id"]))

    def test_a_refused_send_changes_nothing(self):
        code, out, _ = self.loose([self.a["id"], self.c["id"]], "here", reply=(409, {"msg": "Pricey message…"}))
        self.assertEqual((code, out["msg"]), (409, "Pricey message…"))
        self.assertEqual(len(openlist.from_chat(self.runs, self.p, "c1")), 3)

    def test_still_current_asks_the_chat_and_keeps_them_on_the_card(self):
        code, out, send = self.loose([self.a["id"], self.b["id"], self.c["id"]], "check")
        self.assertEqual((code, out["go"]), (200, "c1"))
        text = send.call_args[0][2]["text"]
        self.assertTrue(text.startswith("Are these 3 loose ends from this chat still current?"))
        for x in (self.a, self.b, self.c):
            self.assertIn(f"[{x['id']}] {x['text']}", text)
        for bit in ("Fix nothing in this turn", "no builds, installs, phone steps or changes", "LOOSE END FIXED: [<id>]",
                    "LOOSE END GONE: [<id>]", "LOOSE END STILL OPEN: [<id>]"):
            self.assertIn(bit, text)
        self.assertEqual(len(openlist.from_chat(self.runs, self.p, "c1")), 3)  # not started: the card keeps them
        one = openlist.check_prompt([self.a])
        self.assertTrue(one.startswith("Is this loose end from this chat still current?"))
        self.assertIn("doesn't hold you back here", one)  # the turn note's "only from what you already know"
        self.assertIn("one line for it", one)

    def test_the_answer_settles_them(self):
        """The check's answer at the job's end, as a real chat's (ai.loose_ends_at_end): done ticked, out of date taken
        off, still open marked checked with what's missing; another chat's never; a test chat's never."""
        import ai
        openlist.mark_checking(self.runs, self.p, [self.a["id"], self.b["id"], self.c["id"], self.other["id"]], "c1")
        res = (f"Checked.\nLOOSE END FIXED: [{self.a['id']}] scripts/qbt-copy-to-library.sh:24 reserves it\n"
               f"LOOSE END GONE: [{self.b['id']}] the reseed script was removed\n"
               f"**LOOSE END STILL OPEN:** [{self.c['id']}] build.sh:6 still ignores the exit status\n"
               f"LOOSE END STILL OPEN: [{self.other['id']}] not mine")
        with mock.patch.object(ai, "RUNS", self.runs), mock.patch.object(ai, "quiet", return_value=False), \
                mock.patch.object(ai, "is_ask", return_value=False), mock.patch.object(ai, "job_name", return_value="Abs"), \
                mock.patch("time.time", return_value=1765100000):
            ai.loose_ends_at_end(Path(self.p), {"result": "LOOSE END STILL OPEN: [%s] t" % self.c["id"], "chat": "c1"},
                                 {"id": "c1", "test": True})
            self.assertNotIn("checked", openlist.item(self.runs, self.p, self.c["id"]))
            ai.loose_ends_at_end(Path(self.p), {"result": res, "chat": "c1"}, {"id": "c1"})
        self.assertTrue(openlist.item(self.runs, self.p, self.a["id"])["done"])
        self.assertEqual(openlist.item(self.runs, self.p, self.b["id"])["gone"]["why"], "the reseed script was removed")
        c = openlist.item(self.runs, self.p, self.c["id"])
        self.assertIsNone(c["done"])
        self.assertEqual(c["checked"], {"at": 1765100000, "why": "build.sh:6 still ignores the exit status", "by": "c1"})
        self.assertNotIn("checked", openlist.item(self.runs, self.p, self.other["id"]))
        self.assertEqual([x["text"] for x in openlist.open_items(self.runs, self.p)],
                         ["Installer ignores a failed Swift build", "another chat's thing"])
        self.assertEqual(openlist.found(res), [])  # STILL OPEN is never read as a new loose end
        self.assertNotIn("checking", openlist.item(self.runs, self.p, self.c["id"]))  # its job's end clears what it was asked

    def test_only_the_ones_it_was_asked_to_check(self):
        """The xhigh review: the per-turn note lists all of a chat's own; a STILL OPEN line for one he didn't tick (or in
        a later ordinary turn) mustn't read as checked."""
        openlist.mark_checking(self.runs, self.p, [self.c["id"]], "c1")
        res = f"LOOSE END STILL OPEN: [{self.a['id']}] from memory\nLOOSE END STILL OPEN: [{self.c['id']}] build.sh:6"
        marked = openlist.mark_checked(self.runs, self.p, res, "c1", now=5)
        self.assertEqual([x["id"] for x in marked], [self.c["id"]])
        self.assertNotIn("checked", openlist.item(self.runs, self.p, self.a["id"]))
        self.assertEqual(openlist.mark_checked(self.runs, self.p, res, "c1", now=6), [])  # a later turn: nothing asked
        self.assertEqual(openlist.item(self.runs, self.p, self.c["id"])["checked"]["at"], 5)

    def test_never_into_a_running_job_or_a_takeover(self):
        import ai as ai_mod  # noqa: F401
        self.ai.find_view.side_effect = lambda c: {"chat": c, "kind": "ai", "folder": self.p, "live": True}
        self.ai.running.return_value = True
        code, out, send = self.loose([self.c["id"]], "check")
        self.assertEqual((code, out["msg"]), (409, "This chat is working now: ask once it ends."))
        send.assert_not_called()
        self.assertNotIn("checking", openlist.item(self.runs, self.p, self.c["id"]))
        self.ai.running.return_value = False
        with mock.patch("webapp._limit_redirect", return_value={"chat": "gpt1"}):
            code, out, send = self.loose([self.c["id"]], "check")
        self.assertEqual(code, 409)
        self.assertIn("plan limit", out["msg"])
        send.assert_not_called()
        code, out, send = self.loose([self.c["id"]], "check", reply=(409, {"msg": "Pricey message…"}))
        self.assertEqual(code, 409)
        self.assertNotIn("checking", openlist.item(self.runs, self.p, self.c["id"]))  # refused: none is being checked
        with mock.patch("webapp._limit_redirect", return_value=None):
            code, out, send = self.loose([self.c["id"]], "check")
        self.assertEqual(code, 200)
        self.assertEqual(openlist.item(self.runs, self.p, self.c["id"])["checking"]["chat"], "c1")

    def test_the_card_gets_the_time_and_the_check(self):
        import webapp
        openlist.mark_checking(self.runs, self.p, [self.c["id"]], "c1")
        openlist.mark_checked(self.runs, self.p, f"LOOSE END STILL OPEN: [{self.c['id']}] still missing", "c1", now=1765100000)
        rows = webapp._loose_here(mock.Mock(RUNS=self.runs), {"kind": "ai", "chat": "c1", "folder": self.p})
        self.assertEqual([r["at"] for r in rows], [1765000000] * 3)
        self.assertEqual(rows[2]["checked"]["why"], "still missing")
        self.assertNotIn("checked", rows[0])

    def card(self, c: dict, picks: list | None = None, now: float = 1765003600) -> str:
        js = (self.clock(now) + self.ESC + GoneOnThePage.card_js(self) +
              (f"\nLC.pick[{json.dumps(c['id'])}] = new Set({json.dumps(picks)});" if picks else "") +
              f"\nprocess.stdout.write(looseCardHtml({json.dumps(c)}));")
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, env=self.ENV).stdout

    def test_the_card_shows_times_ticks_and_the_bar(self):
        items = [{"id": "aaaaaaaaaa", "text": "One", "at": 1765000000},
                 {"id": "bbbbbbbbbb", "text": "Two", "at": 1765000000, "checked": {"at": 1765003000, "why": "build.sh:6 <still>"}},
                 {"id": "cccccccccc", "text": "Three", "at": 1764400000}]
        c = {"id": "c1", "loose": items, "running": False, "proj": {"slug": "m"}}
        html = self.card(c)
        self.assertEqual(html.count('class="lpick" data-lcpick='), 3)
        self.assertIn("🕒 Left today ", html)  # 05:46 UTC, now 06:46
        self.assertIn("🕒 Left Nov 29 ", html)  # 7 days ago by the calendar: the date (node's en-US here)
        self.assertIn("· 1h ago</div>", html)
        self.assertIn("· 6d ago</div>", html)
        self.assertIn("✓ Still applies, checked today 6:36 AM · 10m ago: build.sh:6 &lt;still&gt;", html.replace("\u202f", " "))
        self.assertIn('data-lcm="here" disabled', html)
        self.assertIn('data-lcm="start" disabled', html)
        self.assertIn("🔍 Are all 3 still current?", html)
        self.assertIn("Tick some to do them together.", html)
        self.assertIn('<input type="checkbox" data-lcall >', html)
        picked = self.card(c, ["aaaaaaaaaa", "cccccccccc", "gone000000"])
        self.assertIn("↩ Do these here (2)", picked)
        self.assertIn("▶ New chat for these (2)", picked)
        self.assertIn("🔍 Still current? (2)", picked)
        self.assertNotIn('data-lcm="here" disabled', picked)
        self.assertEqual(picked.count('class="lci on"'), 2)
        allp = self.card(c, ["aaaaaaaaaa", "bbbbbbbbbb", "cccccccccc"])
        self.assertIn('data-lcall checked', allp)
        one = self.card({**c, "loose": items[:1]})
        self.assertNotIn("data-lcpick", one)
        self.assertNotIn('data-lcm="here"', one)
        self.assertIn('data-lcm="check"', one)
        self.assertIn(">🔍 Still current?</button>", one)
        old = self.card({**c, "loose": [{"id": "dddddddddd", "text": "No time"}]})  # an item kept before times were sent
        self.assertNotIn("🕒", old)

    def test_left_when_reads_as_his_day(self):
        # now: Sat 6 Dec 2025 17:00 UTC; then 16:00 today, 16:00 yesterday, Tue 16:00, 13 Nov
        js = (self.clock(1765040400) + self.ESC + GoneOnThePage.card_js(self) +
              "\nprocess.stdout.write([1765036800, 1764950400, 1764691200, 1763000000, 0].map(leftWhen).join('|'));")
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, env=self.ENV).stdout
        day = [x.split(" ")[0] for x in out.split("|")]
        self.assertEqual(day[:3], ["today", "yesterday", "Tue"], out)
        self.assertTrue(out.split("|")[3].startswith("Nov 13"), out)  # node's en-US here; his phone writes it his way
        self.assertEqual(out.split("|")[4], "")

    def test_the_bar_sends_the_ticked_or_all(self):
        a = self.PAGE.index('const b = ev.target.closest("[data-lc],[data-lcm]")')
        handler = self.PAGE[a:self.PAGE.index("\n});\n", a)]
        self.assertIn('const ids = picks.size ? [...picks] : act === "check" ? (S.chat.loose || []).map(x => x.id) : [];', handler)
        self.assertIn("{p: slug, ids, action: act}", handler)
        self.assertIn('document.addEventListener("change"', self.PAGE)
        src = (Path(openlist.__file__).parent / "webapp.py").read_text()
        self.assertIn('[str(i) for i in body["ids"]][:MAX_LOOSE_PICK] if isinstance(body.get("ids"), list)', src)

    def test_an_answers_still_open_line_reads_plainly(self):
        a = self.PAGE.index("  // a LOOSE END: line is something the job left for later")
        b = self.PAGE.index("  // Code spans and links are found in the raw text first", a)
        text = "Checked.\n**LOOSE END STILL OPEN:** [abcdef0123] build.sh:6 still ignores it\nLOOSE END STILL OPEN: [abcdef0124]\nEnd."
        out = subprocess.run(["node", "-e", f"let s = {json.dumps(text)};\n" + self.PAGE[a:b] + "\nprocess.stdout.write(s);"],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.split("\n"), ["Checked.", "> 📌 Loose end still applies: build.sh:6 still ignores it",
                                           "> 📌 Loose end still applies", "End."])

    def test_the_sheet_shows_when_and_the_check(self):
        self.assertIn('left ${esc(leftWhen(x.at))} · ${ago(x.at)}</span>', self.PAGE)
        self.assertIn("✓ still applies, checked ${ago(x.checked.at)}", self.PAGE)

    def sheet(self, lo: list, picks: list | None = None, busy: bool = False) -> str:
        a = self.PAGE.index("function looseSheetHtml(lo){")
        fn = self.PAGE[a:self.PAGE.index("\nfunction drawProject(){", a)]
        js = (self.clock(1765003600) + self.ESC + GoneOnThePage.card_js(self) +
              f"\nconst PJ = {{pick: new Set({json.dumps(picks or [])}), busy: {json.dumps(busy)}}};\n" + fn +
              f"\nprocess.stdout.write(looseSheetHtml({json.dumps(lo)}));")
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, env=self.ENV).stdout

    def test_the_sheet_can_do_them_in_their_chat(self):
        """Rohit 2026-12-06, on the MediaServer sheet: "why this section doesn't have option to do it in same chat": its
        bar had only ▶ Do these (a new chat). Now ↩ Do these in its chat and 🔍 Still current? when they're from one chat."""
        lo = [{"id": f"{c * 10}", "text": f"Item {c}", "chat": "c1", "chat_name": "Abs setup", "at": 1765000000}
              for c in "abc"]
        none = self.sheet(lo)
        self.assertIn('data-lsm="here" disabled', none)
        self.assertIn("data-ldo disabled", none)
        self.assertIn('data-lsm="check"  title=', none)
        self.assertIn("🔍 Are all 3 still current?", none)
        self.assertIn("Tick some to do them together. 🔍 asks «Abs setup» about all 3.", none)
        two = self.sheet(lo, ["aaaaaaaaaa", "cccccccccc"])
        self.assertIn("↩ Do these in its chat (2)", two)
        self.assertNotIn('data-lsm="here" disabled', two)
        self.assertIn("▶ New chat for these (2)", two)
        self.assertIn("🔍 Still current? (2)", two)
        self.assertIn("↩ sends them to «Abs setup», which has the context.", two)
        self.assertEqual(two.count('class="lpick"'), 3)
        self.assertEqual(two.count("checked>"), 2)
        self.assertIn('data-lsm="here" disabled', self.sheet(lo, ["aaaaaaaaaa"], busy=True))
        # from two chats: ↩ and 🔍 can't, ▶ can
        mixed = self.sheet(lo[:2] + [{**lo[2], "chat": "c2", "chat_name": "Other"}], ["aaaaaaaaaa", "cccccccccc"])
        self.assertIn('data-lsm="here" disabled', mixed)
        self.assertIn('data-lsm="check" disabled', mixed)
        self.assertNotIn("data-ldo disabled", mixed)
        self.assertIn("These came from 2 different chats", mixed)
        self.assertIn('data-lsm="check" disabled', self.sheet(lo[:2] + [{**lo[2], "chat": "c2"}]))  # all, from two
        # his sheet at the time: all already being done in a new chat; ↩ there would do them twice
        doing = [{**x, "started": {"chat": "n1", "at": 1765003500}} for x in lo]
        busy = self.sheet(doing, ["aaaaaaaaaa", "bbbbbbbbbb"])
        self.assertIn('data-lsm="here" disabled', busy)
        self.assertIn('data-lsm="check" disabled', busy)
        self.assertIn("These are being done in a chat already: open it from its row.", busy)
        self.assertNotIn('data-lact="here"', busy)
        self.assertIn('data-popen="n1"', busy)
        self.assertIn("Tick some to do them together. All 3 are being done in a chat already", self.sheet(doing))
        self.assertIn("Tick some to do them together. These came from 2 different chats",
                      self.sheet(lo[:2] + [{**lo[2], "chat": "c2"}]))
        part = self.sheet(lo[:2] + doing[2:], ["aaaaaaaaaa", "cccccccccc"])
        self.assertIn("1 of these are being done in a chat already", part)
        # one item: no bar or ticks, its row has ↩ and 🔍
        one = self.sheet(lo[:1])
        self.assertNotIn("lpbar", one)
        self.assertNotIn("lpick", one)
        self.assertIn('data-lact="here" data-lid="aaaaaaaaaa"', one)
        self.assertIn(">🔍 Still current?</button>", one)
        self.assertNotIn("🔍 Still current?", self.sheet(doing[:1]))

    def test_the_sheet_bar_sends_into_its_chat(self):
        a = self.PAGE.index('const sm = ev.target.closest("[data-lsm]");')
        handler = self.PAGE[a:self.PAGE.index("const la = ev.target.closest", a)]
        self.assertIn('const ids = PJ.pick.size ? [...PJ.pick] : act === "check" ? lo.map(x => x.id) : [];', handler)
        self.assertIn('post("/api/project/loose", {p: PJ.slug, ids, action: act})', handler)
        self.assertIn("openChat(d.go)", handler)


class CatchUp(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.chat = {"id": "c1", "name": "Dock round 12", "project": "GestureControl"}
        self.said = [("you", "make the dock glass bluer"), ("claude", "Done, build 474 on your Pixel.")]

    def test_it_asks_once_until_the_chat_changes(self):
        ask = mock.Mock(return_value="- **You asked:** a bluer dock")
        a = catchup.catch_up(self.runs, self.chat, self.said, "Rohit", ask=ask, state="idle")
        b = catchup.catch_up(self.runs, self.chat, self.said, "Rohit", ask=ask, state="idle")
        self.assertEqual((a["cached"], b["cached"], ask.call_count), (False, True, 1))
        catchup.catch_up(self.runs, self.chat, self.said + [("you", "and rounder")], "Rohit", ask=ask, state="idle")
        self.assertEqual(ask.call_count, 2)

    def test_what_claude_is_given(self):
        text = catchup.material(self.chat, self.said, ledger_note="Goal: bluer dock", device="474 at 21:47",
                                loose=["Oppo dock 4 px low"], state="working on it now")
        for bit in ("Goal: bluer dock", "474 at 21:47", "Oppo dock 4 px low", "working on it now", "[you] make the dock"):
            self.assertIn(bit, text)
        self.assertIn("Waiting on you", catchup.SYSTEM)


if __name__ == "__main__":
    unittest.main()
