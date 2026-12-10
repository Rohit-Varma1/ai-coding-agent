"""Sign in by Tailscale on the ai cloud box (Rohit, 2026-11-14: "why such complicated"): with "trust_tailscale" on, a
request that tailscale serve passed on from his own Tailscale account opens the page with no link. CASES.md, "Settings:
sign in another device".
Run: .venv/bin/python -m unittest tests.test_tailscale_signin -v   (from the claude-agent folder)"""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import remote  # noqa: E402

STATUS = {"Self": {"UserID": 7, "Tags": None}, "User": {"7": {"LoginName": "rohit@example.com"}}}


class TailscaleSignIn(unittest.TestCase):
    def setUp(self):
        remote._OWNER.update(at=0.0, login=None)

    def says(self, config, peer, login, status=STATUS):
        out = SimpleNamespace(stdout=json.dumps(status))
        with mock.patch.object(remote.subprocess, "run", return_value=out):
            return remote.tailscale_says_owner(config, peer, {"Tailscale-User-Login": login} if login else {})

    def test_his_own_device_through_serve(self):
        self.assertTrue(self.says({"trust_tailscale": True}, "127.0.0.1", "Rohit@Example.com"))

    def test_off_unless_the_setting_is_on(self):  # the Mac keeps its link sign-in
        self.assertFalse(self.says({}, "127.0.0.1", "rohit@example.com"))

    def test_someone_else_on_the_tailnet(self):
        self.assertFalse(self.says({"trust_tailscale": True}, "127.0.0.1", "friend@example.com"))

    def test_not_through_serve_the_header_is_not_believed(self):
        # straight to the Tailscale address: anyone on the tailnet could write the header
        self.assertFalse(self.says({"trust_tailscale": True}, "100.64.0.9", "rohit@example.com"))

    def test_no_header(self):
        self.assertFalse(self.says({"trust_tailscale": True}, "127.0.0.1", ""))

    def test_a_tagged_machine_trusts_no_one(self):
        tagged = {"Self": {"UserID": 7, "Tags": ["tag:server"]}, "User": {"7": {"LoginName": "rohit@example.com"}}}
        self.assertFalse(self.says({"trust_tailscale": True}, "127.0.0.1", "rohit@example.com", tagged))

    def test_the_sign_in_check_asks_it(self):
        src = (Path(remote.__file__)).read_text()
        at = src.index("def _ok(self) -> bool:")
        self.assertIn("tailscale_says_owner(ai.CONFIG, self.client_address[0], self.headers)", src[at:at + 2000])


    def test_another_sites_request_is_refused(self):  # review, 2026-11-14: Tailscale vouches for every request his
        src = Path(remote.__file__).read_text()        # browser sends, another site's form too
        at = src.index("def _ok(self) -> bool:")
        self.assertIn("self._by_tailscale = True", src[at:at + 2000])
        post = src[src.index("        def do_POST(self):"):]
        self.assertIn('if (self._by_cookie or self._by_tailscale) \\\n                    and self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):',
                      post[:3300])  # /explain is dispatched first: its own Origin check (remote._explain)

    def test_never_framed_by_another_site(self):
        src = Path(remote.__file__).read_text()
        send = src[src.index("        def _send(self, code: int, data: bytes"):][:800]
        self.assertIn('"Content-Security-Policy", "frame-ancestors \'self\'"', send)
        self.assertIn('"X-Frame-Options", "SAMEORIGIN"', send)


if __name__ == "__main__":
    unittest.main()
