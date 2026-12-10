"""Phone notifications (remote.send_out, 2026-11-18): the clean look, ai's own notifications first with ntfy as the
fallback, and every sender going through one place."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import remote  # noqa: E402
import tempfile  # noqa: E402

# a notification's link code is never written into his real remote-codes (2026-11-21 review)
remote.CODES = Path(tempfile.mkdtemp()) / "remote-codes"


def fake_ai(**saved):
    return SimpleNamespace(CONFIG={"ntfy_topic": "t"}, RUNS=Path("/tmp/none"),
                           settings=SimpleNamespace(load=lambda: {"notify_via": "app", "notify_style": "clean", **saved}))


JOB = {"title": "✅ Audio Steps · Audio panels · finished · on plan", "message": "⚠ Installed 0.12 on Pixel",
       "priority": 3, "tags": ["white_check_mark"], "click": "https://x/c/1",
       "actions": [{"action": "http", "label": "Yes", "url": "https://x/answer?a=1", "method": "POST"},
                   {"action": "http", "label": "No", "url": "https://x/answer?a=2", "method": "POST"},
                   {"action": "view", "label": "Open", "url": "https://x/c/1"}],
       "_meta": {"project": "Audio Steps", "chat": "Audio panels", "why": "finished"}}


class Look(unittest.TestCase):
    def test_clean_chat_notification(self):
        with mock.patch.object(remote, "icon_url", lambda ai, p: f"https://x/api/icon.png?p={p}"):
            m = remote.clean(fake_ai(), JOB)
        self.assertEqual(m["title"], "Audio panels")
        self.assertEqual(m["message"], "Audio Steps · Finished\nInstalled 0.12 on Pixel")
        self.assertNotIn("tags", m)
        self.assertNotIn("_meta", m)
        self.assertIn("Audio%20Steps", m["icon"].replace(" ", "%20"))

    def test_clean_other_notifications_lose_their_emoji(self):
        m = remote.clean(fake_ai(), {"title": "Sent ✓ · Audio panels", "message": "x", "tags": ["white_check_mark"]})
        self.assertEqual(m["title"], "Sent · Audio panels")
        self.assertEqual(remote.clean(fake_ai(), {"title": "⏰ Reminder · A", "message": ""})["title"], "Reminder · A")

    def test_as_ai_own_notification(self):
        w = remote.to_webpush(remote.clean(fake_ai(), JOB))
        self.assertEqual([a["label"] for a in w["actions"]], ["Yes", "No"])  # two buttons, the answers first
        self.assertEqual(w["actions"][0]["post"], "https://x/answer?a=1")
        self.assertEqual(w["url"], "https://x/c/1")


class Route(unittest.TestCase):
    def run_send(self, sent, **saved):
        posted = []
        with mock.patch("webpush.send", lambda runs, note, urgent=True: {"sent": sent, "gone": 0, "errors": []}), \
                mock.patch.object(remote.urllib.request, "urlopen", lambda req, timeout=10: posted.append(req) or
                                  SimpleNamespace(read=lambda: b"")):
            out = remote.send_out(fake_ai(**saved), dict(JOB))
        return out, posted

    def test_ai_own_first(self):
        out, posted = self.run_send(1)
        self.assertEqual((out["app"], out["ntfy"], len(posted)), (1, False, 0))

    def test_falls_back_to_ntfy(self):
        out, posted = self.run_send(0)
        self.assertEqual((out["app"], out["ntfy"], len(posted)), (0, True, 1))

    def test_ntfy_chosen_and_both(self):
        self.assertEqual(self.run_send(1, notify_via="ntfy")[0], {"ntfy": True, "app": 0})
        self.assertEqual(self.run_send(1, notify_via="both")[0], {"ntfy": True, "app": 1})

    def test_classic_keeps_the_old_look(self):
        _, posted = self.run_send(0, notify_style="classic")
        import json
        body = json.loads(posted[0].data)
        self.assertEqual(body["title"], JOB["title"])
        self.assertNotIn("_meta", body)


class Wiring(unittest.TestCase):
    def test_no_sender_posts_to_ntfy_by_itself(self):
        src = (ROOT / "remote.py").read_text()
        self.assertEqual(src.count("urllib.request.Request(server"), 1)  # only send_out
        for f in ("notify_phone", "notify_stuck", "notify_long_run", "notify_digest"):
            body = src[src.index(f"def {f}("):]
            body = body[:body.index("\ndef ", 10)]
            self.assertIn("send_out(ai", body, f)
        self.assertIn('if parsed.path == "/ping"', src)


class ClearsOnAnswer(unittest.TestCase):
    """A chat's notification goes away once he answers that chat from any screen (Rohit, 2026-11-22), reviewed by an
    xhigh and a medium agent the same day."""

    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        self.ai = fake_ai()
        self.ai.RUNS = self.runs
        self.notes = []
        self.env = mock.patch.dict("os.environ", {}, clear=False)
        self.env.start()
        import os
        os.environ.pop("AI_QUIET", None)
        os.environ.pop("AI_QUIET_PHONE", None)

    def tearDown(self):
        self.env.stop()

    def fake_send(self, runs, note, ttl=86400, urgent=True, min_sw=0, sent=1, skip_sw=()):
        self.notes.append((note, ttl, urgent, min_sw))
        self.skipped = skip_sw
        return {"sent": sent, "gone": 0, "errors": []}

    def push(self, chat="abc"):
        with mock.patch("webpush.send", self.fake_send):
            remote.send_out(self.ai, dict(JOB, _meta=dict(JOB["_meta"], chat_id=chat)))

    def test_chat_push_is_tagged_and_an_answer_clears_it_once(self):
        self.push()
        self.assertEqual(self.notes[0][0]["tag"], "chat-abc")
        with mock.patch("webpush.send", self.fake_send):
            self.assertTrue(remote.clear_push(self.ai, "abc", wait=True))
            clear, ttl, urgent, min_sw = self.notes[1]
            self.assertEqual(clear, {"clear": "chat-abc", "before": clear["before"]})  # nothing an old sw.js would show
            self.assertGreaterEqual(clear["before"], self.notes[0][0]["at"])
            self.assertEqual(min_sw, remote.SW_CLEARS)  # only phones whose sw.js understands it
            self.assertEqual(self.skipped, (3,))  # not sw.js 3, which left a blank notification
            self.assertFalse(urgent)
            self.assertGreater(ttl, 86400)  # a phone that's off gets it later
            self.assertFalse(remote.clear_push(self.ai, "abc", wait=True))  # a second message sends nothing
            self.assertFalse(remote.clear_push(self.ai, "other", wait=True))  # a chat that never pushed sends nothing
        self.assertEqual(len(self.notes), 2)

    def test_answered_with_the_notifications_own_button_sends_no_push(self):
        self.push()
        with mock.patch("webpush.send", self.fake_send):
            self.assertTrue(remote.clear_push(self.ai, "abc", wait=True, tapped=True))  # the tap closed it already
            self.assertFalse(remote.clear_push(self.ai, "abc", wait=True))  # and it's forgotten
        self.assertEqual(len(self.notes), 1)

    def test_quiet_test_runs_never_clear(self):
        self.push()
        import os
        os.environ["AI_QUIET"] = "1"
        with mock.patch("webpush.send", self.fake_send):
            self.assertFalse(remote.clear_push(self.ai, "abc", wait=True))
        self.assertEqual(len(self.notes), 1)

    def test_a_push_no_phone_got_isnt_remembered(self):
        with mock.patch("webpush.send", lambda *a, **k: self.fake_send(*a, sent=0, **k)), \
                mock.patch.object(remote, "ntfy_topic", lambda c: None):
            remote.send_out(self.ai, dict(JOB, _meta=dict(JOB["_meta"], chat_id="abc")))
        self.assertFalse(remote.take_pushed(self.runs, "abc"))

    def test_untagged_notifications_never_ask_for_a_clear(self):
        with mock.patch("webpush.send", self.fake_send):
            remote.send_out(self.ai, dict(JOB))  # no chat id (a digest, a project-wide note)
        self.assertNotIn("tag", self.notes[0][0])
        self.assertFalse((self.runs / "pushed.json").exists())

    def test_nothing_is_written_when_a_chat_had_no_push(self):
        self.assertFalse(remote.take_pushed(self.runs, "abc"))
        self.assertFalse((self.runs / "pushed.json").exists())  # every message he sends goes through here

    def test_an_old_push_is_forgotten(self):
        import json
        (self.runs / "pushed.json").write_text(json.dumps({"old": 1.0}))
        with mock.patch("webpush.send", self.fake_send):
            self.assertFalse(remote.clear_push(self.ai, "old", wait=True))
            remote.mark_pushed(self.runs, "new")
        self.assertEqual(list(json.loads((self.runs / "pushed.json").read_text())), ["new"])

    def test_the_server_waits_for_clears_before_restarting(self):
        src = (ROOT / "remote.py").read_text()
        self.assertIn("while (inflight[0] or CLEARING[0])", src)

    def test_chat_pushes_carry_the_chat(self):
        src = (ROOT / "remote.py").read_text()
        for f in ("phone_message", "stuck_message", "long_run_message"):
            body = src[src.index(f"def {f}("):]
            self.assertIn('"chat_id": job.get("chat")', body[:body.index("\ndef ", 10)], f)

    def test_send_clears_only_after_a_real_send(self):
        import webapp
        cleared = []
        for code, mode, tapped, want in ((200, "auto", False, [("c1", False)]), (200, "urgent", False, [("c1", False)]),
                                         (200, "auto", True, [("c1", True)]), (200, "stop", False, []),
                                         (409, "auto", False, []), (400, "auto", False, [])):
            cleared.clear()
            body = {"mode": mode, "text": "Yes", **({"_tapped": True} if tapped else {})}
            with mock.patch.object(webapp, "_send", lambda ai, view, body, c=code: (c, {})), \
                    mock.patch.object(remote, "clear_push", lambda ai, chat, tapped=False: cleared.append((chat, tapped))):
                webapp.send(SimpleNamespace(), {"chat": "c1"}, body)
            self.assertEqual(cleared, want, (code, mode, tapped))

    def test_every_way_of_answering_clears(self):
        web = (ROOT / "webapp.py").read_text()
        self.assertIn('"confirm_cost": True, "_tapped": True})', web)  # a push's answer button: already closed
        for handler in ("edit_latest(ai, view, body)", "handoff(ai, view, body)", "takeover(ai, view, body, tap=True)"):
            line = web[web.index(handler):]
            self.assertTrue(line[line.index("\n") + 1:].lstrip().startswith("answered(ai, view, code)"), handler)
        rem = (ROOT / "remote.py").read_text()
        body = rem[rem.index("def send_to_chat("):rem.index("def _send_to_chat(")]
        self.assertIn("webapp.answered(ai, view, code)", body)  # the old phone page's send

    def test_a_phone_says_its_sw_version_and_only_new_ones_get_clears(self):
        import json
        import webpush
        (self.runs / "web-push-subs.json").write_text("{}")
        with mock.patch.object(webpush, "subs_file", lambda runs: runs / "subs.json"):
            (self.runs / "subs.json").write_text(json.dumps({"subs": [
                {"endpoint": "https://a", "keys": {"p256dh": "x", "auth": "y"}},
                {"endpoint": "https://b", "keys": {"p256dh": "x", "auth": "y"}}]}))
            self.assertTrue(webpush.mark_sw(self.runs, "https://b", 2))
            self.assertFalse(webpush.mark_sw(self.runs, "https://nope", 2))
            hit = []
            with mock.patch.object(webpush, "encrypt", lambda *a, **k: b""), \
                    mock.patch.object(webpush, "_jwt", lambda e: "j"), \
                    mock.patch.object(webpush, "_keys", lambda: (None, b"k")), \
                    mock.patch.object(webpush.urllib.request, "urlopen",
                                      lambda req, timeout=15: hit.append(req.full_url) or SimpleNamespace(read=lambda: b"")):
                self.assertEqual(webpush.send(self.runs, {"clear": "chat-1"}, min_sw=2)["sent"], 1)
            self.assertEqual(hit, ["https://b"])


@unittest.skipUnless(__import__("shutil").which("node"), "node isn't installed")
class ServiceWorker(unittest.TestCase):
    """web/sw.js itself, run in node with a fake registration: what a clear closes and what it leaves."""

    def run_sw(self, script):
        import subprocess
        harness = """
const shown = []; const handlers = {}; const posted = [];
globalThis.self = {addEventListener: (k, f) => handlers[k] = f, skipWaiting() {}, clients: {claim: async () => {}},
  registration: {pushManager: {getSubscription: async () => ({endpoint: "https://phone"})},
    showNotification: async (title, o) => shown.push({title, tag: o.tag, timestamp: o.timestamp, closed: false,
                                                     close() { this.closed = true; }}),
    getNotifications: async ({tag}) => shown.filter(n => !n.closed && n.tag === tag)}};
globalThis.fetch = async (u, o) => { posted.push([u, JSON.parse(o.body)]); return {ok: true}; };
""" + (ROOT / "web" / "sw.js").read_text() + """
const push = async d => { const w = []; handlers.push({data: {json: () => d}, waitUntil: p => w.push(p)}); await Promise.all(w); };
(async () => {""" + script + """
  console.log(JSON.stringify({open: shown.filter(n => !n.closed).map(n => n.title), posted}));
})();"""
        out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        import json
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_a_clear_closes_only_that_chats_older_notifications(self):
        got = self.run_sw("""
  await push({title: "Q1", tag: "chat-1", at: 100.0}); await push({title: "Q2", tag: "chat-2", at: 100.0});
  await push({title: "Digest", at: 100.0});
  await push({clear: "chat-1", before: 101.0});
  await push({title: "Q2 newer", tag: "chat-2", at: 200.5}); await push({clear: "chat-2", before: 200.4});""")
        # chat 1 closed; chat 2's older one closed but its newer one (after the answer, by under a second) stays;
        # the digest is untouched
        self.assertEqual(sorted(got["open"]), ["Digest", "Q2 newer"])

    def test_a_clear_with_nothing_there_shows_nothing(self):
        # the 12:33 try showed one under the tag and closed it; on his Pixel the close didn't take, leaving a blank "ai"
        got = self.run_sw("""await push({clear: "chat-9", before: 500.0});""")
        self.assertEqual(got["open"], [])
        self.assertNotIn("showNotification(\"ai\", {tag: d.clear", (ROOT / "web" / "sw.js").read_text())

    def test_it_tells_ai_its_version(self):
        got = self.run_sw("""await push({title: "Q1", tag: "chat-1", at: 100.0});""")
        self.assertIn(["/api/push/sw", {"endpoint": "https://phone", "v": 5}], got["posted"])  # 5: silent, close_after

if __name__ == "__main__":
    unittest.main()
