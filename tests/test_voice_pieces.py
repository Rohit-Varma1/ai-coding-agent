"""Voice on a machine without Apple silicon (the ai cloud box, Rohit 2026-11-14: "it's little bit slower compared to Mac
... I have spoken something and it's still not showing"): a small model writes the words while he speaks, turbo writes
each cut piece in the background, and the final words are turbo's. CASES.md, "Voice on the cloud box".
The workers are stand-ins; the piece bookkeeping is real.
Run: .venv/bin/python -m unittest tests.test_voice_pieces -v   (from the claude-agent folder)"""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import voice  # noqa: E402


class Pieces(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "abcdef1234.webm"
        self.path.write_bytes(b"x")
        self.calls = []
        self.slow = threading.Event()
        self.slow.set()
        voice._PIECES.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def fake_ask(self, payload, timeout, role="final"):
        self.calls.append((role, dict(payload)))
        if payload.get("live"):  # the small model: a cut at the next 8 s
            start = payload["from"]
            return {"text": f"small {start:g}", "cut": start + 8, "tail": "grey"}
        if payload.get("to"):  # a turbo piece
            self.slow.wait(5)
            return {"text": f"TURBO {payload['from']:g}-{payload['to']:g}"}
        return {"text": f"{'SMALL' if role == 'live' else 'TURBO'} rest from {payload['from']:g}"}

    def run_live(self, role="live", passes=2, wait=True):
        with mock.patch.object(voice, "_ask", self.fake_ask), mock.patch.object(voice, "live_role", return_value=role):
            start = 0.0
            for _ in range(passes):
                got = voice.transcribe_live(self.path, start, False)
                start = got["cut"]
            if wait:
                for _ in range(100):
                    rec = voice._PIECES.get(self.path.stem)
                    if not rec or not rec["busy"]:
                        break
                    time.sleep(0.02)
            return start

    def final(self, start, role="live", full=True):
        with mock.patch.object(voice, "_ask", self.fake_ask), mock.patch.object(voice, "live_role", return_value=role):
            return voice.transcribe_live(self.path, start, True, full=full)

    def test_live_words_come_from_the_small_model(self):
        self.run_live()
        live = [c for c in self.calls if c[1].get("live")]
        self.assertTrue(live and all(role == "live" for role, _ in live))

    def test_each_cut_piece_is_written_by_turbo(self):
        self.run_live()
        pieces = [(c[1]["from"], c[1]["to"]) for c in self.calls if c[1].get("to")]
        self.assertEqual(pieces, [(0.0, 8.0), (8.0, 16.0)])
        self.assertTrue(all(role == "final" for role, p in self.calls if p.get("to")))

    def test_the_final_words_are_turbos_for_the_whole_recording(self):
        start = self.run_live()
        got = self.final(start)
        self.assertEqual(got["full"], "TURBO 0-8 TURBO 8-16 SMALL rest from 16")  # the end by the small model: fast
        self.assertFalse(self.path.exists())  # the recording is removed at the end
        self.assertNotIn(self.path.stem, voice._PIECES)

    def test_send_never_waits_for_turbo(self):
        # 2026-11-14, "make it fast": a piece turbo is still writing, and the ones behind it, go with the rest
        self.slow.clear()  # the first piece is still being written when he stops; the second waits behind it
        start = self.run_live(wait=False)
        began = time.time()
        got = self.final(start)
        self.assertLess(time.time() - began, 1.0)  # (the stand-in turbo would hold it 5 s)
        self.assertEqual(got["full"], "SMALL rest from 0")
        self.assertNotIn((8.0, 16.0), [(c[1]["from"], c[1].get("to")) for c in self.calls])
        self.slow.set()

    def test_a_failed_piece_falls_back_to_reading_from_there(self):
        self.run_live()
        orig = self.fake_ask

        def failing(payload, timeout, role="final"):
            if payload.get("to") == 16:
                raise RuntimeError("worker stopped")
            return orig(payload, timeout, role)
        voice._PIECES.clear()
        self.calls.clear()
        with mock.patch.object(voice, "_ask", failing), mock.patch.object(voice, "live_role", return_value="live"):
            voice.transcribe_live(self.path, 0.0, False)
            voice.transcribe_live(self.path, 8.0, False)
            time.sleep(0.2)
            got = voice.transcribe_live(self.path, 16.0, True, full=True)
        self.assertEqual(got["full"], "TURBO 0-8 SMALL rest from 8")

    def test_an_old_page_gets_the_rest_as_before(self):
        start = self.run_live()
        got = self.final(start, full=False)
        self.assertNotIn("full", got)
        self.assertEqual(got["text"], "TURBO rest from 16")

    def test_the_mac_is_unchanged(self):
        # one model (MLX turbo): live passes on it, no pieces, no "full"
        start = self.run_live(role="final")
        self.assertFalse([c for c in self.calls if c[1].get("to")])
        self.assertTrue(all(role == "final" for role, _ in self.calls))
        self.assertNotIn("full", self.final(start, role="final"))

    def test_models(self):
        self.assertEqual(voice.MODEL == voice.LIVE_MODEL, voice.ENGINE == "mlx")
        if voice.ENGINE == "faster":
            self.assertEqual(voice.LIVE_MODEL, "base.en")


if __name__ == "__main__":
    unittest.main()
