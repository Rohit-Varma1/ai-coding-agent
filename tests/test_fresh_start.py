"""Start fresh from a summary (webapp.start_fresh, 2026-11-24, gap G2 "handoff"). CASES.md, "Start fresh from a summary".
Never writes ~/.config/claude-agent: a temp runs folder, stand-ins for Sonnet and ai.start.
Run: .venv/bin/python -m unittest tests.test_fresh_start -v   (from the claude-agent folder)"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import chats  # noqa: E402
import webapp  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()
SAID = [("you", "Make the dock glass bluer, like iOS 26"),
        ("claude", "Done: build 474 on your Pixel. I kept the blur at 18 px because 24 px dropped frames."),
        ("you", "rounder corners too\n\n(Rohit's default device is his phone, adb -s 100.64.0.10:5555: use it)"),
        ("claude", "Rounder: 28 px. Build 475 installed; checked on the Pixel at 1x. Not checked on the Oppo.")]
BRIEF = "GOAL: a bluer, rounder dock.\nDECISIONS: blur 18 px (24 px dropped frames).\nOPEN: the Oppo."


class Fresh(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.proj = Path(tempfile.mkdtemp())
        self.started, self.updates = {}, []
        self.env = mock.patch.dict(os.environ, {"AI_RUNS": str(self.runs)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.runs, ignore_errors=True)
        shutil.rmtree(self.proj, ignore_errors=True)

    def view(self, **kw):
        return {"chat": "old1", "kind": "ai", "engine": "claude", "session": "s", "folder": str(self.proj),
                "model": "claude-fable-5-2", "effort": "high", "billing": "credits", "team": True,
                "task": "Make the dock glass bluer", **kw}

    def ai(self, state="done", ask_folder=False):
        return SimpleNamespace(
            NAME="Rohit", RUNS=self.runs, CONFIG={}, PHONE="", BILLINGS=("plan", "credits"), _VIEWS={"at": 1.0},
            DEFAULTS={"model": "claude-sonnet-5-5", "effort": "medium", "budget": 25, "mode": "edit"},
            models=lambda: ["claude-fable-5-2", "claude-sonnet-5-5", "gpt-6-astra"], gpt_default=lambda: "gpt-6-astra",
            efforts_for=lambda m: ("low", "medium", "high", "max") if m.startswith("claude") else ("low", "medium", "high"),
            state_of=lambda v: state, job_name=lambda v: "Dock glass", is_ask=lambda f: ask_folder,
            start=lambda folder, task, follow, opts, **kw: self.started.update(folder=folder, task=task, opts=opts, **kw) or {"chat": "new1"},
            chats=SimpleNamespace(session_file=lambda s: None, transcript=lambda s, n: (SAID, 0), engine_of=chats.engine_of,
                                  session_facts=lambda s: {"tokens": 481_000},
                                  update=lambda runs, chat, **f: self.updates.append((chat, f)) or {}, load=lambda r, c: {"speed": "fast"}))

    def go(self, view=None, ai=None, ask=None):
        ask = ask or mock.Mock(return_value=BRIEF)
        with mock.patch.object(webapp, "_catchup_extra", lambda ai, v: {"state": "finished its last run", "device": "475 at 21:47",
                                                                         "ledger_note": "GOAL: bluer dock", "loose": []}), \
                mock.patch("limitwait.cancel") as cancel, mock.patch("wakeups.drop_all") as drop:
            code, reply = webapp.start_fresh(ai or self.ai(), view or self.view(), {}, ask=ask)
        return code, reply, ask, cancel, drop

    def test_same_engine_and_settings(self):  # F1
        code, reply, *_ = self.go()
        self.assertEqual((code, reply["go"]), (200, "new1"))
        s = self.started
        self.assertEqual((s["opts"]["model"], s["opts"]["effort"], s["billing"], s["team"], s["follow"] if "follow" in s else False),
                         ("claude-fable-5-2", "high", "credits", True, False))
        new = [f for c, f in self.updates if c == "new1"][0]
        self.assertEqual((new["continued_from"], new["speed"], new["topic"]), ("old1", "fast", "Dock glass · fresh"))

    def test_an_effort_the_model_doesnt_take_falls_back(self):  # F1 (a ChatGPT chat on "max" when its model has no max)
        self.go(view=self.view(engine="chatgpt", model="gpt-6-astra", effort="max"))
        self.assertEqual((self.started["opts"]["model"], self.started["opts"]["effort"]), ("gpt-6-astra", "medium"))

    def test_a_gemini_chat_on_a_model_no_longer_offered(self):  # F1: the first Gemini model his plan lists, not a guess
        ai = self.ai()
        ai.models = lambda: ["claude-sonnet-5-5", "gpt-6-astra", "gemini-4-hydrogen", "gemini-3.8-flash"]
        self.go(view=self.view(engine="gemini", model="gemini-4-carbon", effort="high"), ai=ai)
        self.assertEqual((self.started["opts"]["model"], self.started["opts"]["effort"]), ("gemini-4-hydrogen", "high"))

    def test_a_chatgpt_chat_stays_on_chatgpt(self):
        self.go(view=self.view(engine="chatgpt", model="gpt-unknown"))
        self.assertEqual(chats.engine_of(self.started["opts"]["model"]), "chatgpt")

    def test_the_brief_is_asked_with_the_whole_record(self):  # F2
        _, _, ask, *_ = self.go()
        material, system, model, budget, timeout = ask.call_args.args
        self.assertEqual(model, "claude-sonnet-5-5")
        for bit in ("Every message of his in this chat", "- Make the dock glass bluer, like iOS 26", "- rounder corners too",
                    "GOAL: bluer dock", "475 at 21:47", "24 px dropped frames"):
            self.assertIn(bit, material, bit)
        self.assertNotIn("default device is his phone", material.split("Every message of his")[1])  # ai's note isn't his
        for heading in ("GOAL:", "DECISIONS:", "DONE:", "OPEN:", "FILES AND BUILDS:", "DEVICES:", "HIS PREFERENCES:"):
            self.assertIn(heading, system)

    def test_first_message_and_folded_card(self):  # F3
        self.go()
        task = self.started["task"]
        self.assertTrue(task.startswith("Carried over from «Dock glass», a chat of Rohit's in this project that had grown to 481k tokens."))
        self.assertIn(BRIEF, task)
        self.assertIn("in three short lines say where it stands, what you'll do next, and what you need from Rohit", task)
        self.assertIn("Change nothing yet", task)
        items = chats._team_items(task, Path("x"))
        self.assertEqual(len(items), 1)
        who, said = items[0]
        t = json.loads(said)
        self.assertEqual((who, t["kind"], t["from"]), ("partner", "fresh", "Dock glass"))
        import ledger  # its instructions to the new chat aren't kept as his words
        self.assertNotIn("three short lines", ledger.his_words(task))

    def test_no_size_known_says_none(self):  # (the real run's source chat had no conversation: "grown to 0k tokens")
        ai = self.ai()
        ai.chats.session_facts = lambda s: {}
        self.go(ai=ai)
        self.assertTrue(self.started["task"].startswith("Carried over from «Dock glass», a chat of Rohit's in this project. ai started"))
        self.assertEqual(len(chats._team_items(self.started["task"], Path("x"))), 1)

    def test_before_its_record_exists_too(self):
        src = (ROOT / "webapp.py").read_text()
        at = src.index('if not items and view.get("task"):')
        self.assertIn("ai.chats.CARRIED_RE.match(view[\"task\"])", src[at:at + 400])

    def test_the_old_chat_links_and_drops_its_waits(self):  # F4
        _, _, _, cancel, drop = self.go()
        old = [f for c, f in self.updates if c == "old1" and "handed" in f][0]["handed"]
        self.assertEqual((old["chat"], old["kind"], old["engine"]), ("new1", "fresh", "claude"))
        cancel.assert_called_once()
        self.assertEqual(drop.call_args.args[1], "old1")

    def test_refused_while_running(self):  # F5
        code, reply, ask, *_ = self.go(ai=self.ai(state="running"))
        self.assertEqual(code, 409)
        self.assertFalse(self.started)
        ask.assert_not_called()

    def test_refused_for_app_chats(self):  # F6
        self.assertEqual(self.go(view=self.view(kind="app"))[0], 400)
        self.assertEqual(self.go(ai=self.ai(ask_folder=True))[0], 400)
        self.assertFalse(self.started)

    def test_a_failed_summary_starts_nothing(self):  # F7
        code, reply, *_ = self.go(ask=mock.Mock(side_effect=RuntimeError("overloaded")))
        self.assertEqual(code, 500)
        self.assertIn("Nothing was started", reply["msg"])
        code, reply, *_ = self.go(ask=mock.Mock(return_value="  "))
        self.assertEqual(code, 500)
        self.assertFalse(self.started)
        self.assertEqual([c for c, f in self.updates if "handed" in f], [])

    def test_the_payload_says_how_big(self):  # F8
        src = (ROOT / "webapp.py").read_text()
        self.assertIn('"fresh_at": 0 if app or ai.is_ask(folder) else int(ai.CONFIG.get("fresh_hint_tokens", 300000) or 0),', src)
        self.assertIn('"fresh_ok": not app and not ai.is_ask(folder),', src)  # F7: no menu item where it's refused
        self.assertIn('"tokens": int(facts.get("tokens") or 0)', src)


class Page(unittest.TestCase):
    def test_chip_and_menu_item(self):  # F1, F8
        self.assertIn('data-m="fresh"><span aria-hidden="true">✦</span>Start fresh from a summary</button>', PAGE)
        self.assertIn('else if (k === "fresh") startFresh(c.id);', PAGE)
        self.assertIn('(c.running || !c.fresh_ok ? "" : `<button role="menuitem" data-m="fresh">', PAGE)
        # the folded brief in the accent (it was Claude's orange in the early look)
        self.assertIn(".partner.carried{border-left-color:var(--teal);", PAGE)
        self.assertIn("html.clearwords .partner.carried .k{color:color-mix(in srgb,var(--teal) 30%,#fff)}", PAGE)
        self.assertIn("`This chat is ${kRound(c.tokens)} tokens · Start fresh`", PAGE)
        self.assertIn('"Tap again to start fresh"', PAGE)
        self.assertIn("if (c.running || c.kind !== \"ai\" || !c.fresh_at || !(c.tokens >= c.fresh_at)) return \"\";", PAGE)

    def test_old_chat_line(self):  # F4
        self.assertIn('if (h?.kind === "fresh") return `<div class="freshgo"><span>Continued in a fresh chat →</span>', PAGE)
        self.assertIn('["takeover", "fresh"].includes(S.chat?.handed?.kind) ? null', PAGE)  # the joint plan card ignores it
        self.assertIn('if (t.kind === "fresh")', PAGE)


if __name__ == "__main__":
    unittest.main()
