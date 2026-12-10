"""An ai chat's end card recommends releasing (Rohit, 2026-12-07: "why is release left out of it"; ai only)."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ReleaseDefault(unittest.TestCase):
    def test_ai_rule_and_neutral_example(self):
        agents = os.path.join(ROOT, "AGENTS.md")
        if os.path.exists(agents):  # project notes: not part of the public copy
            rules = open(agents).read()
            self.assertIn("Always push and release", rules)  # ai chats read it: release is the default once verified
            self.assertIn("commit and release, not commit only", rules)
        src = open(os.path.join(ROOT, "agent.py")).read()
        start = src.index("give every answer a description")
        held = src[start:src.index("Then call ask_rohit", start)]
        for word in ("release", "Commit it", "commit the change"):  # the example chats copy names no shipping step
            self.assertNotIn(word.lower(), held.lower())
        self.assertIn("Keep the old icon", held)


if __name__ == "__main__":
    unittest.main()
