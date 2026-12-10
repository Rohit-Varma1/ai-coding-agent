"""A calmer chat list (Rohit, 2026-11-22: "how we can make it more elegant... an all view which is just time based...
we have segregation chatgpt claude gemini.. sometimes its hard to figure out... since many chats are teams"). One list by
time with each row's engines as badges, a panel per group, quieter chips and headings, the usage card with every number
kept, and older chats coming as he scrolls (it stopped at "… and 87 older").
Run: .venv/bin/python -m unittest tests.test_calm_list -v   (from the claude-agent folder)"""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ai  # noqa: E402
import webapp  # noqa: E402

PAGE = (ROOT / "web" / "app.html").read_text()
ESC = 'const esc = x => String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");\n'


def fn(name: str) -> str:
    a = PAGE.index(name)
    return PAGE[a:PAGE.index("\n}\n", a) + 3]


class TheServer(unittest.TestCase):
    """Never his real chats: building the live list writes records and starts Codex (test_recommended_effort)."""

    def views(self, n):
        return [{"chat": f"c{i:03d}", "folder": "/p/Proj", "kind": "ai", "_state": "", "engine": "claude",
                 "team": i % 2 == 0} for i in range(n)]

    def payload(self, n, **kw):
        with mock.patch.object(ai, "arranged_chats", return_value=[("Older", self.views(n))]), \
                mock.patch.object(ai, "chat_views", return_value=[]), \
                mock.patch.object(webapp, "_row", side_effect=lambda a, v, st, need, pinned, picks=None:
                                  {"id": v["chat"], "team": bool(v.get("team")), "workers": webapp._workers_n(picks, v["chat"]),
                                   "mate": webapp._mate_n(a, picks, v)}), \
                mock.patch("helpers._picks", return_value={"c000": {"n": 3}, "c001": {"n": 0}, "c002": "junk", "c004": {"n": 99}}), \
                mock.patch("helpers._default", return_value={"n": 2}), \
                mock.patch("team._picks", return_value={"c000": {"_engine": "gemini"}}), \
                mock.patch.object(webapp, "gemini_status", return_value={}), mock.patch.object(webapp, "chatgpt_status", return_value={}):
            return webapp.chats_payload(ai, **kw)

    def test_older_chats_come_forty_more_at_a_time(self):
        g = self.payload(130)["groups"][0]
        self.assertEqual((len(g["chats"]), g["more"]), (40, 90))
        g = self.payload(130, limit=80)["groups"][0]
        self.assertEqual((len(g["chats"]), g["more"]), (80, 50))
        g = self.payload(130, limit="junk")["groups"][0]
        self.assertEqual(len(g["chats"]), 40)
        g = self.payload(130, limit=5)["groups"][0]
        self.assertEqual(len(g["chats"]), 40)  # never fewer than before

    def test_each_row_says_team_and_workers(self):
        rows = {c["id"]: c for c in self.payload(5)["groups"][0]["chats"]}
        self.assertEqual((rows["c000"]["team"], rows["c000"]["workers"]), (True, 3))
        self.assertEqual((rows["c001"]["team"], rows["c001"]["workers"]), (False, 0))  # its own pick: none
        self.assertEqual(rows["c002"]["workers"], 2)  # a broken pick: the setting, as helpers.choice
        self.assertEqual(rows["c003"]["workers"], 2)  # no pick of its own: the setting (the medium review)
        import helpers
        self.assertEqual(rows["c004"]["workers"], helpers.MAX)  # capped as a run caps it
        self.assertEqual(rows["c000"]["mate"], "gemini")  # its own teammate, not the new-chat default
        self.assertEqual(rows["c002"]["mate"], "chatgpt")  # Team on, none kept: other(lead)
        self.assertEqual(rows["c001"]["mate"], "")  # Team off

    def test_the_real_row_carries_them(self):
        src = (ROOT / "webapp.py").read_text()
        self.assertIn('"team": bool(v.get("team")), "workers": _workers_n(picks, v["chat"]), "mate": _mate_n(ai, picks, v),', src)
        self.assertIn('"bg": _row_bg(ai, v, st)}', src)  # (a working chat's background commands, 2026-12-07)
        self.assertIn('(query.get("limit") or ["40"])[0][:6]', src)


@unittest.skipUnless(shutil.which("node"), "needs node")
class TheBadges(unittest.TestCase):
    def marks(self, c, mates=None):
        js = (ESC + 'const GPT_BADGE = `<i class="engb" title="ChatGPT"></i>`; const GEM_BADGE = `<i class="engb gem" title="Gemini"></i>`;\n'
              + f"const S = {{chats: {{mates: {json.dumps(mates or {})}}}}};\n"
              + PAGE[PAGE.index("const ENG_NAME = "):PAGE.index("function mrowHtml(c, need, pinned){")]
              + f"\nconst c = {json.dumps(c)}; process.stdout.write(JSON.stringify([engineMarks(c), engineTip(c)]));")
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)

    def test_a_plain_chat_keeps_today_s_badges(self):
        m, tip = self.marks({"engine": "claude", "project": "P"})
        self.assertEqual(m, "")  # Claude, the usual kind: no badge (ChatGPT and Gemini keep theirs, from badged)
        self.assertIn('title="Claude"', tip)

    def test_a_claude_led_team_chat_shows_both(self):
        m, tip = self.marks({"engine": "claude", "project": "P", "team": True}, {"claude": {"engine": "gemini"}})
        self.assertIn('class="engb lead cl"', m)
        self.assertIn('class="engb mate gem"', m)
        self.assertIn("Claude leads, with Gemini as its teammate", tip)

    def test_a_chatgpt_led_team_chat_adds_claude_as_teammate(self):
        m, tip = self.marks({"engine": "chatgpt", "project": "P", "team": True}, {"chatgpt": {"engine": "claude"}})
        self.assertIn('class="engb mate cl"', m)
        self.assertNotIn("lead", m)  # its own ChatGPT badge comes from badged
        self.assertIn("ChatGPT leads, with Claude as its teammate", tip)

    def test_ask_both_and_workers(self):
        m, tip = self.marks({"engine": "claude", "project": "Ask both"})
        self.assertEqual(m, '<i class="emark ask"></i>')
        self.assertIn("Ask both", tip)
        m, tip = self.marks({"engine": "claude", "project": "P", "workers": 3})
        self.assertRegex(m, r'<b class="ework"><svg [^>]*aria-hidden="true">.*</svg>3</b>')  # a people mark, then the count:
        # a bare number on the avatar read as unread messages (Rohit, 2026-11-23: "what does 2 mean here")
        self.assertIn("3 workers at once", tip)


class TheList(unittest.TestCase):
    def test_one_list_by_time(self):
        body = fn("function drawList(){")
        self.assertIn("const split = false;", body)
        self.assertIn("const asks = [];", body)
        self.assertIn('h += `<div class="mpanel${g === "Running" ? " run" : ""}">`;', body)
        self.assertIn("if (heads && last !== null) h += `</div>`;", body)
        self.assertIn(">Decisions<span>${decided.length}</span>", body)
        self.assertIn('else if (!heads && h) h = `<div class="mpanel">${h}</div>`;', body)  # a chip's or a search's rows too

    def test_the_review_points_on_the_page(self):
        self.assertIn("c.team ? (c.mate || (S.chats?.mates", PAGE)  # the chat's own teammate first
        css = PAGE[PAGE.index('<style id="calm-list">'):]
        self.assertIn(".mpanel .chat.mrow:focus-visible", css)
        self.assertIn("html.look-m .mpanel .chat.mrow", css)
        # light only for the page's own look: a named theme keeps its light words in system light mode (the high review)
        self.assertIn("html.m-calm .mpanel{background:rgba(255,255,255,.55)", css)
        self.assertNotIn("html:not(.clearwords) .mpanel{background:rgba(255,255,255", css)
        self.assertIn(".mpanel > .mgroup.mfold:focus-visible{outline-offset:-2px}", css)  # not clipped by the panel
        self.assertIn(".mpanel > .mdecs > .mdech{display:none}", css)  # one Decisions heading
        self.assertIn("Show older chats (${more} more)", fn("function drawList(){"))
        # off clear mode the headings keep their old colour, size and weight, and the open row in the page's own look
        # has no tint: smaller, fainter or tinted read below today's there (the list audit, 2026-11-23)
        self.assertIn(".mgroup{margin:16px 12px 6px}", css)
        self.assertIn(".mgroup span{color:var(--faint)}", css)
        self.assertIn("html.m-calm.look-m .mpanel .chat.mrow.on{background:linear-gradient(135deg,var(--glass3),var(--glass2))}", css)
        self.assertIn('if (!on || on.closest(".mpanel")) { sel.style.opacity = 0; return; }', fn("function moveSel(){"))  # no glass past a panel
        more = fn("async function moreChats(tapped){")
        self.assertIn("(S.listLimit || 40) >= 2000", more)
        # by itself not again while the last ask brought no more rows, until the list grows (the medium review, twice)
        self.assertIn("!tapped && S.listStuckAt != null && listRows() <= S.listStuckAt", more)
        self.assertIn("else { S.listStuckAt = before; S.listLimit = was; }", more)  # a failed ask: stuck, and the limit as it was
        self.assertTrue(more.rindex("S.listMoreAsked = false;") < more.rindex("drawList();"))  # no "Loading" left showing
        self.assertNotIn("textContent", more)  # "Loading" goes through drawList, which a failed read redraws (the review)
        # the row states win over the hairlines (a top border now) in every look
        css = PAGE[PAGE.index('<style id="calm-list">'):]
        self.assertIn(".mpanel .chat.mrow + .chat.mrow{border-top:1px solid", css)
        for state in (".on{", ":focus-visible{", ":hover{"):
            self.assertIn("html.look-m .mpanel .chat.mrow" + state[:-1], css)
        self.assertNotIn("+ .chat.mrow{box-shadow", css)

    def test_the_chips(self):
        body = fn("function drawList(){")
        self.assertIn('setHtml(chips, chip("all", "All") + chip("need", "Needs you", n.need) + chip("running", "Running", n.running) +', body)
        self.assertNotIn('chip("today", "Today", n.today) + chip("need"', body)
        self.assertIn('class="mchip mfilt micon"', fn("function filterChip(){"))

    def test_older_chats_as_he_scrolls(self):
        self.assertIn('id="mmore" data-mmore', fn("function drawList(){"))
        self.assertIn("watchMore();", fn("function drawList(){"))
        self.assertIn("S.listLimit = Math.min(2000, (S.listLimit || 40) + 40);", PAGE)
        self.assertIn('S.listLimit > 40 ? "limit=" + S.listLimit : ""', fn("async function loadChats(){"))
        self.assertIn('{root: $("#list"), rootMargin: "240px"}', PAGE)

    def test_the_rows_keep_their_engine_and_lose_the_text_tag(self):
        row = fn("function mrowHtml(c, need, pinned){")
        self.assertIn('<span class="mavw"${engineTip(c)}>${badged(avatar(c.project, "", projTap(c.project)), c)}${engineMarks(c)}</span>', row)
        self.assertNotIn('<span class="mapp mgpt"', row)

    def test_the_panels_darkness_is_one_number(self):
        css = PAGE[PAGE.index('<style id="calm-list">'):PAGE.index("</style>", PAGE.index('<style id="calm-list">'))]
        self.assertIn(":root{--mpanel:", css)
        self.assertIn("html.clearwords{--mpanel:", css)
        self.assertIn("var(--mpanel)", css)
        # clear mode's row rule outranks plain ones: the row states need its prefix too
        self.assertIn("html.clearwords.look-m .mpanel .chat.mrow:hover", css)
        self.assertIn("html.clearwords.look-m .mpanel .chat.mrow.on", css)

    def test_the_usage_card_keeps_every_number(self):
        strip = fn("function planStripHtml(d, G, known, real){")
        for bit in ("sfree c", "srow gpt", "srow gem", "apiStripHtml(d.api)", "sline"):
            self.assertIn(bit, strip)  # (only its look changed)


if __name__ == "__main__":
    unittest.main()
