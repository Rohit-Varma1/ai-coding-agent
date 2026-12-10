"""New Claude models reach the pickers by themselves (chats.refresh_claude_catalog, apply_catalog; 2026-11-10, Rohit:
Fable 5.2 "landed yesterday or so and ours doesn't show it"). Run: .venv/bin/python -m unittest discover -s tests -v"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402

LISTED = [{"id": "claude-fable-5-3", "name": "Fable 5.3", "context": 1_000_000},
          {"id": "claude-fable-5-2", "name": "Fable 5.2", "context": 1_000_000},
          {"id": "claude-opus-5-5", "name": "Opus 5.5", "context": 1_000_000},
          {"id": "claude-opus-4-8", "name": "Opus 4.8", "context": 1_000_000},
          {"id": "claude-haiku-4-5-20251001", "name": "Haiku 4.5", "context": 200_000},
          {"id": "claude-mythos-5-2", "name": "Mythos 5.2", "context": 1_000_000},
          {"id": "claude-sonnet-6", "name": "Sonnet 6", "context": 2_000_000}]


class Newest(unittest.TestCase):
    def setUp(self):
        self.names, self.ctx = dict(chats.MODEL_NAMES), dict(chats.CONTEXT_MAX)

    def tearDown(self):
        chats.MODEL_NAMES.clear(); chats.MODEL_NAMES.update(self.names)
        chats.CONTEXT_MAX.clear(); chats.CONTEXT_MAX.update(self.ctx)

    def test_newest_per_family_only_plain_ids(self):
        best = {f: m["id"] for f, m in chats.newest_claude(LISTED).items()}
        self.assertEqual(best, {"fable": "claude-fable-5-3", "opus": "claude-opus-5-5", "sonnet": "claude-sonnet-6"})

    def test_a_newer_model_takes_its_familys_place(self):
        aliases = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5",
                   "fable": "claude-fable-5-2"}
        moved = chats.apply_catalog(aliases, LISTED)
        self.assertEqual(sorted(moved), ["claude-fable-5-3", "claude-sonnet-6"])
        self.assertEqual(aliases, {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-6",
                                   "haiku": "claude-haiku-5-5", "fable": "claude-fable-5-3"})  # Haiku 4.5 never downgrades
        self.assertEqual((chats.MODEL_NAMES["claude-fable-5-3"], chats.CONTEXT_MAX["claude-sonnet-6"]), ("Fable 5.3", 2_000_000))

    def test_nothing_newer_nothing_moves(self):
        aliases = {"fable": "claude-fable-5-3"}
        self.assertEqual(chats.apply_catalog(aliases, LISTED[1:2]), [])
        self.assertEqual(aliases, {"fable": "claude-fable-5-3"})


class Refresh(unittest.TestCase):
    def run_with(self, listed, key="sk-ant-test", age=None):
        with tempfile.TemporaryDirectory() as d:
            cat, keyf = Path(d) / "runs" / "claude-models.json", Path(d) / "api-key"
            if key is not None:
                keyf.write_text(key)
            if age is not None:
                cat.parent.mkdir(parents=True)
                cat.write_text(json.dumps({"at": time.time() - age, "models": [{"id": "old"}]}))
            client = mock.Mock()
            client.models.list.return_value = iter(
                [SimpleNamespace(id=m["id"], display_name="Claude " + m["name"], max_input_tokens=m["context"]) for m in listed])
            fake = SimpleNamespace(Anthropic=mock.Mock(return_value=client))
            with mock.patch.object(chats, "catalog_file", return_value=cat), mock.patch.dict(sys.modules, {"anthropic": fake}):
                got = chats.refresh_claude_catalog(keyf)
                saved = chats.claude_catalog()
            return got, saved, fake.Anthropic

    def test_fetches_and_saves_without_the_claude_prefix(self):
        got, saved, made = self.run_with(LISTED[:2])
        self.assertEqual([m["name"] for m in got], ["Fable 5.3", "Fable 5.2"])
        self.assertEqual(saved, got)
        made.assert_called_once()

    def test_fresh_list_or_no_key_asks_nothing(self):
        got, saved, made = self.run_with(LISTED, age=60)
        self.assertIsNone(got)
        self.assertEqual(saved, [{"id": "old"}])
        made.assert_not_called()
        got, _, made = self.run_with(LISTED, key=None)
        self.assertIsNone(got)
        made.assert_not_called()

    def test_an_old_list_is_fetched_again(self):
        got, saved, _ = self.run_with(LISTED[:1], age=chats.CATALOG_MAX_AGE + 5)
        self.assertEqual([m["id"] for m in saved], ["claude-fable-5-3"])


if __name__ == "__main__":
    unittest.main()
