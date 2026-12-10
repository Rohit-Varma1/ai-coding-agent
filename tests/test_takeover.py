"""Team: the teammate takes the work over (Rohit, 2026-11-14: on ai cloud ChatGPT wouldn't build what he asked; Claude
would, but "I am not allowed to do any changes"). It leads a new chat that carries the old one on; the old lead checks.
CASES.md, "Team: the teammate takes over".
Run: .venv/bin/python -m unittest tests.test_takeover -v   (from the claude-agent folder)"""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chats  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

ITEMS = [("you", "Keep 120 Hz even in extreme heat."),
         ("claude", "Android caps it at Critical heat. I won't bypass that while it's this hot."),
         ("partner", json.dumps({"engine": "claude", "kind": "review", "text": "CHANGES NEEDED\nThe Critical switch already does it."})),
         ("you", "@claude pls implement the change"),
         ("partner", json.dumps({"engine": "claude", "kind": "answer", "text": "I can't edit here; it's small, do it."}))]


def fake_ai(started):
    views = {"new1": {"chat": "new1", "topic": "x"}}
    updates = []
    return SimpleNamespace(
        NAME="Rohit", RUNS=Path("/nonexistent"), CONFIG={}, DEFAULTS={"model": "claude-opus-5-5", "effort": None},
        GPT_DEFAULT="gpt-6-astra", gpt_default=lambda: "gpt-6-astra", _VIEWS={"at": 1.0}, state_of=lambda v: "done",
        job_name=lambda v: "Refresh heat", models=lambda: ["claude-opus-5-5", "claude-sonnet-5-5", "gpt-6-astra"],
        efforts_for=lambda m: ("low", "medium", "high"), find_view=lambda c: views.get(c),
        start=lambda folder, task, follow, opts, foreground, team=None: started.update(
            folder=folder, task=task, opts=opts, team=team) or {"chat": "new1"},
        chats=SimpleNamespace(transcript=lambda sid, n: (ITEMS, 0), engine_of=chats.engine_of,
                              update=lambda runs, chat, **f: updates.append((chat, f)) or {}),
        updates=updates)


class Takeover(unittest.TestCase):
    def view(self, **kw):
        return {"chat": "old1", "kind": "ai", "engine": "chatgpt", "session": "s", "folder": "/tmp/proj",
                "task": "Keep 120 Hz even in extreme heat.", "team": True, **kw}

    def go(self, view=None, body=None):
        started = {}
        ai = fake_ai(started)
        with mock.patch.object(team, "partner_choice", return_value={"model": "claude-opus-5-5", "effort": "high"}):
            code, reply = webapp.takeover(ai, view or self.view(), body or {})
        return code, reply, started, ai

    def test_the_teammate_leads_a_new_chat_with_team_on(self):
        code, reply, started, ai = self.go()
        self.assertEqual(code, 200)
        self.assertEqual(reply["go"], "new1")
        self.assertEqual(started["opts"]["model"], "claude-opus-5-5")
        self.assertEqual(started["opts"]["effort"], "high")
        self.assertTrue(started["team"])
        self.assertIn("Claude is taking over", reply["msg"])

    def test_the_brief_carries_the_story_and_the_objection(self):
        _, _, started, _ = self.go()
        brief = started["task"]
        self.assertTrue(brief.startswith("Take over this work."))
        self.assertIn("ChatGPT (lead): Android caps it at Critical heat", brief)  # the objection, kept
        self.assertIn("Rohit: @claude pls implement the change", brief)
        self.assertIn("weigh its reasons", brief)
        self.assertIn("own judgment", brief)  # it can still say no

    def test_the_old_chat_says_where_it_went(self):
        _, _, _, ai = self.go()
        old = [f for chat, f in ai.updates if chat == "old1"]
        self.assertEqual(old[0]["handed"]["chat"], "new1")
        self.assertEqual(old[0]["handed"]["kind"], "takeover")
        new = [f for chat, f in ai.updates if chat == "new1"]
        self.assertTrue(new[0]["topic"].startswith("Claude takes over: Refresh heat"))

    def test_not_while_it_runs(self):
        started = {}
        ai = fake_ai(started)
        ai.state_of = lambda v: "running"
        code, _ = webapp.takeover(ai, self.view(), {})
        self.assertEqual(code, 409)
        self.assertFalse(started)

    def test_claude_led_hands_to_chatgpt(self):
        started = {}
        ai = fake_ai(started)
        with mock.patch.object(team, "partner_choice", return_value={"model": "claude-opus-5-5", "effort": ""}):
            webapp.takeover(ai, self.view(engine="claude"), {})
        self.assertEqual(chats.engine_of(started["opts"]["model"]), "chatgpt")  # never a Claude model for ChatGPT

    def test_a_long_chat_keeps_the_latest_and_the_first_message(self):
        items = [("you", "first ask " + "x" * 50)] + [("claude", "y" * 2900)] * 20 + [("you", "the latest ask")]
        brief = webapp.takeover_brief(fake_ai({}), self.view(task="first ask " + "x" * 50), items, "chatgpt")
        self.assertIn("the latest ask", brief)
        self.assertIn("first ask", brief)
        self.assertLess(len(brief), webapp.TAKEOVER_CHARS + 5000)

    def test_the_new_chat_shows_a_folded_card_not_a_wall_of_text(self):
        _, _, started, _ = self.go()
        items = chats._team_items(started["task"], Path("x"))
        self.assertEqual(len(items), 1)
        who, said = items[0]
        t = json.loads(said)
        self.assertEqual((who, t["kind"], t["engine"], t["from"]), ("partner", "takeover", "claude", "chatgpt"))
        self.assertNotIn("alone", t)

    def test_before_its_record_exists_too(self):
        # 2026-11-14, seen in the page: the brief showed as a wall of text from him for the run's first seconds
        src = (ROOT / "webapp.py").read_text()
        at = src.index('if not items and view.get("task"):')
        self.assertIn("TAKEOVER_RE.match(view[\"task\"])", src[at:at + 300])

    def test_asked_to_do_the_work_it_takes_over_itself(self):
        # 2026-11-16: it used to point him to the button ("tap Let ChatGPT take over"), and he had asked twice
        rules = team.TEAMMATE_RULES.format(me="Claude", lead="ChatGPT", owner="Rohit")
        self.assertIn("start your answer with the line TAKE OVER", rules)

    def test_the_page_draws_the_button_on_the_latest_card_only(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn("partnerHtml(text, a, it === S.lastPartner)", page)
        self.assertIn('data-takeover="1"', page)
        self.assertIn("/takeover`", page)
        # the joint plan card ignores a takeover (and, since 2026-11-24, a fresh start: test_fresh_start)
        self.assertIn('["takeover", "fresh"].includes(S.chat?.handed?.kind) ? null', page)


class Alone(unittest.TestCase):
    """Take over alone: the new chat has Team mode off (2026-11-17, his unlock chat went Claude, ChatGPT, Claude, each
    time with the other one reviewing, round after round)."""
    go = Takeover.go
    view = Takeover.view

    def test_alone_means_team_off(self):
        code, reply, started, ai = self.go(body={"alone": True})
        self.assertEqual(len(chats._team_items(started["task"], Path("x"))), 1)  # folded card
        self.assertEqual(code, 200)
        self.assertFalse(started["team"])
        self.assertIn("on its own", reply["msg"])
        self.assertIn("on your own", started["task"])
        self.assertNotIn("checks your work (Team mode)", started["task"])
        old = [f for chat, f in ai.updates if chat == "old1"]
        self.assertTrue(old[0]["handed"]["alone"])

    def test_from_a_team_off_chat_it_is_alone(self):
        _, reply, started, _ = self.go(view=self.view(team=False))
        self.assertFalse(started["team"])
        self.assertIn("Team mode off", started["task"])
        self.assertNotIn("as its teammate", started["task"])
        # the new chat's first message is still the folded card (2026-11-17: this wording first broke the fold, and
        # the brief showed as a wall of text from him; seen in the page)
        items = chats._team_items(started["task"], Path("x"))
        self.assertEqual([(w, json.loads(t)["kind"]) for w, t in items], [("partner", "takeover")])
        self.assertTrue(json.loads(items[0][1])["alone"])  # the card says "on its own, Team off", not "checks the work"

    def test_without_alone_team_stays_on(self):
        _, _, started, ai = self.go()
        self.assertTrue(started["team"])
        self.assertNotIn("alone", [f for chat, f in ai.updates if chat == "old1"][0]["handed"])

    def test_the_page_has_both_buttons(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn('data-alone="1"', page)
        self.assertIn("alone, no review", page)
        self.assertIn('b.dataset.alone === "1" ? {alone: true} : {}', page)
        self.assertIn("on its own (Team off)", page)
        self.assertIn("Shown to you first", page)
        self.assertIn('t.alone ? "on its own, Team off"', page)

    def test_both_engines_get_hand_over_with_team_off(self):
        import agent
        import codex_agent
        dev = codex_agent.instructions(Path("/tmp"), "Rohit", False, None, None, hand_to="claude")
        self.assertIn("call hand_over", dev)
        self.assertIn("Claude leads on its own", dev)
        self.assertNotIn("call hand_over", codex_agent.instructions(Path("/tmp"), "Rohit", False, None, None))
        src = (ROOT / "agent.py").read_text()
        self.assertIn("handover_tool(Path(args.result_file).with_suffix(\".handover\"), args.hand_to, alone=True)", src)
        self.assertIn('cmd += ["--hand-to", mate]', (ROOT / "ai.py").read_text())


class DeviceLink(unittest.TestCase):
    """Settings › Sign in another device (2026-11-14, his Samsung): a two-day code link, never the token."""

    def test_a_code_link_on_the_https_address(self):
        import remote
        with mock.patch.object(remote, "https_url", return_value="https://box.ts.net:8443"), \
                mock.patch.object(remote, "link_code", return_value="CODE123"), \
                mock.patch.object(remote, "token", return_value="SECRET"):
            code, reply = webapp.device_link(SimpleNamespace(CONFIG={}))
        self.assertEqual((code, reply["url"]), (200, "https://box.ts.net:8443/?c=CODE123"))
        self.assertNotIn("SECRET", reply["url"])

    def test_no_https_no_link(self):
        import remote
        with mock.patch.object(remote, "https_url", return_value=None):
            code, reply = webapp.device_link(SimpleNamespace(CONFIG={}))
        self.assertEqual(code, 409)
        self.assertNotIn("url", reply)

    def test_settings_has_the_button(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn("data-sdev", page)
        self.assertIn('post("/api/device-link"', page)



class NeverTwice(unittest.TestCase):
    """2026-11-25, Rohit: "the take over is buggy...almost always 2 start": his Native recents chat got two Gemini
    takeovers, the lead's hand_over at 13:12 and the old chat's takeover again at 13:19, both working on his phone."""

    def go(self, handed, view_extra=None, archived=False, new_there=True, tap=True, body=None, sent=None):
        started = {}
        ai = fake_ai(started)
        recs = {"old1": {"handed": handed}, "new1": {"archived": archived}}
        ai.chats.load = lambda runs, chat: recs.get(chat)
        if not new_there:
            ai.find_view = lambda c: None
        view = {"chat": "old1", "kind": "ai", "engine": "chatgpt", "session": "s", "folder": "/tmp/proj",
                "task": "x", "team": True, "started": 100.0, **(view_extra or {})}
        sent = [] if sent is None else sent
        with mock.patch.object(team, "partner_choice", return_value={"model": "claude-opus-5-5", "effort": "high"}), \
                mock.patch.object(webapp, "_send", lambda a, v, b: sent.append((v["chat"], b["text"])) or (200, {"msg": "Started."})):
            code, reply = webapp.takeover(ai, view, body or {}, tap=tap)
        return code, reply, started

    def test_already_handed_opens_that_chat(self):
        code, reply, started = self.go({"chat": "new1", "engine": "gemini", "at": 200.0, "kind": "takeover"})
        self.assertEqual(code, 200)
        self.assertEqual(reply["go"], "new1")
        self.assertTrue(reply["already"])
        self.assertIn("Gemini already took over", reply["msg"])
        self.assertEqual(started, {})  # nothing started

    def test_carried_on_here_since_then_a_new_one_is_his(self):
        code, reply, started = self.go({"chat": "new1", "engine": "gemini", "at": 200.0, "kind": "takeover"},
                                       view_extra={"started": 300.0}, tap=True)
        self.assertEqual(reply["go"], "new1")
        self.assertNotIn("already", reply)
        self.assertTrue(started)

    def test_an_automatic_hand_over_after_a_run_since_opens_that_chat(self):
        # 2026-11-27 «Visual recents app menu»: his message ran in the old Gemini chat, hit the limit again, and the
        # automatic hand-over started a second ChatGPT chat beside the first; only his own tap may start a new one
        import time
        sent = []
        code, reply, started = self.go({"chat": "new1", "engine": "chatgpt", "at": 200.0, "kind": "takeover",
                                        "why": "limit", "resets": time.time() + 3600},
                                       view_extra={"started": 300.0}, tap=False,
                                       body={"forward": "Looks great, release 0.39.16-dev"}, sent=sent)
        self.assertEqual(code, 200)
        self.assertTrue(reply["already"])
        self.assertEqual(reply["go"], "new1")
        self.assertEqual(started, {})  # no second chat
        self.assertEqual(sent, [("new1", "Looks great, release 0.39.16-dev")])  # his message went there
        self.assertIn("your message went there", reply["msg"])

    def test_an_automatic_one_never_reuses_an_old_takeover(self):
        # the xhigh review: a chat that took over weeks ago knows nothing of what this chat did since: a fresh takeover
        import time
        for h in ({"why": "limit", "resets": time.time() - 3600}, {}):  # that limit reset long ago, or his own takeover
            code, reply, started = self.go({"chat": "new1", "engine": "chatgpt", "at": 200.0, "kind": "takeover", **h},
                                           view_extra={"started": 300.0}, tap=False, body={"forward": "x"})
            self.assertNotIn("already", reply)
            self.assertTrue(started)

    def test_his_tap_never_passes_a_message_on(self):
        sent = []
        code, reply, started = self.go({"chat": "new1", "engine": "chatgpt", "at": 200.0, "kind": "takeover"},
                                       tap=True, body={"forward": "x"}, sent=sent)
        self.assertTrue(reply["already"])
        self.assertEqual(sent, [])

    def test_nothing_to_pass_on_just_opens_it(self):
        sent = []
        code, reply, started = self.go({"chat": "new1", "engine": "chatgpt", "at": 200.0, "kind": "takeover"},
                                       tap=False, sent=sent)
        self.assertTrue(reply["already"])
        self.assertEqual(sent, [])
        self.assertNotIn("forwarded", reply)

    def test_the_route_is_his_tap(self):
        import inspect
        self.assertIn("takeover(ai, view, body, tap=True)", inspect.getsource(webapp))
        import ai
        src = inspect.getsource(ai.run_job)
        self.assertIn("tap=True) if view else (404", src)  # the lead's hand_over is his ask too (medium review)


    def test_the_new_chat_gone_or_archived_starts_again(self):
        for kw in ({"archived": True}, {"new_there": False}):
            code, reply, started = self.go({"chat": "new1", "engine": "gemini", "at": 200.0, "kind": "takeover"}, **kw)
            self.assertNotIn("already", reply)
            self.assertTrue(started)

    def test_a_plan_hand_off_isnt_a_takeover(self):
        code, reply, started = self.go({"chat": "new1", "engine": "gemini", "at": 200.0, "kind": "plan"})
        self.assertNotIn("already", reply)
        self.assertTrue(started)

    def test_two_at_once_are_one_at_a_time(self):
        import inspect
        self.assertIn("with _TAKEOVER_LOCK:", inspect.getsource(webapp.takeover))

class LimitRedirect(unittest.TestCase):
    """His message in a chat whose lead is still at its plan limit and whose work a teammate's chat carries on goes to
    that chat (2026-11-27: «Looks great, release 0.39.16-dev» ran in the Gemini chat at its limit and failed at once)."""

    def setUp(self):
        self.recs = {"new1": {}}
        self.ai = SimpleNamespace(RUNS=Path("/nonexistent"), find_view=lambda c: {"chat": c, "kind": "ai"} if c == "new1" else None,
                                  chats=SimpleNamespace(load=lambda runs, c: self.recs.get(c)))

    def handed(self, **kw):
        return {"handed": {"chat": "new1", "engine": "chatgpt", "at": 100.0, "kind": "takeover", "why": "limit", **kw}}

    def test_before_the_reset_it_goes_to_the_teammate(self):
        import time
        to = webapp._limit_redirect(self.ai, {"engine": "gemini"}, self.handed(resets=time.time() + 3600))
        self.assertEqual(to["chat"], "new1")

    def test_after_the_reset_it_stays_his(self):
        import time
        self.assertIsNone(webapp._limit_redirect(self.ai, {"engine": "gemini"}, self.handed(resets=time.time() - 1)))

    def test_no_reset_time_asks_the_limits(self):
        import limitwait
        with mock.patch.object(limitwait, "room", lambda e, now=None: False):
            self.assertEqual(webapp._limit_redirect(self.ai, {"engine": "gemini"}, self.handed())["chat"], "new1")
        with mock.patch.object(limitwait, "room", lambda e, now=None: True):
            self.assertIsNone(webapp._limit_redirect(self.ai, {"engine": "gemini"}, self.handed()))

    def test_his_own_takeover_or_an_archived_one_stays(self):
        import time
        rec = self.handed(resets=time.time() + 3600)
        rec["handed"].pop("why")
        self.assertIsNone(webapp._limit_redirect(self.ai, {"engine": "gemini"}, rec))
        self.recs["new1"] = {"archived": True}
        self.assertIsNone(webapp._limit_redirect(self.ai, {"engine": "gemini"}, self.handed(resets=time.time() + 3600)))

    def test_send_goes_there_and_says_so(self):
        import time
        real = webapp._send
        rec = {"id": "old1", **self.handed(resets=time.time() + 3600)}
        ai = SimpleNamespace(RUNS=Path("/nonexistent"), job_folder=lambda v: Path("/tmp/x"), read_job=lambda f: {},
                             running=lambda j: False, job_name=lambda v: "ChatGPT takes over: Visual recents",
                             find_view=self.ai.find_view,
                             chats=SimpleNamespace(load=lambda runs, c: rec if c == "old1" else self.recs.get(c)))
        inner = []
        with mock.patch.object(webapp, "_send", lambda a, v, b: inner.append((v["chat"], b["text"], sorted(b))) or (200, {"msg": "Started.", "go": v["chat"]})):
            code, reply = real(ai, {"chat": "old1", "kind": "ai", "engine": "gemini", "model": "gemini-4-carbon"},
                               {"text": "Looks great, release", "model": "gemini-4-carbon", "effort": "high"})
            # he picked another model in the old chat, or it runs: his to carry on there
            try:  # (not redirected: it goes on to the old chat's own start, which this stand-in can't do)
                real(ai, {"chat": "old1", "kind": "ai", "engine": "gemini", "model": "gemini-4-carbon"},
                     {"text": "x", "model": "claude-sonnet-5-5"})
            except AttributeError:
                pass
        self.assertEqual(code, 200)
        # the old chat's model never goes with it (the xhigh review: the ChatGPT chat refused a Gemini model)
        self.assertEqual(inner[0], ("new1", "Looks great, release", ["text"]))
        self.assertEqual(len(inner), 1)  # another model picked: not sent to the teammate's chat
        self.assertEqual(reply["go"], "new1")
        self.assertIn("Gemini is at its plan limit", reply["msg"])
        self.assertIn("ChatGPT carries this work on there", reply["msg"])

    def test_the_page_drops_the_pending_copy_when_it_goes_elsewhere(self):
        page = (ROOT / "web" / "app.html").read_text()
        self.assertIn("S.outbox = S.outbox.filter(o => o !== entry);  // it went to that chat", page)



if __name__ == "__main__":
    unittest.main()
