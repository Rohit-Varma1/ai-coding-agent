"""Gemini's models from agy's own list, re-read hourly by the server (Rohit, 2026-11-23: "why is gemini carbon not
present in model list... just today it got included.. is it hardcoded?"). agy listed Carbon from about 16:45 that
day; ai's pickers kept the list it had saved at 09:58 and read once at the server's start."""

import json
import shutil
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agy_server  # noqa: E402
import ai  # noqa: E402
import chats  # noqa: E402

# `agy models` on his Google AI Pro plan, 2026-11-23 16:45 (the Claude and GPT-OSS rows it also lists left out)
TODAY = """Fetching available models...
gemini-4-neon-high\tGemini 4 Neon (High)
gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)
gemini-4-neon-medium\tGemini 4 Neon (Medium)
gemini-4-neon-low\tGemini 4 Neon (Low)
gemini-4-carbon-medium\tGemini 4 Carbon (Medium)
gemini-4-carbon-high\tGemini 4 Carbon (High)
gemini-4-carbon-low\tGemini 4 Carbon (Low)
gemini-4-argon-medium\tGemini 4 Argon (Medium)
gemini-4-argon-high\tGemini 4 Argon (High)
gemini-4-argon-low\tGemini 4 Argon (Low)
gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)
gemini-4-hydrogen-xhigh\tGemini 4 Hydrogen (XHigh)
gemini-4-hydrogen-medium\tGemini 4 Hydrogen (Medium)
gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)
gemini-pro-orchestrator-neon\tOrchestrator (Neon)
gemini-pro-orchestrator\tOrchestrator (Carbon)
gemini-pro-orchestrator-argon\tOrchestrator (Argon)
gemini-3.8-flash-high\tGemini 3.8 Flash (High)
gemini-3.8-flash-medium\tGemini 3.8 Flash (Medium)
gemini-3.8-flash-low\tGemini 3.8 Flash (Low)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
"""
# the same, as saved at 09:58 that morning: no Carbon
MORNING = "\n".join(ln for ln in TODAY.splitlines() if "carbon" not in ln.lower()) + "\n"


def rows(text: str) -> tuple[list, dict]:
    pairs = [ln.split("\t", 1) for ln in text.splitlines() if ln.startswith("gemini-") and "\t" in ln]
    return [s for s, _ in pairs], {s: n for s, n in pairs}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "agy-account.json"
        self.calls = self.dir / "calls"
        self.patches = [mock.patch.object(agy_server, "ACCOUNT_FILE", self.file)]
        for p in self.patches:
            p.start()
        self.saved = (chats.GEMINI_NAMES, chats.GEMINI_EFFORTS, dict(chats.MODEL_NAMES),
                      dict(chats.RECOMMENDED_EFFORT), dict(chats.CONTEXT_MAX))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        chats.GEMINI_NAMES, chats.GEMINI_EFFORTS = self.saved[0], self.saved[1]
        for live, before in zip((chats.MODEL_NAMES, chats.RECOMMENDED_EFFORT, chats.CONTEXT_MAX), self.saved[2:]):
            live.clear()
            live.update(before)

    def save(self, text: str, at: float | None = None, **extra):
        models, names = rows(text)
        self.file.write_text(json.dumps({"signed_in": True, "account": {"type": "google"}, "plan": "",
                                         "at": time.time() if at is None else at, "models": models, "names": names,
                                         **extra}))

    def fake_agy(self, out: str = "", code: int = 0) -> str:
        """A stand-in agy: prints `out`, exits with `code`, and counts its runs."""
        script = self.dir / "agy"
        body = self.dir / "out.txt"
        body.write_text(out)
        script.write_text(f"#!/bin/sh\necho x >> '{self.calls}'\ncat '{body}'\nexit {code}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        p = mock.patch.object(agy_server, "binary", return_value=str(script))
        p.start()
        self.patches.append(p)
        return str(script)

    def runs(self) -> int:
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0


class TheList(Base):
    def test_a_new_model_sits_by_the_one_agy_lists_before_it(self):
        self.save(TODAY)
        names, efforts = agy_server.catalog()
        self.assertEqual(list(names), ["gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-argon",
                                       "gemini-3.8-flash"])
        self.assertEqual(names["gemini-4-carbon"], "Gemini 4 Carbon")
        self.assertEqual(efforts["gemini-4-carbon"], ("low", "medium", "high"))  # no xhigh for Carbon
        self.assertNotIn("gemini-pro-orchestrator", names)  # orchestrators stay out, the new bare slug too

    def test_a_new_model_listed_first_goes_first(self):
        self.save("gemini-5-boron-high\tGemini 5 Boron (High)\n" + MORNING)
        self.assertEqual(list(agy_server.catalog()[0])[:2], ["gemini-5-boron", "gemini-4-neon"])

    def test_no_saved_list_is_ais_own(self):
        self.assertEqual(list(agy_server.catalog()[0]), list(agy_server.MODELS))


class TheCheck(Base):
    def test_a_failed_check_keeps_the_last_list(self):
        # before: a failed `agy models` saved no models, and the server's next start fell back to the fixed four
        self.save(TODAY, at=time.time() - 7200)
        self.fake_agy("network unreachable", code=1)
        d = agy_server.status(max_age=0)
        self.assertFalse(d["signed_in"])
        self.assertIn("gemini-4-carbon-high", d["models"])
        self.assertIn("gemini-4-carbon", agy_server.catalog()[0])
        self.assertEqual(json.loads(self.file.read_text())["models"], d["models"])

    def test_a_good_check_is_the_list_even_when_a_model_goes(self):
        self.save(TODAY, at=time.time() - 7200)
        self.fake_agy(MORNING)
        d = agy_server.status(max_age=0)
        self.assertTrue(d["signed_in"])
        self.assertNotIn("gemini-4-carbon", agy_server.catalog()[0])

    def test_a_broken_file_is_no_crash(self):
        self.file.write_text("[1, 2")
        self.fake_agy(TODAY)
        self.assertTrue(agy_server.status(max_age=0)["signed_in"])
        self.file.write_text("[1, 2]")  # valid JSON, not a dict
        self.assertTrue(agy_server.status(max_age=0)["signed_in"])

    def test_any_file_still_lets_ai_start(self):
        # the reviews: catalog() runs at every ai process's start (chats), and these stopped `import chats`
        for bad in ("[1, 2]", "null", '"x"', '{"models": [1, 2]}', '{"models": "gemini-4-neon-high"}',
                    '{"models": ["gemini-4-neon-high"], "names": ["x"]}', '{"models": [null, {"a": 1}]}'):
            with self.subTest(bad):
                self.file.write_text(bad)
                names, efforts = agy_server.catalog()
                self.assertTrue(names)
                self.assertEqual(set(names), set(efforts))
                chats.apply_gemini_catalog()
                self.assertIn("gemini-4-neon", ai.models())
        self.file.write_text('{"models": ["gemini-4-neon-high"], "names": ["x"]}')
        self.assertEqual(agy_server.catalog()[0], {"gemini-4-neon": "Gemini 4 Neon"})

    def test_a_failed_check_keeps_only_real_names(self):
        self.file.write_text(json.dumps({"at": 0, "models": ["gemini-4-carbon-high", 7, None]}))
        self.fake_agy("offline", code=1)
        self.assertEqual(agy_server.status(max_age=0)["models"], ["gemini-4-carbon-high"])

    def test_a_listing_read_as_nothing_is_said_and_the_list_stays(self):
        # (the medium review) agy answered and is signed in, but its rows didn't read: a changed format
        self.save(TODAY, at=time.time() - 7200)
        self.fake_agy("gemini-4-neon-high  Gemini 4 Neon (High)\n")
        d = agy_server.status(max_age=0)
        self.assertTrue(d["signed_in"])  # Gemini chats still start
        self.assertIn("no model rows read", d["why"])
        self.assertIn("gemini-4-carbon", agy_server.catalog()[0])


class ThePickers(Base):
    def test_the_server_offers_a_new_model_without_a_restart(self):
        self.save(MORNING)
        chats.apply_gemini_catalog()
        self.assertNotIn("gemini-4-carbon", ai.models())
        self.save(MORNING, at=time.time() - 7200)  # two hours on: Google turned Carbon on for his plan
        self.fake_agy(TODAY)
        new = agy_server.refresh_catalog()
        self.assertEqual(new, ["gemini-4-carbon"])
        self.assertEqual(self.runs(), 1)
        self.assertIn("gemini-4-carbon", ai.models())
        self.assertEqual(chats.engine_of("gemini-4-carbon"), "gemini")
        self.assertEqual(chats.MODEL_NAMES["gemini-4-carbon"], "Gemini 4 Carbon")
        self.assertEqual(ai.efforts_for("gemini-4-carbon"), ("low", "medium", "high"))
        self.assertEqual(chats.RECOMMENDED_EFFORT["gemini-4-carbon"], "high")
        self.assertEqual(chats.CONTEXT_MAX["gemini-4-carbon"], agy_server.CONTEXT)
        self.assertEqual(agy_server.effort_of("gemini-4-carbon", "max"), "high")

    def test_a_model_agy_stops_listing_leaves_the_pickers(self):
        self.save(TODAY)
        chats.apply_gemini_catalog()
        self.assertIn("gemini-4-carbon", ai.models())
        self.save(TODAY, at=time.time() - 7200)
        self.fake_agy(MORNING)
        self.assertEqual(agy_server.refresh_catalog(), [])
        self.assertNotIn("gemini-4-carbon", ai.models())
        self.assertEqual(chats.MODEL_NAMES["gemini-4-carbon"], "Gemini 4 Carbon")  # old chats still name it

    def test_within_the_hour(self):
        # the server looks every 10 minutes (remote.serve, gemini_at) and agy is asked once the list is this old
        self.assertLessEqual(agy_server.CATALOG_MAX_AGE + 600, 3600)
        self.save(TODAY, at=time.time() - agy_server.CATALOG_MAX_AGE - 1)
        self.fake_agy(TODAY)
        agy_server.refresh_catalog()
        self.assertEqual(self.runs(), 1)

    def test_a_fresh_list_isnt_asked_again(self):
        self.save(TODAY)
        self.fake_agy(TODAY)
        agy_server.refresh_catalog()
        self.assertEqual(self.runs(), 0)

    def test_a_list_a_job_saved_reaches_the_server_without_asking_agy(self):
        self.save(MORNING)
        chats.apply_gemini_catalog()
        self.save(TODAY)  # a Gemini chat's own check (ai.py, status(max_age=1800)) saved it a moment ago
        self.fake_agy(TODAY)
        self.assertEqual(agy_server.refresh_catalog(), ["gemini-4-carbon"])
        self.assertEqual(self.runs(), 0)

    def test_nothing_new_leaves_the_lists_as_they_were(self):
        self.save(TODAY)
        chats.apply_gemini_catalog()
        before = chats.GEMINI_NAMES
        self.assertEqual(chats.apply_gemini_catalog(), [])
        self.assertIs(chats.GEMINI_NAMES, before)  # not rebuilt under a page request every hour

    def test_typed_carbon(self):
        self.assertEqual(ai.model_id("carbon"), "gemini-4-carbon")


if __name__ == "__main__":
    unittest.main()
