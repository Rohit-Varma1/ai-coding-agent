"""The theme panel's Motion slider: how fast a moving theme's scene moves, kept per theme on this device. Rohit,
2026-11-16: "i want a way to control the animated or moving part... like how much they move"."""
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()


class Motion(unittest.TestCase):
    def test_slider_from_still_to_twice_as_fast_in_ones(self):
        self.assertIn('id="motion" min="0" max="200" step="1" value="100"', PAGE)
        self.assertIn('<span>Still</span><span>Faster</span>', PAGE)

    def test_kept_per_theme_and_as_made_when_never_set(self):
        self.assertIn('localStorage.setItem(KEY + "Motion", JSON.stringify(motions))', PAGE)
        self.assertIn('return typeof v === "number" && v >= 0 && v <= 2 ? v : 1;', PAGE)
        self.assertIn("GLOW.speed?.(t ? motionOf(t) : 1);", PAGE)  # every theme painted gets its own speed, ai's own 1

    def test_the_scene_clock_runs_at_the_speed_without_jumping(self):
        # the clock moves on by what has passed times the speed, and is brought up to now before the speed changes
        self.assertIn("clock += Math.min(now - ran, 60000) / 1000 * speed; ran = now;", PAGE)
        self.assertIn("if (s === speed) return; draw(performance.now(), true); speed = s;", PAGE)
        self.assertIn("gl.uniform1f(cur.ut, at ?? clock)", PAGE)
        self.assertNotIn("(now - t0) / 1000", PAGE)

    def test_still_is_not_redrawn_each_frame(self):
        self.assertIn("(document.hidden || speed === 0 || now - last < 50)", PAGE)

    def test_the_probe_looks_ahead_without_moving_the_clock(self):
        self.assertIn("draw(performance.now(), true, clock + dt);", PAGE)

    def test_off_on_still_themes_and_ais_own(self):
        self.assertIn(".tread.still .mpart input{pointer-events:none}", PAGE.replace(".tread.nowhite .wpart input,", ""))
        self.assertIn('$("#motionlab").textContent = !on ? "for moving themes"', PAGE)


if __name__ == "__main__":
    unittest.main()
