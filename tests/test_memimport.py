"""Reading a ChatGPT or Claude data export for Ask both's memory (memimport.py, 2026-11-17: "nothing like auto
import?... Build it"). CASES.md "Ask both remembers him". Run: .venv/bin/python -m unittest tests.test_memimport -v"""

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import memimport  # noqa: E402
import team  # noqa: E402
import webapp  # noqa: E402


def chatgpt_conv(title, t, said, answer="Sure."):
    mapping = {"root": {"message": None}}
    for i, text in enumerate(said):
        mapping[f"u{i}"] = {"message": {"author": {"role": "user"}, "create_time": t + i * 10,
                                         "content": {"content_type": "text", "parts": [text]}}}
        mapping[f"a{i}"] = {"message": {"author": {"role": "assistant"}, "create_time": t + i * 10 + 5,
                                         "content": {"content_type": "text", "parts": [answer]}}}
    mapping["img"] = {"message": {"author": {"role": "user"}, "create_time": t + 99,
                                   "content": {"content_type": "multimodal_text",
                                               "parts": [{"content_type": "image_asset_pointer"}, "what is this plant?"]}}}
    return {"title": title, "create_time": t, "update_time": t + 100, "mapping": mapping}


def claude_conv(name, when, said):
    msgs = []
    for text in said:
        msgs.append({"sender": "human", "text": text, "content": [{"type": "text", "text": text}], "created_at": when})
        msgs.append({"sender": "assistant", "text": "Happy to help.", "created_at": when})
    return {"uuid": "x", "name": name, "created_at": when, "updated_at": when, "chat_messages": msgs}


def make_zip(folder: Path, files: dict) -> Path:
    z = folder / "export.zip"
    with zipfile.ZipFile(z, "w") as f:
        for name, data in files.items():
            f.writestr(name, data if isinstance(data, (str, bytes)) else json.dumps(data))
        f.writestr("dalle-generations/pic.webp", b"\x00" * 100)
    return z


class Reading(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_chatgpt_export_his_messages_only_newest_first(self):
        z = make_zip(self.tmp, {"conversations.json": [
            chatgpt_conv("Old chat", 1_600_000_000, ["I live in Portland with my two cats"]),
            chatgpt_conv("Desk lamp", 1_700_000_000, ["Which desk lamp for my desk? Budget $60", "I prefer warm light btw"]),
        ], "user.json": {"email": "x"}})
        e = memimport.read_export(z)
        self.assertEqual(e["source"], "chatgpt")
        self.assertEqual([c["title"] for c in e["chats"]], ["Desk lamp", "Old chat"])
        self.assertIn("I prefer warm light btw", e["chats"][0]["said"])
        self.assertIn("what is this plant?", e["chats"][0]["said"])  # a picture's words kept, the picture not
        self.assertNotIn("Sure.", sum((c["said"] for c in e["chats"]), []))  # never the assistant's words

    def test_claude_export_and_its_memory_file(self):
        z = make_zip(self.tmp, {"conversations.json": [claude_conv("Trip", "2026-10-01T10:00:00Z", ["Planning a trip, I have no car"])],
                                "users.json": [{"uuid": "u"}],
                                "memories.json": [{"conversations_memory": "Lives in Portland.\nWorks as a nurse."}]})
        e = memimport.read_export(z)
        self.assertEqual(e["source"], "claude")
        self.assertEqual(e["chats"][0]["said"], ["Planning a trip, I have no car"])
        self.assertEqual(e["memories"], ["Lives in Portland.", "Works as a nurse."])

    def test_not_an_export(self):
        bad = self.tmp / "x.zip"
        bad.write_text("hello")
        with self.assertRaisesRegex(ValueError, "isn't a zip"):
            memimport.read_export(bad)
        with self.assertRaisesRegex(ValueError, "No chats found"):
            memimport.read_export(make_zip(self.tmp, {"photos/a.txt": "x"}))

    def test_parts_newest_first_within_budget(self):
        chats = [{"title": f"chat {i}", "at": 1_700_000_000 - i, "said": ["x" * 900 + f" message {i}"]} for i in range(100)]
        p = memimport.parts(chats, part_chars=5000, total=20000)
        self.assertTrue(p[0].startswith("## chat 0"))
        self.assertLessEqual(sum(len(x) for x in p), 21000)
        self.assertTrue(all(len(x) <= 5000 + 1000 for x in p))
        self.assertNotIn("chat 99", "".join(p))


class TheJob(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = [mock.patch.object(memimport, "DIR", self.tmp / "imports"),
                  mock.patch.object(team, "MEMORY_FILE", self.tmp / "m.json")]  # never his real memory
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def upload(self, files: dict) -> str:
        data = make_zip(self.tmp, files).read_bytes()
        pos = [0]

        def read(n):
            chunk = data[pos[0]:pos[0] + n]
            pos[0] += n
            return chunk
        code, reply = memimport.save_upload("export.zip", len(data), read)
        self.assertEqual(code, 200)
        return reply["job"]

    def test_facts_found_marked_known_and_the_zip_deleted(self):
        team.remember_from("REMEMBER: He lives in Portland", "claude")
        job = self.upload({"conversations.json": [chatgpt_conv("Lamp", 1_700_000_000, ["I live in Portland", "I prefer warm light"])],
                           "memories.json": {"memory": "Has a Pixel 11 Pro"}})
        seen = []

        def ask(text):
            seen.append(text)
            return "Here you go:\n- Lives in Portland\n- Prefers warm light\n- none"
        d = memimport.run(job, ask_fn=ask, engine="claude")
        self.assertEqual(d["state"], "done")
        self.assertEqual((d["source"], d["chats"], d["parts"], d["done_parts"]), ("chatgpt", 1, 1, 1))
        facts = {i["fact"]: i["known"] for i in d["items"]}
        self.assertEqual(facts, {"Has a Pixel 11 Pro": False, "Lives in Portland": True, "Prefers warm light": False})
        self.assertIn("I prefer warm light", seen[0])
        self.assertFalse((self.tmp / "imports" / f"{job}.zip").exists())  # his chats aren't kept
        self.assertEqual(memimport.latest()["job"], job)
        memimport.close(job)
        self.assertEqual(memimport.latest(), {})

    def test_one_part_failing_keeps_the_rest(self):
        conv = [chatgpt_conv(f"c{i}", 1_700_000_000 - i * 1000, ["y" * 1400 + f" fact {i}"] * 30) for i in range(6)]
        job = self.upload({"conversations.json": conv})
        calls = [0]

        def ask(text):
            calls[0] += 1
            if calls[0] == 1:
                raise RuntimeError("overloaded")
            return f"- Fact from part {calls[0]}"
        d = memimport.run(job, ask_fn=ask, engine="claude")
        self.assertEqual(d["state"], "done")
        self.assertEqual(d["part_errors"], 1)
        self.assertGreaterEqual(len(d["items"]), 1)

    def test_every_part_failing_says_why(self):
        job = self.upload({"conversations.json": [chatgpt_conv("Pad", 1_700_000_000, ["I live in Portland"])]})
        d = memimport.run(job, ask_fn=lambda t: (_ for _ in ()).throw(RuntimeError("not signed in")), engine="claude")
        self.assertEqual(d["state"], "failed")
        self.assertIn("not signed in", d["error"])

    def test_a_wrong_file_fails_plainly(self):
        job = self.upload({"photos/a.txt": "x"})
        d = memimport.run(job, ask_fn=lambda t: "", engine="claude")
        self.assertEqual(d["state"], "failed")
        self.assertIn("conversations.json", d["error"])

    def test_upload_limits(self):
        self.assertEqual(memimport.save_upload("x.zip", 0, lambda n: b"")[0], 413)
        self.assertEqual(memimport.save_upload("x.zip", 10, lambda n: b"")[0], 400)  # cut off

    def test_status_and_close_endpoints(self):
        job = self.upload({"conversations.json": []})
        code, body, _ = webapp.get(None, "/api/memory/export", {})
        self.assertEqual(json.loads(body)["job"]["job"], job)
        webapp.post(None, "/api/memory/export/close", {"job": job}, None)
        self.assertEqual(json.loads(webapp.get(None, "/api/memory/export", {})[1])["job"], {})


class ThePanel(unittest.TestCase):
    def test_settings_has_the_export_upload(self):
        page = (ROOT / "web" / "app.html").read_text()
        for bit in ('data-simphow="${k}"', 'data-simp="pick"', 'id="set-impfile"', '"/api/memory/export?t="',
                    '"/api/memory/export/close"', "Settings › Data controls › Export data"):
            self.assertIn(bit, page)
        self.assertIn("memimport.py", (ROOT / "install.sh").read_text())
        self.assertIn('"_memimport"', (ROOT / "ai.py").read_text())


if __name__ == "__main__":
    unittest.main()
