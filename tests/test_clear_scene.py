"""Clear scene, the switch for moving themes (Rohit, 2026-11-13: "I see the theme clearly as well and it's mostly
legible"; Readability fogged and darkened the whole window). The page has no script tests, so this holds the wiring in
place; how it looks was checked on the page at phone size and on the Pixel."""
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class TheSwitch(unittest.TestCase):
    def test_off_unless_he_turned_it_on(self):
        self.assertIn('let clear = false;', PAGE)
        self.assertIn('clear = localStorage.getItem(KEY + "Clear") === "1";', PAGE)

    def test_two_choices_in_the_theme_panel(self):
        self.assertIn('data-clear="0">Frosted</button>', PAGE)
        self.assertIn('data-clear="1">Clear scene</button>', PAGE)
        self.assertIn('if (cw) { THEME.setClear(cw.dataset.clear === "1"); return; }', PAGE)

    def test_only_on_a_theme_that_moves(self):
        # a still theme and ai's own keep their glass: the class goes on only with a moving scene
        self.assertIn('cls.toggle("clearwords", clear && movingNow); GLOW.fine?.(clear && movingNow);', PAGE)
        self.assertIn('cls.remove("clearwords");', PAGE)
        self.assertIn('if (!t) { movingNow = false; GLOW.fine?.(false);', PAGE)


class TheScene(unittest.TestCase):
    def test_no_blur_no_dimming(self):
        self.assertIn("const r = moving && clear ? 0 : readable;", PAGE)
        self.assertIn('moving ? (clear ? "0px" : `${Math.round(2 + 26 * r)}px`) : "30px"', PAGE)
        self.assertIn("boost: t.shader ? 2.4 - 1.1 * (clear ? 0 : readable) : 1,", PAGE)

    def test_drawn_finer_within_a_limit(self):
        # with no blur over it the half-size picture showed as squares; the limit keeps a big Mac window affordable
        self.assertIn("scale = fineOn ? Math.max(.5, Math.min(1.5, Math.sqrt(1.1e6 / (innerWidth * innerHeight)))) : .5;", PAGE)


class TheWords(unittest.TestCase):
    def test_every_word_has_a_dark_edge(self):
        self.assertIn("html.clearwords body{text-shadow:", PAGE)

    def test_not_on_solid_chips_or_gradient_words(self):
        # a shadow shows through words drawn with a gradient (the running step's shine) and muddies dark-on-colour chips
        self.assertIn("html.clearwords .activity .what,html.clearwords .working .what,", PAGE)
        self.assertIn('html.clearwords .tchips button[aria-checked="true"],html.clearwords .you,', PAGE)

    def test_words_straight_on_the_scene_get_a_dark_backing(self):
        # Rohit, 2026-11-13: the dark blocks read fine; the notes, the answered card, the working line and Edit did not
        self.assertIn("html.clearwords.look-m .linknote,html.clearwords.look-m .ask.done,html.clearwords.look-m .working,"
                      "html.clearwords.look-m .yed button{background:var(--back)}", PAGE)
        self.assertIn("html.clearwords.look-m .ask.done{opacity:1}", PAGE)

    def test_a_card_about_another_chat_has_a_light_heading(self):
        self.assertIn("html.clearwords .partner.link .k{color:color-mix(in srgb,#2bb3a6 30%,#fff)}", PAGE)

    def test_the_open_button_has_no_dark_edge(self):
        # 2026-11-16: the edge smeared the button's dark words and it looked muddy
        self.assertIn("html.clearwords .ask .copen a,html.clearwords .ask .copen a small{text-shadow:none;color:#070910}", PAGE)

    def test_the_teammates_and_helpers_cards_have_the_dark_backing(self):
        # 2026-11-16: ChatGPT's card was 9% green over the scene and its words were hard to read
        self.assertIn("html.clearwords .partner{background:color-mix(in srgb,var(--claude) 12%,var(--back2))}", PAGE)
        self.assertIn("html.clearwords .partner.gpt{background:color-mix(in srgb,#10a37f 12%,var(--back2))}", PAGE)
        self.assertIn("html.clearwords .helper{background:color-mix(in srgb,#8b7cf6 12%,var(--back2))}", PAGE)
        self.assertIn("html.clearwords .partner.gpt .k{color:color-mix(in srgb,#5fd4a4 30%,#fff)}", PAGE)
        self.assertIn("html.clearwords .partner .alab,html.clearwords .partner .askq .ql{opacity:1}", PAGE)

    def test_grey_labels_go_near_white_and_times_are_not_faded(self):
        self.assertIn('"--dim": hex(moving && clear ? mixc(fg, bg, .06) : legible(fg, bg, .32, 4.5))', PAGE)
        self.assertIn('"--faint": hex(moving && clear ? mixc(fg, bg, .12) : legible(fg, bg, .52, 3))', PAGE)
        self.assertIn("html.clearwords .said{opacity:1}", PAGE)

    def test_dark_words_on_a_solid_accent_have_no_edge_and_are_near_black(self):
        # a recommended answer's dark words on the accent measured 1.4:1 with the edge behind them, 5:1 without
        self.assertIn("html.clearwords :is(.opts:not(.rows) button.rec,.mopts:not(.rows) button.rec,.bopts button.rec,"
                      ".lacts button.rec,.ask .k i,", PAGE)
        self.assertIn('.tchips button[aria-checked="true"]){color:#070910 !important}', PAGE)

    def test_a_recommended_answer_drawn_as_a_row_keeps_its_light_words(self):
        # Rohit, 2026-11-13: "Yes, commit it" was near black on its tinted row; and the mic's recording button is .rec too
        rules = [l for l in PAGE.splitlines() if l.startswith("html.clearwords :is(")]
        self.assertEqual(len(rules), 2)
        for rule in rules:
            self.assertNotIn("(button.rec", rule)
            self.assertNotIn(",button.rec", rule)

    def test_each_chat_in_the_list_has_its_own_plate(self):
        self.assertIn("html.clearwords.look-m .chat.mrow{margin-block:3px;background:", PAGE)
        self.assertIn("box-shadow:inset 0 0 0 1px var(--line2)}", PAGE)

    def test_coloured_words_are_lightened_until_they_read(self):
        self.assertIn("for (let i = 0; i < 14 && ratio(c, on) < 7; i++) c = mixc(c, [1, 1, 1], .12); return c; };", PAGE)
        self.assertIn('"--teal": hex(pop(acc))', PAGE)
        self.assertIn('"--bad": hex(pop(pal(t, 9, 1)))', PAGE)

    def test_his_own_bubble_is_darker_under_white_words(self):
        self.assertIn("mixc(mixc(acc, bg, .62), [0, 0, 0], clear ? .4 : 0)", PAGE)

    def test_readability_says_it_is_not_used(self):
        self.assertIn('"not used while Clear scene is on"', PAGE)


if __name__ == "__main__":
    unittest.main()


class CodeColours(unittest.TestCase):
    def test_a_theme_keeps_the_light_code_colours_on_a_device_in_light_mode(self):
        # the dark-on-light set is for ai's own light look only; under a (dark) theme `cd` and paths measured 3.3:1
        self.assertIn("@media (prefers-color-scheme: light){html.m-calm{--codebg:rgba(40,60,90,.07);--t-k:#1d5fc4;", PAGE)
        self.assertNotIn("@media (prefers-color-scheme: light){:root{--codebg", PAGE)

