"""A video (or picture) he sends while Claude works shows as itself, not as ai's notes on it (2026-11-28, «So here I
have shared two video recordings»: his third video, sent mid-run, showed as "[video 1: /Users/…mp4 · 21.6 s · …" and
"[video 1 at 0.7 s]" lines in his bubble). Claude Code saves a message it takes in at a step (queue-operation,
"absorbed_mid_turn") as one text: its blocks joined, frames and pictures gone, ai's notes after everything it sent.
The "queued_command" record just before it keeps the blocks apart, pictures included.
The messages here are built the way agent.py builds them (mail_text, URGENT_NOTE, bump_note, with_pictures).
Run: .venv/bin/python -m unittest discover -s tests -v   (from the claude-agent folder)"""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import chats  # noqa: E402
import images  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
       b"\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


class Built(unittest.TestCase):
    """A temp pasted folder with videos a.mp4, b.mp4 and picture p.png; blocks() gives what client.query gets."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        (root / "videos").mkdir()
        frame = root / "f.jpg"
        frame.write_bytes(b"\xff\xd8\xff")
        for v in ("a.mp4", "b.mp4"):
            (root / "videos" / v).write_bytes(b"x")
        (root / "p.png").write_bytes(PNG)
        self.root = root
        info = {"seconds": 21.6, "width": 2448, "height": 1972, "sound": False}
        for patch in (mock.patch.object(images, "PASTED", root), mock.patch.object(images, "VIDEOS", root / "videos"),
                      mock.patch.object(images, "video_frames", return_value=(info, [(0.7, frame), (2.0, frame)]))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def video(self, name):
        return str(self.root / "videos" / name)

    @staticmethod
    def blocks(query):
        got = agent.with_pictures(query)
        if isinstance(got, str):
            return [{"type": "text", "text": got}]

        async def first():
            async for m in got:
                return m["message"]["content"]
        return asyncio.run(first())

    def taken_in(self, query, queued="before"):
        """The records Claude Code writes for a message taken in at a step: its queued record (with its blocks) before
        or after the joined text (2.1.32x mostly after), or none."""
        content = self.blocks(query)
        flat = "\n".join(b["text"] for b in content if b["type"] == "text")
        rec = {"type": "attachment", "timestamp": "2026-11-28T22:27:31Z",
               "attachment": {"type": "queued_command", "prompt": content}}
        took = {"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                "timestamp": "2026-11-28T22:27:31Z", "content": flat}
        return {"before": [rec, took], "after": [took, rec]}.get(queued, [took])

    def lines(self, query, steps=(), queued="before"):
        out = [{"type": "user", "timestamp": "2026-11-28T22:20:00Z", "message": {"role": "user", "content": "hi"}},
               {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-11-28T22:27:00Z", "content": None}]
        return out + self.taken_in(query, queued) + list(steps)

    def shown(self, query, steps=(), queued="before", kinds=("you", "video", "image"), lines=None):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text("".join(json.dumps(x) + "\n" for x in (lines or self.lines(query, steps, queued))))
            with mock.patch.object(chats, "session_file", return_value=f), mock.patch.object(chats, "PICTURES", Path(d) / "pics"):
                items = chats.transcript("s", rich=True)[0]  # (pictures written in the temp folder, never his)
                last = chats.latest_message("s")
        return [(w, t) for w, t in items if w in kinds], last


def mail(words, n=1):
    return agent.mail_text([words], numbers=[n])


class MidRunVideo(Built):
    def test_his_words_then_the_video(self):
        got, last = self.shown(mail("notice the frame drop\n[video: videos/a.mp4]"))
        self.assertEqual(got, [("you", "hi"), ("you", "notice the frame drop"), ("video", self.video("a.mp4"))])
        self.assertEqual(got[1][1].numbers, (1,))
        self.assertEqual(last["text"], "notice the frame drop")

    def test_no_note_text_left(self):
        got, _ = self.shown(mail("portrait to landscape\n[video: videos/a.mp4]"))
        self.assertFalse(any("[video" in str(t) for w, t in got))

    def test_two_videos_in_order(self):
        got, _ = self.shown(mail("both [video: videos/a.mp4] [video: videos/b.mp4]"))
        self.assertEqual(got[1:], [("you", "both"), ("video", self.video("a.mp4")), ("video", self.video("b.mp4"))])

    def test_a_video_alone(self):
        got, last = self.shown(mail("[video: videos/a.mp4]", 4))
        self.assertEqual(got[1:], [("you", "(a video)"), ("video", self.video("a.mp4"))])
        self.assertEqual(got[1][1].numbers, (4,))  # its answer still finds it
        self.assertEqual(last["text"], "(a video)")

    def test_marked_urgent(self):
        got, _ = self.shown(mail("look now [video: videos/a.mp4]") + agent.URGENT_NOTE)
        self.assertEqual(got[1:], [("you", "look now"), ("video", self.video("a.mp4"))])

    def test_with_a_glued_make_urgent_note(self):  # the bump note comes before the videos' notes (agent.py)
        bump = agent.bump_note([1], {"answers": {}, "sent": {1: "the earlier one [video: videos/b.mp4]"}})
        got, last = self.shown(mail("look now [video: videos/a.mp4]", 2) + "\n\n" + bump, kinds=("you", "video", "note"))
        self.assertEqual(got[1:3], [("you", "look now"), ("video", self.video("a.mp4"))])  # not the re-sent one's video
        self.assertNotIn(("video", self.video("b.mp4")), got)
        self.assertTrue(any(w == "note" and "urgent" in t for w, t in got))
        self.assertEqual(last["text"], "look now")

    def test_several_sent_together_one_only_a_video(self):
        got, last = self.shown(agent.mail_text(["[video: videos/a.mp4]", "words only"], numbers=[3, 4]))
        self.assertEqual(got[1], ("you", "- (a video)\n- words only"))
        self.assertEqual(got[1][1].numbers, (3, 4))
        self.assertEqual(got[2], ("video", self.video("a.mp4")))
        self.assertIn("(a video)", last["text"])

    def test_a_message_without_a_video_is_unchanged(self):
        got, _ = self.shown(mail("he wrote [video 1: in brackets] himself"))
        self.assertEqual(got[1:], [("you", "he wrote [video 1: in brackets] himself")])

    def test_no_queued_record_still_shows_the_video(self):
        got, _ = self.shown(mail("notice [video: videos/a.mp4]"), queued=None)
        self.assertEqual(got[1:], [("you", "notice"), ("video", self.video("a.mp4"))])

    def test_receipt_and_answer_come_after_his_attachments(self):
        # the page draws them in his bubble's box with his videos (app.html drawChat, S.qMedia)
        steps = [{"type": "assistant", "timestamp": "2026-11-28T22:27:40Z", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "mcp__ai__answer_rohit",
             "input": {"message": "1", "kind": "answer", "reply": "Got the third recording."}}]}},
            {"type": "user", "timestamp": "2026-11-28T22:27:41Z", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "Sent."}]}}]
        got, _ = self.shown(mail("notice [video: videos/a.mp4]"), steps, kinds=("you", "video", "note", "answer"))
        at = got.index(("video", self.video("a.mp4")))
        self.assertEqual(got[at - 1][0], "you")
        self.assertIn("answer", [w for w, _t in got[at + 1:]])
        self.assertTrue(all(w in ("note", "answer") for w, _t in got[at + 1:]), got)


class MidRunPicture(Built):
    def test_a_picture_shows(self):
        got, _ = self.shown(mail("see this [picture: p.png]"))
        self.assertEqual([w for w, _t in got[1:]], ["you", "image"])

    def test_a_picture_and_a_video(self):
        got, _ = self.shown(mail("see [picture: p.png] and [video: videos/a.mp4]"))
        self.assertEqual([w for w, _t in got[1:]], ["you", "video", "image"])
        self.assertEqual(got[2][1], self.video("a.mp4"))

    def test_its_record_written_after_the_message(self):  # Claude Code 2.1.32x mostly
        got, _ = self.shown(mail("see [picture: p.png] and [video: videos/a.mp4]"), queued="after")
        self.assertEqual([w for w, _t in got[1:]], ["you", "video", "image"])

    def test_record_after_with_receipt_and_answer(self):
        steps = [{"type": "assistant", "timestamp": "2026-11-28T22:27:40Z", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "mcp__ai__answer_rohit",
             "input": {"message": "1", "kind": "answer", "reply": "Seen."}}]}},
            {"type": "user", "timestamp": "2026-11-28T22:27:41Z", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "Sent."}]}}]
        got, _ = self.shown(mail("see this [picture: p.png]"), steps, queued="after",
                            kinds=("you", "image", "note", "answer"))
        at = [w for w, _t in got].index("image")
        self.assertEqual(got[at - 1][0], "you")
        self.assertIn("answer", [w for w, _t in got[at + 1:]])

    def test_several_waiting_then_taken_in(self):  # a task notification queued, then his message, then both taken in
        other = "<task-notification>done</task-notification>"
        notify = [{"type": "attachment", "timestamp": "2026-11-28T22:27:30Z",
                   "attachment": {"type": "queued_command", "prompt": other}}]
        his = self.taken_in(mail("see this [picture: p.png]"))
        lines = (self.lines("hi", queued=None)[:2] + notify + [his[0]]
                 + [{"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                     "timestamp": "2026-11-28T22:27:31Z", "content": other}, his[1]])
        got, _ = self.shown(None, lines=lines)
        self.assertEqual([w for w, _t in got[1:]], ["you", "image"])

    def test_a_message_typed_in_the_claude_app(self):  # no ai note, no [picture N] marks: its pictures are his
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}},
                   {"type": "text", "text": "you test also showed white icon"}]
        lines = [{"type": "user", "timestamp": "2026-11-28T22:20:00Z", "message": {"role": "user", "content": "hi"}},
                 {"type": "attachment", "timestamp": "2026-11-28T22:27:31Z",
                  "attachment": {"type": "queued_command", "prompt": content}},
                 {"type": "queue-operation", "operation": "remove", "reason": "absorbed_mid_turn",
                  "timestamp": "2026-11-28T22:27:31Z", "content": "you test also showed white icon"}]
        got, _ = self.shown(None, lines=lines)
        self.assertEqual(got[1:][0], ("you", "you test also showed white icon"))
        self.assertEqual([w for w, _t in got[1:]], ["you", "image"])

    def test_no_queued_record_no_picture_and_no_crash(self):
        got, _ = self.shown(mail("see this [picture: p.png]"), queued=None)
        self.assertEqual([w for w, _t in got[1:]], ["you"])

    def test_a_record_of_another_message_is_not_used(self):
        content = self.blocks(mail("other [picture: p.png]"))
        self.assertEqual(chats.queued_pictures(content, "something else", "[picture 1]"), [])


class Waiting(Built):
    """chats.waiting reads the enqueue line: Claude Code writes it with no text for a message sent as blocks (every
    real video message in 30 days of logs), so the page's own Sent bubble shows those; a text one is read as before."""

    def waiting(self, content):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.jsonl"
            f.write_text(json.dumps({"type": "queue-operation", "operation": "enqueue",
                                     "timestamp": "2026-11-28T22:27:00Z", "content": content}) + "\n")
            with mock.patch.object(chats, "session_file", return_value=f):
                return chats.waiting("s")

    def test_block_message_has_no_text(self):
        self.assertEqual(self.waiting(None), [])

    def test_joined_text_hides_the_notes_and_keeps_urgent(self):
        content = self.blocks(mail("look now [video: videos/a.mp4]") + agent.URGENT_NOTE)
        flat = "\n".join(b["text"] for b in content if b["type"] == "text")
        self.assertEqual([(w["text"], w["urgent"]) for w in self.waiting(flat)], [("look now", True)])

    def test_plain_text_unchanged(self):
        self.assertEqual([w["text"] for w in self.waiting(mail("just words"))], ["just words"])


if __name__ == "__main__":
    unittest.main()
