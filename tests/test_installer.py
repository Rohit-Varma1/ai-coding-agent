"""The installer copies every module ai runs (0.3.19 nearly shipped without helpers.py, 2026-11-12: every Claude job
imports it, so an install from the zip would have failed)."""
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


class TheInstaller(unittest.TestCase):
    def test_every_module_is_copied(self):
        line = re.search(r"^for f in (.*); do$", (HERE / "install.sh").read_text(), re.M)
        self.assertIsNotNone(line, "install.sh's file list moved")
        copied = set(line.group(1).split())
        missing = sorted(p.name for p in HERE.glob("*.py") if p.name not in copied)
        self.assertEqual(missing, [], f"install.sh doesn't copy {missing}")


if __name__ == "__main__":
    unittest.main()
