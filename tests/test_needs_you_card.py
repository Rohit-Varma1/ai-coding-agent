"""The list's Needs you card: folded to one slim line, opened with a tap, put away with a sideways swipe or Hide without
answering, Undo brings it back; synced through the chat record (Rohit, 2026-11-28: "Need a way to swipe or cancel needs
you... I don't wanna even reply otherwise just takes up space or some smart way to hide it like suggested rule 1 sleek
line which can be opened").
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import chats  # noqa: E402
import webapp  # noqa: E402

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class Server(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.runs = Path(self.d.name)
        self.p = mock.patch.object(ai, "RUNS", self.runs)
        self.p.start()
        proj = self.runs / "Proj"
        proj.mkdir()
        self.proj = proj
        chats.save(self.runs, {"id": "c1", "folder": str(proj), "kind": "ai", "created": 1.0, "updated": 2.0,
                               "last": {"status": "done", "started": 1.0, "ended": 2.0,
                                        "asked": {"question": "Build it?", "options": ["Not now", "Start it"]}}})

    def tearDown(self):
        self.p.stop()
        self.d.cleanup()

    def hide(self, q):
        with mock.patch.object(ai, "projects", lambda: [self.proj]):
            ai._VIEWS["at"] = 0.0
            code, body, _ = webapp.post(ai, "/api/chat/c1/cardhide", {"q": q}, lambda s: None)
            ai._VIEWS["at"] = 0.0
            return code, json.loads(body), ai.find_view("c1")

    def test_hide_keeps_the_key_and_the_row_carries_it(self):
        code, said, view = self.hide("0059bda5")
        self.assertEqual((code, said), (200, {"hidden": "0059bda5"}))
        self.assertEqual(chats.load(self.runs, "c1")["card_hidden"], "0059bda5")
        self.assertEqual(view["card_hidden"], "0059bda5")
        self.assertEqual(webapp._row(ai, view, "done", True, False)["card_hidden"], "0059bda5")
        self.assertEqual(webapp._row(ai, view, "done", True, False)["ask"]["question"], "Build it?")  # the question stays

    def test_undo_clears_it(self):
        self.hide("0059bda5")
        code, _, view = self.hide("")
        self.assertEqual(code, 200)
        self.assertEqual(view["card_hidden"], "")

    def test_only_a_question_key(self):
        code, _, _ = self.hide("../../etc")
        self.assertEqual(code, 400)
        self.assertNotIn("card_hidden", chats.load(self.runs, "c1"))

    def test_a_gone_chat(self):
        with mock.patch.object(ai, "projects", lambda: [self.proj]):
            code, _, _ = webapp.post(ai, "/api/chat/nope/cardhide", {"q": "0059bda5"}, lambda s: None)
        self.assertEqual(code, 404)


@unittest.skipUnless(shutil.which("node"), "needs node")
class Page(unittest.TestCase):
    def run_js(self, expr, state="{}"):
        def grab(start, end):
            a = PAGE.index(start)
            return PAGE[a:PAGE.index(end, a)]
        code = (grab("const questionKey = text =>", "\n\n") + "\n" +
                grab("const needKey = c =>", "async function hideNeed("))
        stubs = ('const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'
                 'const engTag = c => ""; const fmtAt = at => "3:18 PM";\n'
                 f"const S = Object.assign({{needShow: {{}}, needGone: {{}}}}, {state});\n")
        js = stubs + code + "\nprocess.stdout.write(JSON.stringify(" + expr + "));\n"
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)

    C = '{id: "c1", project: "GestureControl", name: "Dock colour", at: 1, ask: {question: "Build it?", options: ["Not now", "Start it"]}}'

    def test_folded_by_default_one_line(self):
        html = self.run_js(f"needCard({self.C})")
        self.assertIn('class="mneed mrule mnd"', html)  # (no mropen: the body is hidden, one slim line shows)
        self.assertIn('<b>Needs you</b><span class="mrline">Build it?</span>', html)
        self.assertIn('data-needhide="c1"', html)
        self.assertIn('data-mans="c1" data-a="Not now"', html)  # his answers are still there when opened

    def test_open_after_a_tap(self):
        html = self.run_js(f"needCard({self.C})", '{needShow: {c1: true}}')
        self.assertIn('class="mneed mrule mnd mropen"', html)

    def test_hidden_until_a_new_question(self):
        key = self.run_js('questionKey("Build it?")')
        self.assertTrue(self.run_js(f'needHidden(Object.assign({self.C}, {{card_hidden: "{key}"}}))'))
        self.assertFalse(self.run_js(f'needHidden(Object.assign({self.C}, {{card_hidden: "{key}", ask: {{question: "Another?"}}}}))'))
        # Undo on this device wins over the list's older answer
        self.assertFalse(self.run_js(f'needHidden(Object.assign({self.C}, {{card_hidden: "{key}"}}))', '{needGone: {c1: ""}}'))

    def test_swipe_and_click_wiring(self):
        self.assertIn("!needHidden(c)) html += needCard(c)", PAGE)
        self.assertIn('if (t.closest(".mnd") && Date.now() - NSW.at < 350) return;', PAGE)  # a swipe's click opens nothing
        self.assertIn("Math.abs(NSW.dx) > 90", PAGE)
        self.assertIn(".mnd{box-shadow:", PAGE)
        self.assertIn("touch-action:pan-y", PAGE)  # vertical scrolling stays the list's


if __name__ == "__main__":
    unittest.main()
