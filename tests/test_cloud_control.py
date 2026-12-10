"""ai cloud control (cloud/control_lambda.py, 2026-11-13): the one-tap Start page's AWS function, with stand-ins for
AWS. CASES.md "ai cloud". Run: .venv/bin/python -m unittest tests.test_cloud_control -v"""

import datetime
import importlib
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
NOW = datetime.datetime.now(datetime.timezone.utc)


class Box:
    def __init__(self, state="stopped", up_min=0, last_min=71, ended_min=30):
        self.state, self.calls = state, []
        self.launch = NOW - datetime.timedelta(minutes=up_min if state == "running" else last_min + ended_min)
        self.reason = f"User initiated ({(NOW - datetime.timedelta(minutes=ended_min)).strftime('%Y-%m-%d %H:%M:%S')} GMT)"

    def describe_instances(self, InstanceIds):
        return {"Reservations": [{"Instances": [{"State": {"Name": self.state}, "InstanceType": "c7i.2xlarge",
                                                 "LaunchTime": self.launch, "StateTransitionReason": self.reason}]}]}

    def start_instances(self, InstanceIds):
        self.calls.append("start")

    def stop_instances(self, InstanceIds):
        self.calls.append("stop")


class Costs:
    def __init__(self, fail=False):
        self.fail, self.n = fail, 0

    def get_cost_and_usage(self, TimePeriod, GroupBy, **k):
        self.n += 1
        if self.fail:
            raise RuntimeError("Cost Explorer not enabled")
        start = TimePeriod["Start"]
        group = lambda kind, amount: {"Keys": [kind], "Metrics": {"UnblendedCost": {"Amount": amount}}}
        return {"ResultsByTime": [{"TimePeriod": {"Start": start}, "Groups": [group("Usage", "1.83"), group("Credit", "-1.83")]}]}


class Store:
    """Parameter Store: what survives a Lambda's cold start."""
    def __init__(self):
        self.kept = {}

    def get_parameter(self, Name):
        if Name not in self.kept:
            raise RuntimeError("ParameterNotFound")
        return {"Parameter": {"Value": self.kept[Name]}}

    def put_parameter(self, Name, Value, **k):
        self.kept[Name] = Value


def load(box, costs, store=None):
    env = {"INSTANCE_ID": "i-x", "TOKEN": "secret", "PAGE_URL": "https://box:8443/", "CREDITS": "120"}
    store = store or Store()
    pick = lambda n, **k: box if n == "ec2" else store if n == "ssm" else costs
    with mock.patch.dict(os.environ, env), mock.patch.dict(sys.modules, {"boto3": types.SimpleNamespace(client=pick)}):
        sys.path.insert(0, str(HERE / "cloud"))
        try:
            sys.modules.pop("control_lambda", None)
            return importlib.import_module("control_lambda")
        finally:
            sys.path.remove(str(HERE / "cloud"))


def call(mod, **q):
    return mod.lambda_handler({"queryStringParameters": q}, None)


class Control(unittest.TestCase):
    def test_needs_the_secret(self):
        mod = load(Box(), Costs())
        for q in ({}, {"t": "wrong"}, {"t": "", "a": "start"}):
            self.assertEqual(call(mod, **q)["statusCode"], 403)

    def test_off_shows_the_last_session(self):
        d = json.loads(call(load(Box(), Costs()), t="secret", a="status")["body"])
        self.assertEqual(d["state"], "stopped")
        self.assertEqual(round(d["last"]["seconds"] / 60), 71)
        self.assertAlmostEqual(d["last"]["cost"], 0.42, delta=0.02)
        self.assertEqual((d["month_cost"], d["credits_left"]), (1.83, 118.17))

    def test_running_shows_this_session(self):
        d = json.loads(call(load(Box("running", up_min=120), Costs()), t="secret", a="status")["body"])
        self.assertAlmostEqual(d["session_cost"], 0.71, delta=0.02)
        self.assertIsNone(d["last"])

    def test_starts_only_a_stopped_box(self):
        box = Box()
        mod = load(box, Costs())
        call(mod, t="secret", a="start")
        box.state = "running"
        call(mod, t="secret", a="start")
        self.assertEqual(box.calls, ["start"])
        call(mod, t="secret", a="stop")
        self.assertEqual(box.calls, ["start", "stop"])

    def test_the_page_starts_nothing_by_itself_on_the_server(self):
        box = Box()
        r = call(load(box, Costs()), t="secret")  # default: the page (it asks to start from the phone)
        self.assertIn("text/html", r["headers"]["Content-Type"])
        self.assertIn('"https://box:8443/"', r["body"])
        self.assertEqual(box.calls, [])

    def test_cost_is_asked_at_most_every_six_hours_and_its_failure_is_said(self):
        costs = Costs()
        mod = load(Box(), costs)
        for _ in range(3):
            call(mod, t="secret", a="status")
        self.assertEqual(costs.n, 1)  # one call gives the month and the credits

    def test_a_cold_start_reuses_the_kept_costs(self):
        # 2026-11-13: every cold page load asked Cost Explorer again ($0.12 on the first day)
        costs, store = Costs(), Store()
        call(load(Box(), costs, store), t="secret", a="status")
        d = json.loads(call(load(Box(), costs, store), t="secret", a="status")["body"])  # a fresh Lambda
        self.assertEqual(costs.n, 1)
        self.assertEqual((d["month_cost"], d["credits_left"]), (1.83, 118.17))
        d = json.loads(call(load(Box(), Costs(fail=True)), t="secret", a="status")["body"])
        self.assertIsNone(d["month_cost"])
        self.assertIn("not enabled", d["cost_error"])

    def test_setup_script_carries_this_code(self):
        script = (HERE / "cloud" / "setup-control.sh").read_text()
        self.assertIn((HERE / "cloud" / "control_lambda.py").read_text().rstrip("\n"), script)


if __name__ == "__main__":
    unittest.main()
