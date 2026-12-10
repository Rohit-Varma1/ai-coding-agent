"""ai's own notifications (webpush.py): the encryption matches RFC 8291's worked example, the VAPID token is signed
right, subscriptions are kept, and the routes are wired."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import webpush  # noqa: E402


class Rfc8291(unittest.TestCase):
    def test_the_worked_example(self):
        """RFC 8291 Appendix A: the same keys and salt give exactly its message."""
        from cryptography.hazmat.primitives.asymmetric import ec
        as_priv = ec.derive_private_key(int.from_bytes(webpush.unb64u("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"),
                                        ec.SECP256R1())
        body = webpush.encrypt(b"When I grow up, I want to be a watermelon",
                               "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                               "BTBZMqHH6r4Tts7J_aSIgg", salt=webpush.unb64u("DGv6ra1nlYgDCS1FRnbzlw"), server_key=as_priv)
        self.assertEqual(webpush.b64u(body),
                         "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
                         "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


class Vapid(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(webpush, "VAPID", self.tmp / "vapid.json")
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_token_verifies_with_the_public_key(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        tok = webpush._jwt("https://fcm.googleapis.com/fcm/send/abc")
        head, claims, sig = tok.split(".")
        self.assertEqual(json.loads(webpush.unb64u(claims))["aud"], "https://fcm.googleapis.com")
        raw = webpush.unb64u(sig)
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.unb64u(webpush.public_key()))
        pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                   f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
        self.assertEqual(oct((self.tmp / "vapid.json").stat().st_mode & 0o777), "0o600")
        self.assertEqual(webpush.public_key(), webpush.public_key())  # made once


class Subs(unittest.TestCase):
    def test_kept_replaced_and_dropped(self):
        runs = Path(tempfile.mkdtemp())
        s = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "a", "auth": "b"}}
        self.assertEqual(webpush.subscribe(runs, s), 1)
        self.assertEqual(webpush.subscribe(runs, s), 1)
        webpush.unsubscribe(runs, s["endpoint"])
        self.assertEqual(webpush.subscriptions(runs), [])
        with self.assertRaises(ValueError):
            webpush.subscribe(runs, {"endpoint": "http://x"})


class Wiring(unittest.TestCase):
    def test_routes_and_page(self):
        self.assertIn('path in ("/sw.js", "/badge.png")', (ROOT / "remote.py").read_text())
        self.assertIn('"/api/push/subscribe"', (ROOT / "webapp.py").read_text())
        self.assertTrue((ROOT / "web" / "sw.js").is_file() and (ROOT / "web" / "badge.png").is_file())


if __name__ == "__main__":
    unittest.main()
