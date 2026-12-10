"""A Claude chat calls ai's chat-to-chat tool by its full name (2026-11-25: «Quick Controls panel size» called the
bare message_other_chat all day, got "No such tool available" ten times and never reached another chat)."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import peers  # noqa: E402

BARE = re.compile(r"(?<!\w)message_other_chat\b")


class FullName(unittest.TestCase):
    def test_every_rule_names_claudes_tool(self):
        for text in (peers.RULE.format(name="Rohit"), peers.SHORT_RULE):
            out = agent.full_tool_names(text)
            self.assertFalse(BARE.search(out), out)
            self.assertIn("mcp__ai__message_other_chat", out)

    def test_already_full_stays_one_prefix(self):
        self.assertEqual(agent.full_tool_names("call mcp__ai__message_other_chat"), "call mcp__ai__message_other_chat")

    def test_other_words_and_non_text_untouched(self):
        self.assertEqual(agent.full_tool_names("message_other_chats and answer_rohit"),
                         "message_other_chats and answer_rohit")
        blocks = [{"type": "text", "text": "x"}]
        self.assertIs(agent.full_tool_names(blocks), blocks)

    def test_the_prompt_and_every_query_go_through_it(self):
        src = (Path(agent.__file__)).read_text()
        self.assertIn('"append": full_tool_names(extra)', src)
        self.assertIn("client.query = _named_query", src)


if __name__ == "__main__":
    unittest.main()
