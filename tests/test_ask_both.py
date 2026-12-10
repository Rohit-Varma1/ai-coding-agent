"""Ask both: Claude and ChatGPT on a question that isn't code (CASES.md, "Ask both").
Run: .venv/bin/python -m unittest tests.test_ask_both -v   (from the claude-agent folder)"""

import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import agent  # noqa: E402
import chats  # noqa: E402
import codex_agent  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402


class TheHome(unittest.TestCase):
    def test_its_own_folder_outside_the_projects(self):
        f = ai.ask_folder()
        self.assertTrue(ai.is_ask(f))
        self.assertNotEqual(f.parent, Path(ai.ROOT))  # no project's AGENTS.md reaches it
        self.assertEqual((ai.project_label(f), ai.slug(f)), ("Ask both", "askboth"))
        self.assertEqual(ai.find_project("ask"), f)

    def test_every_message_goes_to_both(self):
        src = inspect.getsource(ai.start)
        self.assertIn('if is_ask(folder) and both != "askmerge" and not task.lstrip().startswith("/") and not background:', src)
        self.assertIn("team_mod.ASK_START.format(", src)
        run = inspect.getsource(ai.run_job)
        self.assertIn('both_begin(folder, job, work, mate, lead, ask=True) if job.get("both") == "ask"', run)
        self.assertIn('cmd += ["--ask", mate]', run)
        self.assertIn('"askmerge" if job.get("both") == "ask"', run)


class TheRules(unittest.TestCase):
    def test_research_rules_not_coding_rules(self):
        rules = codex_agent.instructions(ai.ask_folder(), "Rohit", False, None, ask="claude")
        self.assertIn("search the web", rules)
        self.assertNotIn("case table, CASES.md", rules.replace("No case table or CASES.md", ""))
        self.assertNotIn("early look", rules)
        self.assertIn("args.ask", inspect.getsource(agent.run))
        import types  # (agent.web_tools: Ask both's web, and a project chat's since 2026-11-24)
        self.assertEqual(agent.web_tools(types.SimpleNamespace(ask="claude", background=False)), ["WebSearch", "WebFetch"])
        self.assertIn("+ web_tools(args)", inspect.getsource(agent.run))

    def test_web_for_the_teammate(self):
        self.assertIn('(["WebSearch", "WebFetch"] if web else [])', inspect.getsource(team._claude_turn))
        self.assertIn("codex_agent.WEB_SEARCH", inspect.getsource(team._consult_chatgpt))

    def test_the_merge_asks_for_the_joint_card_and_allows_a_question(self):
        m = team.ASK_MERGE.format(partner="ChatGPT", owner="Rohit", **team.pair("claude", "chatgpt"))
        self.assertIn("```duet", m)
        self.assertIn("ask him after the block with ask_rohit", m)
        self.assertTrue(team.ASK_MERGE_RE.search("x\n\n" + m))


class TheChat(unittest.TestCase):
    def test_his_words_without_ais_instructions(self):
        text = team.ASK_START.format(owner="Rohit", partner="ChatGPT") + "\n\nBest earbuds under $150?"
        self.assertTrue(chats.ask_start(text))
        self.assertEqual(chats.ask_start(text, strip=True), "Best earbuds under $150?")

    def test_the_teammates_answer_is_its_own_card(self):
        note = team.ask_note("chatgpt", "claude", "Rohit", "Pick: Peak 4", "Claude got the Race 2 wrong")
        m = team.ASKBOTH_RE.match(note)
        self.assertEqual(m.group(1), "ChatGPT")
        body = note[m.end():][:team.ASK_MERGE_RE.search(note[m.end():]).start()]
        answer, _, view = body.partition(team.ASK_SPLIT)
        self.assertEqual((answer.strip(), view.strip()), ("Pick: Peak 4", "Claude got the Race 2 wrong"))

    def test_missing_half_is_said(self):
        self.assertIn("didn't come back", chats.ask_missing(team.ask_missing("chatgpt", "Rohit", "timed out")))


class Decisions(unittest.TestCase):
    def test_pin_and_unpin(self):
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d)
            (runs / "chats").mkdir()
            with mock.patch.object(ai, "RUNS", runs):
                chats.save(runs, {"id": "c1", "folder": str(ai.ask_folder())})
                view = {"chat": "c1"}
                code, r = webapp.pin_decision(ai, view, {"key": "c1|duet|0|10", "q": "Best earbuds", "pick": "Peak 4", "why": "IP68"})
                self.assertEqual((code, r["pinned"]), (200, True))
                self.assertEqual(chats.load(runs, "c1")["decisions"][0]["pick"], "Peak 4")
                webapp.pin_decision(ai, view, {"key": "c1|duet|0|10", "pin": False})
                self.assertEqual(chats.load(runs, "c1")["decisions"], [])
                self.assertEqual(webapp.pin_decision(ai, view, {})[0], 400)


class ThePage(unittest.TestCase):
    page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()

    def test_card_section_and_pin(self):
        # (since 2026-11-22 Ask both chats sit in the one list by time; their pinned decisions keep a fold: data-msec="ask")
        for piece in ("function duetHtml(d, key)", 'data-pindec="', "/decision`", "📌 Decisions", 'class="mgroup mfold" data-msec="ask"',
                      'target.ask', '!/```duet[ \\t]*\\n/.test(placed[j][0][1])'):
            self.assertIn(piece, self.page)


if __name__ == "__main__":
    unittest.main()


class TheJointCard(unittest.TestCase):
    """2026-11-16: ChatGPT leading answered through answer_rohit and asked its card with no ```duet block."""

    def test_the_last_step_must_write_it(self):
        note = team.ask_note("claude", "chatgpt", "Rohit", "its answer", "its view")
        self.assertTrue(agent.duet_gap(note, "My pick is X."))
        self.assertFalse(agent.duet_gap(note, 'My pick\n```duet\n{"pick": "X"}\n```'))
        self.assertTrue(agent.duet_gap(team.ask_missing("claude", "Rohit", "timed out"), "only text"))
        self.assertFalse(agent.duet_gap("Best earbuds?", "no block"))  # not the last step

    def test_both_engines_check_it(self):
        self.assertIn("duet_gap(args.task", inspect.getsource(agent.run))
        self.assertIn("agent.duet_gap(args.task", inspect.getsource(codex_agent.run))
        self.assertIn("not with answer_rohit", agent.gap_note(agent.DUET_GAP, True))
        self.assertIn("Then call ask_rohit again.", agent.gap_note(agent.DUET_GAP, True))


class Memory(unittest.TestCase):
    """2026-11-16, Rohit: "can our tool also have memories". About me (Settings) and his pinned decisions."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "runs" / "chats").mkdir(parents=True)
        self.p = mock.patch.object(team, "ABOUT_FILE", self.home / "about-me.md")
        self.m = mock.patch.object(team, "MEMORY_FILE", self.home / "ask-memory.json")  # never his real memories
        self.p.start()
        self.m.start()

    def tearDown(self):
        self.p.stop()
        self.m.stop()
        self.tmp.cleanup()

    def test_saved_and_read_back(self):
        self.assertEqual(team.about_me(), "")
        kept, cut = team.save_about_me("  I prefer compact lists.\r\nI use dark mode.  ")
        self.assertEqual((kept, cut), ("I prefer compact lists.\nI use dark mode.", False))
        self.assertEqual(team.about_me(), kept)
        kept, cut = team.save_about_me("x" * 5000)
        self.assertEqual((len(kept), cut), (team.ABOUT_MAX, True))

    def test_both_engines_get_it_with_his_decisions(self):
        team.save_about_me("Prefers compact lists and dark mode.")
        chats.save(self.home / "runs", {"id": "a1", "decisions": [{"key": "k", "q": "Laptop or desktop", "pick": "Laptop", "at": 2}]})
        chats.save(self.home / "runs", {"id": "t1", "test": True, "decisions": [{"key": "k", "q": "test q", "pick": "Test pick", "at": 3}]})
        m = team.ask_memory("Rohit")
        self.assertIn("ABOUT ROHIT", m)
        self.assertIn("Prefers compact lists and dark mode.", m)
        self.assertIn("- Laptop or desktop: Laptop", m)
        self.assertNotIn("Test pick", m)  # a test chat's decision is never his
        self.assertIn("REMEMBER: <the fact", m)

    def test_nothing_to_tell(self):
        m = team.ask_memory("Rohit")
        self.assertNotIn("ABOUT ROHIT", m)
        self.assertNotIn("DECIDED BEFORE", m)

    def test_wired_to_both_leads_and_the_teammate(self):
        # (worked out with the other notes that change between turns: turnnotes.py, 2026-11-22)
        self.assertIn("team_mod.ask_memory(owner)", inspect.getsource(agent.turn_notes))
        self.assertIn('notes["about_him"]', inspect.getsource(agent.run))
        self.assertIn("team_mod.ask_memory(owner)", inspect.getsource(codex_agent.rule_notes))
        self.assertIn('notes["about_him"]', inspect.getsource(codex_agent.instructions))
        self.assertEqual(inspect.getsource(ai.both_begin).count("team.ask_memory(NAME)"), 1)
        self.assertEqual(inspect.getsource(ai.both_end).count("team.ask_memory(NAME)"), 1)
        # project chats: the coding rules, no About me
        self.assertNotIn("ask_memory", inspect.getsource(codex_agent.instructions).split("if ask:")[0])

    def test_settings_show_and_save_it(self):
        team.save_about_me("Pixel 11 Pro")
        self.assertEqual(webapp.settings_payload(ai)["about"], "Pixel 11 Pro")
        page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
        self.assertIn('id="set-about"', page)
        self.assertIn('post("/api/about", {text: t.value})', page)
        self.assertIn('elif path == "/api/about":', inspect.getsource(webapp))


class NoClash(unittest.TestCase):
    """2026-11-16: Ask both's ASK_HEAD replaced team.ASK_HEAD (the @teammate question's note), so that note no longer
    matched ASKED_RE and showed as Rohit's own message."""

    def test_the_asked_note_is_the_teammates_card(self):
        note = team.asked_note("Rohit", "chatgpt", "ur turn to make me some really beautiful", "On it")
        self.assertTrue(team.ASKED_RE.match(note))
        items = chats._team_items(note, Path("/nonexistent"))  # his question as his, then the teammate's answer card
        self.assertEqual(items[0], ("you", "@chatgpt ur turn to make me some really beautiful"))
        self.assertEqual((items[1][0], json.loads(items[1][1])["kind"]), ("partner", "answer"))
        self.assertNotIn("From ai", items[0][1])

    def test_ask_both_has_its_own_names(self):
        self.assertTrue(team.ASK_HEAD.startswith("(From ai: {name} asked"))
        self.assertTrue(team.ASKBOTH_HEAD.startswith("(From {partner}, your teammate"))


class HandOver(unittest.TestCase):
    """2026-11-16: asking the teammate to do the work only got 'tap Let ChatGPT take over'."""

    def test_both_leads_have_the_tool_and_the_rule(self):
        rule = agent.TEAM_RULE.format(partner="ChatGPT", name="Rohit")
        self.assertIn("call hand_over", rule)
        self.assertIn('"@ChatGPT your turn"', rule)
        self.assertIn("HANDOVER_TOOL", inspect.getsource(agent.run))
        specs = codex_agent.tool_specs(False, team=True)
        self.assertIn("hand_over", [t["name"] for t in specs])
        self.assertNotIn("hand_over", [t["name"] for t in codex_agent.tool_specs(False, team=False)])

    def test_the_teammate_says_take_over_instead_of_tap(self):
        rules = team.TEAMMATE_RULES.format(me="ChatGPT", lead="Claude", owner="Rohit")
        self.assertIn("start your answer with the line TAKE OVER", rules)
        self.assertNotIn('he can tap "Let', rules)
        self.assertTrue(team.TAKEOVER_MARK.match("TAKE OVER\\nI'll build two themes"))
        self.assertTrue(team.TAKEOVER_MARK.match("**TAKE OVER**\\nOn it"))
        self.assertFalse(team.TAKEOVER_MARK.match("I think you should take over the layout"))

    def test_an_old_chatgpt_conversation_points_to_the_button(self):
        rules = codex_agent.instructions(Path("/tmp"), "Rohit", False, None, team="claude", no_handover=True)
        self.assertIn('tap "Let Claude take over" on its latest card', rules)


class Links(unittest.TestCase):
    """2026-11-16: an Ask both answer's Reddit link opened the side panel on 'can't be shown here'."""
    page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()

    def test_ask_both_and_known_refusers_go_to_the_browser(self):
        self.assertIn('if (u.origin !== location.origin && (S.chat?.project === "Ask both" || noFrame(u.host))) return false;', self.page)
        for host in ("reddit.com", "nytimes.com", "amazon.com", "youtube.com"):
            self.assertIn(f'"{host}"', self.page)

    def test_a_refusing_site_is_learned(self):
        self.assertIn("learn(u.host);  // next time it goes straight to the browser", self.page)
        self.assertIn("Next time it opens in your browser.", self.page)


class FoldTheSolo(unittest.TestCase):
    """2026-11-16, a product-comparison chat: the lead's own first answer showed in full before the joint one."""

    def test_the_leads_own_answer_is_folded(self):
        mate = json.dumps({"engine": "chatgpt", "kind": "ask", "text": "ChatGPT's own"})
        items = [("you", "best pad?"), ("step", "{}"), ("claude", "part one"), ("claude", "part two"),
                 ("partner", mate), ("claude", "joint ```duet\n{}\n```"), ("you", "budget $40"),
                 ("claude", "second own"), ("partner", mate), ("claude", "second joint")]
        out, times = webapp.fold_ask_solo(items, list(range(len(items))), "claude")
        kinds = [k for k, _ in out]
        self.assertEqual(kinds, ["you", "step", "partner", "partner", "claude", "you", "partner", "partner", "claude"])
        own = json.loads(out[2][1])
        self.assertEqual((own["engine"], own["kind"], own["text"], own["own"]), ("claude", "ask", "part one\n\npart two", True))
        self.assertEqual(len(times), len(out))

    def test_a_round_still_running_shows_its_words(self):
        items = [("you", "q"), ("claude", "still writing")]  # no teammate answer yet: nothing to fold
        self.assertEqual(webapp.fold_ask_solo(items, [], "claude")[0], items)

    def test_the_lead_may_ask_first_and_then_no_merge(self):
        start = team.ASK_START.format(owner="Rohit", partner="ChatGPT")
        self.assertIn("call ask_rohit right away, before researching", start)
        self.assertTrue(team.ASK_START_RE.match(start + "\n\nmy question"))
        self.assertIn('asked_first = ask and asked_before_answering(result)', inspect.getsource(ai.both_end))
        self.assertIn('both_out is not None and both_out.get("note")', inspect.getsource(ai.run_job))

    # 2026-12-05, a theme-picking chat: Claude searched, gave 5 picks, then ai's offer nudge (agent.OFFER_NOTE) had it
    # add a card. Ask both took that card for "asked first" and hid ChatGPT's finished answer until his reply.
    CARD = {"question": "Do you prefer dark or light themes?", "options": ["Dark", "Light"]}

    def test_a_card_from_ai_offer_nudge_never_holds_the_teammate(self):  # a theme-picking chat, and a short one too
        long = {"asked": self.CARD, "offered": True, "result": "Bro, I went with a mix.\n\n## My top 5\n" + "x" * 3900,
                "work": [{"tool": "WebSearch"}, {"tool": "mcp__ai__ask_rohit"}]}
        self.assertFalse(ai.asked_before_answering(long))
        short = {"asked": self.CARD, "offered": True, "result": "Start with Project Hail Mary.", "work": []}
        self.assertFalse(ai.asked_before_answering(short))  # (a follow-up answered from memory, then the nudge)

    def test_a_card_after_a_long_researched_answer_does_not_hold_it(self):  # one the lead added itself, no nudge
        result = {"asked": self.CARD, "result": "x" * ai.ASK_FIRST_MAX,
                  "work": [{"tool": "WebSearch"}, {"tool": "mcp__ai__ask_rohit"}]}
        self.assertFalse(ai.asked_before_answering(result))
        self.assertFalse(ai.asked_before_answering({**result, "work": [{"tool": "WebSearch"}, {"tool": "ask_rohit"}]}))

    def test_a_long_explanation_with_no_step_before_the_card_still_asks_first(self):  # review round 2
        result = {"asked": self.CARD, "result": "y" * 700, "work": [{"tool": "mcp__ai__ask_rohit"}]}
        self.assertTrue(ai.asked_before_answering(result))
        self.assertTrue(ai.asked_before_answering({**result, "work": [{"tool": "ai"}, {"tool": "ask_rohit"}]}))  # codex
        self.assertTrue(ai.asked_before_answering({**result, "work": None}))

    def test_a_card_before_answering_still_holds_it(self):  # team.ASK_START, as before
        result = {"asked": self.CARD, "result": "Before I dig in: one thing changes the picks.\n\nPick an option on the card.",
                  "work": [{"tool": "mcp__ai__ask_rohit"}]}
        self.assertTrue(ai.asked_before_answering(result))
        self.assertTrue(ai.asked_before_answering({**result, "work": None}))
        # a lead that looked once on the web and then asked first is still asking first (the review of this fix)
        self.assertTrue(ai.asked_before_answering({**result, "work": [{"tool": "WebSearch"}, {"tool": "mcp__ai__ask_rohit"}]}))

    def test_no_card_never_holds(self):
        self.assertFalse(ai.asked_before_answering({"result": "short", "work": []}))
        self.assertFalse(ai.asked_before_answering({}))
        self.assertFalse(ai.asked_before_answering({"offered": True, "result": "short"}))

    def test_both_runners_save_whether_the_card_came_from_the_nudge(self):
        import codex_agent
        line = 'offered=bool(asked and mail["offered"] and mail["n"] == mail.get("offered_n")) or None'
        self.assertIn(line, inspect.getsource(agent))
        self.assertIn(line, inspect.getsource(codex_agent))
        # a message from him after the nudge makes the card a real one (the Team fix's review)
        self.assertIn('mail["offered_n"] = mail["n"]', inspect.getsource(agent))
        self.assertIn('mail["offered_n"] = mail["n"]', inspect.getsource(codex_agent))
        self.assertIn('job["offered"] = prev.get("offered")', inspect.getsource(ai.run_job))  # (the late take's copy)
        # the nudge fires only with no card yet, so a card in the same job came after it
        self.assertIn("and not mail[\"offered\"] and isinstance(sys.exc_info()[1], asyncio.TimeoutError)",
                      inspect.getsource(agent))
        self.assertIn('if not asked and not mail["offered"] and offers_work(', inspect.getsource(codex_agent))

    def test_the_early_check_uses_the_same_rule(self):  # (both_begin's 15 s look at a lead that ended quickly)
        self.assertIn("return asked_before_answering(json.loads(", inspect.getsource(ai.both_begin))

    def test_a_card_before_the_joint_answer_block_is_refused_twice(self):  # 2026-12-05 real run: once wasn't enough
        import codex_agent
        self.assertEqual(agent.DUET_HOLDS, 2)
        self.assertIn('cases_told["duet"] < DUET_HOLDS and duet_gap(', inspect.getsource(agent))
        self.assertIn('st.get("duet_holds", 0) < agent.DUET_HOLDS', inspect.getsource(codex_agent))

    def test_a_missing_teammate_keeps_the_card_question(self):
        note = team.ask_missing("chatgpt", "Rohit", "timed out", "claude", card=self.CARD["question"])
        self.assertTrue(team.ASK_MISSING_RE.match(note))
        self.assertIn("Your earlier card («Do you prefer dark or light themes?»)", note)
        self.assertNotIn("Your earlier card", team.ask_missing("chatgpt", "Rohit", "timed out", "claude"))
        self.assertIn('team.ask_missing(partner, NAME, why, lead, card=(result.get("asked") or {}).get("question") or "")',
                      inspect.getsource(ai.both_end))

    def test_the_joint_answer_re_asks_the_lead_card_if_it_still_matters(self):
        note = team.ask_note("chatgpt", "claude", "Rohit", "ChatGPT's 5", "Claude missed the Nord theme",
                             card=self.CARD["question"])
        self.assertIn("Your earlier card («Do you prefer dark or light themes?») closes", note)
        self.assertLess(note.index("duet block first"), note.index("ask it again with ask_rohit"))  # the block first
        self.assertTrue(note.endswith("Don't change any files.)"))
        # still all hidden by the chat view's own pattern, so he never sees ai's instructions
        self.assertNotIn("closes when your joint answer", team.ASK_MERGE_RE.sub("", note))
        self.assertIn("If his reply to it is in this message, use it.", note)
        self.assertNotIn("Your earlier card", team.ask_note("chatgpt", "claude", "Rohit", "a", "b"))
        self.assertIn('card=(result.get("asked") or {}).get("question") or ""', inspect.getsource(ai.both_end))


class Round2(unittest.TestCase):
    """2026-11-16, Rohit: memory "should be automatic... both of them need to create their own memories"; and the
    quota, wasted research, pictures and Decisions points."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "runs" / "chats").mkdir(parents=True)
        self.ps = [mock.patch.object(team, "ABOUT_FILE", self.home / "about-me.md"),
                   mock.patch.object(team, "MEMORY_FILE", self.home / "ask-memory.json")]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in self.ps:
            p.stop()
        self.tmp.cleanup()

    def test_remembered_by_itself_once_and_given_to_both(self):
        new = team.remember_from("Pick X.\n\nREMEMBER: He works at a standing desk most of the day.\n**REMEMBER:** He has a Pixel.", "claude", "c1")
        self.assertEqual(new, ["He works at a standing desk most of the day.", "He has a Pixel."])
        self.assertEqual(team.remember_from("REMEMBER: he has a pixel", "chatgpt", "c1"), [])  # known already
        m = team.ask_memory("Rohit")
        self.assertIn("WHAT YOU BOTH LEARNED ABOUT ROHIT", m)
        self.assertIn("- He has a Pixel.", m)
        self.assertTrue(team.forget("He has a Pixel."))
        self.assertNotIn("He has a Pixel.", team.ask_memory("Rohit"))

    def test_the_newest_kept(self):  # (60 until 2026-11-17, 150 since: imports bring dozens at once)
        for i in range(team.MEMORY_MAX + 10):
            team.remember_from(f"REMEMBER: fact number {i} about him", "claude")
        facts = [m["fact"] for m in team.learned()]
        self.assertEqual((len(facts), facts[0]), (team.MEMORY_MAX, f"fact number {team.MEMORY_MAX + 9} about him"))

    def test_harvested_from_both_engines(self):
        self.assertIn('team.remember_from(result["result"], lead, job.get("chat"))', inspect.getsource(ai.run_job))
        src = inspect.getsource(ai.both_end)
        self.assertIn('team.remember_from(found["text"], partner, job.get("chat"))', src)
        self.assertIn('team.remember_from(check.get("text") or "", partner, job.get("chat"))', src)

    def test_claude_nearly_out(self):
        (self.home / "runs" / "plan-usage.json").write_text(json.dumps({"good": [
            {"name": "Week", "pct": 77, "resets": 9e12}, {"name": "Week · Fable", "pct": 96, "resets": 9e12}]}))
        self.assertEqual((team.claude_week(), team.claude_tight()), (96.0, True))
        (self.home / "runs" / "plan-usage.json").write_text(json.dumps({"good": [{"name": "Week", "pct": 50, "resets": 9e12}]}))
        self.assertFalse(team.claude_tight())
        self.assertIn("team.LIGHT_CLAUDE", inspect.getsource(ai.both_begin))

    def test_no_research_before_the_lead_works_and_pictures_go_along(self):
        src = inspect.getsource(ai.both_begin)
        self.assertIn("if ask and lead_asked_first():", src)
        self.assertIn("task, pics = team.his_pictures(task, NAME)", src)  # (2026-11-29: videos too, and a line saying so)
        self.assertIn("pictures=pics or None", src)
        self.assertIn('both_mate["child"] = child', inspect.getsource(ai.run_job))

    def test_the_page(self):
        page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
        for piece in ("📝 Remembered:", 'data-sforget="', "/api/memory/forget", "S.chats?.claude_tight", 'data-decunpin="',
                      "data-decall", "📌 Decisions${q ?"):
            self.assertIn(piece, page)


class MemoryOverlap(unittest.TestCase):
    def test_covered_facts_arent_saved_twice(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(team, "MEMORY_FILE", Path(d) / "m.json"):
            team.remember_from("REMEMBER: He has no car.", "chatgpt")
            team.remember_from("REMEMBER: He has no car and commutes about 5 miles.", "claude")  # fuller: replaces it
            self.assertEqual([m["fact"] for m in team.learned()], ["He has no car and commutes about 5 miles."])
            self.assertEqual(team.remember_from("REMEMBER: He has no car.", "chatgpt"), [])  # covered already
