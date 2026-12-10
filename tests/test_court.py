"""Plan court (court.py; idea 3 of Rohit's orchestration list). Cases in CASES.md, "Plan court"."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import board  # noqa: E402
import chats  # noqa: E402
import court  # noqa: E402
import helpers  # noqa: E402
import payoff  # noqa: E402
import workers  # noqa: E402

GPT, GEM = "gpt-6.2-astra", "gemini-4-neon"
JUDGES = [{"engine": "chatgpt", "model": GPT, "effort": "", "name": "GPT-6.2 Astra"},
          {"engine": "gemini", "model": GEM, "effort": "", "name": "Gemini 4 Neon"}]
PLAN = ("Build shop/receipt.py (build_receipt(items, discount=None) -> str) with Sonnet, and the receipt subcommand in "
        "shop/cli.py with GPT; Gemini writes the README section. Money as Decimal, two places.")


def make(texts, meter=None):
    """A court whose critics answer with texts[name] (a dict means: return it as found)."""
    async def consult(engine, folder, prompt, model, effort, session, say, owner, lead, **more):
        assert more.get("read_only") and more.get("strict_read")  # one round, read only
        got = texts[model]
        if isinstance(got, Exception):
            raise got
        return got if isinstance(got, dict) else {"text": got, "cost": 0.1}
    return court.Court("claude", "Fable 5.2", JUDGES, Path(tempfile.mkdtemp()), "Rohit", "Add receipts", consult=consult,
                       meter=meter)


class TheCritics(unittest.TestCase):
    def test_his_workers_from_other_families_else_ai_picks_each_other_family(self):
        with mock.patch("team.partner_model", lambda family, config: {"gemini": GEM, "claude": "claude-opus-5-5",
                                                                      "chatgpt": "gpt-6.1-sol"}[family]):
            got = court.critics("claude", {"workers": [{"model": GPT, "effort": "high"}]}, {})
            self.assertEqual([(j["engine"], j["model"], j["effort"], j["picked"]) for j in got],
                             [("chatgpt", GPT, "high", "worker")])  # (before 2026-11-23: Gemini 4 Neon too)
            got = court.critics("chatgpt", {"workers": []}, {})
            self.assertEqual([(j["engine"], j["picked"]) for j in got], [("claude", "ai"), ("gemini", "ai")])
            self.assertEqual([j["engine"] for j in court.critics("gemini", {}, {})], ["claude", "chatgpt"])

    def test_objections_as_written(self):
        self.assertEqual(court.parse("O1: the CLI and the module disagree on errors\nO2: no test for 0%"),
                         ["the CLI and the module disagree on errors", "no test for 0%"])
        self.assertEqual(court.parse("1. one\n2) two"), ["one", "two"])  # a numbered list when it wrote no O-lines
        self.assertEqual(court.parse("O1: none"), [])
        self.assertEqual(court.parse("I think the plan misses the README."), ["I think the plan misses the README."])
        self.assertEqual(len(court.parse("\n".join(f"O{k}: x{k}" for k in range(1, 9)))), court.MAX_OBJECTIONS)

    def test_the_ways_models_write_them(self):
        """The xhigh review: these were run together, read as none, or lost their second line."""
        got = court.parse("- O1: the CLI and module disagree\n  because main() raises KeyError\n  instead: ValueError\n"
                          "**O2 (high):** no test for 0%\n### O3 — README misses --discount\nO4: none")
        self.assertEqual(got, ["the CLI and module disagree because main() raises KeyError instead: ValueError",
                               "no test for 0%", "README misses --discount"])
        self.assertEqual(court.parse("None of the pieces validate input."), ["None of the pieces validate input."])
        self.assertEqual(court.parse("No objections."), [])
        long = court.parse("O1: " + "x" * 5000)[0]
        self.assertEqual((len(long), long[-1]), (court.TEXT_MAX, "…"))


class TheRounds(unittest.TestCase):
    def test_both_critics_question_it_and_the_lead_answers_each(self):
        meter = payoff.Meter("claude-fable-5-2", "claude", True)
        c = make({GPT: "O1: build_receipt and the CLI disagree on errors\nO2: no test for a 0% discount",
                  GEM: "O1: the README should show --discount"}, meter)
        text, refused = asyncio.run(c.hear(PLAN))
        self.assertFalse(refused)
        self.assertIn("O1 (GPT-6.2 Astra): build_receipt and the CLI disagree on errors", text)
        self.assertIn("O3 (Gemini 4 Neon): the README should show --discount", text)
        self.assertEqual(c.state, "asked")
        self.assertEqual([x for x, _ in meter.extra], ["plan court (GPT-6.2 Astra)", "plan court (Gemini 4 Neon)"])
        text, refused = c.answer([{"id": "O1", "verdict": "accept", "answer": "ValueError in both"}], PLAN)
        self.assertTrue(refused)
        self.assertIn("O2, O3 are missing", text)
        text, refused = c.answer([{"id": "O1", "verdict": "accept", "answer": "ValueError in both"},
                                  {"id": "O2", "verdict": "accept", "answer": "added"},
                                  {"id": "o3", "verdict": "accept", "answer": "added"}], PLAN + " Errors: ValueError.")
        self.assertFalse(refused)
        self.assertIn("3 objections answered, 3 taken into the plan, 0 in dispute.", text)
        card = court.card_of(text)  # nothing in dispute: still his card, every objection and its answer
        self.assertEqual((card["taken"], card["disputed"]), (3, 0))
        self.assertEqual([o["answer"] for o in card["objections"]], ["ValueError in both", "added", "added"])
        self.assertTrue(c.plan.endswith("Errors: ValueError."))
        self.assertEqual(c.state, "closed")

    def test_one_point_in_dispute_makes_a_card_with_a_button_for_each_side(self):
        c = make({GPT: "O1: use float, Decimal is overkill", GEM: "O1: none"})
        asyncio.run(c.hear(PLAN))
        text, _ = c.answer([{"id": "O1", "verdict": "reject", "answer": "Money must not drift: Decimal stays"}], "")
        self.assertIn("1 in dispute. Rohit has a card with each objection and your answer. On the point in dispute he "
                      "can pick a side", text)
        card = court.card_of(text)
        self.assertEqual(card["objections"], [{"id": "O1", "by": "GPT-6.2 Astra", "text": "use float, Decimal is overkill",
                                               "verdict": "reject", "answer": "Money must not drift: Decimal stays"}])
        self.assertEqual((card["lead"], card["disputed"], card["judges"]), ("Fable 5.2", 1, ["GPT-6.2 Astra", "Gemini 4 Neon"]))
        self.assertNotIn(court.CARD_OPEN, court.strip_card(text))

    def test_several_points_in_dispute(self):
        c = make({GPT: "O1: a\nO2: b", GEM: "O1: c"})
        asyncio.run(c.hear(PLAN))
        text, _ = c.answer([{"id": "O1", "verdict": "reject", "answer": "no"}, {"id": "O2", "verdict": "reject", "answer": "no"},
                            {"id": "O3", "verdict": "accept", "answer": "yes"}], "")
        card = court.card_of(text)
        self.assertEqual([o["verdict"] for o in card["objections"]], ["reject", "reject", "accept"])
        self.assertEqual((card["taken"], card["disputed"]), (1, 2))  # every point, whole: none dropped for length

    def test_a_critic_that_fails_is_said_and_the_other_counts(self):
        c = make({GPT: RuntimeError("codex missing"), GEM: "O1: the README misses --discount"})
        text, refused = asyncio.run(c.hear(PLAN))
        self.assertFalse(refused)
        self.assertIn("O1 (Gemini 4 Neon): the README misses --discount", text)
        self.assertIn("(The plan court couldn't hear GPT-6.2 Astra: RuntimeError: codex missing.)", text)

    def test_nothing_to_object_or_nobody_heard_closes_it(self):
        c = make({GPT: "O1: none", GEM: "O1: none"})
        text, _ = asyncio.run(c.hear(PLAN))
        self.assertIn("found nothing to object to", text)
        self.assertEqual(c.state, "closed")
        c = make({GPT: {"text": "", "error": "not signed in"}, GEM: {"text": ""}})
        text, _ = asyncio.run(c.hear(PLAN))
        self.assertIn("couldn't hear either critic", text)
        self.assertEqual(c.state, "closed")

    def test_what_it_refuses(self):
        c = make({GPT: "O1: x", GEM: "O1: y"})
        self.assertTrue(asyncio.run(c.hear("short"))[1])
        self.assertTrue(c.answer([], "")[1])  # nothing asked yet
        asyncio.run(c.hear(PLAN))
        self.assertIn("are missing", c.answer([{"id": "O1", "verdict": "maybe", "answer": "x"},
                                               {"id": "O2", "verdict": "accept", "answer": ""}], "")[0])


class TheXhighReview(unittest.TestCase):
    """The xhigh review of the plan court (2026-11-23)."""

    def test_the_critics_get_his_request_as_the_chat_has_it(self):
        import ledger
        runs = Path(tempfile.mkdtemp())
        with mock.patch.object(ledger, "runs_dir", lambda: runs):
            ledger.said("c1", "Add gift cards to the shop")
            ledger.said("c1", "Save cards in a file")
            got = court.request_of("c1", "Save cards in a file")
        self.assertIn("His first message in this chat (the goal): Add gift cards to the shop", got)
        self.assertIn("His message now: Save cards in a file", got)
        seen = {}

        async def consult(engine, folder, prompt, model, effort, session, say, owner, lead, **more):
            seen[model] = (prompt, more.get("meter"))
            return {"text": "O1: none", "cost": 0.01}
        c = court.Court("claude", "Fable 5.2", JUDGES, Path(tempfile.mkdtemp()), "Rohit", lambda: got, consult=consult,
                        usage=(runs, lambda: "c1"))
        asyncio.run(c.hear(PLAN))
        self.assertIn("the goal): Add gift cards", seen[GPT][0])
        self.assertEqual(seen[GPT][1], (runs, "c1"))  # a ChatGPT critic counts in his ChatGPT week
        self.assertIsNone(seen[GEM][1])

    def test_one_round_each(self):
        c = make({GPT: "O1: x", GEM: "O1: y"})
        asyncio.run(c.hear(PLAN))
        text, refused = asyncio.run(c.hear(PLAN + " again"))
        self.assertTrue(refused)
        self.assertIn("waiting for your answers", text)
        self.assertEqual(len(c.objections), 2)  # not heard again

    def test_a_critic_that_broke_off_after_narration_isnt_an_objection(self):
        c = make({GPT: {"text": "Let me read the files first.", "error": "turn failed"}, GEM: "O1: real point"})
        text, _ = asyncio.run(c.hear(PLAN))
        self.assertEqual([o["text"] for o in c.objections], ["real point"])
        self.assertIn("couldn't hear GPT-6.2 Astra: turn failed", text)

    def test_its_time_and_the_leads_writing_are_overhead_in_the_payoff(self):
        m = payoff.Meter("claude-fable-5-2", "claude", True)
        c = make({GPT: "O1: x", GEM: "O1: none"}, m)
        asyncio.run(c.hear(PLAN))
        c.answer([{"id": "O1", "verdict": "accept", "answer": "done"}], PLAN)
        self.assertEqual(len(m.extra_spans), 1)
        self.assertEqual(len(m.briefs), 2)  # the plan, then the answers
        self.assertEqual(len(m.reports), 1)  # the objections it read
        m.extra_spans = [(0.0, 100.0)]
        m.worker("GPT-6.2 Astra", GPT, "chatgpt", 0, 1, 0.1, 360)
        self.assertGreaterEqual(m.facts(300.0, 1.0)["waited"], 100.0)

    def test_what_it_came_to_is_said_at_the_end(self):
        c = make({GPT: "O1: x\nO2: y", GEM: "O1: none"})
        self.assertEqual(c.status(), "")
        asyncio.run(c.hear(PLAN))
        self.assertEqual(c.status(), "plan court: 2 objections left unanswered · critics ≈ $0.20 at API prices")
        c.answer([{"id": "O1", "verdict": "accept", "answer": "a"}, {"id": "O2", "verdict": "reject", "answer": "b"}], "")
        self.assertEqual(c.status(), "plan court: 2 objections, 1 taken, 1 in dispute · critics ≈ $0.20 at API prices")
        c2 = make({GPT: "O1: x", GEM: "O1: none"})
        c2.skipped = True
        self.assertEqual(c2.status(), "plan court skipped by the lead")

    def test_an_empty_answer_list_is_a_try_at_answering(self):
        c = make({GPT: "O1: x", GEM: "O1: none"})
        asyncio.run(c.hear(PLAN))
        text, refused = c.answer([], "")
        self.assertTrue(refused)
        self.assertIn("O1 is missing", text)

    def test_the_strongest_ticked_model_of_a_family_is_its_critic(self):
        with mock.patch("team.partner_model", lambda family, config: GEM):
            got = court.critics("chatgpt", {"workers": [{"model": "claude-haiku-5-5"}, {"model": "claude-opus-5-5"}]}, {})
        self.assertEqual(got[0]["model"], "claude-opus-5-5")

    def test_given_again_unchanged_skips_both_court_and_board(self):
        async def go():
            pool = workers.Pool()
            b = board.Board(Path(tempfile.mkdtemp()), [])
            pool.board, b.pool = b, pool
            pool.court = make({GPT: "O1: none", GEM: "O1: none"})
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "done", False
            asyncio.ensure_future(pool.run({"worker": "a", "title": "CLI", "task": "cli"}, piece))
            await asyncio.sleep(0.01)
            self.assertTrue((await pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))[1])
            again = asyncio.ensure_future(pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))
            await asyncio.sleep(0.02)
            self.assertEqual(len(pool.live), 2)  # it starts: neither hold catches it again
            gate.set()
            await asyncio.gather(again)
            await pool.run({"waiting": True}, piece)
        asyncio.run(go())


class TheMediumReview(unittest.TestCase):
    """The medium review of the plan court (2026-11-23)."""

    def test_no_second_sitting_while_the_critics_work(self):
        calls = []

        async def consult(engine, folder, prompt, model, effort, session, say, owner, lead, **more):
            calls.append(model)
            await asyncio.sleep(0.05)
            return {"text": "O1: x", "cost": 0.1}
        c = court.Court("claude", "Fable 5.2", JUDGES, Path(tempfile.mkdtemp()), "Rohit", "r", consult=consult)

        async def go():
            return await asyncio.gather(c.hear(PLAN), c.hear(PLAN))
        first, second = asyncio.run(go())
        self.assertFalse(first[1])
        self.assertTrue(second[1])
        self.assertIn("sitting now", second[0])
        self.assertEqual(len(calls), 2)  # each critic once

    def test_a_held_piece_given_again_while_answers_are_owed_doesnt_say_skipped(self):
        async def go():
            pool = workers.Pool()
            c = make({GPT: "O1: x", GEM: "O1: none"})
            pool.court = c
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "done", False
            asyncio.ensure_future(pool.run({"worker": "a", "title": "CLI", "task": "cli"}, piece))
            await asyncio.sleep(0.01)
            self.assertTrue((await pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))[1])
            await c.hear(PLAN)  # it sat; answers owed
            asyncio.ensure_future(pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))
            await asyncio.sleep(0.01)
            self.assertFalse(c.skipped)
            c.answer([{"id": "O1", "verdict": "accept", "answer": "ok"}], "")
            self.assertTrue(c.status().startswith("plan court: 1 objection, 1 taken, 0 in dispute"))
            third = asyncio.ensure_future(pool.run({"worker": "c", "title": "Docs", "task": "docs"}, piece))
            await asyncio.sleep(0.01)
            self.assertEqual(len(pool.live), 3)  # closed: no hold
            gate.set()
            await third
            await pool.run({"waiting": True}, piece)
        asyncio.run(go())

    def test_a_third_piece_while_answers_are_owed_is_told_to_answer(self):
        async def go():
            pool = workers.Pool()
            c = make({GPT: "O1: x", GEM: "O1: none"})
            pool.court = c
            await c.hear(PLAN)
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "done", False
            asyncio.ensure_future(pool.run({"worker": "a", "title": "CLI", "task": "cli"}, piece))
            await asyncio.sleep(0.01)
            text, failed = await pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece)
            self.assertTrue(failed)
            self.assertIn("waiting for your answers: call plan_court with answers for O1", text)
            gate.set()
            await pool.run({"waiting": True}, piece)
        asyncio.run(go())

    def test_its_cost_is_said_with_what_it_came_to(self):
        c = make({GPT: "O1: x", GEM: "O1: none"})
        asyncio.run(c.hear(PLAN))
        c.answer([{"id": "O1", "verdict": "reject", "answer": "no"}], "")
        self.assertEqual(c.status(), "plan court: 1 objection, 0 taken, 1 in dispute · critics ≈ $0.20 at API prices")

    def test_none_with_a_reason_and_words_that_arent_markers(self):
        self.assertEqual(court.parse("O1: No objections — the plan is sound."), [])
        self.assertEqual(court.parse("O1: none — the plan covers it."), [])
        self.assertEqual(court.parse("O1: the cache\nO1's fix re-uses the cache, fine."),
                         ["the cache O1's fix re-uses the cache, fine."])
        self.assertEqual(court.parse("- **O1 — Wrong file:** a.py"), ["Wrong file: a.py"])

    def test_the_page_remembers_a_pick_and_shows_it(self):
        page = (HERE / "web" / "app.html").read_text()
        self.assertIn("S.courtPicks[key] = {...(S.courtPicks[key] || {}), [id]: said};", page)  # per card
        self.assertIn("const said = {...(live?.said || {}), ...(S.courtPicks?.[key] || {})};", page)
        # two taps taken in together are one message, a "- " line each (the review): every line read
        self.assertIn('String(p[1]).split("\\n").map(l => l.replace(/^- /, "").trim()).filter(Boolean);', page)
        # a second tap before the first is back never puts "" over his draft (the review)
        self.assertIn("const restore = () => { if (!box.value.trim() || box.value === said) { box.value = draft; grow(); } };", page)
        # each point in dispute keeps its own buttons until it has a pick (a real run had two: one tap ended both)
        self.assertIn("You picked: ${esc(said[o.id].replace(/^Plan court O\\d+: /, \"\"))}", page)
        self.assertIn('if (m) said[m[1]] = m[0]; else live = false;', page)  # his picks don't end the other points
        self.assertIn("${said_(o.text)}", page)  # its markdown as the card's own, escaped (cardText)
        self.assertIn('const said_ = t => cardText(String(t || "").replace(', page)  # a file link as its name (2026-11-23)
        # the taken objections folded to one line, shut, its own fold key (8 objections were ~4 phone screens, 2026-11-23)
        self.assertIn('const disp = obj.filter(o => o.verdict === "reject"), took = obj.filter(o => o.verdict !== "reject");', page)
        self.assertIn('<details class="ctk" data-mk="${mk}"><summary><span>✓ Taken into the plan</span>', page)
        self.assertNotIn('<details class="ctk" open', page)
        # after the run: past tense (the parent session's review: "builds its way meanwhile" after the run ended)
        self.assertIn('"builds its way meanwhile" : "built it its way"', page)
        self.assertIn("const away = S.chat?.moved && !S.chat?.running;", page)  # moved to ai cloud: picked there (the review)
        self.assertIn('court=bool(helper_plan["edit"] and helper_plan["outside"]', (HERE / "agent.py").read_text())
        self.assertIn('and not ledger.his_words(getattr(args, "task", "") or "").startswith("Plan court ")))', (HERE / "agent.py").read_text())


class HisTapInTheChat(unittest.TestCase):
    def test_ais_workers_note_isnt_shown_as_his_words(self):
        """A real run (2026-11-23): his tap showed as "Plan court O2: Sonnet 5.5's way (From ai: your workers carry on.
        task 4, None; …" in his own bubble (workers.Pool.note, said to the lead with a message of his)."""
        import chats
        import workers
        for live in (True, False):
            pool = workers.Pool()
            key = ("sonnet", "t", "x")
            (pool.live if live else pool.kept)[key] = None if live else ("r", False)
            pool.names[key] = "sonnet: Points"
            note = pool.note()
            self.assertTrue(note)
            self.assertEqual(chats.WORKERS_NOTE.sub("", "Plan court O2: Sonnet 5.5's way" + note), "Plan court O2: Sonnet 5.5's way")
            import agent  # and the note when it stopped the lead's wait for its workers (the review)
            said = "Plan court O2: Sonnet 5.5's way" + agent.WAITING_NOTE + note
            self.assertEqual(chats.WORKERS_NOTE.sub("", said), "Plan court O2: Sonnet 5.5's way")


class UnderTheAnswer(unittest.TestCase):
    def test_the_courts_part_of_the_workers_line_isnt_cut(self):
        """A real run (2026-11-23): the line under the answer ended "… 2 in dispute · cri" (cut at 200 characters)."""
        import webapp
        line = ("👥 Workers were on; this reply used none: the lead changed 3 files itself · plan court: 8 objections, 6 "
                "taken, 2 in dispute · critics ≈ $0.36 at API prices, and the rest of a long line to pass 200 characters ....")
        view = {"kind": "ai", "result": "All done here.", "honesty": {"skipped": True, "workers_line": line, "workers_idle": True}}
        got = webapp._honesty(view, "done", [("claude", "All done here.")])
        self.assertEqual(got["workers"], line)


class TheHold(unittest.TestCase):
    def test_a_second_piece_waits_for_the_court_and_the_running_wait_returns(self):
        async def go():
            pool = workers.Pool()
            b = board.Board(Path(tempfile.mkdtemp()), [])
            pool.board, b.pool = b, pool
            c = make({GPT: "O1: none", GEM: "O1: none"})
            pool.court = c
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "Task, its report: done", False
            first = asyncio.ensure_future(pool.run({"worker": "a", "title": "CLI", "task": "cli"}, piece))
            await asyncio.sleep(0.01)
            text, failed = await pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece)
            self.assertTrue(failed)
            self.assertTrue(text.startswith("Not started yet: pieces that work at the same time go to the plan court"))
            self.assertIn("then write the contract board", text)
            self.assertIn("(the worker already working carries on)", text)
            self.assertTrue(chats.HELPER_NOT_STARTED_RE.search(text))  # no card
            await asyncio.sleep(0.05)
            self.assertEqual(first.result(), (board.OTHER_WAIT, False))  # the lead can act now
            await c.hear(PLAN)  # closed: nothing to object to
            b.post({"pieces": [{"title": "CLI", "owns": ["cli.py"]}, {"title": "Tests", "owns": ["t.py"]}]})
            second = asyncio.ensure_future(pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))
            await asyncio.sleep(0.01)
            self.assertEqual(len(pool.live), 2)
            gate.set()
            await second
            await pool.run({"waiting": True}, piece)
        asyncio.run(go())

    def test_given_again_unchanged_it_goes_on_without_a_court(self):
        async def go():
            pool = workers.Pool()
            pool.court = make({GPT: "O1: none", GEM: "O1: none"})
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "done", False
            a = asyncio.ensure_future(pool.run({"worker": "a", "title": "CLI", "task": "cli"}, piece))
            await asyncio.sleep(0.01)
            self.assertTrue((await pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))[1])
            b2 = asyncio.ensure_future(pool.run({"worker": "b", "title": "Tests", "task": "tests"}, piece))
            await asyncio.sleep(0.01)
            self.assertTrue(pool.court.skipped)
            self.assertEqual(len(pool.live), 2)
            gate.set()
            await asyncio.gather(a, b2)
        asyncio.run(go())

    def test_no_court_no_hold(self):
        async def go():
            pool = workers.Pool()
            gate = asyncio.Event()

            async def piece(box=None):
                await gate.wait()
                return "done", False
            a = asyncio.ensure_future(pool.run({"worker": "a", "task": "x"}, piece))
            b2 = asyncio.ensure_future(pool.run({"worker": "b", "task": "y"}, piece))
            await asyncio.sleep(0.01)
            self.assertEqual(len(pool.live), 2)
            gate.set()
            await asyncio.gather(a, b2)
        asyncio.run(go())


class TheCardAndTheLine(unittest.TestCase):
    def test_the_card_is_drawn_in_the_chat_from_the_result(self):
        c = make({GPT: "O1: use float", GEM: "O1: none"})
        asyncio.run(c.hear(PLAN))
        text, _ = c.answer([{"id": "O1", "verdict": "reject", "answer": "Decimal stays"}], "")
        rows = [{"type": "user", "message": {"role": "user", "content": "go"}},
                {"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": "p1", "name": "mcp__ai__plan_court", "input": {"answers": []}}]}},
                {"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "p1", "content": [{"type": "text", "text": text}]}]}}]
        f = Path(tempfile.mkdtemp()) / "s.jsonl"
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        with mock.patch.object(chats, "session_file", lambda sid: f):
            items = chats.transcript("s", 50, rich=True, live={}, running=True)[0]
        cards = [json.loads(t) for who, t in items if who == "court"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["objections"][0]["text"], "use float")
        page = (HERE / "web" / "app.html").read_text()
        self.assertIn('if (who === "court") return courtHtml(text, a, live);', page)
        self.assertIn("data-court=", page)
        self.assertIn('const side = t.closest(".court:not(.done) [data-court]");', page)

    def test_what_the_critics_cost_is_in_the_runs_line(self):
        m = payoff.Meter("claude-fable-5-2", "claude", True)
        m.extra.append(("plan court (GPT-6.2 Astra)", 0.20))
        m.worker("GPT-6.2 Astra", GPT, "chatgpt", 0, 10, 0.50, 3600)
        f = m.facts(100.0, 1.00)
        self.assertAlmostEqual(f["run_cost"], 1.70)
        line, _ = payoff.words(f)
        self.assertIn("(Fable 5.2 $1.00, workers $0.50, the plan court $0.20)", line)

    def test_the_lead_is_told_and_both_runners_have_it(self):
        plan = helpers.plan({"n": 2, "edit": True, "workers": [{"model": GPT, "effort": ""}]}, "claude-fable-5-2", True, True)
        self.assertIn("plan_court", helpers.lead_note(plan, True, board=True, court=True))
        self.assertNotIn("plan_court", helpers.lead_note(plan, True, board=True))
        agent = (HERE / "agent.py").read_text()
        self.assertIn("if settings.load().get(\"plan_court\", True) and not ledger.his_words(args.task).startswith(", agent)
        self.assertIn("lambda: court_mod.request_of(chat_id(), args.task)", agent)
        self.assertIn("if \"answers\" in data:", agent)
        self.assertIn("moving.append(court_tool(worker_pool.court, out))", agent)
        self.assertIn("[\"mcp__ai__plan_court\"] if worker_pool is not None", agent)
        codex = (HERE / "codex_agent.py").read_text()
        self.assertIn("if name == \"plan_court\":", codex)
        self.assertIn("and not ledger.his_words(args.task).startswith(court_mod.ANSWER_PREFIX)", codex)
        self.assertIn("lambda: court_mod.request_of(chat_now(), args.task)", codex)
        self.assertIn("not resume or (tools_then is not None and court_mod.TOOL in tools_then))", codex)
        import codex_agent
        self.assertIn("plan_court", [t["name"] for t in codex_agent.tool_specs(False, True)])
        self.assertEqual(codex_agent.MIRROR_NAME["plan_court"], "mcp__ai__plan_court")


SOL, OPUS, SONNET = "gpt-6.2-sol", "claude-opus-5-5", "claude-sonnet-5-5"
TEAMMATES = {"gemini": GEM, "claude": OPUS, "chatgpt": GPT}


def court_html(card, note_only=False):
    """The page's own courtHtml run in node on a card (esc and cardText as the page's, simplified)."""
    import re
    import subprocess
    page = (HERE / "web" / "app.html").read_text()
    src = re.search(r"\nfunction courtHtml\(.*?\n}\n", page, re.S).group(0)
    js = ("const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')"
          ".replace(/\"/g,'&quot;');\nconst cardText = esc;\nconst S = {current: 'c', chat: {running: true}};\n"
          + src + f"\nprocess.stdout.write(courtHtml({json.dumps(json.dumps(card))}, '', true));")
    return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout


class TheCriticsAreHisWorkers(unittest.TestCase):
    """Rohit, 2026-11-23, his Audio Steps chat (Opus 5.5 high lead, workers Opus 5.5, GPT-6.2 Sol and GPT-6.2 Astra):
    the card showed objections by Gemini 4 Neon. "why it is showing objections from Gemini? That's confusing"."""

    def setUp(self):
        patcher = mock.patch("team.partner_model", lambda family, config: TEAMMATES[family])
        patcher.start()
        self.addCleanup(patcher.stop)

    def models(self, lead, ticked):
        return [(j["model"], j["picked"]) for j in court.critics(lead, helpers._clean(
            {"n": 3, "edit": True, "workers": [{"model": m, "effort": "high"} for m in ticked]}), {})]

    def test_his_audio_steps_chat_gets_his_two_gpt_workers_and_no_gemini(self):
        got = self.models("claude", [OPUS, SOL, GPT])  # as ai.py passes them (helpers.choice's workers)
        self.assertEqual(got, [(GPT, "worker"), (SOL, "worker")])  # the strongest first
        self.assertNotIn(GEM, [m for m, _ in got])

    def test_one_model_ticked_from_another_family_is_the_only_critic(self):
        self.assertEqual(self.models("claude", [OPUS, GPT]), [(GPT, "worker")])
        c = court.Court("claude", "Opus 5.5", court.critics("claude", {"workers": [{"model": GPT}]}, {}),
                        Path(tempfile.mkdtemp()), "Rohit", "x",
                        consult=lambda *a, **k: asyncio.sleep(0, {"text": "", "error": "not signed in"}))
        text, _ = asyncio.run(c.hear(PLAN))
        self.assertIn("couldn't hear its critic.", text)  # not "either", with one
        self.assertNotIn("either", text)
        c = court.Court("claude", "Opus 5.5", court.critics("claude", {"workers": [{"model": GPT}]}, {}),
                        Path(tempfile.mkdtemp()), "Rohit", "x",
                        consult=lambda *a, **k: asyncio.sleep(0, {"text": "O1: no test for 0%"}))
        self.assertIn("The plan court's critic (GPT-6.2 Astra) objects:", asyncio.run(c.hear(PLAN))[0])
        c = make({GPT: "O1: x", GEM: "O1: y"})  # (two: as before)
        self.assertIn("The plan court's critics (GPT-6.2 Astra, Gemini 4 Neon) object:", asyncio.run(c.hear(PLAN))[0])

    def test_both_other_families_ticked_one_from_each(self):
        self.assertEqual(self.models("claude", [SOL, GPT, GEM, OPUS]), [(GPT, "worker"), (GEM, "worker")])

    def test_a_chatgpt_or_gemini_lead_gets_his_workers_of_other_families(self):
        self.assertEqual(self.models("chatgpt", [GPT, SONNET, OPUS]), [(OPUS, "worker"), (SONNET, "worker")])
        self.assertEqual(self.models("gemini", [GEM, GPT, OPUS]), [(GPT, "worker"), (OPUS, "worker")])
        self.assertEqual(self.models("chatgpt", [GPT, SOL, GEM]), [(GEM, "worker")])  # his GPTs are the lead's family

    def test_only_the_leads_family_ticked_ai_picks_and_the_card_says_so(self):
        self.assertEqual(self.models("claude", [OPUS, SONNET]), [(GPT, "ai"), (GEM, "ai")])
        self.assertEqual(self.models("claude", []), [(GPT, "ai"), (GEM, "ai")])  # none ticked (workers that edit)
        judges = court.critics("claude", {"workers": [{"model": OPUS}, {"model": SONNET}]}, {})
        c = make({GPT: "O1: the CLI and module disagree", GEM: "O1: no test for 0%"})
        c.judges = judges
        asyncio.run(c.hear(PLAN))
        text, _ = c.answer([{"id": "O1", "verdict": "accept", "answer": "fixed"},
                            {"id": "O2", "verdict": "reject", "answer": "covered"}], PLAN)
        card = court.card_of(text)
        self.assertEqual(card["note"], "ai picked GPT-6.2 Astra and Gemini 4 Neon: the court asks AI families other "
                                       "than the lead's (Claude), and you ticked no worker from one.")
        html = court_html(card)
        self.assertIn('<div class="cnote cwho">ai picked GPT-6.2 Astra and Gemini 4 Neon: the court asks AI families', html)
        self.assertLess(html.index("cwho"), html.index("<ol>"))  # above the points

    def test_his_own_workers_need_no_line_and_an_old_card_draws_as_before(self):
        c = make({GPT: "O1: the CLI and module disagree", GEM: "O1: none"})
        c.judges = court.critics("claude", {"workers": [{"model": GPT}, {"model": GEM}]}, {})
        asyncio.run(c.hear(PLAN))
        card = court.card_of(c.answer([{"id": "O1", "verdict": "reject", "answer": "kept"}], PLAN)[0])
        self.assertNotIn("note", card)
        self.assertNotIn("cwho", court_html(card))
        old = {"lead": "Opus 5.5", "judges": ["GPT-6.2 Astra", "Gemini 4 Neon"], "taken": 1, "disputed": 0,
               "failed": [], "objections": [{"id": "O1", "by": "Gemini 4 Neon", "text": "x", "verdict": "accept",
                                             "answer": "y"}]}  # (a card from before: his Audio Steps chat's)
        html = court_html(old)
        self.assertIn("GPT-6.2 Astra and Gemini 4 Neon questioned Opus 5.5's plan", html)
        self.assertNotIn("cwho", html)


if __name__ == "__main__":
    unittest.main()
