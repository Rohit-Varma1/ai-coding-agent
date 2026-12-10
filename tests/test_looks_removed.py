"""ai's own looks (Poster in four colours, and Blueprint, Clay and Editorial before them) are gone from the theme
panel: Rohit, 2026-11-13, "lets remove 4 AI looks they are useless". The window's own look and the Ghostty themes stay."""
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class NoLooks(unittest.TestCase):
    def test_nothing_of_them_is_left(self):
        for word in ("LOOKS", "lookOf", "html.th", "th-poster", "ai looks", "set by this look"):
            self.assertNotIn(word, PAGE, word)

    def test_a_device_that_had_one_picked_goes_to_ais_own(self):
        # the choice is kept per device as "look:poster-navy" and the like
        self.assertIn('if (String(chosen).startsWith("look:")) chosen = "ai";', PAGE)

    def test_the_panel_still_lists_the_window_and_the_themes(self):
        self.assertIn('`<h4>Window</h4>` + row("ai", "ai", swatch(null), "default") +', PAGE)
        self.assertIn('`<h4>Your Ghostty themes</h4>`', PAGE)


class FineSliders(unittest.TestCase):
    """Rohit, 2026-11-13: "brightness is just 5 increments... can we do 1 2 3 4 5... fine tuning"."""

    def test_brightness_text_and_readability_move_in_ones(self):
        self.assertIn('id="bright" min="0" max="80" step="1"', PAGE)
        self.assertIn('id="white" min="0" max="100" step="1"', PAGE)
        self.assertIn('id="readable" min="0" max="100" step="1"', PAGE)
        self.assertNotIn('step="5"', PAGE)


if __name__ == "__main__":
    unittest.main()
