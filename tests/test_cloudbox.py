"""The ☁️ chip's view of the cloud box (cloudbox.py, 2026-11-13), with a stand-in `aws` command. CASES.md "ai cloud".
Run: .venv/bin/python -m unittest tests.test_cloudbox -v"""

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cloudbox  # noqa: E402

CFG = {"cloud": {"instance": "i-x", "region": "us-east-2", "profile": "p", "page": "https://box:8443/"}}


def fake_aws(folder: Path, state="running", launch="2026-11-13T22:00:00+00:00", fail=False):
    log = folder / "calls.txt"
    reply = json.dumps({"Reservations": [{"Instances": [{"State": {"Name": state}, "InstanceType": "c7i.2xlarge",
                                                         "LaunchTime": launch}]}]})
    f = folder / "aws"
    f.write_text("#!/bin/bash\n" + f'echo "$@" >> "{log}"\n' +
                 ('echo "An error occurred (ExpiredToken)" >&2; exit 254\n' if fail else f"echo '{reply}'\n"))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return log


class Chip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = mock.patch.dict(os.environ, {"PATH": f"{self.dir}:{os.environ['PATH']}"})
        self.path.start()
        cloudbox._CACHE.update(at=0.0, value=None)

    def tearDown(self):
        self.path.stop()
        self.tmp.cleanup()

    def test_no_setting_no_chip(self):
        self.assertEqual(cloudbox.status({}), {"on": False})
        self.assertEqual(cloudbox.status({"cloud": {"instance": "i-x"}}), {"on": False})  # no profile

    def test_running_box_and_its_session_cost(self):
        fake_aws(self.dir)
        with mock.patch.object(cloudbox.time, "time", return_value=1794614400.0):  # 2h after 22:00 UTC
            d = cloudbox.status(CFG)
        self.assertEqual((d["state"], d["up_seconds"], d["session_cost"]), ("running", 7200, 0.71))
        self.assertEqual(d["page"], "https://box:8443/")

    def test_asks_aws_at_most_every_15_seconds(self):
        log = fake_aws(self.dir, state="stopped")
        for _ in range(3):
            self.assertEqual(cloudbox.status(CFG)["state"], "stopped")
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.assertIn("--profile p --region us-east-2", log.read_text())

    def test_aws_failing_is_shown_not_raised(self):
        fake_aws(self.dir, fail=True)
        d = cloudbox.status(CFG)
        self.assertEqual(d["state"], "unknown")
        self.assertIn("ExpiredToken", d["error"])

    def test_start_and_stop_only(self):
        log = fake_aws(self.dir, state="pending")
        self.assertEqual(cloudbox.act(CFG, "start")["state"], "pending")
        self.assertIn("ec2 start-instances --instance-ids i-x", log.read_text())
        with self.assertRaises(ValueError):
            cloudbox.act(CFG, "terminate")
        self.assertNotIn("terminate", log.read_text())


if __name__ == "__main__":
    unittest.main()
