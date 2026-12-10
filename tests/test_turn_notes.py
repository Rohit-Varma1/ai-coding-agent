"""Notes that change between turns reach a carried-on chat on each turn (turnnotes.py, 2026-11-22).

A carried-on conversation keeps its first turn's instructions in both engines (proved for Claude with the Agent SDK,
and in probe test chats for both), so whose build is on the phone, the other chats working, the copy, the Workers plan,
Team mode, the loose ends and the other chats' changes were frozen at a chat's first turn. Cases, from how a chat goes
on: a fresh chat; a carried-on one where nothing changed, where a note changed, where one stopped applying, where a
turn doesn't use one (read only); a chat from before this, an edited message's branch, a copy; a compaction; his
/commands; what his bubble and the ledger show. The engines' live loops need Claude and ChatGPT: those are the real
runs in CASES.md (Every run: notes that change between turns).
"""

import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402
import ledger  # noqa: E402
import turnnotes  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PHONE_1 = "Last install on the device X: app-debug.apk, at 14:05, by «Pill colour» in GestureControl. If you test..."
PHONE_2 = "Last install on the device X: app-debug.apk, at 15:40, by «Dock glass» in GestureControl. If you test..."


def notes(**over):
    base = {"device_rules": "Phone safety rules.", "phone": PHONE_1, "team": "", "workers": "", "copy": "",
            "peers": "", "servers": "", "history": "Chat history rule.", "loose_ends": ""}
    base.update(over)
    return base


def told_after_first(n):
    """What a fresh conversation has been told after its first turn: its instructions, and the message's own notes."""
    return turnnotes.plan(n, turnnotes.base_of(n))[1]


class FirstTurn(unittest.TestCase):
    def test_a_fresh_chat_has_them_in_its_instructions_not_its_message(self):
        n = notes(peers="Right now, as you start, another chat is working in this project: «X»")
        parts, told = turnnotes.plan(n, turnnotes.base_of(n))
        self.assertEqual(parts, [])  # all in the instructions already
        self.assertEqual(told["peers"], turnnotes.fingerprint(n["peers"]))

    def test_servers_still_running_come_with_the_message_as_before(self):
        n = notes(servers="Still running in this project from an earlier job: port 8765 ...")
        parts, _ = turnnotes.plan(n, turnnotes.base_of(n))
        self.assertEqual([k for k, _ in parts], ["servers"])
        self.assertNotIn("servers", turnnotes.base_of(n))


class CarriedOn(unittest.TestCase):
    def setUp(self):
        self.first = notes()
        self.told = told_after_first(self.first)

    def test_nothing_changed_nothing_said(self):
        parts, told = turnnotes.plan(notes(), self.told)
        self.assertEqual(parts, [])
        self.assertEqual(told, self.told)
        self.assertEqual(turnnotes.block(parts), "")

    def test_a_new_build_on_the_phone_is_told(self):
        parts, told = turnnotes.plan(notes(phone=PHONE_2), self.told)
        self.assertEqual(parts, [("phone", PHONE_2)])
        self.assertEqual(turnnotes.plan(notes(phone=PHONE_2), told)[0], [])  # once

    def test_workers_turned_on_at_the_third_message(self):
        lead = "\n\n(Workers: Rohit turned workers on for this chat, so you lead and the workers build. ...)"
        parts, told = turnnotes.plan(notes(workers=lead), self.told)
        self.assertEqual(parts, [("workers", lead.strip())])
        parts, _ = turnnotes.plan(notes(workers=""), told)  # and off again
        self.assertEqual(parts, [("workers", turnnotes.GONE["workers"])])

    def test_what_stops_applying_is_said_once(self):
        busy = notes(peers="Right now, as you start, another chat is working in this project: «Dock glass»",
                     copy="This run works in a separate copy of the project, at /copies/1 ...",
                     team="Team mode rule", loose_ends="The project's open loose ends ...",
                     servers="Still running in this project from an earlier job: port 8765 ...")
        _, told = turnnotes.plan(busy, self.told)
        parts, told = turnnotes.plan(notes(), told)
        self.assertEqual(dict(parts), {k: turnnotes.GONE[k] for k in ("team", "copy", "servers", "peers", "loose_ends")})
        self.assertEqual(turnnotes.plan(notes(), told)[0], [])
        # the medium review: a project that dropped docs/notes/, a phone ledger cleared, were never taken back
        _, told = turnnotes.plan(notes(notes_rule="History goes in docs/notes/."), told)
        parts, _ = turnnotes.plan(notes(notes_rule="", phone=""), told)
        self.assertEqual(dict(parts), {"notes_rule": turnnotes.GONE["notes_rule"], "phone": turnnotes.GONE["phone"]})

    def test_a_read_only_turn_leaves_the_phone_as_told(self):
        planning = {k: v for k, v in notes().items() if k not in ("device_rules", "phone")}  # no Bash: not worked out
        parts, told = turnnotes.plan(planning, self.told)
        self.assertEqual(parts, [])
        self.assertEqual(told["phone"], self.told["phone"])
        self.assertEqual(turnnotes.plan(notes(), told)[0], [])  # building again: nothing new to say

    def test_phone_rules_reach_a_chat_that_began_read_only(self):
        planning = {k: v for k, v in notes().items() if k not in ("device_rules", "phone")}
        told = told_after_first(planning)  # Plan together: read only, no phone rules in its instructions
        parts, _ = turnnotes.plan(notes(), told)  # "Build it"
        self.assertEqual([k for k, _ in parts], ["device_rules", "phone"])

    def test_the_clock_alone_is_no_change(self):
        a = notes(history="Other chats' recent changes:\n- «X»: 1a2b3c4 today 07:28 (2h ago) \"Fix\" (a.kt)")
        b = notes(history="Other chats' recent changes:\n- «X»: 1a2b3c4 yesterday 07:28 (26h ago) \"Fix\" (a.kt)")
        c = notes(history="Other chats' recent changes:\n- «X»: 1a2b3c4 Nov 20 07:28 (3 days ago) \"Fix\" (a.kt)\n"
                          "- «Y»: 9f8e7d6 today 09:00 (5 min ago) \"New\" (b.kt)")
        told = turnnotes.plan(a, self.told)[1]
        self.assertEqual(turnnotes.plan(b, told)[0], [])
        self.assertEqual([k for k, _ in turnnotes.plan(c, told)[0]], ["history"])

    def test_another_chats_state_and_a_day_passing_are_no_change(self):
        # the medium review: "(Claude chat c1, waiting, last active 12 min ago)" re-sent the whole history note each turn
        a = notes(history="- «X» (Claude chat 1a2b3c4d5e6f, waiting, last active 12 min ago): 1a2b3c4 \"Fix\" (a.kt)",
                  phone="Last install on the device X: app.apk, at 14:05, by «Pill» in GC. If you test...")
        b = notes(history="- «X» (Claude chat 1a2b3c4d5e6f, working right now): 1a2b3c4 \"Fix\" (a.kt)",
                  phone="Last install on the device X: app.apk, at Nov 21 14:05, by «Pill» in GC. If you test...")
        told = turnnotes.plan(a, self.told)[1]
        self.assertEqual(turnnotes.plan(b, told)[0], [])
        c = notes(history=a["history"].replace("1a2b3c4 ", "9f9f9f9 "), phone=PHONE_2)
        self.assertEqual({k for k, _ in turnnotes.plan(c, told)[0]}, {"history", "phone"})

    def test_a_new_day_is_told(self):
        # the engines' own environment details stay as of the first turn: the date too
        first = notes(today=turnnotes.today(1795400000))
        told = told_after_first(first)
        self.assertEqual(turnnotes.plan(notes(today=turnnotes.today(1795400000 + 3600)), told)[0], [])
        later = turnnotes.today(1795400000 + 2 * 86400)
        self.assertEqual(turnnotes.plan(notes(today=later), told)[0], [("today", later)])
        self.assertTrue(later.startswith("Today is "))
        self.assertNotIn("today", inspect.getsource(codex_agent.instructions))
        self.assertNotIn('notes["today"]', inspect.getsource(agent.run))  # never in Claude's instructions either

    def test_another_chats_live_step_is_no_change(self):
        # the xhigh review: "Doing now" changes on most turns while his other chats work
        a = notes(peers="Right now, as you start, another chat is working in this project:\n«D» (Claude), started 21:06.\n"
                        "  Rohit asked it: fix\n  Doing now: Thinking\n  Files it has edited: a.kt\n\n"
                        "Working now in other projects (…):\n- «Y» in Alarmy: Running gradle")
        b = notes(peers=a["peers"].replace("Doing now: Thinking", "Doing now: Editing a.kt").replace(
            "Running gradle", "Waiting for a background task"))
        told = turnnotes.plan(a, self.told)[1]
        self.assertEqual(turnnotes.plan(b, told)[0], [])
        c = notes(peers=a["peers"].replace("a.kt\n", "a.kt, b.kt\n"))  # what it edits does count
        d = notes(peers=a["peers"] + "\n- «Z» in Notes: x")  # and who is working
        self.assertEqual([k for k, _ in turnnotes.plan(c, told)[0]], ["peers"])
        self.assertEqual([k for k, _ in turnnotes.plan(d, told)[0]], ["peers"])

    def test_a_moved_chat_is_told_the_rule_is_gone(self):
        _, told = turnnotes.plan(notes(move="Move rule"), self.told)
        self.assertEqual(turnnotes.plan(notes(move=""), told)[0], [("move", turnnotes.GONE["move"])])

    def test_rules_come_before_whats_going_on(self):
        parts, _ = turnnotes.plan(notes(phone=PHONE_2, team="Team mode rule", loose_ends="list"), {})
        keys = [k for k, _ in parts]
        self.assertLess(keys.index("device_rules"), keys.index("phone"))
        self.assertLess(keys.index("team"), keys.index("phone"))
        self.assertEqual(keys[-1], "loose_ends")


class Record(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())

    def test_kept_per_chat_and_conversation(self):
        turnnotes.remember(self.runs, "c1", "s1", {"team": ""}, {"team": "", "phone": "ab"})
        self.assertEqual(turnnotes.told_for(self.runs, "c1", "s1"), ({"team": ""}, {"team": "", "phone": "ab"}))

    def test_unknown_conversations_are_told_everything(self):
        turnnotes.remember(self.runs, "c1", "s1", {}, {"phone": "ab"})
        self.assertIsNone(turnnotes.told_for(self.runs, "c2", "s1"))  # a chat from before this
        self.assertIsNone(turnnotes.told_for(self.runs, "c1", "s9"))  # a fresh conversation in the chat since
        self.assertIsNone(turnnotes.told_for(self.runs, "c1", "s1", branched=True))  # an edited message's branch
        self.assertIsNone(turnnotes.told_for(self.runs, "", "s1"))
        parts, _ = turnnotes.plan(notes(), {})
        self.assertEqual({k for k, _ in parts}, {"device_rules", "phone", "history"})

    def test_after_a_compaction_what_differs_from_the_instructions_goes_again_at_once(self):
        # the xhigh review: a chat that began read only got the phone rules in a message; a compaction mid-job could
        # drop them from the summary and the job built on without them until its next turn
        planning = {k: v for k, v in notes().items() if k not in ("device_rules", "phone")}
        base = turnnotes.base_of(planning)
        state = {"base": base, "told": turnnotes.plan(notes(workers="(Workers: lead)"), base)[1]}
        again, parts = turnnotes.after_compaction(state, notes(workers="(Workers: lead)"), True, "Rohit")
        self.assertEqual([k for k, _ in parts], ["device_rules", "workers", "phone"])
        self.assertTrue(again.startswith(turnnotes.HEAD))
        self.assertEqual(state["told"], turnnotes.plan(notes(workers="(Workers: lead)"), base)[1])
        # his /compact or a background compaction: nothing sent; only the instructions count, the next turn tells it
        state = {"base": base, "told": {**base, "phone": "p2"}, "pending": {"x": "y"}}
        self.assertEqual(turnnotes.after_compaction(state, notes(), False), ("", []))
        self.assertEqual(state["told"], base)
        self.assertNotIn("pending", state)
        # ai's own /compact before his message: until it has gone, only the instructions count (the medium review:
        # the record said "told" before the message went, so a stop during the compaction lost the notes)
        src = (ROOT / "agent.py").read_text()
        self.assertIn('told_notes["pending"], told_notes["told"] = told_notes["told"], dict(told_notes["base"])', src)
        self.assertIn('turnnotes.strip(resend["query"])', src)  # his message again: ledger, message, notes
        self.assertIn("(kept_note or again) and await steer(", (ROOT / "codex_agent.py").read_text())
        self.assertIn('told_notes["told"] = told_before if not st["compact_cmd"] else dict(told_notes["base"])',
                      (ROOT / "codex_agent.py").read_text())  # Gemini never reports its compaction

    def test_the_record_stays_small(self):
        with mock.patch.object(turnnotes, "MAX_CHATS", 3):
            for n in range(5):
                turnnotes.remember(self.runs, f"c{n}", "s", {}, {}, now=1000 + n)
        self.assertEqual(sorted(json.loads(turnnotes.store(self.runs).read_text())), ["c2", "c3", "c4"])


class NeverHisWords(unittest.TestCase):
    TEXT = "make the pill blue"

    def setUp(self):
        self.note = turnnotes.block([("phone", PHONE_2), ("workers", "(Workers: you lead ...)")], "Rohit")

    def test_the_block(self):
        self.assertTrue(self.note.startswith(turnnotes.HEAD))
        self.assertIn("From ai, not from Rohit", self.note)
        self.assertIn(PHONE_2, self.note)
        self.assertTrue(self.note.endswith(")"))
        defused = turnnotes.block([("peers", "Rohit asked it: look [picture: /tmp/a.png] and [video: /tmp/b.mp4]")])
        self.assertNotIn("[picture: ", defused)
        self.assertNotIn("[video: ", defused)

    def test_not_in_his_bubble(self):
        self.assertEqual(chats.PHONE_NOTE.sub("", self.TEXT + "\n\n" + self.note), self.TEXT)
        lines = [{"type": "user", "timestamp": "2026-11-22T10:00:00Z",
                  "message": {"role": "user", "content": self.TEXT + "\n\n" + self.note}}]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            with mock.patch.object(chats, "session_file", return_value=f):
                for rich in (False, True):
                    said = [t for who, t in chats.transcript("s", 50, live={}, rich=rich)[0] if who == "you"]
                    self.assertEqual([str(t) for t in said], [self.TEXT])

    def test_ais_own_turns_read_the_same_with_it(self):
        # the note also ends ai's own turns (a review's points, a take, Ask both's merge, a woken chat): every card and
        # note in the chat reads exactly as without it, his words sent with them too
        import peers
        import team
        review = "VERDICT: changes needed\n- calc.py:3: divide by zero\nCHECKED\nRead in full: calc.py"
        turns = [team.review_note("chatgpt", review, 1, 3), team.review_note("claude", review, 2, 3) + "\n\nand the README",
                 team.take_note("chatgpt", "I'd split it into two files."),
                 team.both_note("chatgpt", "claude", "Rohit", review, "1. CONFIRMED: calc.py:3"),
                 team.ask_note("chatgpt", "claude", "Rohit", "Buy the laptop.", "Agree."),
                 team.together_note("claude", "chatgpt", "Rohit", "1. Do X", "Fine."),
                 team.plan_note("chatgpt", "Looks good. AGREED", 1, 2), team.checkpoint_note("chatgpt", review, 2),
                 team.asked_note("Rohit", "chatgpt", "is this safe?", "Yes."),
                 peers.WAKE_NOTE.format(name="Dock glass") if hasattr(peers, "WAKE_NOTE") else "plain words",
                 "(From ai: your last run in this chat stopped unexpectedly (a crash). Carry on.)",
                 self.TEXT,
                 team.review_note("chatgpt", review, 1, 3).split("\n\n(From ai:")[0]]  # a review with no ai tail

        def items(text):
            lines = [{"type": "user", "timestamp": "2026-11-22T10:00:00Z", "message": {"role": "user", "content": text}}]
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "s.jsonl"
                f.write_text("".join(json.dumps(x) + "\n" for x in lines))
                with mock.patch.object(chats, "session_file", return_value=f):
                    return [(w, str(t)) for w, t in chats.transcript("s", 50, live={}, rich=True)[0]]
        for turn in turns:
            self.assertEqual(items(turn + "\n\n" + self.note), items(turn), turn[:60])
            self.assertNotIn("as of this message", json.dumps(items(turn + "\n\n" + self.note)))
        lines = [{"type": "user", "uuid": "u1", "message": {"role": "user", "content": self.TEXT + "\n\n" + self.note}}]
        with tempfile.TemporaryDirectory() as d:  # Edit's "your latest message"
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            with mock.patch.object(chats, "session_file", return_value=f):
                self.assertEqual(chats.latest_message("s")["text"], self.TEXT)

    def test_a_message_that_is_only_the_note_shows_nothing(self):
        # sent after a compaction with no ledger to hand back
        lines = [{"type": "user", "timestamp": "2026-11-22T10:00:00Z", "message": {"role": "user", "content": self.TEXT}},
                 {"type": "user", "timestamp": "2026-11-22T10:01:00Z", "message": {"role": "user", "content": self.note}}]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in lines))
            with mock.patch.object(chats, "session_file", return_value=f):
                got = [(w, str(t)) for w, t in chats.transcript("s", 50, live={}, rich=True)[0]]
                self.assertEqual(got, [("you", self.TEXT)])
                self.assertEqual(chats.latest_message("s")["text"], self.TEXT)
        self.assertEqual(turnnotes.strip(self.note), "")
        self.assertEqual(turnnotes.strip("ledger note\n\n" + self.note), "ledger note")

    def test_a_gemini_chat_asked_later_reads_his_words_only(self):
        import agy_server
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "runs" / "codex-chats" / "g1.jsonl"
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": self.TEXT + "\n\n" + self.note}})
                         + "\n" + json.dumps({"type": "assistant", "message": {"role": "assistant", "content": "ok"}}) + "\n")
            with mock.patch.object(agy_server, "STATE", Path(d)):
                self.assertEqual(agy_server.transcript_text("g1"), "Rohit: " + self.TEXT + "\n\nYou: ok")

    def test_not_in_the_ledger(self):
        self.assertEqual(ledger.his_words(self.TEXT + "\n\n" + self.note), self.TEXT)

    def test_never_in_the_jobs_task(self):
        # the note goes on what the engine sends, never on args.task (his bubble, the ledger, search read the task)
        for src in ((ROOT / "agent.py").read_text(), (ROOT / "codex_agent.py").read_text()):
            self.assertIn("+= \"\\n\\n\" + turnnotes.block(parts, owner)", src)
            self.assertNotIn("args.task += ", src)
        self.assertIn('first_query += "\\n\\n" + turnnotes.block(parts, owner)', (ROOT / "agent.py").read_text())
        self.assertIn('lead_text += "\\n\\n" + turnnotes.block(parts, owner)', (ROOT / "codex_agent.py").read_text())


class TheEngines(unittest.TestCase):
    """What each engine works out (agent.turn_notes, codex_agent.rule_notes and run) and where it goes."""

    def args(self, **over):
        a = dict(projects_root=None, move_file=None, team=None, hand_to=None, result_file="/tmp/r.json", ask=None,
                 background=False)
        a.update(over)
        return SimpleNamespace(**a)

    def claude(self, tools=("Read", "Edit", "Bash"), in_copy=False, here=(), helper_plan=None, elsewhere="", **over):
        # every source stood in for: the tests never read or write his live state (history's index, the phone ledger)
        with mock.patch.object(agent.peers, "device_note", return_value=PHONE_1), \
                mock.patch.object(agent.peers, "default_serial", return_value="X"), \
                mock.patch.object(agent.peers, "start_note", return_value="Right now ... «Dock glass»" if here else
                                  elsewhere), \
                mock.patch.object(agent.history, "start", return_value="Chat history rule."), \
                mock.patch.object(agent, "servers_note", return_value=""), \
                mock.patch("openlist.brief", return_value=""), \
                mock.patch("copies.note_for_run", return_value="This run works in a separate copy ..."):
            return agent.turn_notes(self.args(**over), "Rohit", list(tools), Path("/p/x"), Path("/p/x"), in_copy,
                                    "x", "c1", list(here), None, helper_plan)

    def test_claude_device_job(self):
        n = self.claude()
        self.assertEqual(n["device_rules"], agent.DEVICE_RULES.format(name="Rohit"))
        self.assertEqual(n["phone"], PHONE_1)
        self.assertEqual((n["workers"], n["copy"], n["peers"]), ("", "", ""))
        self.assertIsNone(n.get("team"))  # a Both review or Plan together's own plan: Team left as it was told
        self.assertNotIn("peer_rules", n)
        self.assertNotIn("about_him", n)

    def test_no_chat_here_is_said_outright(self):
        # Gemini, probe turn 3: the note listed only chats in other projects, and it took the one here as still there
        n = self.claude(elsewhere="Working now in other projects ...:\n- «Y» in Z")
        self.assertTrue(n["peers"].startswith(agent.peers.NONE_HERE + "\n\n"))
        self.assertIn("notes[\"peers\"] = peers.NONE_HERE", inspect.getsource(codex_agent.run))
        self.assertEqual(self.claude()["peers"], "")  # nobody anywhere: nothing (GONE says so once)

    def test_claude_read_only_job_has_no_phone_notes(self):
        n = self.claude(tools=("Read", "Glob"))
        self.assertNotIn("device_rules", n)
        self.assertNotIn("phone", n)

    def test_claude_team_copy_peers_and_workers(self):
        plan = {"n": 2, "kinds": {}, "outside": [{"model": "gpt-6-astra", "engine": "chatgpt", "id": "w1"}],
                "edit": True}
        n = self.claude(team="chatgpt", in_copy=True, here=[{"name": "Dock glass"}], helper_plan=plan)
        self.assertEqual(n["team"], agent.TEAM_RULE.format(partner=agent.TEAM_NAMES["chatgpt"], name="Rohit") + "\n"
                         + agent.EARLY_RULE_BACKGROUND.format(partner=agent.TEAM_NAMES["chatgpt"], name="Rohit"))
        self.assertTrue(n["copy"].startswith("This run works in a separate copy"))
        self.assertEqual(n["peer_rules"], agent.peers.RULE.format(name="Rohit"))
        self.assertIn("(Workers: Rohit turned workers on", n["workers"])
        alone = self.claude(hand_to="chatgpt")  # Team off: told so, with how to hand over
        self.assertTrue(alone["team"].startswith("Team mode is off in this chat"))
        self.assertEqual(alone["team"], agent.HANDOVER_ALONE_RULE.format(partner=agent.TEAM_NAMES["chatgpt"],
                                                                         name="Rohit"))

    def test_claude_ask_chat(self):
        with mock.patch("team.ask_memory", return_value="ABOUT ROHIT ..."):
            n = self.claude(ask="chatgpt", tools=("Read", "WebSearch"))
        self.assertEqual(n["about_him"], "ABOUT ROHIT ...")
        self.assertNotIn("loose_ends", n)

    def test_codex_instructions_unchanged_by_the_notes(self):
        with tempfile.TemporaryDirectory() as d:
            for kw in ({}, {"team": "claude"}, {"team": "claude", "no_handover": True}, {"hand_to": "claude"},
                       {"loop_on": True}, {"team": "claude", "no_team_tool": True}):
                n = codex_agent.rule_notes(Path(d), "Rohit", True, "/root", **kw)
                self.assertEqual(codex_agent.instructions(Path(d), "Rohit", True, "/root", **kw),
                                 codex_agent.instructions(Path(d), "Rohit", True, "/root", notes=n, **kw))
                for key in ("device_rules", "move", "team"):
                    self.assertIn(n[key], codex_agent.instructions(Path(d), "Rohit", True, "/root", **kw))
            self.assertIn("Team mode is off in this chat: don't call ask_teammate.",
                          codex_agent.rule_notes(Path(d), "Rohit", False, None)["team"])
            self.assertNotIn("device_rules", codex_agent.rule_notes(Path(d), "Rohit", False, None))

    def test_a_both_review_turn_doesnt_say_team_is_off(self):
        # ai passes neither --team nor --hand-to for a Both review or Plan together's own plan (ai.run_job)
        told = turnnotes.plan({"team": agent.TEAM_RULE}, {})[1]
        parts, told = turnnotes.plan(self.claude(), told)
        self.assertNotIn("team", [k for k, _ in parts])
        self.assertEqual(turnnotes.plan({"team": agent.TEAM_RULE}, told)[0], [])  # back to a normal turn: nothing
        self.assertIn('notes["team"] = None', inspect.getsource(codex_agent.run))

    def test_both_engines_tell_the_changed_ones_with_the_message(self):
        for name in ("agent.py", "codex_agent.py"):
            src = (ROOT / name).read_text()
            self.assertIn("turnnotes.told_for(peers.runs_dir()", src, name)
            self.assertIn("turnnotes.base_of(notes)", src, name)
            self.assertIn("turnnotes.plan(notes, ", src, name)
            self.assertIn("turnnotes.after_compaction(", src, name)
            self.assertIn('args.task.lstrip().startswith("/")', src, name)  # never on a /command
        codex_run = inspect.getsource(codex_agent.run)
        for key in ("workers", "phone", "copy", "servers", "history", "gdocs", "peers", "peer_rules", "loose_ends",
                    "today"):
            self.assertIn(f'notes["{key}"]', codex_run, key)
        claude = inspect.getsource(agent.turn_notes)
        for key in ("device_rules", "phone", "move", "team", "loop", "about_him", "notes_rule", "loose_ends", "history",
                    "copy", "peer_rules", "peers", "workers", "servers", "today"):
            self.assertIn(f'notes["{key}"]', claude, key)
        # the running-servers note moved into the notes (it showed in his bubble as "(From ai: still running …")
        self.assertNotIn("running_note", inspect.getsource(agent.run))
        self.assertNotIn("running_note", codex_run)

    def test_servers_note_loses_its_wrapper(self):
        with mock.patch("procs.note_for", return_value="(From ai: still running in this project: port 1 (pid 2).)"):
            self.assertEqual(agent.servers_note(Path("/p")), "Still running in this project: port 1 (pid 2).")
        with mock.patch("procs.note_for", return_value=""):
            self.assertEqual(agent.servers_note(Path("/p")), "")


if __name__ == "__main__":
    unittest.main()
