"""Plan together (team.TOGETHER_*, 2026-11-09): both engines plan on their own, the teammate judges the lead's plan,
the lead merges them into a joint plan card. And a disagreement that outlives review round 2 goes to Rohit (team.SETTLE).
Also: chat names in messages between chats open those chats (webapp.peer_ids).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chats  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402

ASK = "The keyboard flashes the old height the first time it opens. Fix it properly."


def user(text, ts="2026-11-10T01:00:00Z"):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}


def said(text, ts="2026-11-10T01:00:05Z"):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": text}]}}


def items(lines):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.jsonl"
        f.write_text("".join(json.dumps(x) + "\n" for x in lines))
        with mock.patch.object(chats, "session_file", return_value=f):
            return [(w, t) for w, t in chats.transcript("s")[0] if w in ("you", "claude", "note", "partner")]


class Prompts(unittest.TestCase):
    def test_start_note_comes_off_his_words(self):
        start = team.TOGETHER_START.format(owner="Rohit", partner="ChatGPT") + "\n\n" + ASK
        self.assertEqual(team.TOGETHER_START_RE.sub("", start, count=1), ASK)
        self.assertIn("ChatGPT is planning now", start)
        self.assertIn("Don't call ask_teammate or ask_rohit", start)

    def test_merge_note_asks_for_the_card_and_question(self):
        note = team.together_note("chatgpt", "claude", "Rohit", "PLAN\n1. a", "1. AGREE")
        self.assertTrue(note.startswith(team.TOGETHER_HEAD.format(partner="ChatGPT") + ")"))
        self.assertIn("```jointplan", note)
        self.assertIn('"builder": "claude"', note)
        self.assertIn('"Build this joint plan?"', note)
        # the instructions are recognised whole, so the card shows none of them
        self.assertEqual(team.TOGETHER_MERGE_RE.sub("", note).strip(),
                         note.split("\n\n(From ai:")[0].strip())

    def test_missing_teammate_note(self):
        note = team.together_missing("chatgpt", "claude", "Rohit", "timed out")
        self.assertIn("didn't come back (timed out)", note)
        self.assertIn("```jointplan", note)

    def test_final_plan_after_another_round_is_a_joint_card(self):
        final = team.plan_note("chatgpt", "AGREED\n- fine", 1, 3)
        self.assertIn("```jointplan", final)
        self.assertIn('"builder": "claude"', final)
        self.assertNotIn("```jointplan", team.plan_note("chatgpt", "SUGGESTIONS\n- x", 1, 3))

    def test_settle_from_round_two(self):
        review = "CHANGES NEEDED\n- [must fix · every time · reproduced · code] a.kt:1: wrong"
        self.assertNotIn("```disagree", team.review_note("chatgpt", review, 1, 5))
        r2 = team.review_note("chatgpt", review, 2, 5)
        self.assertIn("```disagree", r2)
        self.assertIn('"Go with Claude", "Go with ChatGPT"', r2)
        self.assertTrue(r2.rstrip().endswith(")"))
        # the review card in the chat still reads the same (its points, not ai's instructions)
        card = json.loads(chats._team_items(r2, Path("/x"))[0][1])
        self.assertEqual(card["kind"], "review")
        self.assertNotIn("disagree", card["text"])


class ChatView(unittest.TestCase):
    def test_start_shows_a_note_then_his_words(self):
        got = items([user(team.TOGETHER_START.format(owner="Rohit", partner="ChatGPT") + "\n\n" + ASK)])
        self.assertEqual(got[0][0], "note")
        self.assertIn("Plan together", got[0][1])
        self.assertEqual(got[1], ("you", ASK))

    def test_teammates_plan_is_its_card_and_his_late_words_his(self):
        note = team.together_note("chatgpt", "claude", "Rohit", "PLAN\n1. Store the height", "1. AGREE\nCHOICE: x | a | b")
        got = items([user(note + "\n\nalso check the Oppo")])
        card = json.loads(got[0][1])
        self.assertEqual((got[0][0], card["kind"], card["engine"]), ("partner", "together", "chatgpt"))
        self.assertEqual(card["text"], "PLAN\n1. Store the height")
        self.assertEqual(card["check"], "1. AGREE\nCHOICE: x | a | b")
        self.assertEqual(got[1:], [("you", "also check the Oppo")])

    def test_teammate_missing_is_a_note(self):
        got = items([user(team.together_missing("chatgpt", "claude", "Rohit", "timed out"))])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "note")
        self.assertIn("ChatGPT's own plan didn't come back (timed out)", got[0][1])

    def test_old_plan_first_chats_still_read(self):
        got = items([user(team.PLAN_START.format(owner="Rohit", partner="ChatGPT") + "\n\n" + ASK)])
        self.assertIn("Plan first", got[0][1])
        self.assertEqual(got[1], ("you", ASK))


class PeerLinks(unittest.TestCase):
    def ids(self, views, items_, me="me"):
        ai = mock.Mock()
        ai.chat_views.return_value = views
        ai.job_name.side_effect = lambda v: v["name"]
        return webapp.peer_ids(ai, {"chat": me, "folder": "/p/A"}, items_)

    def test_names_in_peer_cards_and_notes(self):
        views = [{"chat": "a1", "name": "One-handed mode plan", "folder": "/p/A", "updated": 5},
                 {"chat": "b1", "name": "Keyboard", "folder": "/p/B", "updated": 9},
                 {"chat": "me", "name": "Me", "folder": "/p/A", "updated": 1}]
        got = self.ids(views, [("peer", json.dumps({"dir": "from", "name": "One-handed mode plan", "text": "hi"})),
                               ("note", "🔀 «Keyboard» started working in this project too"),
                               ("you", "«Me» is not a peer")])
        self.assertEqual(got, {"One-handed mode plan": "a1", "Keyboard": "b1"})

    def test_same_name_prefers_this_project_then_newest(self):
        views = [{"chat": "x1", "name": "Fix", "folder": "/p/B", "updated": 99},
                 {"chat": "x2", "name": "Fix", "folder": "/p/A", "updated": 1},
                 {"chat": "x3", "name": "Fix", "folder": "/p/A", "updated": 7}]
        self.assertEqual(self.ids(views, [("peer", json.dumps({"name": "Fix"}))]), {"Fix": "x3"})

    def test_waiting_messages_link_too(self):
        # 2026-11-11, Rohit: the name opened the chat only once the message was read; "should be both ways"
        ai = mock.Mock()
        ai.chat_views.return_value = [{"chat": "k1", "name": "Lantern-style keyboard key designs", "folder": "/p/A"}]
        ai.job_name.side_effect = lambda v: v["name"]
        got = webapp.peer_ids(ai, {"chat": "me", "folder": "/p/A"}, [("you", "hi")],
                              [{"from": "Lantern-style keyboard key designs", "text": "Heads-up"}])
        self.assertEqual(got, {"Lantern-style keyboard key designs": "k1"})
        page = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
        waiting = page[page.index("function peerWaitingHtml"):page.index("function chatLink")]
        self.assertIn("The other chat, ${peerLink(", waiting)
        self.assertNotIn("«${p.from", waiting)

    def test_no_peers_no_lookup(self):
        ai = mock.Mock()
        self.assertEqual(webapp.peer_ids(ai, {"chat": "me"}, [("you", "hi")]), {})
        ai.chat_views.assert_not_called()


class Handoff(unittest.TestCase):
    def setUp(self):
        self.ai = mock.Mock()
        self.ai.state_of.return_value = "done"
        self.ai.RUNS, self.ai.CONFIG, self.ai.NAME, self.ai._VIEWS = Path("/r"), {}, "Rohit", {}
        self.ai.DEFAULTS = {"model": "claude-opus-5-5", "effort": "high", "budget": 25.0, "mode": "device"}
        self.ai.models.return_value = ["claude-opus-5-5", "gpt-6-astra"]
        self.ai.efforts_for.return_value = ("low", "medium", "high", "xhigh", "max", "ultra")
        self.ai.job_name.return_value = "Keyboard flash"
        self.ai.answered_mark.return_value = "q@1"
        self.ai.start.return_value = {"chat": "new1"}
        plan = team.together_note("chatgpt", "claude", "Rohit", "PLAN\n1. Store it", "1. AGREE")
        self.ai.chats.transcript.return_value = ([("you", "fix it"), ("claude", "PLAN\n1. Cache it"),
                                                  *chats._team_items(plan, Path("/x"))], 0)

    def test_teammate_builds_in_a_new_chat_with_both_plans(self):
        view = {"chat": "c1", "kind": "ai", "engine": "claude", "folder": "/p/A", "session": "s"}
        with mock.patch.object(team, "partner_choice", return_value={"model": "gpt-6-astra", "effort": "xhigh"}):
            code, reply = webapp.handoff(self.ai, view, {"text": "The approved plan:\n1. Store it", "title": "Remember heights"})
        self.assertEqual((code, reply["go"]), (200, "new1"))
        folder, brief, follow_up, opts = self.ai.start.call_args[0]
        self.assertEqual((str(folder), follow_up, opts["model"], opts["effort"]), ("/p/A", False, "gpt-6-astra", "xhigh"))
        self.assertTrue(self.ai.start.call_args[1]["team"])
        self.assertIn("You build it; Claude checks your work", brief)
        self.assertIn("Claude's plan:\nPLAN\n1. Cache it", brief)
        self.assertIn("ChatGPT's plan:\nPLAN\n1. Store it", brief)
        updates = [c.kwargs for c in self.ai.chats.update.call_args_list]
        self.assertIn({"topic": "Build: Remember heights"}, updates)
        mine = next(u for u in updates if "handed" in u)
        self.assertEqual((mine["plan_state"], mine["answered_q"], mine["handed"]["chat"]), (None, "q@1", "new1"))

    def test_refused_while_running_or_empty(self):
        view = {"chat": "c1", "kind": "ai", "engine": "claude", "folder": "/p/A", "session": "s"}
        self.assertEqual(webapp.handoff(self.ai, view, {"text": " "})[0], 400)
        self.ai.state_of.return_value = "running"
        self.assertEqual(webapp.handoff(self.ai, view, {"text": "x"})[0], 409)
        self.ai.start.assert_not_called()


class MidStepReview(unittest.TestCase):
    def test_review_taken_in_at_a_step_is_its_card(self):
        note = team.review_note("chatgpt", "CHANGES NEEDED\n- [must fix · sometimes · read in code · code] a.kt:1: x", 1, 5)
        absorbed = {"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                    "timestamp": "2026-11-10T03:20:19Z", "content": note + "\n\nalso put it on the handle?"}
        got = items([user("hi"), said("Working on it."), absorbed])
        self.assertEqual(got[-2][0], "partner")
        self.assertEqual(json.loads(got[-2][1])["kind"], "review")
        self.assertEqual(got[-1], ("you", "also put it on the handle?"))


if __name__ == "__main__":
    unittest.main()
