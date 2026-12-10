"""Voice in a loud room (voice_worker.margin / has_voice). 2026-11-17, Rohit: "voice is not working at all... half
words, and then when I send it, it says didn't catch any words". Since the Nov 15 phone-mic change runs the mic without
Android's noise suppression and auto-gain, his room measured -24 dB and his speech only 9-11 dB above it: every finished
part and every Send read as silence. CASES.md "Voice". Needs numpy: skipped in ai's venv; run them in the voice one:
~/.config/claude-agent/voice/venv/bin/python -m unittest tests.test_voice_noisy_room -v"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None


def worker():
    """voice_worker.py's functions without loading Whisper or reading stdin."""
    src = (ROOT / "voice_worker.py").read_text().split("\nfor line in sys.stdin")[0]
    src = src.replace('if ENGINE == "mlx":', 'if False:', 1)  # no mlx import
    old_argv = sys.argv
    sys.argv = ["voice_worker.py", "m", "faster"]
    try:
        g = {"__name__": "voice_worker_test"}
        exec(compile(src.replace("from faster_whisper import WhisperModel", "WhisperModel = None"), "voice_worker", "exec"), g)
    finally:
        sys.argv = old_argv
    return g


@unittest.skipIf(np is None, "numpy not installed")
class NoisyRoom(unittest.TestCase):
    R = 16000

    @classmethod
    def setUpClass(cls):
        cls.w = worker()
        cls.rng = np.random.default_rng(7)

    def noise(self, db, secs, wobble=0.0):
        n = self.rng.standard_normal(int(self.R * secs)).astype(np.float32)
        n *= 10 ** (db / 20) / np.sqrt((n ** 2).mean())
        if wobble:
            n *= (1 + wobble * np.sin(np.linspace(0, secs * np.pi, n.size))).astype(np.float32)
        return n

    def speech_over(self, floor_db, peak_above, secs=8):
        """Syllable-like bursts peak_above dB over a steady background (speech's shape for the level check)."""
        a = self.noise(floor_db, secs)
        for k in range(int(secs * 3)):  # three 0.15 s syllables a second
            i = int((k / 3 + 0.05) * self.R)
            a[i:i + int(0.15 * self.R)] += self.noise(floor_db + peak_above, 0.15)
        return a

    def test_his_loud_room_counts_as_speech(self):
        self.assertTrue(self.w["has_voice"](self.speech_over(-24, 10)))

    def test_a_quiet_room_still_needs_15_db(self):
        self.assertEqual(self.w["margin"](-58), 15)
        self.assertTrue(self.w["has_voice"](self.speech_over(-58, 30)))

    def test_noise_alone_is_never_speech(self):
        hv = self.w["has_voice"]
        self.assertFalse(hv(self.noise(-60, 5)))            # silence
        self.assertFalse(hv(self.noise(-24, 8)))            # a steady fan
        self.assertFalse(hv(self.noise(-24, 8, wobble=0.3)))  # road noise rising and falling
        self.assertFalse(hv(self.noise(-30, 8)))            # a loud room
        knock = self.noise(-24, 8)
        knock[3 * self.R:3 * self.R + int(0.12 * self.R)] *= 3
        self.assertFalse(hv(knock))                         # one knock

    def test_margin_shrinks_with_the_background(self):
        m = self.w["margin"]
        self.assertEqual((m(-60), m(-45), m(-30), m(-20)), (15, 15, 6, 6))


if __name__ == "__main__":
    unittest.main()
