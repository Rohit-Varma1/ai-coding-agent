"""The live cost meter (webapp.spend_of) and asking first before a pricey message (2026-11-18)."""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import webapp  # noqa: E402


class Spend(unittest.TestCase):
    def test_idle_chat_on_the_plan(self):
        s = webapp.spend_of({"plan_cost": 27.6, "cost": 19.7}, {}, False, True)
        self.assertEqual((s["billing"], s["plan"], s["next"], s["warn"]), ("plan", 27.6, 19.7, True))

    def test_cheap_chat_not_warned(self):
        self.assertFalse(webapp.spend_of({"plan_cost": 3, "cost": 2.1}, {}, False, True)["warn"])
        self.assertFalse(webapp.spend_of({"total_cost": 0.5, "cost": 0.3}, {}, False, False)["warn"])

    def test_credits_line_is_lower(self):
        s = webapp.spend_of({"total_cost": 4.0, "cost": 1.2}, {}, False, False)
        self.assertEqual((s["billing"], s["credits"], s["warn"]), ("credits", 4.0, True))

    def test_running_counts_this_run_live(self):
        s = webapp.spend_of({"total_cost": 1.0, "cost": 0.2}, {"run_cost": 1.5, "context_tokens": 90000}, True, False)
        self.assertEqual((s["run"], s["credits"], s["next"], s["warn"], s["ctx_tokens"]), (1.5, 2.5, 0.0, True, 90000))


class AskFirst(unittest.TestCase):
    def fake_ai(self):
        ai = types.SimpleNamespace(DEFAULTS={"model": "m", "effort": "low", "budget": 2, "mode": "write"},
                                   models=lambda: ["m"], job_folder=lambda v: Path("/tmp"), read_job=lambda f: {},
                                   running=lambda j: False, money=lambda v: f"${v:.2f}", RUNS=Path("/tmp"),
                                   _VIEWS={"at": 0}, ALL_EFFORTS=("low",))
        ai.start = mock.Mock(return_value={"chat": "c1"})
        ai.chats = types.SimpleNamespace(load=lambda runs, chat: {}, update=lambda *a, **k: None)
        return ai

    def send(self, view, body):
        ai = self.fake_ai()
        with mock.patch.object(webapp, "_effort", return_value="low"):
            code, reply = webapp.send(ai, {"kind": "ai", "chat": "c1", "folder": "/tmp", "live": False, **view},
                                      {"text": "next step", **body})
        return code, reply, ai.start

    def test_pricey_plan_message_asks_first(self):
        code, reply, start = self.send({"billing": "plan", "cost": 19.7}, {})
        self.assertEqual(code, 409)
        self.assertIn("Pricey message", reply["msg"])
        self.assertEqual(reply["confirm"]["billing"], "plan")
        start.assert_not_called()

    def test_send_anyway_goes(self):
        code, reply, start = self.send({"billing": "plan", "cost": 19.7}, {"confirm_cost": True})
        self.assertEqual(code, 200)
        start.assert_called_once()

    def test_cheap_message_just_goes(self):
        code, _, start = self.send({"billing": "credits", "cost": 0.4}, {})
        self.assertEqual(code, 200)
        start.assert_called_once()

    def test_credits_line(self):
        self.assertEqual(self.send({"billing": "credits", "cost": 1.3}, {})[0], 409)


if __name__ == "__main__":
    unittest.main()



class SendAnywaySendsTheWarnedMessage(unittest.TestCase):
    """2026-11-21: a card's answer had left the box, so Send anyway said "Type something first"."""

    def test_the_page_keeps_the_message_for_send_anyway(self):
        page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
        self.assertIn("S.costRetry = {chat: entry.chat, text, pictures, mode}; askCost(d)", page)
        self.assertIn("const retry = confirmCost ? S.costRetry : null", page)
        self.assertIn('if (t.closest("#cost-no")) { S.costRetry = null;', page)
