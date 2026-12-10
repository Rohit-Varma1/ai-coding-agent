"""You stay where you are (Rohit, 2026-11-12: reading one chat's answer to another on his phone, the page threw him to
the bottom, for days). The page reloaded itself whenever ai's page changed, and a reload opened the chat at its end.
Now it reloads only while you're away from it, and a reload comes back on the line you were reading. The page has no
script tests, so this holds the wiring in place; the flows were run on a copy of the page at phone size."""
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


def part(start, end):
    return PAGE[PAGE.index(start):PAGE.index(end)]


class NoReloadWhileYouLook(unittest.TestCase):
    def test_a_newer_page_waits_while_the_window_is_seen_and_used(self):
        check = part("function pageCheck(ver){", "function reloadNow(){")
        self.assertIn("S.pageNew = ver;", check)
        self.assertIn("if (!document.hidden && (document.hasFocus() || Date.now() - (S.inputAt || 0) < 600000)) return;", check)
        self.assertNotIn("location.reload()", check)  # only reloadNow reloads

    def test_it_loads_as_you_put_the_app_away(self):
        self.assertIn('document.addEventListener("visibilitychange", () => { if (!document.hidden) { loadChats(); poll(false); return; }\n'
                      '  PLACE.save(); if (S.pageNew) reloadNow(); });', PAGE)

    def test_never_over_words_typed_or_a_recording_and_never_in_a_loop(self):
        now = part("function reloadNow(){", "async function loadChats(){")
        self.assertTrue(now.startswith("function reloadNow(){\n  if (!safeToReload()) return;"))
        self.assertIn("if (Date.now() - last < 30000) return;", now)
        self.assertLess(now.index("PLACE.save();"), now.index("location.reload();"))

    def test_your_last_touch_is_counted_from_when_the_page_opened(self):
        self.assertIn("S.inputAt = Date.now();\nfor (const e of [\"pointerdown\", \"touchstart\", \"wheel\", \"keydown\"])", PAGE)


class BackWhereYouWere(unittest.TestCase):
    def test_the_place_is_saved_as_the_page_goes(self):
        self.assertIn('addEventListener("pagehide", () => PLACE.save());', PAGE)
        save = part("  save(){ try {", "  // the innermost block crossing")
        self.assertIn("open: [...WORK.open]", save)  # cards and steps you'd opened
        self.assertIn("turns: S.turns", save)  # earlier messages you'd opened
        self.assertIn("talk.scrollHeight - talk.clientHeight - talk.scrollTop < 4", save)  # at the end: it follows again
        self.assertIn("url: location.pathname", save)  # never the anchor's own "path"

    def test_the_chat_opens_as_it_was(self):
        self.assertIn("S.turns = PLACE.reopen(id) || 80;", PAGE)
        self.assertIn("if (opening && PLACE.want && PLACE.restore()) requestAnimationFrame(", PAGE)
        self.assertIn("else stickSoon();", PAGE)

    def test_a_block_is_matched_by_its_kind_and_words_not_its_fade_in(self):
        self.assertIn('sig: el => el ? ((el.className || "").split(" ")[0]) + "|"', PAGE)

    def test_pictures_loading_afterwards_dont_move_it_until_you_scroll(self):
        self.assertIn("new ResizeObserver(() => { holdTalkTop(); stickToEnd(); PLACE.hold(); READ.put(); })", PAGE)
        hold = part("  hold(){", "try { const p = JSON.parse(sessionStorage.getItem(\"ai.place\")")
        self.assertIn("(S.inputAt || 0) > PLACE.holdFrom || S.stick) { PLACE.find = null; return; }", hold)

    def test_the_list_too(self):
        self.assertIn('if (PLACE.list) { $("#list").scrollTop = PLACE.list; PLACE.list = 0; }', PAGE)


if __name__ == "__main__":
    unittest.main()


class StillWhileReading(unittest.TestCase):
    """2026-11-25, Rohit: "i hate chat moving around when i am reading somethig...i thought this was fixed long back..
    still happening" (phone and Mac). Measured on a loopback copy at 412 px, scrolled up with two pictures above while a
    run redrew the chat: the live code moved the line up to 359 px; with these, under 1 px over 30 s."""

    def test_every_redraw_keeps_his_line_when_scrolled_up(self):
        self.assertIn('keep = !opening && !S.stick && !talkEl.hidden ? READ.take() : null;\n    col.innerHTML = html;', PAGE)
        self.assertIn("if (keep && keep.length) { READ.c = keep;", PAGE)
        self.assertIn("if (READ.c) { READ.put(); requestAnimationFrame(READ.put); }", PAGE)

    def test_a_changing_live_block_is_skipped_for_the_next(self):
        self.assertIn("for (const a of c) {", PAGE)
        self.assertIn("if (best < 0) continue;", PAGE)
        self.assertIn("(S.inputAt || 0) > READ.from || S.stick) { READ.c = null; return; }", PAGE)  # his own scroll ends it

    def test_the_page_never_turns_following_back_on_by_itself(self):
        self.assertIn("if (!yours) { if (S.stick) stickToEnd(); return; }", PAGE)
        self.assertNotIn("if (gap < (yours ? 4 : 80)) S.stick = true;", PAGE)
        self.assertIn("(lastYours && now - lastScroll < 120)", PAGE)  # a fling's glide is still his

    def test_anything_above_the_chat_changing_height_doesnt_move_it(self):
        # the header's activity line between steps (measured 17 px at 1280 px), the phone-queue bar, the stage strip
        self.assertIn("if (talkTop0 !== null && !S.stick && Math.abs(t - talkTop0) > 0.5) talk.scrollTop += t - talkTop0;", PAGE)
        self.assertIn("new ResizeObserver(() => { holdTalkTop(); stickToEnd(); PLACE.hold(); READ.put(); })", PAGE)
        self.assertIn("off: r.top - shift}); });  // (on screen)", PAGE)  # READ keeps screen positions, so the two agree

    def test_kept_screenshots_are_kept_by_the_browser(self):
        import remote
        src = Path(remote.__file__).read_text()
        self.assertIn('cache="private, max-age=86400, immutable" if kept else ""', src)
