"""Explain for the study sites (explain.py, remote.py /explain): who may call it, and what reaches Claude."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import explain  # noqa: E402


class AllowedOrigin(unittest.TestCase):
    def test_study_sites_and_local_copies(self):
        for o in ("https://rohit-aieng.pages.dev", "https://rohit-cloud.pages.dev", "https://rohit-llm.pages.dev", "https://rohit-javascript.pages.dev", "http://localhost:8788", "http://127.0.0.1:8788"):
            self.assertTrue(explain.allowed_origin(o), o)

    def test_everything_else_is_refused(self):
        for o in (None, "", "null", "https://evil.example", "https://rohit-aieng.pages.dev.evil.example",
                  "http://rohit-aieng.pages.dev", "https://x.rohit-aieng.pages.dev", "https://rohit-AIENG.pages.dev",
                  "https://rohit-aieng.pages.dev/", "http://localhost.evil.example",
                  "https://rohit-squatter-x1.pages.dev", "https://rohit-aieng-xyz.pages.dev",  # look-alike pages.dev projects
                  "http://localhost:3000", "http://127.0.0.1:4340"):  # other local dev pages
            self.assertFalse(explain.allowed_origin(o), o)


class PromptFrom(unittest.TestCase):
    def test_one_question(self):
        system, prompt = explain.prompt_from({"system": "s", "messages": [{"role": "user", "content": "Explain X."}]})
        self.assertEqual((system, prompt), ("s", "Explain X."))

    def test_follow_ups_carry_the_earlier_answers(self):
        _, prompt = explain.prompt_from({"system": "s", "messages": [
            {"role": "user", "content": "Explain X."}, {"role": "assistant", "content": "X is…"},
            {"role": "user", "content": "Simpler?"}]})
        self.assertIn("<your_earlier_answer>\nX is…", prompt)
        self.assertIn("<follow_up>\nSimpler?", prompt)
        self.assertTrue(prompt.endswith("building on your earlier answers."))

    def test_bad_requests(self):
        for body in ({}, {"system": "s"}, {"system": "s", "messages": []}, {"system": 1, "messages": [{"role": "user", "content": "x"}]},
                     {"system": "s", "messages": [{"role": "system", "content": "x"}]}, {"system": "s", "messages": [{"role": "user", "content": 5}]},
                     {"system": "s", "messages": [{"role": "user", "content": "x" * (explain.MAX_BODY + 1)}]}):
            with self.assertRaises(ValueError, msg=str(body)[:80]):
                explain.prompt_from(body)


class EffortTest(unittest.TestCase):
    def test_the_four_choices_pass_through(self):
        for e in ("low", "medium", "high", "max"):
            self.assertEqual(explain.effort_from({"effort": e}), e)

    def test_anything_else_is_balanced(self):
        for bad in (None, "", "xhigh", "MAX", 3, ["high"], {"type": "high"}):
            self.assertEqual(explain.effort_from({"effort": bad}), "medium")
        self.assertEqual(explain.effort_from({}), "medium")


if __name__ == "__main__":
    unittest.main()
