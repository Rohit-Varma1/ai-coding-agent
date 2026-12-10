"""A teammate sees the pictures he attached, as the lead does (Rohit, 2026-11-29: "Chatgpt couldn't see the images I
attached?": ChatGPT's own take in his Alarmy chat said "I couldn't inspect the two pictures"). Its own take, Both
review, Plan together, Plan first and the review (and second opinion) got his words with "[picture: …png]" and no
picture; only Ask both sent them. CASES.md, "Team: the teammate sees his pictures".
Run: .venv/bin/python -m unittest tests.test_teammate_pictures -v   (from the claude-agent folder)"""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ai  # noqa: E402
import images  # noqa: E402
import team  # noqa: E402

def _png(rgb=(255, 140, 0), w=8, h=8) -> bytes:  # a whole, valid PNG (images.broken passes it)
    import struct
    import zlib
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PNG = _png()
ASKED = "Bro I set dark green but doesn't look like dark green right looks very lightish"


class Pasted(unittest.TestCase):
    """A temp pasted folder holding his two pictures (and a video), and a temp runs folder for ai's state."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.pasted, self.runs, self.project = root / "pasted", root / "runs", root / "Alarmy"
        for d in (self.pasted / "videos", self.runs, self.project):
            d.mkdir(parents=True)
        for n in (0, 1):
            (self.pasted / f"20261129-133620-web{n}.png").write_bytes(PNG)
        (self.pasted / "videos" / "v.mp4").write_bytes(b"x")
        self.frames = [root / f"f{i}.jpg" for i in range(16)]
        for f in self.frames:
            f.write_bytes(b"\xff\xd8\xff")
        for p in (mock.patch.object(images, "PASTED", self.pasted), mock.patch.object(images, "VIDEOS", self.pasted / "videos"),
                  mock.patch.object(images, "video_frames", return_value=({"seconds": 8}, [(i * .5, f) for i, f in enumerate(self.frames)])),
                  mock.patch.object(ai, "RUNS", self.runs)):
            p.start()
            self.addCleanup(p.stop)
        self.task = ASKED + "\n[picture: 20261129-133620-web0.png] [picture: 20261129-133620-web1.png]"
        self.his = [self.pasted / "20261129-133620-web0.png", self.pasted / "20261129-133620-web1.png"]


class HisPictures(Pasted):
    def test_his_two_pictures_as_pictures(self):
        text, files = team.his_pictures(self.task)
        self.assertEqual(files, self.his)
        self.assertIn(ASKED + "\n[picture 1] [picture 2]", text)
        self.assertIn("The 2 pictures attached above are what Rohit sent with this message", text)
        self.assertNotIn("[picture: ", text)

    def test_none_attached_is_unchanged(self):
        self.assertEqual(team.his_pictures(ASKED), (ASKED, []))

    def test_a_picture_no_longer_there_is_said_so(self):
        text, files = team.his_pictures(ASKED + " [picture: gone.png]")
        self.assertEqual(files, [])
        self.assertIn("[a picture that is no longer there]", text)

    def test_a_video_as_four_of_its_frames(self):
        text, files = team.his_pictures("watch [video: videos/v.mp4] and [picture: 20261129-133620-web0.png]")
        self.assertEqual(files[0], self.his[0])
        self.assertEqual(len(files), 5)
        self.assertIn("[video 1: " + str(self.pasted / "videos" / "v.mp4") + ", shown as pictures 2-5]", text)
        self.assertIn("[picture 1]", text)


class Frames(Pasted):
    def frames_of(self, count):
        with mock.patch.object(images, "video_frames", return_value=({"seconds": 8}, [(i, self.frames[i]) for i in range(count)])):
            return team.his_pictures("[video: videos/v.mp4]")[1]

    def test_spread_from_first_to_last(self):  # (the reviews: 5-7 frames gave the first four, the end never)
        for count in (2, 5, 7, 15, 16):
            got = self.frames_of(count)
            self.assertEqual(got[0], self.frames[0], count)
            self.assertEqual(got[-1], self.frames[count - 1], count)
            self.assertEqual(len(got), min(4, count))
            self.assertEqual(len(set(got)), len(got))


class Copies(Pasted):
    """Each picture keeps its number on the way out: a label before it, and one that can't be sent is said so."""

    def test_aligned_with_a_hole_for_one_that_cant_go(self):
        bad = self.pasted / "cut.png"
        bad.write_bytes(PNG[:30])  # a cut-off PNG (images.broken)
        out = team._picture_copies([self.his[0], bad, self.his[1]])
        self.assertEqual(len(out), 3)
        self.assertIsNone(out[1])
        self.assertEqual([team.picture_label(out[0]), team.picture_label(out[2])], ["[picture 1]", "[picture 3]"])

    def test_the_prompt_says_which_couldnt_go_and_each_goes_labelled(self):
        bad = self.pasted / "cut.png"
        bad.write_bytes(PNG[:30])
        seen = {}

        async def fake_claude(folder, prompt, model, effort, session, say, rules, pictures=(), *a, **k):
            seen.update(prompt=prompt, labels=[team.picture_label(f) for f in pictures])
            return {"text": "ok", "session": None, "steps": [], "error": None}
        import asyncio
        with mock.patch.object(team, "_consult_claude", fake_claude):
            asyncio.run(team.consult("claude", self.project, "Look.", "m", "low", None, lambda l: None, "Rohit", "chatgpt",
                                     pictures=[self.his[0], bad, self.his[1]]))
        self.assertEqual(seen["labels"], ["[picture 1]", "[picture 3]"])
        self.assertIn("Picture 2 couldn't be attached", seen["prompt"])

    def test_claude_gets_a_label_before_each_picture_and_its_real_type(self):
        import inspect
        src = inspect.getsource(team._claude_turn)
        self.assertIn('[{"type": "text", "text": picture_label(f)}] if picture_label(f) else []', src)
        self.assertIn('"media_type": picture_type(f)', src)
        self.assertEqual(team.picture_type(Path("3.jpg")), "image/jpeg")

    def test_codex_and_gemini_get_a_label_before_each_picture(self):
        import inspect
        self.assertIn('[{"type": "text", "text": picture_label(f)}] if picture_label(f) else []',
                      inspect.getsource(team._consult_chatgpt))

    def test_a_big_photo_goes_as_a_jpeg(self):
        with mock.patch.object(images, "thumbnail", return_value=b"x" * (images.MAX_BYTES + 1)), \
                mock.patch.object(team, "_jpeg_copy", return_value=b"\xff\xd8\xffsmall"):
            out = team._picture_copies([self.his[0]])
        self.assertEqual(out[0].name, "1.jpg")

    def test_other_files_get_no_label(self):
        self.assertIsNone(team.picture_label(Path("/s/shot.png")))


class LaterRounds(Pasted):
    """Round 2 on (its job is the last review's points) and the second opinion still get his request's pictures."""

    def test_kept_on_the_chat_from_round_one(self):
        import chats
        chats.save(self.runs, {"id": "c1", "folder": str(self.project)})
        self.assertEqual(ai.his_team_pictures({"chat": "c1"}, self.his, 1), self.his)
        self.assertEqual(ai.his_team_pictures({"chat": "c1"}, [], 2), self.his)
        self.assertEqual(ai.his_team_pictures({"chat": "c1"}, [], 1), [])  # a new request without pictures replaces them
        self.assertEqual(ai.his_team_pictures({"chat": "c1"}, [], 2), [])


class LongRequest(Pasted):
    def test_the_line_naming_them_survives_the_cut(self):
        text, his = team.his_pictures(("x" * 7000 + " [picture: 20261129-133620-web0.png]")[:5600])
        brief = team.briefing(text, "ok", [], self.project, None, pictures=his, his=len(his))
        self.assertEqual(his, [])  # the tag was past the cut: nothing attached that isn't named
        text, his = team.his_pictures(("[picture: 20261129-133620-web0.png] " + "x" * 7000)[:5600])
        brief = team.briefing(text, "ok", [], self.project, None, pictures=his, his=len(his))
        self.assertIn("The 1 picture attached above is what Rohit sent", brief)


class TheReviewBrief(Pasted):
    def test_his_pictures_first_then_the_leads_screenshots_numbered_on(self):
        text, his = team.his_pictures(self.task)
        brief = team.briefing(text, "Fixed.", [], self.project, None, pictures=his + [Path("/s/shot.png")], his=len(his))
        self.assertIn("[picture 1] [picture 2]", brief)
        self.assertIn("SCREENSHOTS THE LEAD TOOK OR LOOKED AT (attached above as pictures 3-3", brief)
        self.assertIn("3. /s/shot.png", brief)

    def test_screenshots_alone_as_before(self):
        brief = team.briefing(ASKED, "Fixed.", [], self.project, None, pictures=[Path("/s/a.png"), Path("/s/b.png")])
        self.assertIn("(attached above as pictures 1-2", brief)


class WhatTheTeammateGets(Pasted):
    """The real take_begin and both_begin, with the teammate's turn replaced by a recorder."""

    def consult(self):
        got = {}

        def fake(engine, folder, prompt, *a, **k):
            got.update(prompt=prompt, pictures=k.get("pictures"))
            return {"text": "", "session": None, "steps": [], "error": None}
        return got, mock.patch.object(team, "run_consult", fake)

    def wait(self, holder, secs=10):
        holder["thread"].join(secs)

    def test_its_own_take_gets_his_pictures(self):  # (his Alarmy chat)
        got, patch = self.consult()
        with patch, mock.patch.object(team, "partner_choice", return_value={"model": "gpt", "effort": "low"}):
            self.wait(ai.take_begin(self.project, {"task": self.task, "chat": None}, self.project, "chatgpt", "claude"))
        self.assertEqual(got["pictures"], self.his)
        self.assertIn("[picture 1] [picture 2]", got["prompt"])
        self.assertNotIn("[picture: ", got["prompt"])

    def test_both_review_and_plan_together_get_them(self):
        for plan in (False, True):
            got, patch = self.consult()
            with patch, mock.patch.object(team, "partner_choice", return_value={"model": "gpt", "effort": "low"}):
                holder = ai.both_begin(self.project, {"task": self.task, "chat": None}, self.project, "chatgpt", "claude",
                                       plan=plan)
                self.wait(holder)
            self.assertEqual(got["pictures"], self.his, plan)
            self.assertIn("[picture 1]", got["prompt"])

    def test_ask_both_still_gets_them(self):
        got, patch = self.consult()
        with patch, mock.patch.object(team, "partner_choice", return_value={"model": "gpt", "effort": "low"}), \
                mock.patch.object(ai, "ask_mate_session", return_value=None), \
                mock.patch.object(ai, "keep_ask_mate_session"), mock.patch.object(team, "ask_memory", return_value=""):
            holder = ai.both_begin(self.project, {"task": self.task, "chat": None}, self.project, "chatgpt", "claude",
                                   ask=True)
            holder["child"] = mock.Mock(poll=lambda: None)  # the lead is working: it starts after its 15 s wait
            self.wait(holder, 25)
        self.assertEqual(got.get("pictures"), self.his)

    def test_without_pictures_none_are_sent(self):
        got, patch = self.consult()
        with patch, mock.patch.object(team, "partner_choice", return_value={"model": "gpt", "effort": "low"}):
            self.wait(ai.take_begin(self.project, {"task": ASKED, "chat": None}, self.project, "chatgpt", "claude"))
        self.assertIsNone(got["pictures"])


class EverySite(unittest.TestCase):
    """Each place a teammate gets his request sends his pictures (read in the code: the review and Plan first run a
    whole job around them)."""

    def test_review_and_second_opinion(self):
        import inspect
        src = inspect.getsource(ai)
        self.assertIn('task, his = team.his_pictures((job.get("task") or "")[:5600], NAME)', src)
        self.assertIn("his = his_team_pictures(job, his, round_no)", src)
        self.assertIn("pictures = his + [f for f in team.review_pictures(", src)

    def test_plan_first(self):
        import inspect
        src = inspect.getsource(ai)
        self.assertIn("meter=(RUNS, job.get(\"chat\")), pictures=his or None)", src)

    def test_his_at_question(self):  # "@chatgpt does this look dark green?" with a picture
        import inspect
        self.assertIn("question, his = team.his_pictures(question, NAME)", inspect.getsource(ai.teammate_turn))

    def test_the_leads_own_question_and_checkpoints_both_runners(self):
        import inspect
        import agent
        import codex_agent
        self.assertEqual(inspect.getsource(agent).count("team.his_pictures(args.task[:5600], owner)"), 2)
        self.assertIn("team_mod.his_pictures(args.task[:5600], owner)", inspect.getsource(codex_agent))
        self.assertIn("pictures: list[Path] | None = None) -> dict:", inspect.getsource(team.consult_limited))


if __name__ == "__main__":
    unittest.main()
