"""ai's own phone notifications (Rohit, 2026-11-18: ntfy's "look kinda cheap with toyish icons... if that green ntfy icon
can be changed"). ntfy always shows its own green icon; a notification from the installed ai app (Web Push, through
Chrome's push service) shows ai's name and its own mark instead, with the project's icon beside the text.

How it works: the page (on the https address, where Android installed ai as an app) registers web/sw.js, asks once for
permission and subscribes; the subscription is kept in runs/push-subscriptions.json. ai sends each notification as an
encrypted Web Push message (RFC 8291, aes128gcm, signed with a VAPID key kept in ~/.config/claude-agent/vapid.json,
owner-only). The service worker shows it and handles its buttons. Only cryptography is needed (already installed).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

STATE = Path.home() / ".config" / "claude-agent"
VAPID = STATE / "vapid.json"
SUBJECT = "mailto:ai-notifications@example.com"  # the push services want a contact; not his address


def subs_file(runs: Path) -> Path:
    return runs / "push-subscriptions.json"


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _keys():
    """The VAPID key pair (made once): (private key object, public key bytes)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    if VAPID.exists():
        d = json.loads(VAPID.read_text())
        priv = serialization.load_pem_private_key(d["private"].encode(), None)
    else:
        priv = ec.generate_private_key(ec.SECP256R1())
        pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode()
        VAPID.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(VAPID, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"private": pem}, f)
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return priv, pub


def public_key() -> str:
    """The key the page subscribes with (applicationServerKey)."""
    return b64u(_keys()[1])


def _jwt(endpoint: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    priv, _ = _keys()
    u = urllib.parse.urlparse(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": SUBJECT},
                             separators=(",", ":")).encode())
    r, s = decode_dss_signature(priv.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"{head}.{claims}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None, server_key=None) -> bytes:
    """RFC 8291 (aes128gcm): the body of one push message for this subscription."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    ua_pub = unb64u(p256dh)
    secret = unb64u(auth)
    as_priv = server_key or ec.generate_private_key(ec.SECP256R1())
    as_pub = as_priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = as_priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = _hmac(_hmac(secret, shared), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    salt = salt or os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">I", 4096) + bytes([len(as_pub)]) + as_pub + body


def subscriptions(runs: Path) -> list[dict]:
    try:
        return [s for s in json.loads(subs_file(runs).read_text()).get("subs") or [] if s.get("endpoint")]
    except (OSError, ValueError):
        return []


def subscribe(runs: Path, sub: dict, device: str = "") -> int:
    """Keep a browser's subscription (the same endpoint replaces itself). Returns how many are kept."""
    import safefile
    if not str(sub.get("endpoint") or "").startswith("https://") or not (sub.get("keys") or {}).get("p256dh"):
        raise ValueError("not a push subscription")
    rec = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]},
           "device": device[:80], "at": time.time()}

    def add(d):
        d["subs"] = [s for s in d.get("subs") or [] if s.get("endpoint") != rec["endpoint"]] + [rec]
    return len(safefile.update_json(subs_file(runs), add)["subs"])


def unsubscribe(runs: Path, endpoint: str) -> None:
    import safefile

    def drop(d):
        d["subs"] = [s for s in d.get("subs") or [] if s.get("endpoint") != endpoint]
    safefile.update_json(subs_file(runs), drop)


def mark_sw(runs: Path, endpoint: str, version: int) -> bool:
    """A phone's sw.js says which version it is (web/sw.js SW_VERSION), so a push only an update understands (a
    clear) goes only to phones that have it. False when the endpoint isn't a kept subscription."""
    import safefile
    hit = {}

    def setv(d):
        for s in d.get("subs") or []:
            if s.get("endpoint") == endpoint:
                s["sw"] = int(version)
                hit["ok"] = True
    if not any(s.get("endpoint") == endpoint for s in subscriptions(runs)):
        return False
    safefile.update_json(subs_file(runs), setv)
    return bool(hit)


def send(runs: Path, note: dict, ttl: int = 86400, urgent: bool = True, min_sw: int = 0, skip_sw: tuple = (),
         max_sw: int = 0) -> dict:
    """Send one notification to every subscribed phone. note: {title, body, icon, url, tag, actions:[{label, url} or
    {label, post}]} (the service worker shows it). {"sent": n, "gone": n, "errors": [...]}. A subscription the push
    service says is gone (404/410) is dropped."""
    data = json.dumps(note, separators=(",", ":")).encode()
    out = {"sent": 0, "gone": 0, "errors": []}
    _, pub = _keys()
    for s in subscriptions(runs):
        if int(s.get("sw") or 0) < min_sw or int(s.get("sw") or 0) in skip_sw:  # older than it needs, or a bad one
            continue
        if max_sw and int(s.get("sw") or 0) > max_sw:  # only the older ones (they get the old way of doing it)
            continue
        try:
            body = encrypt(data, s["keys"]["p256dh"], s["keys"]["auth"])
            req = urllib.request.Request(s["endpoint"], data=body, method="POST", headers={
                "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl),
                "Urgency": "high" if urgent else "normal",
                "Authorization": f"vapid t={_jwt(s['endpoint'])}, k={b64u(pub)}"})
            urllib.request.urlopen(req, timeout=15).read()
            out["sent"] += 1
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                unsubscribe(runs, s["endpoint"])
                out["gone"] += 1
            else:
                out["errors"].append(f"{exc.code} {exc.read()[:160]!r}")
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{type(exc).__name__}: {str(exc)[:160]}")
    return out
