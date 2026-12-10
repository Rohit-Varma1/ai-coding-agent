"""A Claude teammate's failed call is an error, never its answer (team._claude_turn, 2026-12-02).

Found in a real run of the early review: a Claude teammate whose model didn't exist "reviewed" with Claude Code's own
words, "There's an issue with the selected model (claude-no-such-model)…", sent as an assistant message (model
"<synthetic>", error "model_not_found"), and the end-of-run review sent that to the lead as review points.
Run: .venv/bin/python -m unittest tests.test_mate_errors -v   (from the claude-agent folder)"""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import claude_agent_sdk as sdk  # noqa: E402
import team  # noqa: E402

SAID = "There's an issue with the selected model (claude-no-such-model). It may not exist or you may not have access to it."


def turn(messages, raise_after=None):
    async def fake_query(prompt=None, options=None):
        if hasattr(prompt, "__aiter__"):  # (a mailbox turn hands it a stream: read its first message)
            async for _ in prompt:
                break
        for m in messages:
            yield m
        if raise_after:
            raise raise_after
    with mock.patch.object(sdk, "query", fake_query):
        return asyncio.run(team._claude_turn(Path("/tmp"), "Review it", "claude-no-such-model", "low", None,
                                             lambda line: None, "rules"))


def init():
    return sdk.SystemMessage("init", {"session_id": "s1"})


def result(text, error):
    return sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=error, num_turns=1,
                             session_id="s1", result=text)


class AFailedCall(unittest.TestCase):
    def test_its_own_words_are_the_error_not_the_answer(self):
        got = turn([init(), sdk.AssistantMessage([sdk.TextBlock(SAID)], "<synthetic>", error="model_not_found"),
                    result(SAID, True)])
        self.assertEqual(got["text"], "")
        self.assertIn("issue with the selected model", got["error"])

    def test_same_when_the_sdk_then_raises(self):  # (the SDK raises ResultError after the result, as it did for real)
        got = turn([init(), sdk.AssistantMessage([sdk.TextBlock(SAID)], "<synthetic>", error="model_not_found"),
                    result(SAID, True)], raise_after=RuntimeError("Claude Code returned an error result: " + SAID))
        self.assertEqual(got["text"], "")
        self.assertTrue(got["error"].startswith("There's an issue with the selected model"))  # its plain words

    def test_a_rate_limit_message_too(self):
        got = turn([init(), sdk.AssistantMessage([sdk.TextBlock("API Error: rate limited")], "<synthetic>",
                                                 error="rate_limit"), result("API Error: rate limited", True)])
        self.assertEqual(got["text"], "")
        self.assertIn("rate limited", got["error"])

    def test_an_sdk_failure_with_no_words_of_its_own_is_still_said(self):
        got = turn([init()], raise_after=RuntimeError("the CLI went away"))
        self.assertEqual((got["text"], got["error"]), ("", "RuntimeError: the CLI went away"))

    def test_a_real_answer_is_still_the_answer(self):
        got = turn([init(), sdk.AssistantMessage([sdk.TextBlock("APPROVED\nIN SHORT: fine")], "claude-opus-5-5"),
                    result("APPROVED\nIN SHORT: fine", False)])
        self.assertEqual(got["text"], "APPROVED\nIN SHORT: fine")
        self.assertIsNone(got.get("error"))

    def test_too_long_still_compacts(self):  # (team._too_long reads the error as well as the text)
        self.assertTrue(team._too_long({"text": "", "error": "Prompt is too long"}))


if __name__ == "__main__":
    unittest.main()
