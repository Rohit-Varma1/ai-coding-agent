import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import consolecredits


class ConsoleCredits(unittest.TestCase):
    def test_wallet_grant_and_failure_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            cli = state / "providers/CodexBar.app/Contents/Helpers/CodexBarCLI"
            cli.parent.mkdir(parents=True)
            usage = {"providerCost": {"currencyCode": "USD", "balance": 284.57},
                     "primary": {"resetDescription": "$180 of $200 left"}, "updatedAt": "2026-11-21T22:00:00Z"}
            row = {"provider": "claudeplatform", "usage": usage}
            cli.write_text("#!/bin/sh\necho '" + json.dumps([row]) + "'")
            cli.chmod(0o700)
            with patch.object(consolecredits.threading.Thread, "start", lambda thread: thread.run()):
                self.assertEqual(consolecredits.current(state, state), {})
                first = consolecredits.current(state, state)
                self.assertEqual(first["wallet"]["left"], 284.57)
                self.assertEqual(first["wallet"]["grant"], "$180 of $200 left")
                cli.write_text("#!/bin/sh\nexit 1")
                with patch("consolecredits.time.time", return_value=first["attempt"] + 901):
                    consolecredits.current(state, state)
                    stale = consolecredits.current(state, state)
                self.assertTrue(stale["failed"])
                self.assertEqual(stale["wallet"], first["wallet"])
            usage["providerCost"]["balance"] = 0
            self.assertEqual(consolecredits.reading([row])["left"], 0)
            del usage["providerCost"]["balance"]
            with self.assertRaises(KeyError):
                consolecredits.reading([row])
