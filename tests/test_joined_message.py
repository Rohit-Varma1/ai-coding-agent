"""Several waiting things taken in as one message never show ai's notes as his words (Rohit, 2026-11-29: "am I supposed
to see these messages, sent while you were working?", his "Ahh ok gotcha thanks" drawn under ai's whole mid-run note,
its [#6], the urgent note and the "stopped your current step" note). Claude Code (and ChatGPT's runner) takes
everything queued at once, his messages, ai's notes, a teammate's take or answer, another chat's note, and saves it as
ONE message, a line break between them. chats.split_parts cuts it where each of ai's own items starts and transcript()
reads each part as if it had come alone. Every message here is built by ai's own code (agent.mail_text, bump_note,
team.take_note, asked_note, peers.with_lead, ledger). CASES.md, "The page: several waiting things in one message".
Run: .venv/bin/python -m unittest tests.test_joined_message -v   (from the claude-agent folder)"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import ledger  # noqa: E402
import peers  # noqa: E402
import team  # noqa: E402

T = "2026-11-29T18:24:22.007Z"


def mail(words, n):
    return agent.mail_text([words], numbers=[n])


def bump(n, words):
    return agent.bump_note([n], {"sent": {n: words}, "answers": {}})


def user(content, t=T, **kw):
    return {"type": "user", "timestamp": t, "uuid": kw.pop("uuid", "u-" + t), "parentUuid": "p",
            "message": {"role": "user", "content": content}, **kw}


def answer(n, reply, t="2026-11-29T18:25:00Z"):  # Claude's answer_rohit to message n
    return [{"type": "assistant", "timestamp": t, "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": f"a{n}", "name": "mcp__ai__answer_rohit", "input": {"message": f"#{n}", "kind": "answer", "reply": reply}}]}},
            user([{"type": "tool_result", "tool_use_id": f"a{n}", "content": "Sent to Rohit."}], t)]


def read(records):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in records))
        with mock.patch.object(chats, "session_file", return_value=f), mock.patch.object(chats, "PICTURES", Path(d) / "pics"):
            return chats.transcript("s", 100000, rich=True)[0], chats.latest_message("s")  # (pictures: never his folder)


NOTES = ("(Sent while you were working", "(From ai", "(This message stopped", "your teammate in this chat", "[#",
         "answer_rohit", "(Before you finish")


class HisCase(unittest.TestCase):
    """His own chat, 2026-11-29 18:24:22: ChatGPT's take, his message #6 and his Make urgent, joined by Claude Code."""

    def setUp(self):
        words = "Ahh ok gotcha thanks"
        joined = "\n".join([team.take_note("chatgpt", "The mirror drops the long press."), mail(words, 6), bump(6, words)])
        self.items, self.last = read([user("first message"), user(joined)] + answer(6, "👍 still on it"))

    def kinds(self):
        return [(w, str(t)[:40]) for w, t in self.items]

    def test_the_take_card_then_his_words_then_the_urgent_note(self):
        self.assertEqual([w for w, _ in self.items], ["you", "partner", "you", "note", "answer"])
        self.assertEqual(json.loads(self.items[1][1])["kind"], "take")
        self.assertEqual(self.items[2][1], "Ahh ok gotcha thanks")
        self.assertEqual(self.items[3][1], "⚡ You marked #6 urgent: its step was stopped")

    def test_no_note_in_any_bubble_of_his(self):
        for w, t in self.items:
            if w == "you":
                self.assertFalse(any(n in str(t) for n in NOTES), t)

    def test_its_answer_finds_it(self):
        self.assertEqual(self.items[2][1].numbers, (6,))
        self.assertEqual(json.loads(self.items[4][1])["q"], "Ahh ok gotcha thanks")

    def test_edit_gets_his_words(self):
        self.assertEqual(self.last, {"kind": "mid", "text": "Ahh ok gotcha thanks"})


class OtherJoins(unittest.TestCase):
    def test_his_words_then_a_mid_run_message(self):  # (2026-11-17, "Feel free to test" then [#4] "Can yt music…")
        items, last = read([user("Feel free to test\n" + mail("Can yt music also show", 4))] + answer(4, "Yes"))
        self.assertEqual([(w, str(t)) for w, t in items[:2]], [("you", "Feel free to test"), ("you", "Can yt music also show")])
        self.assertEqual(items[1][1].numbers, (4,))
        self.assertEqual(last["text"], "Can yt music also show")

    def test_two_mid_run_messages(self):
        items, _ = read([user("go\n" + mail("one", 2) + "\n" + mail("two", 3))])
        self.assertEqual([str(t) for w, t in items if w == "you"], ["go", "one", "two"])

    def test_his_words_then_a_teammates_answer_to_his_question(self):  # (ChatGPT lead, "@claude where is your feedback")
        note = team.asked_note("Rohit", "claude", "where is your feedback", "Nothing to check yet.", mid=True)
        items, last = read([user("@claude where is your feedback\n\n" + note)])
        self.assertEqual([w for w, _ in items], ["you", "partner"])
        self.assertEqual(items[0][1], "@claude where is your feedback")
        self.assertEqual(json.loads(items[1][1]), {"engine": "claude", "kind": "answer", "text": "Nothing to check yet."})
        self.assertEqual(last, {"kind": "mid", "text": "@claude where is your feedback"})

    def test_after_a_compaction_the_ledger_another_chats_note_and_his_message(self):
        led = (ledger.HEAD + ", kept by ai outside the conversation. Read it before your next step:\n\nGOAL (his first "
               "message in this chat):\nfix the pill\n\n" + ledger.TAIL)
        lead = peers.with_lead("Go, phone is yours", [{"from": "Native recents", "text": "Got your note.", "ack": True}],
                               Path("/tmp"))
        items, last = read([user(led + "\n\n" + lead)])
        self.assertEqual([w for w, _ in items], ["note", "peer", "you"])
        self.assertEqual(items[2][1], "Go, phone is yours")
        self.assertEqual(json.loads(items[1][1])["text"], "Got your note.")
        # Edit sends a correction after it: rewinding and resending only his words would drop the other chat's note
        self.assertEqual(last, {"kind": "mid", "text": "Go, phone is yours"})

    def test_edit_never_offers_ais_wake_up_note(self):  # (2026-11-22 test chat: «Logo maker» replied after the notes)
        woke = "(From ai, not from Rohit: «Logo maker» replied to the message you stopped to wait for; carry on.)"
        lead = peers.with_lead(woke, [{"from": "Logo maker", "text": "Got it.", "ack": True}], Path("/tmp"))
        items, last = read([user("make logo.txt", uuid="u1"), user(lead, t="2026-11-29T18:30:00Z")])
        self.assertEqual(last["text"], "make logo.txt")
        self.assertFalse(any(w == "you" and "Logo maker" in str(t) for w, t in items))

    def test_edit_skips_a_take_that_came_alone(self):  # (the review: Edit said "isn't your latest" after it)
        items, last = read([user("fix the pill", uuid="u1"), user(team.take_note("chatgpt", "A take."), t="2026-11-29T18:30:00Z")])
        self.assertEqual(last, {"kind": "prompt", "text": "fix the pill", "uuid": "u1", "parent": "p"})

    def test_a_late_message_then_ais_offer_note(self):  # (the review: a turn-end note after his message)
        joined = agent.mail_text(["late one"], agent.LATE_NOTE) + "\n" + agent.OFFER_NOTE
        items, last = read([user(joined)])
        self.assertEqual([(w, str(t)) for w, t in items if w == "you"], [("you", "late one")])
        self.assertEqual(last["text"], "late one")

    def test_his_words_pasting_an_old_ai_line_are_not_cut(self):  # (2026-11-28, his Claude app chat: the xhigh review)
        said = "i sent them message..\n\n(Sent while you were working.) is this u bro python3.14 asked so many permissions"
        items, last = read([user(said, uuid="u1")])
        self.assertEqual(items, [("you", said)])
        self.assertEqual(last["kind"], "prompt")

    def test_edit_never_rewinds_past_a_review_that_carried_his_words(self):  # (the xhigh review)
        for item in (team.take_note("chatgpt", "A take."),):
            items, last = read([user(item + "\n\nyes do the long press first", uuid="u1")])
            self.assertEqual(last, {"kind": "mid", "text": "yes do the long press first"})

    def test_a_message_of_one_is_read_as_before(self):
        items, last = read([user("just this, with (brackets) and a\n(new line in brackets)", uuid="u1")])
        self.assertEqual(items, [("you", "just this, with (brackets) and a\n(new line in brackets)")])
        self.assertEqual(last["kind"], "prompt")  # rewound as before
        self.assertEqual(last["uuid"], "u1")

    def test_his_own_words_quoting_ai_are_not_cut(self):  # only at a line start, and only ai's item heads
        said = "why does it say (Sent while you were working. ...) in my bubble?"
        items, _ = read([user(said)])
        self.assertEqual(items, [("you", said)])


class OldFormats(unittest.TestCase):
    def test_the_old_workers_note_is_not_his(self):  # (before 2026-11-22)
        note = ("(From ai: your workers were not stopped with your step. Still working or finished meanwhile: gpt: "
                "Build five looks. Answer Rohit first, then collect their reports with give_task and waiting: true "
                "(nothing else). Don't give those pieces out again: that work is not lost.)")
        items, _ = read([user("lets also make sure they move\n\n" + note)])
        self.assertEqual(items, [("you", "lets also make sure they move")])

    def test_the_old_ask_answer_is_a_card(self):  # (2026-11-17)
        old = ("(From ChatGPT, your teammate in this chat, who answered the same question on its own: “ur turn”)\n"
               "(Their answer:)\nTap Let ChatGPT take over.\n\n(From ai: Rohit asked your teammate directly. Take the "
               "answer into account; tell Rohit in a line or two whether you agree.)")
        items, _ = read([user(old)])
        self.assertEqual(items, [("partner", json.dumps({"engine": "chatgpt", "kind": "answer",
                                                         "text": "Tap Let ChatGPT take over."}))])


class Media(unittest.TestCase):
    PIC = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}

    def test_a_picture_stays_with_his_words_and_keeps_its_place(self):
        joined = "look at this\n[picture 1]\n" + mail("and this one", 3)
        items, _ = read([user([{"type": "text", "text": joined}, self.PIC])])
        self.assertEqual([w for w, _ in items], ["you", "image", "you"])
        self.assertEqual(Path(items[1][1]).stem.split("-")[-1], "1")  # block 1, as before the split
        self.assertEqual(str(items[2][1]), "and this one")

    def test_two_messages_each_with_its_picture(self):  # (2026-11-22: #3's screenshot showed in #2's box)
        a = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUFB"}}
        b = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QkJC"}}
        blocks = [a, {"type": "text", "text": mail("one\n[picture 1]", 2)}, b,
                  {"type": "text", "text": mail("two\n[picture 1]", 3)}, {"type": "text", "text": mail("three", 4)},
                  {"type": "text", "text": bump(4, "three")}]
        items, _ = read([user(blocks)])
        self.assertEqual([w for w, _ in items], ["you", "image", "you", "image", "you", "note"])
        self.assertEqual([Path(t).stem.split("-")[-1] for w, t in items if w == "image"], ["0", "2"])  # keys as before
        self.assertEqual([str(t) for w, t in items if w == "you"], ["one\n[picture 1]", "two\n[picture 1]", "three"])

    def test_a_video_stays_a_video_under_his_words(self):  # (2026-11-17, another chat's note, then his video)
        lead = peers.with_lead("shared real video [video 1]", [{"from": "Liquid", "text": "FYI main moved.", "ack": True}],
                               Path("/tmp"))
        blocks = [{"type": "text", "text": lead},
                  {"type": "text", "text": "[video 1: /tmp/v.mp4 · 11.2 s · 100×100 · 2 frames below, spread over the clip]"},
                  {"type": "text", "text": "[video 1 at 0.3 s]"}, self.PIC, {"type": "text", "text": "[video 1 at 1.1 s]"}, self.PIC]
        items, _ = read([user(blocks)])
        self.assertEqual([w for w, _ in items], ["peer", "you", "video"])
        self.assertEqual(items[2][1], "/tmp/v.mp4")


class Quotes(unittest.TestCase):
    """ai's own text that quotes earlier words is one item: nothing inside the quote becomes a card of its own."""

    def test_a_takeover_brief_stays_one_card(self):  # (2026-11-25, «Native recents empty-tap delay» taken over by Gemini)
        quoted = ("Rohit: what useless work\n\n@gemini take it over\n\n" +
                  team.asked_note("Rohit", "gemini", "take it over", "I'll keep the closing animation.", mid=True) +
                  "\n\nChatGPT (lead): Gemini is taking over both Pixel fixes.")
        brief = ("Take over this work. Rohit was working in the chat «Native recents» with ChatGPT leading and you "
                 "(Gemini) checking. The conversation so far, latest last:\n\n" + quoted)
        items, _ = read([user(brief)])
        self.assertEqual([w for w, _ in items], ["partner"])
        card = json.loads(items[0][1])
        self.assertEqual(card["kind"], "takeover")
        self.assertTrue(card["text"].endswith("Gemini is taking over both Pixel fixes."))  # whole, not cut short

    def test_the_ledger_in_ais_restart_note_is_not_cut(self):  # (revive.py: the xhigh review)
        led = (ledger.HEAD + ", kept by ai. Read it:\n\nHIS LATEST MESSAGES, word for word:\n1. hi\n" + mail("pasted", 3) +
               "\n\n" + ledger.TAIL).replace("your conversation was just compacted", "this is a restart, not a compaction")
        note = "(From ai: your last run in this chat stopped unexpectedly (its process ended). Carry on.)\n\n" + led
        self.assertEqual(chats.split_parts(note), [note])
        items, _ = read([user("go"), user(note, t="2026-11-29T18:40:00Z")])
        self.assertFalse(any(w == "you" and "pasted" in str(t) for w, t in items))

    def test_a_plan_brief_stays_whole(self):
        brief = "Build this plan. Claude and ChatGPT planned it together.\n\n(Sent while you were working. quoted)"
        self.assertEqual(chats.split_parts(brief), [brief])

    def test_the_ledger_quoting_his_words_is_not_cut_but_what_follows_it_is(self):
        led = (ledger.HEAD + ", kept by ai outside the conversation. Read it before your next step:\n\nHIS LATEST "
               "MESSAGES, word for word:\n1. hi\n(From ai: those were left for you while you waited, and are not from "
               "Rohit. His message follows.)\n2. Go\n\n" + ledger.TAIL)
        self.assertEqual(chats.split_parts(led), [led])
        self.assertEqual(len(chats.split_parts(led + "\n" + mail("after", 5))), 2)


class Bookkeeping(unittest.TestCase):
    def tasks_after(self, message, status):
        """The task list the page shows once `message` (his next one) has been read: the turn before made one task
        with TodoWrite (its result came back), left in `status`."""
        todo = [{"type": "assistant", "timestamp": "2026-11-29T18:00:00Z", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "TodoWrite", "input": {"todos": [
                {"content": "Build it", "status": status, "activeForm": "Building it"}]}}]}},
                user([{"type": "tool_result", "tool_use_id": "t1", "content": "Todos have been modified"}], "2026-11-29T18:00:01Z")]
        live = {}
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(r) + "\n" for r in [user("go", "2026-11-29T17:59:00Z")] + todo + [user(message)]))
            with mock.patch.object(chats, "session_file", return_value=f), mock.patch.object(chats, "PICTURES", Path(d) / "pics"):
                chats.transcript("s", 100000, rich=True, live=live)
        return [t["text"] for t in live.get("tasks") or []]

    def test_the_task_list_is_live(self):  # (the helper reads what it claims: a plain message, as before)
        self.assertEqual(self.tasks_after(mail("more", 2), "in_progress"), ["Building it"])
        self.assertEqual(self.tasks_after("next thing please", "completed"), [])

    def test_a_list_still_worked_on_carries_over_once_for_the_whole_message(self):
        joined = "\n".join([team.take_note("chatgpt", "A take."), mail("ok", 2), bump(2, "ok")])
        self.assertEqual(self.tasks_after(joined, "in_progress"), ["Building it"])  # a second carry-over hid it

    def test_a_finished_list_goes_when_his_words_follow_other_chats_notes(self):  # (the review, 2026-11-29)
        lead = peers.with_lead("next thing please", [{"from": "Other", "text": "FYI main moved.", "ack": True}], Path("/tmp"))
        self.assertEqual(self.tasks_after(lead, "completed"), [])

    def test_split_parts(self):
        self.assertEqual(chats.split_parts("a"), ["a"])
        self.assertEqual(chats.split_parts("a\n" + mail("b", 1)), ["a", mail("b", 1)])
        self.assertEqual(len(chats.split_parts(team.take_note("claude", "t") + "\n" + mail("b", 1))), 2)
        # a note ai writes inside one item stays with it
        self.assertEqual(len(chats.split_parts(team.take_note("claude", "t"))), 1)


if __name__ == "__main__":
    unittest.main()
