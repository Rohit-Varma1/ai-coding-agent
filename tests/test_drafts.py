"""The draft board (drafts.py, 2026-11-20)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import drafts  # noqa: E402


class Board(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.proj = Path(tempfile.mkdtemp())
        d = self.proj / "work" / "round3"
        d.mkdir(parents=True)
        (d / "eclipse.html").write_text("<script src='lib.js'></script>eclipse")
        (d / "lib.js").write_text("//lib")
        (d / "sculpt.png").write_bytes(b"\x89PNG")
        self.data = {"title": "Screenshot looks, round 3", "folder": "work/round3",
                     "drafts": [{"name": "Eclipse", "file": "eclipse.html", "note": "a moon passes"},
                                {"name": "Sculpt", "file": "sculpt.png"}]}

    def make(self):
        ok, text, board = drafts.make(self.runs, self.proj, "c1", self.data)
        self.assertTrue(ok, text)
        return text, board

    def test_a_board_is_made_copied_and_named_for_the_card(self):
        text, board = self.make()
        got = drafts.MADE_RE.match(text)
        self.assertEqual((got.group(2), got.group(3)), (board["id"], "2"))
        self.assertTrue((self.runs / "boards" / board["id"] / "lib.js").is_file())  # outlives the job
        self.assertEqual(drafts.file_of(self.runs, board["id"], "lib.js").read_text(), "//lib")

    def test_files_outside_the_board_are_never_served(self):
        _, board = self.make()
        self.assertIsNone(drafts.file_of(self.runs, board["id"], "../../boards/x.json"))
        self.assertIsNone(drafts.file_of(self.runs, "0" * 16, "lib.js"))

    def test_a_missing_draft_is_refused(self):
        self.data["drafts"].append({"name": "Gone", "file": "gone.html"})
        ok, text, _ = drafts.make(self.runs, self.proj, "c1", self.data)
        self.assertFalse(ok)
        self.assertIn("gone.html", text)

    def test_marks_are_saved_and_become_his_message(self):
        _, board = self.make()
        drafts.pick(self.runs, board["id"], "Eclipse", "build", "keep the glow")
        drafts.pick(self.runs, board["id"], "Sculpt", "skip")
        drafts.pick(self.runs, board["id"], "Sculpt", None, "too plain")
        b = drafts.load(self.runs, board["id"])
        self.assertEqual(b["picks"]["Sculpt"], {"verdict": "skip", "comment": "too plain"})
        msg = drafts.picks_message(b)
        self.assertIn("- Build: Eclipse (keep the glow)", msg)
        self.assertIn("- Skip: Sculpt (too plain)", msg)
        self.assertIsNone(drafts.pick(self.runs, board["id"], "Nope", "build"))

    def test_the_page_has_every_draft_sandboxed(self):
        _, board = self.make()
        html = drafts.page(board)
        self.assertIn('"Eclipse"', html)
        self.assertIn('sandbox="allow-scripts', html)
        self.assertNotIn("</script>\"", html)

    def test_every_engine_has_the_tool(self):
        root = Path(drafts.__file__).parent
        self.assertIn("drafts_tool(project, me_key, out)", (root / "agent.py").read_text())
        self.assertIn('"mcp__ai__show_drafts"', (root / "agent.py").read_text())
        import codex_agent
        self.assertIn("show_drafts", [t["name"] for t in codex_agent.tool_specs(False)])

    def test_a_board_link_on_the_plain_address_goes_to_the_https_one(self):
        # 2026-11-21: a job wrote http://100.x:47615/d/<id>; that address can't keep a sign-in, so his phone showed
        # "not signed in" for every draft
        import remote
        https = "https://mac.tail.ts.net:8443"
        with mock.patch.object(remote, "https_url", return_value=https):
            self.assertEqual(remote.board_elsewhere({}, "/d/aa2df205e776a45d", "100.64.0.13:47615"),
                             https + "/d/aa2df205e776a45d")
            self.assertIsNone(remote.board_elsewhere({}, "/d/aa2df205e776a45d", "mac.tail.ts.net:8443"))  # no loop
            self.assertIsNone(remote.board_elsewhere({}, "/api/chats", "100.64.0.13:47615"))
            self.assertIsNone(remote.board_elsewhere({}, "/d/aa2df205e776a45d/f/x.html", "100.64.0.13:47615"))
        with mock.patch.object(remote, "https_url", return_value=None):
            self.assertIsNone(remote.board_elsewhere({}, "/d/aa2df205e776a45d", "100.64.0.13:47615"))

    def test_the_job_is_given_the_full_https_link(self):
        import remote
        with mock.patch.object(remote, "https_url", return_value="https://mac.tail.ts.net:8443"):
            text, board = self.make()
        self.assertIn(f"Board ready: https://mac.tail.ts.net:8443/d/{board['id']} (board", text)
        self.assertIn("never another address", text)
        self.assertEqual(drafts.MADE_RE.match(text).group(2), board["id"])

    def test_board_files_allow_fonts_in_the_sandbox(self):
        import remote
        src = Path(remote.__file__).read_text()
        self.assertIn('self.send_header("Access-Control-Allow-Origin", "*")', src)
        self.assertIn("cors=True)", src)

    def test_old_plain_board_links_open_on_the_page_s_own_address(self):
        page = (Path(drafts.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("function ownHref(href)", page)
        self.assertEqual(page.count('href="${esc(ownHref(href))}"'), 2)  # answers and cards

    def test_on_a_phone_the_board_opens_inside_the_app_with_its_own_back_step(self):
        # 2026-11-21: the board opened as a page of the installed app, and Back closed the whole app
        page = (Path(drafts.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("openBoardView(a.href) || openPicLink(a) || SIDE.open(a.href)", page)
        self.assertIn('ai: "board"', page)
        self.assertIn("if (S.boardStep) {", page)  # popstate closes it (its full-screen draft first)
        self.assertIn('$("#bvframe")?.remove();', page)  # a fresh frame: moving a frame adds a history step
        self.assertNotIn('$("#bvframe").src =', page)

    def test_the_chat_shows_a_board_card(self):
        import chats
        src = Path(chats.__file__).read_text()
        self.assertIn('items.append(("board"', src)


if __name__ == "__main__":
    unittest.main()


class AiOwnLinksEverywhere(unittest.TestCase):
    """2026-11-21: the https board link was another site to the Mac's page ("not signed in"); on the plain address the
    card and the board's saves had no sign-in."""

    def test_the_page_rewrites_every_ai_address_and_keeps_the_sign_in(self):
        page = (Path(drafts.__file__).parent / "web" / "app.html").read_text()
        self.assertIn("/\\.ts\\.net(:8443)?$/.test(host)", page)
        self.assertIn("t = /[?]/.test(m[2]) ? \"\" : tq();", page)
        self.assertIn('<a href="/d/${esc(t.id)}${esc(tq())}"', page)
        self.assertIn("f.src = u.pathname + u.search;", page)

    def test_the_board_page_is_handed_the_sign_in(self):
        src = (Path(drafts.__file__).parent / "webapp.py").read_text()
        self.assertIn('drafts.page(board, ("t=" + _up.quote(t)) if t else "")', src)


class SealedFrame(unittest.TestCase):
    """2026-11-21: all six drafts of a keyboard-lights board said "Could not start the draft: The operation is
    insecure" (Safari) inside the board: a draft in its sealed frame has no site of its own, so the board's own
    pictures counted as another site's and WebGL refused them. Each draft page is served with drafts.SHIM first."""

    def page(self, text, name="d.html"):
        f = Path(tempfile.mkdtemp()) / name
        f.write_text(text)
        return drafts.served(f).decode()

    def test_shim_goes_first_in_the_head(self):
        out = self.page("<!doctype html><html><head><title>x</title><script>boot()</script></head></html>")
        self.assertTrue(out.startswith("<!doctype html><html><head><script>/* ai's draft board"))
        self.assertLess(out.index("ai's draft board"), out.index("boot()"))

    def test_no_head_after_the_doctype_or_at_the_start(self):
        self.assertTrue(self.page("<!DOCTYPE html><body>hi</body>").startswith("<!DOCTYPE html><script>"))
        self.assertTrue(self.page("<body>hi</body>").startswith("<script>"))

    def test_other_files_are_sent_as_they_are(self):
        self.assertEqual(self.page("const a = 1;", "draft.js"), "const a = 1;")

    def test_what_the_shim_does(self):
        self.assertIn("crossOrigin='anonymous'", drafts.SHIM)  # the board's own pictures asked for with CORS
        self.assertIn("localStorage", drafts.SHIM)  # storage falls back to memory
        self.assertIn("u.host===here", drafts.SHIM)  # only the board's own server: other sites' pictures untouched

    def test_the_server_sends_draft_pages_through_it(self):
        src = (Path(drafts.__file__).parent / "remote.py").read_text()
        self.assertIn("drafts.served(f)", src)

    def test_jobs_are_told(self):
        self.assertIn("crossOrigin='anonymous'", drafts.DESCRIPTION)
