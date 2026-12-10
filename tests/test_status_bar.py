"""The phone's status bar follows the page (Rohit, 2026-11-12: a near-black bar over a blue theme). The page has no
script tests, so this holds the wiring in place; the colours were measured on all themes at phone size."""
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class TheStatusBar(unittest.TestCase):
    def test_every_theme_change_sets_the_bar_after_painting(self):
        self.assertIn("function apply(){ paint(); BAR.set(); }", PAGE)
        self.assertEqual(PAGE.count("function paint(){"), 1)

    def test_the_bar_is_the_colour_under_it(self):
        self.assertIn("document.elementFromPoint(innerWidth / 2, 1)", PAGE)
        self.assertIn("const glow = GLOW.top ? GLOW.top() : null;", PAGE)
        self.assertIn(r"/saturate\(([\d.]+)\)/", PAGE)  # the glass's backdrop saturate() applied to the glow

    def test_the_glow_edge_is_read_while_drawn_and_only_when_shown(self):
        self.assertIn("gl.readPixels(0, h - rows, w, rows, gl.RGBA, gl.UNSIGNED_BYTE, px);", PAGE)
        self.assertIn('getComputedStyle(c).display !== "none" ? edgeRGB : null', PAGE)
        self.assertIn("const api = {scene, moves, top, fine, speed: setSpeed, ok: true, onRestore: null};", PAGE)

    def test_it_follows_the_moving_glow_and_the_screen(self):
        self.assertIn("setInterval(set, 1000);", PAGE)
        self.assertIn("if (hex && meta.content !== hex) meta.content = hex;", PAGE)

    def test_bar_is_made_before_the_themes_use_it(self):
        self.assertLess(PAGE.index("const BAR = (function(){"), PAGE.index("const THEME = (function(){"))


class FullScreenOnATabletSizeScreen(unittest.TestCase):
    """His Z Fold 8 unfolded (2026-11-28): Chrome paints its own grey bar there, so ai goes full screen."""

    def test_only_the_installed_app_on_a_touch_screen_600_wide_or_more(self):
        self.assertIn("const wide = () => Math.min(screen.width, screen.height) >= 600;", PAGE)
        self.assertIn('matchMedia("(hover:none)").matches', PAGE)
        self.assertIn('matchMedia("(display-mode:standalone),(display-mode:fullscreen)").matches', PAGE)
        self.assertIn("const want = () => on && able() && wide();", PAGE)

    def test_it_is_asked_on_a_tap_and_left_when_folded(self):
        self.assertIn('addEventListener("click", e => setTimeout(() => enter(e), 0));', PAGE)
        self.assertIn("function sync(){ if (!want()) leave(); draw(); }", PAGE)
        self.assertIn('addEventListener("resize", sync);', PAGE)
        # only its own full screen is left: a video he made full screen stays
        self.assertIn("if (document.fullscreenElement === root)", PAGE)

    def test_a_tap_that_opens_a_picker_is_left_alone(self):
        # asking for full screen spends the tap: + as the first tap went full screen and the picker stayed shut
        # (2026-11-28, ChatGPT's review). Asked after the page's handlers, never when the tap is already spent.
        self.assertNotIn('addEventListener("click", enter, true)', PAGE)
        self.assertIn("""if (t?.closest?.('[data-wideapp], #attach, a[href], input[type="file"], label, video, audio')) return;""", PAGE)
        self.assertIn("if (e && navigator.userActivation && !navigator.userActivation.isActive) return;", PAGE)

    def test_the_switch_is_kept_on_the_device_and_shown_only_where_it_applies(self):
        self.assertIn('localStorage.getItem(KEY) !== "0"', PAGE)  # on unless he chose Status bar
        self.assertIn("line.hidden = chips.hidden = !show;", PAGE)
        self.assertIn('<div class="tline" id="fullline" hidden>', PAGE)
        self.assertIn('const fw = t.closest("[data-wideapp]"); if (fw) { FULL.set(fw.dataset.wideapp === "1"); return; }', PAGE)

    def test_its_chips_do_not_take_the_show_all_lines_button(self):
        # data-full is the "Show all N lines" button's: the first save reused it (2026-11-28, caught before a test)
        self.assertEqual(PAGE.count('data-full="'), 1)
        self.assertNotIn('closest("[data-full]"); if (fw)', PAGE)


if __name__ == "__main__":
    unittest.main()
