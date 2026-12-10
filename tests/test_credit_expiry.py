import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import alarmy
import consolecredits


class CreditExpiry(unittest.TestCase):
    def test_compact_card_includes_expiry_rows(self):
        page = (Path(__file__).resolve().parents[1] / "web/app.html").read_text()
        strip = page.split("function apiStripHtml(A){", 1)[1].split("function apiPlanHtml", 1)[0]
        self.assertIn("${expiryRows(b, true)}", strip)

    def test_group_and_schedule(self):
        now = datetime.datetime(2026, 11, 21, 23).timestamp()
        usage = {"primary": {"resetDescription": "$84.17 of $200.00 left · Expires Nov 24 (UTC)"},
                 "details": [{"title": "Other credit grants", "rows": [
                     {"value": f"${amount} of $200.00 left", "secondaryValue": "Expires Dec 24 (UTC)"}
                     for amount in ("100.00", "100.39", "0.00")]}]}
        groups = consolecredits.expiries(usage, now)
        self.assertEqual(groups, [{"date": "2026-11-24", "amount": 84.17}, {"date": "2026-12-24", "amount": 200.39}])
        wallet = {"expiries": groups, "at": now, "console": True}
        send = Mock(return_value={"status": "done", "message": "id:12345678-1234-1234-1234-123456789abc"})
        remove = Mock(return_value={"status": "done"})
        with tempfile.TemporaryDirectory() as directory, patch.object(alarmy, "MADE_FILE", Path(directory)/"alarms"), \
                patch.object(alarmy, "connected", return_value=True), patch("settings.load", return_value={}):
            def scan(w):
                return alarmy.reset_pass({}, {}, send, now, remove, wallet=w)
            scheduled = scan(wallet)
            self.assertEqual([datetime.datetime.fromtimestamp(d["when"]).strftime("%m-%d %H:%M") for d in scheduled],
                             ["11-22 10:00", "12-22 10:00"])
            self.assertFalse(scan(wallet))
            self.assertFalse(scan(None))
            self.assertFalse(scan(dict(wallet, at=now-8000, expiries=[])))
            remove.assert_not_called()
            scan(dict(wallet, expiries=groups[1:]))
            remove.assert_called_once()
