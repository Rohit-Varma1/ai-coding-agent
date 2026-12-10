"""Saved prompts in the box's / menu (prompts.py, 2026-11-24, gap G12). CASES.md, "Saved prompts in the box's / menu".
Never writes ~/.config/claude-agent: every test passes its own file and runs folder.
Run: .venv/bin/python -m unittest tests.test_prompts -v   (from the claude-agent folder)"""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import prompts  # noqa: E402
import settings  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()


class Store(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.f = self.dir / "prompts.json"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_never_the_real_file(self):
        self.assertTrue(str(prompts.path()).startswith(str(settings.STATE)))  # the server's own: only when not passed
        self.assertNotIn(str(Path.home()), str(self.f))

    def test_save_list_edit_rename_delete(self):  # P1, P7
        code, d = prompts.act({"action": "save", "name": "Install-Check", "text": "  Install it on my Pixel and check  "}, self.f)
        self.assertEqual(code, 200)
        self.assertEqual(d["prompts"][0]["name"], "install-check")  # names are kept lower-case
        self.assertEqual(d["prompts"][0]["text"], "Install it on my Pixel and check")
        self.assertIn("/install-check", d["msg"])
        code, d = prompts.act({"action": "edit", "name": "install-check", "new": "install", "text": "Install it, then check"}, self.f)
        self.assertEqual(code, 200)
        self.assertEqual([(p["name"], p["text"]) for p in prompts.listed(self.f)], [("install", "Install it, then check")])
        self.assertIsNone(prompts.get("install-check", self.f))
        code, d = prompts.act({"action": "delete", "name": "install"}, self.f)
        self.assertEqual((code, prompts.listed(self.f)), (200, []))
        self.assertEqual(d["undo"]["text"], "Install it, then check")  # the toast's Undo saves it again

    def test_bad_names_are_refused(self):  # P2
        prompts.act({"action": "save", "name": "ship", "text": "Ship it"}, self.f)
        for name, why in (("", "Give it a name"), ("two words", "letters, digits and dashes"), ("a" * 33, "32"),
                          ("ship", "already have /ship"), ("btw", "box's own commands"), ("model", "box's own commands"),
                          ("-dash", "letters, digits and dashes")):
            code, d = prompts.act({"action": "save", "name": name, "text": "x"}, self.f)
            self.assertEqual(code, 400, name)
            self.assertIn(why, d["msg"], name)
        code, d = prompts.act({"action": "save", "name": "empty", "text": "   "}, self.f)
        self.assertEqual(code, 400)
        self.assertEqual([p["name"] for p in prompts.listed(self.f)], ["ship"])  # nothing changed

    def test_rename_onto_another_is_refused(self):
        prompts.act({"action": "save", "name": "a", "text": "A"}, self.f)
        prompts.act({"action": "save", "name": "b", "text": "B"}, self.f)
        code, d = prompts.act({"action": "edit", "name": "a", "new": "b", "text": "A"}, self.f)
        self.assertEqual(code, 400)
        code, _ = prompts.act({"action": "edit", "name": "a", "new": "a", "text": "A2"}, self.f)  # its own name: fine
        self.assertEqual(code, 200)

    def test_two_saves_both_kept(self):  # P9
        threads = [threading.Thread(target=prompts.act, args=({"action": "save", "name": f"p{i}", "text": f"t{i}"}, self.f))
                   for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(prompts.listed(self.f)), 8)


def ledger(runs: Path, chat: str, goal: str, said=(), record=True):
    (runs / "ledgers").mkdir(parents=True, exist_ok=True)
    (runs / "ledgers" / f"{chat}.json").write_text(json.dumps({"goal": goal, "said": [{"text": t, "at": 1} for t in said]}))
    if record:  # the chat itself (a chat of his: not a test one)
        (runs / "chats").mkdir(parents=True, exist_ok=True)
        (runs / "chats" / f"{chat}.json").write_text(json.dumps({"id": chat}))


class Suggest(unittest.TestCase):  # P8
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.f = self.runs / "prompts.json"

    def tearDown(self):
        shutil.rmtree(self.runs, ignore_errors=True)

    def test_three_times_is_offered(self):
        for i in range(3):
            ledger(self.runs, f"c{i}", f"Fix the dock {i}", ["Install it on my phone and check it yourself"])
        got = prompts.suggestions(self.runs, file=self.f)
        self.assertEqual([(g["text"], g["times"]) for g in got], [("Install it on my phone and check it yourself", 3)])
        self.assertEqual(got[0]["name"], "install-it-on")

    def test_nearly_the_same_counts(self):
        ledger(self.runs, "c1", "x goal one", ["Install it on my phone and check it yourself"])
        ledger(self.runs, "c2", "x goal two", ["install it on my phone and check it yourself."])
        ledger(self.runs, "c3", "x goal three", ["Install it on my phone, and check it yourself!!"])
        self.assertEqual(prompts.suggestions(self.runs, file=self.f)[0]["times"], 3)

    def test_twice_isnt(self):
        ledger(self.runs, "c1", "Install it on my phone and check it yourself")
        ledger(self.runs, "c2", "Install it on my phone and check it yourself")
        self.assertEqual(prompts.suggestions(self.runs, file=self.f), [])

    def test_saved_ones_and_ai_turns_are_left_out(self):
        for i in range(3):
            ledger(self.runs, f"c{i}", "Take over this work. Rohit was working in the chat «x» with Claude leading",
                   ["/compact keep the release steps", "Carried over from «Dock», a chat of Rohit's", "Install it and check"])
        self.assertEqual([g["text"] for g in prompts.suggestions(self.runs, file=self.f)], ["Install it and check"])
        prompts.act({"action": "save", "name": "inst", "text": "Install it and check"}, self.f)
        self.assertEqual(prompts.suggestions(self.runs, file=self.f), [])  # saved: not offered again

    def test_test_chats_and_the_phone_note_are_left_out(self):  # (seen on his real ledgers: calc.py test runs)
        for i in range(3):
            ledger(self.runs, f"t{i}", "Create calc.py with add(a, b)")
            (self.runs / "chats").mkdir(exist_ok=True)
            (self.runs / "chats" / f"t{i}.json").write_text(json.dumps({"id": f"t{i}", "test": True}))
            ledger(self.runs, f"c{i}", f"goal {i}", ["Release it\n\n(Rohit's default device is his phone, adb -s x: use it)"])
        self.assertEqual([g["text"] for g in prompts.suggestions(self.runs, file=self.f)], ["Release it"])

    def test_a_ledger_whose_chat_is_gone_is_left_out(self):  # (39 of them on his Mac, from deleted test chats)
        for i in range(3):
            ledger(self.runs, f"g{i}", "Create calc.py with add(a, b)", record=False)
        self.assertEqual(prompts.suggestions(self.runs, file=self.f), [])

    def test_one_chat_counts_once(self):
        ledger(self.runs, "c1", "Install it and check", ["Install it and check", "install it and check"])
        self.assertEqual(prompts.suggestions(self.runs, file=self.f), [])

    def test_the_payload_has_both(self):
        d = prompts.payload(self.runs, self.f)
        self.assertEqual(set(d), {"prompts", "suggestions"})


class Page(unittest.TestCase):
    def test_the_menu_lists_prompts_after_commands(self):  # P3
        self.assertIn('return [...promptsFor(w), ...(w ? [] : PROMPTS.sugg.map(s => ({s}))),\n            ...COMMANDS.filter(', PAGE)
        self.assertIn('<div class="slh">Commands</div>', PAGE)
        self.assertIn('<div class="slh">You often type</div>', PAGE)
        self.assertIn('<div class="slh">Your prompts</div>', PAGE)

    def test_the_save_row_and_its_name_ask(self):  # P1
        self.assertIn("Save what's in the box as a prompt", PAGE)
        self.assertIn('const e = v.match(/(^|\\s)\\/([a-z0-9-]*)$/i);', PAGE)  # a / after his text
        self.assertIn('id="slname"', PAGE)
        self.assertIn('post("/api/prompts", {action: "save", name, text: was.text})', PAGE)

    def test_picking_a_prompt_fills_the_box_never_sends(self):  # P4
        a = PAGE.index("  function put(c){\n    if (c.p)")
        body = PAGE[a:PAGE.index("\n  }\n", a)]
        self.assertIn("fill(c.p.text)", body)
        self.assertNotIn("send(", body)

    def test_slash_name_and_enter_fills_the_box(self):  # P5
        self.assertIn('const p = exact(msg.value); if (p) { e.preventDefault(); e.stopImmediatePropagation(); mode = "start"; fill(p.text); return; }', PAGE)
        self.assertIn("if (!retry && !S.atts.length && SLASH.exact(text)) { SLASH.fill(SLASH.exact(text).text); return; }", PAGE)
        self.assertLess(PAGE.index("SLASH.exact(text)) {"), PAGE.index("if (/^\\/[a-z]/i.test(text) && !S.atts.length && slash(text))"))

    def test_settings_section(self):  # P7
        self.assertIn("h += promptsSettingsHtml();", PAGE)
        for bit in ("data-spsave", "data-spdel", "data-spsugg", '"Undo"'):
            self.assertIn(bit, PAGE)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_menu_in_node(self):
        """The / menu's find() in node, with a fake box: commands, prompts, suggestions; a / after text; /name."""
        a = PAGE.index("const PROMPTS = {list: null")
        code = PAGE[a:PAGE.index("// Enter or Send while recording a voice message")]
        js = r"""
const listeners = {}; const mk = () => ({hidden: true, innerHTML: "", addEventListener(){}, contains: () => false, querySelector: () => null});
const el = mk();
const msg = {value: "", selectionStart: 0, focus(){}, setSelectionRange(){}, addEventListener(t, f){ (listeners[t] ||= []).push(f); }};
const $ = q => el, esc = s => String(s), grow = () => {}, toast = () => {}, api = async () => ({}), post = async () => ({});
const S = {chats: {efforts: ["low"], models: []}};
const document = {activeElement: null};
CODE
PROMPTS.list = [{name: "install-check", text: "Install it on my Pixel and check it yourself"}];
PROMPTS.sugg = [{text: "make it more beautiful", times: 4, name: "make-it-more"}];
const type = v => { msg.value = v; msg.selectionStart = v.length; listeners.input.forEach(f => f()); return el.innerHTML; };
const out = {};
let h = type("/"); out.slash = [h.includes("/btw"), h.includes("/install-check"), h.includes("You often type"), h.includes("make it more")];
h = type("/inst"); out.inst = [h.includes("/btw"), h.includes("/install-check")];
h = type("check the dock /"); out.end = [h.includes("Save what's in the box"), h.includes("/install-check")];
h = type("hello"); out.none = el.hidden;
out.exact = [!!SLASH.exact("/install-check"), !!SLASH.exact("/btw"), !!SLASH.exact("/nope")];
SLASH.fill("Install it on my Pixel and check it yourself"); out.filled = msg.value;
console.log(JSON.stringify(out));
""".replace("CODE", code)
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(got["slash"], [True, True, True, True])
        self.assertEqual(got["inst"], [False, True])
        self.assertEqual(got["end"], [True, True])
        self.assertTrue(got["none"])
        self.assertEqual(got["exact"], [True, False, False])
        self.assertEqual(got["filled"], "Install it on my Pixel and check it yourself")


if __name__ == "__main__":
    unittest.main()
