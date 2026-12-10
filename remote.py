"""The phone remote. When a background job ends, a notification goes to your phone through your ntfy
topic; tapping it (or its Open button) opens a small page served from this Mac over
Tailscale: the job's live log, its report, and a box to reply, steer (urgent too) or stop it.

The server listens only on this Mac's Tailscale address and every request must carry a secret token
(~/.config/claude-agent/remote-token), so only devices on your tailnet holding the link get in. It
starts by itself with the first job and quits after two idle hours. The notification's text goes
through ntfy.sh like your release pings; nothing else leaves your tailnet."""

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATE = Path.home() / ".config" / "claude-agent"
TOKEN_FILE = STATE / "remote-token"
PORT = 47615
REAL_PORT = 47615  # his server's port (a loopback test copy sets PORT to another: no phone queue ticker there)
IDLE_QUIT = 2 * 3600
# ai cloud keeps itself on while a person is using its page (cloud/ai-idle-stop reads this file's time). 2026-11-17:
# a tab left open overnight polled the box and kept it on for 17 hours ($6 of his $20 month), because any open
# connection counted. Now only a request from a page someone touched in the last few minutes counts (the page sends
# X-Ai-Active then), or anything he sends.
PAGE_ACTIVE = STATE / "page-active"
_page_noted = [0.0]


def note_person(headers, posted: bool) -> None:
    """A signed-in request from a person: a POST, or the page saying it was touched lately. At most every 30 s."""
    if not (posted or (headers.get("X-Ai-Active") or "") == "1"):
        return
    now = time.time()
    if now - _page_noted[0] < 30:
        return
    _page_noted[0] = now
    try:
        PAGE_ACTIVE.parent.mkdir(parents=True, exist_ok=True)
        PAGE_ACTIVE.touch()
    except OSError:
        pass


_ZONE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}")
_zone_noted = [""]


def note_zone(headers) -> None:
    """His page's own time zone (X-Ai-Zone, "America/New_York"), kept for what the server says with a clock time when
    no page asked: a plan-limit wait's "carries on at 21:50" in the notification and the log (limitwait.his_zone), as
    ai cloud runs on UTC (the reviews 2026-11-24). Written only when it changes."""
    name = (headers.get("X-Ai-Zone") or "").strip()
    if not name or name == _zone_noted[0] or len(name) > 64 or not _ZONE_NAME.fullmatch(name):
        return
    _zone_noted[0] = name
    try:
        import limitwait
        if limitwait._zone(name) is None:  # not a zone this machine knows
            return
        f = limitwait.ZONE_FILE
        if not f.exists() or f.read_text().strip() != name:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(name + "\n")
            os.replace(tmp, f)
    except OSError:
        pass


def reset_request_allowed(headers) -> bool:
    """Reset actions need an explicit JSON fetch. HTML forms cannot supply the custom header;
    cross-origin JavaScript cannot pass its preflight (this server offers no CORS)."""
    return (headers.get("X-Ai-Reset") == "1" and
            headers.get("Content-Type", "").split(";")[0].strip().lower() == "application/json" and
            headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none") and
            headers.get("Origin") != "null")


def token() -> str:
    if TOKEN_FILE.is_file():
        return TOKEN_FILE.read_text().strip()
    STATE.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(24)
    old = os.umask(0o077)
    try:
        TOKEN_FILE.write_text(value + "\n")
    finally:
        os.umask(old)
    return value


def tailscale_ip(config: dict) -> str | None:
    if config.get("remote_host"):
        return config["remote_host"]
    for exe in ("tailscale", "/usr/local/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5).stdout.split()
            if out and out[0].startswith("100."):
                return out[0]
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def base_url(config: dict) -> str | None:
    ip = tailscale_ip(config)
    return f"http://{ip}:{PORT}" if ip else None


HTTPS_CACHE = STATE / "runs" / "remote-https.json"


def board_elsewhere(config: dict, path: str, host: str) -> str | None:
    """Where a draft board asked for on an address that isn't signed in should go: the same board on the https
    address. A job wrote the plain http://100.x:47615/d/<id> link and his phone got "not signed in" (2026-11-21):
    the sign-in cookie is kept only over https. None when it isn't a board page, there's no https address, or this
    request already came to it (no loop)."""
    if not re.fullmatch(r"/d/[0-9a-f]{16}", path):
        return None
    https = https_url(config)
    if not https or urllib.parse.urlparse(https).netloc.lower() == host.strip().lower():
        return None
    return https + path


def https_url(config: dict) -> str | None:
    """The page's https address, where Tailscale serves it (`tailscale serve --https=8443 http://127.0.0.1:47615`):
    an Android phone installs it as an app, and links to it open in that app. Read from Tailscale's own serve
    settings, kept 10 minutes in a file (jobs are short-lived processes); config "remote_https" overrides. None
    when it isn't served, or when it is open to the whole internet (Funnel): then nothing should point there."""
    if config.get("remote_https"):
        return str(config["remote_https"]).rstrip("/")
    try:
        cached = json.loads(HTTPS_CACHE.read_text())
        if isinstance(cached, dict) and time.time() - float(cached.get("at", 0)) < 600:
            return cached.get("url") or None
    except (OSError, ValueError, TypeError):
        pass
    url = None
    exe = shutil.which("tailscale") or next((p for p in ("/usr/local/bin/tailscale",
                                             "/Applications/Tailscale.app/Contents/MacOS/Tailscale") if Path(p).exists()), None)
    try:
        done = subprocess.run([exe, "serve", "status", "--json"], capture_output=True, text=True, timeout=5) if exe else None
        status = json.loads(done.stdout) if done and done.returncode == 0 and done.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        status = {}
    web = status.get("Web") if isinstance(status, dict) else None
    funnel = status.get("AllowFunnel") if isinstance(status, dict) else None
    targets = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
    for host, site in (web.items() if isinstance(web, dict) else []):
        handlers = site.get("Handlers") if isinstance(site, dict) else None
        root = handlers.get("/") if isinstance(handlers, dict) else None
        proxy = root.get("Proxy") if isinstance(root, dict) else None
        if isinstance(proxy, str) and proxy.rstrip("/") in targets:
            if isinstance(funnel, dict) and funnel.get(host):
                print(f"{host} is open to the internet (Funnel): not linking there", file=sys.stderr)
                continue
            url = "https://" + str(host).removesuffix(":443")
            break
    try:
        HTTPS_CACHE.write_text(json.dumps({"at": time.time(), "url": url}))
    except OSError:
        pass
    return url


CODES = STATE / "runs" / "remote-codes"  # one file per code, named by its hash, so jobs never overwrite each other's
CODE_HOURS = 48


def link_code() -> str | None:
    """A short-lived key for phone links (a notification), instead of the token itself: whoever relays the push
    (ntfy.sh) never sees the token. Opening a link with one signs that phone in (a cookie) and the page is shown
    without it; after two days a code is no use, and a phone signed in by then doesn't need it any more."""
    try:
        old = os.umask(0o077)
        try:
            CODES.mkdir(parents=True, exist_ok=True)
            code = secrets.token_urlsafe(12)
            (CODES / hashlib.sha256(code.encode()).hexdigest()).write_text("")
        finally:
            os.umask(old)
        cutoff = time.time() - CODE_HOURS * 3600
        for f in CODES.iterdir():
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
        return code
    except OSError:
        return None


_OWNER = {"at": 0.0, "login": None}


def tailscale_owner(config: dict) -> str | None:
    """The Tailscale account this machine belongs to, when the setting "trust_tailscale" is on (the ai cloud box,
    Rohit 2026-11-14: "why such complicated"): his own devices then open the https address with no link, as Tailscale
    tells the page who is asking. Asked of Tailscale once per 10 minutes; None when off, tagged or unknown."""
    if not config.get("trust_tailscale"):
        return None
    if time.time() - _OWNER["at"] < 600:
        return _OWNER["login"]
    login = None
    for exe in ("tailscale", "/usr/local/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        try:
            d = json.loads(subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5).stdout)
            me = d.get("Self") or {}
            if not me.get("Tags"):  # a tagged machine belongs to no one person: nobody is trusted by name
                login = ((d.get("User") or {}).get(str(me.get("UserID"))) or {}).get("LoginName") or None
            break
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    _OWNER.update(at=time.time(), login=login)
    return login


# /explain (study sites): answers running at once, and when each of the last hour's started.
explain_slots = threading.BoundedSemaphore(2)
explain_lock = threading.Lock()
explain_times: list[float] = []


def tailscale_says_owner(config: dict, peer: str, headers) -> bool:
    """A request Tailscale passed on (tailscale serve, from 127.0.0.1) from the owner's own account. Only through serve:
    on the Tailscale address itself anyone on the tailnet could write that header."""
    owner = tailscale_owner(config)
    who = (headers.get("Tailscale-User-Login") or "").strip().lower()
    return bool(owner and who and peer in ("127.0.0.1", "::1") and who == owner.lower())


def code_ok(code: str) -> bool:
    try:
        f = CODES / hashlib.sha256(code.encode()).hexdigest()
        return f.stat().st_mtime > time.time() - CODE_HOURS * 3600
    except (OSError, ValueError):
        return False


ANSWERS = STATE / "runs" / "remote-answers"  # one file per answer button, named by its key's hash


def remind_code(chat: str, q: str = "") -> str | None:
    """A one-time key for a push's Tomorrow button: remind me about this chat tomorrow at 9 (and, for a question,
    only while that question is still open)."""
    return answer_code(chat, q, "", remind="tomorrow")


def answer_code(chat: str, q: str, answer: str, **more) -> str | None:
    """A one-time key for one answer button on a phone push (2026-11-01: Rohit picked an answer on his watch and
    still had to tap it again on the phone). The button sends the answer itself, so the key is good for nothing
    else: this one answer, to this one question in this one chat, once, for two days. ntfy.sh, which relays the
    push, sees the key but never the token, and with it could only send what Rohit's own tap would."""
    try:
        old = os.umask(0o077)
        try:
            ANSWERS.mkdir(parents=True, exist_ok=True)
            code = secrets.token_urlsafe(16)
            (ANSWERS / hashlib.sha256(code.encode()).hexdigest()).write_text(
                json.dumps({"chat": chat, "q": q, "answer": answer, "made": time.time(), **more}))
        finally:
            os.umask(old)
        cutoff = time.time() - CODE_HOURS * 3600
        for f in ANSWERS.iterdir():
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
        return code
    except OSError:
        return None


def ping_action(ai) -> dict | None:
    """A harmless "Try a button" for a notification: its tap reaches ai and a "Buttons work" notification answers."""
    code = answer_code("", "", "", ping=True)
    url = answer_url(ai.CONFIG, code, "/ping") if code else None
    return {"action": "http", "label": "Try a button", "url": url, "method": "POST", "clear": True} if url else None


def take_answer_code(code: str) -> dict | None:
    """What an answer key was made for, used up as it is read (a second tap, or a retry, finds nothing)."""
    if not code or len(code) > 64:
        return None
    f = ANSWERS / hashlib.sha256(code.encode()).hexdigest()
    try:
        rec = json.loads(f.read_text())
        f.unlink()
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("made", 0) < time.time() - CODE_HOURS * 3600:
        return None
    return rec


def answer_url(config: dict, code: str, path: str = "/answer") -> str | None:
    """Where an answer (or Tomorrow) button posts: the https address when it is served, else the Tailscale one."""
    base = https_url(config) or base_url(config)
    return f"{base}{path}?a={code}" if base else None


def push(ai, message: dict) -> None:
    """A push to the phone now, whether or not Rohit is at the Mac (an answer's receipt: he just tapped the phone)."""
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return
    send_out(ai, message)


# How a notification looks and which way it goes (2026-11-18, Rohit: ntfy's "look kinda cheap with toyish icons...
# if that green ntfy icon can be changed"). config "notify_style": "clean" (no emoji; the chat's name as the title; the
# project and what happened on the first line; the project's icon beside it) or "classic"; "notify_via": "ntfy", "app"
# (ai's own notifications, webpush.py: ai's name and mark, no ntfy) or "both". "app" falls back to ntfy when no phone
# has turned them on or they fail.
WHY_WORDS = {"finished": "Finished", "asks you": "Needs your answer", "failed": "Failed", "crashed": "Crashed",
             "stopped unexpectedly": "Stopped unexpectedly", "may be stuck": "May be stuck", "reminder": "Reminder"}
EMOJI_LEAD = re.compile(r"^[^\w«“\"'(]+\s*")


def icon_url(ai, project: str) -> str | None:
    """The project's icon (PNG) for a notification: the https address, with a link code (it's fetched by the phone)."""
    base = https_url(ai.CONFIG)
    code = link_code() if base else None
    return f"{base}/api/icon.png?p={urllib.parse.quote(project)}&c={code}" if base and code and project else None


def clean(ai, message: dict) -> dict:
    """The clean look of a notification (its "_meta" says what it's about, when it's a chat's)."""
    m = {k: v for k, v in message.items() if k not in ("tags", "_meta")}
    meta = message.get("_meta") or {}
    body = re.sub(r"(^|\n)⚠\s*", r"\1", str(m.get("message") or ""))
    if meta.get("project"):
        why = WHY_WORDS.get(meta.get("why") or "", str(meta.get("why") or "").lstrip("⚠ ").strip().capitalize())
        m["title"] = meta.get("chat") or meta["project"]
        m["message"] = " · ".join(x for x in (meta["project"], why) if x) + ("\n" + body if body else "")
        icon = icon_url(ai, meta["project"])
        if icon:
            m["icon"] = icon
    else:
        m["title"] = EMOJI_LEAD.sub("", str(m.get("title") or "")).replace(" ✓", "").strip() or "ai"
        m["message"] = body
    return m


def to_webpush(message: dict, tag: str = "", renotify: bool = True, silent: bool = False, close_after: float = 0,
               seq: int = 0) -> dict:
    """An ntfy message as ai's own notification (web/sw.js): its buttons, the first two (Android shows two). tag: the
    chat's (push_tag), so a newer one for that chat replaces it and an answer clears it. renotify False: a newer one
    replaces it without a second buzz (the phone queue's, updated as chats join it). silent: no sound or buzz even
    when it shows as a new one (the queue's updates: he may have swiped the last away). close_after: sw.js closes it
    after that many seconds (the queue's "free" one, sw.js 5 and later). seq: the phone queue's number for its device;
    sw.js shows, replaces or closes nothing under the tag that a higher number already holds (pushes can arrive out of
    order)."""
    acts = []
    for a in message.get("actions") or []:
        if a.get("action") == "view" and a.get("url"):
            acts.append({"label": a.get("label") or "Open", "url": a["url"]})
        elif a.get("action") == "http" and a.get("url"):
            acts.append({"label": a.get("label") or "Send", "post": a["url"]})
    return {"title": message.get("title") or "ai", "body": message.get("message") or "", "icon": message.get("icon"),
            "url": message.get("click") or "/", "actions": acts[:2], "at": round(time.time(), 3),
            **({"tag": tag} if tag else {}), **({"renotify": False} if tag and not renotify else {}),
            **({"silent": True} if silent else {}), **({"close_after": close_after} if close_after else {}),
            **({"seq": int(seq)} if seq and tag else {})}


def send_out(ai, message: dict) -> dict:
    """Every phone notification goes out here: styled, then sent the chosen way(s). {"ntfy": bool, "app": n}."""
    config = ai.CONFIG
    try:  # the Settings page's choice, as saved (the server's ai.CONFIG may predate it)
        saved = ai.settings.load()
    except Exception:  # noqa: BLE001
        saved = {}
    style = str(saved.get("notify_style") or config.get("notify_style") or "clean")
    via = str(saved.get("notify_via") or config.get("notify_via") or "app")
    meta = message.get("_meta") or {}
    chat_id = str(meta.get("chat_id") or "")
    try:  # he's away with his phone (phonequeue.py): held for the one "While you were out" push when he's back
        import phonequeue
        if phonequeue.hold_push(ai.RUNS, message):
            return {"ntfy": False, "app": 0, "held": True}
    except Exception:  # noqa: BLE001  a push is never lost over this
        pass
    msg = clean(ai, message) if style == "clean" else {k: v for k, v in message.items() if k != "_meta"}
    out = {"ntfy": False, "app": 0}
    # the phone queue's and away's own tags ("phone-<serial>", "away"): one notification each, updated in place
    tag = str(meta.get("tag") or "") or push_tag(chat_id)
    if via in ("app", "both"):
        try:
            import webpush
            if chat_id:  # noted before sending: an answer while the phones are still being sent to clears it too
                mark_pushed(ai.RUNS, chat_id)
            close_after = float(meta.get("close_after") or 0)
            got = webpush.send(ai.RUNS, to_webpush(msg, tag, meta.get("renotify", True) is not False,
                                                   bool(meta.get("silent")), close_after, int(meta.get("seq") or 0)),
                               urgent=int(msg.get("priority") or 3) >= 3, **({"min_sw": SW_CLOSES} if close_after else {}))
            if close_after and tag:  # a phone on an older sw.js can't close it by itself: the old clear for those
                old = webpush.send(ai.RUNS, {"clear": tag, "before": round(time.time(), 3)}, ttl=PUSHED_KEEP,
                                   urgent=False, min_sw=SW_CLEARS, skip_sw=(3,), max_sw=SW_CLOSES - 1)
                got = {**got, "errors": got["errors"] + old["errors"]}
            out["app"] = got["sent"]
            if chat_id and not got["sent"]:
                take_pushed(ai.RUNS, chat_id)
            if got["errors"]:
                print(f"ai's own notification failed: {'; '.join(got['errors'])[:300]}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"ai's own notification failed: {exc}", file=sys.stderr)
    # ntfy can't replace a notification: an update of the phone queue's (renotify False) would be a second one, so
    # only its first goes that way
    updating = meta.get("renotify") is False and bool(meta.get("update"))
    if (via in ("ntfy", "both") or (via == "app" and not out["app"])) and not updating:
        topic = ntfy_topic(config)
        if topic:
            server = (config.get("ntfy_server") or "https://ntfy.sh").rstrip("/")
            try:  # JSON publishing carries any character (headers mangle "·" and emoji)
                req = urllib.request.Request(server, data=json.dumps({"topic": topic, **msg}).encode("utf-8"),
                                             method="POST", headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10).read()
                out["ntfy"] = True
            except Exception as exc:  # noqa: BLE001
                print(f"phone notification failed: {exc}", file=sys.stderr)
    return out


# A chat's notification goes away once he answers (Rohit, 2026-11-22: "I manually went to chat and selected option but
# notification stays"). Each chat's push carries the tag "chat-<id>"; the chats with one still showing are kept in
# runs/pushed.json, and his next message to that chat, from any screen (webapp.send: the page, the Mac, a push's own
# answer button, the watch), sends one quiet "clear" push that closes it (web/sw.js). Only notifications shown before
# the answer close, so a newer one for the same chat that overtakes the clear stays.
PUSHED_KEEP = 2 * 86400  # s: a push this old has long been swiped or has expired (webpush's TTL is a day)


def push_tag(chat_id: str) -> str:
    return f"chat-{chat_id}" if chat_id else ""


def _pushed_file(runs: Path) -> Path:
    return runs / "pushed.json"


def mark_pushed(runs: Path, chat_id: str) -> None:
    import safefile
    now = time.time()

    def add(d):  # old entries drop off as new ones come
        kept = {k: v for k, v in d.items() if isinstance(v, (int, float)) and now - v < PUSHED_KEEP}
        kept[chat_id] = now
        return kept
    safefile.update_json(_pushed_file(runs), add)


def take_pushed(runs: Path, chat_id: str) -> bool:
    """Whether this chat has a notification still showing (sent less than PUSHED_KEEP ago); forgets it."""
    import safefile
    if chat_id not in safefile.read_json(_pushed_file(runs), {}):  # the usual case: nothing to forget, nothing written
        return False
    got = {}

    def take(d):
        got["at"] = d.pop(chat_id, None)
    safefile.update_json(_pushed_file(runs), take)
    return isinstance(got.get("at"), (int, float)) and time.time() - got["at"] < PUSHED_KEEP


SW_CLOSES = 5  # the first web/sw.js that closes a notification by itself (close_after: the phone queue's "free" one)
SW_CLEARS = 2  # the first web/sw.js version that understands a clear push (it says so: webpush.mark_sw)
CLEARING = [0]  # clears being sent: the server waits for them before restarting on new code (serve loop)


def clear_push(ai, chat_id: str, wait: bool = False, tapped: bool = False) -> bool:
    """He has answered this chat: close its notification on his phones, in the background. False when it had none.
    tapped: he answered with the notification's own button, which already closed it, so no push goes (a push that
    shows nothing counts against Chrome's allowance of silent pushes). Only phones whose sw.js understands a clear get
    one; an older one would show it as a new notification."""
    if not chat_id or os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET"):
        return False
    if not take_pushed(ai.RUNS, chat_id):
        return False
    if tapped:
        return True
    return clear_tag(ai, push_tag(chat_id), wait)


def clear_tag(ai, tag: str, wait: bool = False) -> bool:
    """Close the notifications under this tag on his phones, in the background (a chat's, or the phone queue's
    "phone-<serial>" once nobody waits)."""
    if not tag or os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET"):
        return False
    CLEARING[0] += 1

    def go():
        try:
            import webpush
            got = webpush.send(ai.RUNS, {"clear": tag, "before": round(time.time(), 3)}, ttl=PUSHED_KEEP,
                               urgent=False, min_sw=SW_CLEARS, skip_sw=(3,))  # (sw.js 3 left a blank one: until it updates)
            if got["errors"]:
                print(f"clearing the phone notification failed: {'; '.join(got['errors'])[:300]}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"clearing the phone notification failed: {exc}", file=sys.stderr)
        finally:
            CLEARING[0] -= 1
    if wait:
        go()
    else:
        threading.Thread(target=go, daemon=True).start()
    return True


def wake_waiting(ai, code_dir: Path) -> list[str]:
    """Chats that stopped to wait for another chat's reply, now that it came (peers.due_wakes; Rohit, 2026-11-22): each
    starts a turn by itself, in its own process (ai.py _wake), quiet when it's a test chat. The chats woken."""
    import peers
    running = set()
    for f in ai.RUNS.glob("*.json"):
        if "." in f.stem:
            continue
        j = ai.read_job_file(f)
        if isinstance(j, dict) and j.get("folder") and ai.running(j):
            running.add(j.get("chat"))
    woken = []
    for w in peers.due_wakes(running, ai.RUNS):
        rec = ai.chats.load(ai.RUNS, w["chat"]) or {}
        peers.woke(w["chat"], ai.RUNS)  # noted first: never woken twice for one reply
        env = {**os.environ, **({"AI_QUIET": "1"} if rec.get("test") else {})}
        try:
            with open(ai.RUNS / "wake.log", "a") as log:  # (a wake that fails says why here, never silently)
                subprocess.Popen([sys.executable, "-I", str(code_dir / "ai.py"), "_wake", w["chat"], w.get("on_name") or ""],
                                 env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            woken.append(w["chat"])
            print(f"woke chat {w['chat']}: «{w.get('on_name')}» replied to the message it waited for", flush=True)
        except OSError as exc:
            print(f"waking chat {w['chat']} failed: {exc}", flush=True)
    return woken


PARK_GRACE = 90.0  # s a chat the phone queue just unparked still waits: its own start (ai.py _back) goes first
_PARKED_SEEN: dict = {}  # chat -> when wake_own last saw it parked (this server process)
# A run that just ended: its own wake-up waits (the second review). run_job writes "done" before it starts its follow-up
# (a Team review's points, Plan first's critique, Both's merge, his leftover messages: carry_on_with), and an edit of his
# last message stops the run (ai.stop his=False) before it starts it again; a wake-up starting in that gap took the lane
# and the follow-up was refused, his messages lost. END_GRACE after any end; and while that run's own process (run_job,
# which starts the follow-up) is still alive, up to SETTLE_MAX.
END_GRACE = 90.0
SETTLE_MAX = 900.0


def wake_own(ai, code_dir: Path, now: float | None = None) -> list[str]:
    """Chats whose own wake-up (the agent's wake_me, wakeups.py) is due: each starts a turn with its note, in its own
    process (ai.py _wakeme), quiet when it's a test chat. One running, asking him on a card, parked while he's away
    with the phone (or unparked under PARK_GRACE ago: the phone queue's start of it goes first, the review), whose
    project has every lane working, whose run ended under END_GRACE ago or whose run's process is still deciding on
    its follow-up, or whose last run ended badly or was stopped other than by him (held: hit its cap, failed, crashed,
    a signal) waits; one he stopped (ai.stop's stopped_by "him") or archived is never started. ai.start refuses a
    second job on one chat under chats' lock in any case. The chats woken."""
    import wakeups
    now = now or time.time()
    running: dict = {}  # chat -> its running job's task (wakeups.tick: a dead claimant's run told from his)
    lanes_busy: dict = {}
    for f in ai.RUNS.glob("*.json"):
        if "." in f.stem:
            continue
        j = ai.read_job_file(f)
        if isinstance(j, dict) and j.get("folder") and ai.running(j):
            running[j.get("chat")] = str(j.get("task") or "")
            base = str(j.get("folder"))
            lanes_busy[base] = lanes_busy.get(base, 0) + 1
    try:
        import phonequeue
        parked = set((phonequeue.read(ai.RUNS).get("parked") or {}).keys())  # (a chat on a device's wants list
        # isn't held here: its own wake-up may start it; its device steps still wait for him in the gate)
    except Exception:  # noqa: BLE001
        parked = set()
    for chat in parked:
        _PARKED_SEEN[chat] = now
    for chat in [c for c, at in _PARKED_SEEN.items() if now - at > PARK_GRACE]:
        _PARKED_SEEN.pop(chat, None)

    def settling(view, ended):
        """Its run's own job process (ai.py _job, which starts run_job's follow-up) is still alive after it ended. A
        foreground run's process (the terminal, the window) lives on after its job and starts no follow-up: not it."""
        pid = int(view.get("pid") or 0)
        if not (view.get("live") and pid and now - ended < SETTLE_MAX and ai.alive(pid)):
            return False
        cmd = wakeups._cmd(pid)
        return cmd is None or "_job" in cmd.split()

    def look(chat):
        view = ai.find_view(chat)
        if not view or view.get("kind") != "ai" or view.get("moved"):
            return "gone"
        if view.get("archived"):
            return "archived"
        state = ai.state_of(view)
        if state == "running":
            return "running"
        ended = float(view.get("ended") or 0)
        if now - ended < END_GRACE or settling(view, ended):
            return "running"  # it just ended, or its run's process is still starting the follow-up: that goes first
        if state == "stopped" and view.get("stopped_by") == "him":
            return "stopped"  # his Stop (ai.stop marks it; it dropped them already): never started by ai
        if (view.get("asked") or {}).get("question") and not ai.question_answered(view):
            return "asks"  # its card is still open: a new turn would bury his question
        if chat in parked or chat in _PARKED_SEEN:
            return "parked"  # away with the phone: the phone queue starts it when he's back (and goes first)
        if state in wakeups.HELD:  # (also "stopped" not by him: a signal, an Esc pause, past END_GRACE)
            return "held:" + state  # never more spending on its own after a run that ended badly: his call
        if lanes_busy.get(str(view.get("folder"))) and lanes_busy[str(view.get("folder"))] >= ai.MAX_LANES:
            return "lanes"  # every lane of its project works: it would only be refused
        return None

    def spawn(chat, wid, test):
        env = {**os.environ, **({"AI_QUIET": "1"} if test else {})}
        with open(ai.RUNS / "wake.log", "a") as log:  # (a wake that fails says why here, never silently)
            subprocess.Popen([sys.executable, "-I", str(code_dir / "ai.py"), "_wakeme", chat, wid], env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    return wakeups.tick(ai.RUNS, running, look, spawn, now)


def answer_from_push(ai, code: str) -> tuple[int, str]:
    """An answer button tapped on the phone or the watch: send that answer to its chat, as a tap on the card in the
    window would, but only while that card is still the open question. A receipt push says what happened either
    way, since the tap itself shows nothing."""
    import webapp
    rec = take_answer_code(code)
    if not rec or rec.get("remind"):
        return 403, "That answer button has been used already, or is too old."
    view = ai.find_view(rec.get("chat") or "")
    name = ai.job_name(view) if view else "that chat"
    page = phone_link(ai.CONFIG, f"/c/{rec['chat']}") if view else None
    try:
        code_, reply = webapp.answer_card(ai, view, rec.get("q") or "", rec.get("answer") or "") if view \
            else (404, {"msg": "That chat is gone."})
    except SystemExit as exc:  # ai.start refused (the project is busy with another chat, or gone)
        code_, reply = 409, {"msg": str(exc).split(" Watch it:")[0]}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        code_, reply = 500, {"msg": f"Something went wrong on the Mac: {exc}"}
    answer = short_label(rec.get("answer") or "", 60)
    if code_ == 200:
        message = {"title": f"Sent ✓ · {name}", "message": f"“{answer}”: it's working on it.",
                   "priority": 2, "tags": ["white_check_mark"]}
    else:
        message = {"title": f"Not sent · {name}", "message": f"“{answer}” wasn't sent: {reply.get('msg')}",
                   "priority": 4, "tags": ["warning"]}
    message["_meta"] = {"away_ok": True}  # the receipt of his own tap: never held while he's away
    if page:
        message["click"] = page
    push(ai, message)
    return code_, reply.get("msg") or ""


def remind_from_push(ai, code: str) -> tuple[int, str]:
    """A push's Tomorrow button: remind me about this chat tomorrow at 9, with a receipt push saying so. For a
    question, only while that question is still the chat's open one (answered already: nothing to remind)."""
    import webapp
    rec = take_answer_code(code)
    if not rec or rec.get("remind") != "tomorrow":
        return 403, "That button has been used already, or is too old."
    view = ai.find_view(rec.get("chat") or "")
    if not view:
        return 404, "That chat is gone."
    name = ai.job_name(view)
    card = webapp.open_question(ai, view) if rec.get("q") else None
    if rec.get("q") and (card is None or question_key(card.get("question") or "") != rec["q"]):
        message = {"title": f"No reminder · {name}", "message": "That question has been answered already, or the chat has moved on.",
                   "priority": 3, "tags": ["information_source"]}
        code_, msg = 409, message["message"]
    else:
        at = ai.reminder_time("tomorrow")
        ai.set_reminder(view, at)
        message = {"title": f"⏰ Reminder set · {name}", "message": f"I'll bring it back {ai.when_words(at)}.",
                   "priority": 2, "tags": ["alarm_clock"]}
        code_, msg = 200, message["message"]
    message["_meta"] = {"away_ok": True}  # the receipt of his own tap
    page = phone_link(ai.CONFIG, f"/c/{rec['chat']}")
    if page:
        message["click"] = page
    push(ai, message)
    return code_, msg


def notify_reminder(ai, folder: Path, view: dict) -> None:
    """A reminder going off: the same push as the job's own (its question with answer buttons, or its summary),
    titled as a reminder. Like every push, the phone stays quiet while he is at the Mac (its notification shows)."""
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return
    if at_the_mac() and not config.get("phone_when_at_mac"):
        return
    try:
        message = phone_message(ai, folder, view)
        message["title"] = f"⏰ Reminder · {folder.name} · {ai.job_name(view)}"
        message["priority"] = 4
        message["tags"] = ["alarm_clock"]
        message.setdefault("_meta", {}).update(why="reminder")
        push(ai, message)
    except Exception as exc:
        print(f"reminder push failed: {exc}", file=sys.stderr)


def notify_line_reminder(ai, folder: Path, view: dict, rem: dict) -> None:
    """A reminder about a line he picked in a chat: that line, and a tap opens the chat on it (?r=<id>). The phone
    stays quiet while he is at the Mac, like every push: the Mac notification shows instead."""
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return
    if at_the_mac() and not config.get("phone_when_at_mac"):
        return
    try:
        message = {"title": f"⏰ Reminder · {folder.name} · {ai.job_name(view)}", "message": rem["text"][:900],
                   "priority": 4, "tags": ["alarm_clock"],
                   "_meta": {"project": ai.project_label(folder), "chat": ai.job_name(view), "why": "reminder"}}
        page = phone_link(config, f"/c/{view['chat']}")
        if page:
            page += ("&" if "?" in page else "?") + f"r={rem['id']}"
            message["click"] = page
            message["actions"] = [{"action": "view", "label": "Open the chat", "url": page}]
        push(ai, message)
    except Exception as exc:
        print(f"line reminder push failed: {exc}", file=sys.stderr)


def phone_link(config: dict, path: str) -> str | None:
    """Where a phone notification goes: the https address with a link code (opens the installed app), or, when
    that isn't served, the Tailscale address with the token as before."""
    https = https_url(config)
    code = link_code() if https else None
    if https and code:
        return f"{https}{path}?c={code}"
    url = base_url(config)
    if url:
        print("phone link: no https address served, so this link carries the token", file=sys.stderr)
    return f"{url}{path}?t={token()}" if url else None


def ntfy_topic(config: dict) -> str | None:
    if config.get("ntfy_topic"):
        return config["ntfy_topic"]
    shared = Path.home() / ".config" / "rohit-downloads" / "ntfy-topic"  # the release pings' topic
    return shared.read_text().strip() if shared.is_file() else None


def running_server(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_running(config: dict, ai_path: Path, python: str) -> None:
    """Start the server in the background if it isn't up (called when a job starts)."""
    url = base_url(config)
    if not url or not config.get("phone_remote") or running_server(url):
        return
    log = open(STATE / "runs" / "remote.log", "a")
    subprocess.Popen([python, "-I", str(ai_path), "_serve"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def idle_seconds() -> float | None:
    """How long since the Mac's keyboard or mouse was last used (None if macOS won't say)."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        return int(m.group(1)) / 1e9 if m else None
    except Exception:
        return None


AT_MAC_SECONDS = 120  # used the Mac this recently: the Mac's own notification is enough


def at_the_mac() -> bool:
    idle = idle_seconds()
    return idle is not None and idle < AT_MAC_SECONDS


def phone_message(ai, folder: Path, job: dict) -> dict:
    """The push for a finished job: why it wants you (as in `ai`'s Needs-you list), its one-line summary and
    cost, and buttons. A question card's answers send themselves (2026-11-01, Rohit's ask: an answer picked on
    his watch should go end to end), each through a one-time key good only for that answer to that open question;
    the Mac refuses it once the chat has moved on, and a receipt push says which. An answer that wants his own
    words ("Something else…") only opens the chat. Nothing else here sends anything: Open and Reply open pages,
    since a stray "Go ahead" tap once gave a job permission he had held back. ntfy allows three buttons."""
    status = job.get("status", "done")
    why = ai.sessions.reason(job, status)
    eng = job.get("engine") or ai.chats.engine_of(job.get("model"))
    cost = ("ChatGPT plan" if eng == "chatgpt" else "AI Pro plan" if eng == "gemini" else "on plan" if job.get("billing") == "plan"
            else ai.money(job.get("cost"))) \
        if job.get("cost") is not None else ""
    chat = job.get("title") or job.get("topic")
    where = ai.project_label(job.get("moved_to") or folder)
    name = f"{where} · {chat}" if chat else where
    title = f"{name} · {why}" + (f" · {cost}" if cost else "")
    body = ai.sessions.summary_line(job, 300) or "No answer; open the page for the log."
    if job.get("gave_up") and job.get("why") and not job.get("looped"):  # it stopped waiting for its background commands: say so first
        body = "⚠ " + job["why"] + ".\n" + body
    if (job.get("asked") or {}).get("question"):  # asked with a card: the question itself (answered in the window, never here)
        # the question alone: its answers are the buttons (a third or more is under Open); no red ❓ marks (2026-11-01)
        opts = job["asked"].get("options") or []
        more = job["asked"].get("details") or []
        if any(more):  # what each answer means, so the buttons can be tapped from the push alone
            body = job["asked"]["question"] + "".join(f"\n• {o}: {d}" if d else f"\n• {o}"
                                                      for o, d in zip(opts, list(more) + [""] * len(opts)))
        else:
            body = job["asked"]["question"] + ("\n" + " · ".join(opts) if len(opts) > 2 else "")
        why_said = " ".join(str(job["asked"].get("why") or "").split())
        if why_said:  # the card's explanation first: the push is often all he sees (2026-11-07)
            body = (why_said if len(why_said) <= 400 else why_said[:399].rstrip() + "…") + "\n\n" + body
    if job.get("unanswered"):  # a message sent while it worked that it never answered (no question left behind)
        body = ai.unanswered_line(job) + "\n" + body
    if job.get("chat"):  # a note for an earlier chat waiting for his Send (history.py): it waits in the chat
        try:
            import history
            for sh in history.open_shares(job["chat"])[-2:]:
                body += f"\n🔗 A note for «{sh.get('to_name') or 'an earlier chat'}» waits for your Send in the chat."
        except Exception:
            pass
    if job.get("looped") and job.get("why"):  # the loop breaker stopped it: said first, even above a card's question
        body = "⚠ " + job["why"] + ".\n" + body
    urgent = why.startswith("⚠") or why in ("asks you", "failed", "crashed", "stopped unexpectedly")
    tags = {"asks you": ["speech_balloon"], "finished": ["white_check_mark"]}.get(why, ["warning"])
    message = {"title": title, "message": body, "priority": 4 if urgent else 3, "tags": tags,
               "_meta": {"project": where, "chat": chat or "", "why": why, "chat_id": job.get("chat") or ""}}
    s = ai.slug(folder)
    page = phone_link(ai.CONFIG, f"/c/{job['chat']}" if job.get("chat") else f"/p/{s}")
    if page:
        message["click"] = page
        asked = job.get("asked") or {}
        answers = [o for o in (asked.get("options") or []) if isinstance(o, str) and o.strip()]
        if asked.get("question") and answers:  # the first two answers, then Open for the rest or your own words
            q = question_key(asked["question"])  # the Mac checks it's still this question before sending
            actions = [answer_action(ai, job.get("chat"), page, q, o) for o in answers[:2]]
            actions.append(tomorrow_action(ai, job.get("chat"), q) or {"action": "view", "label": "Open", "url": page})
        else:  # tapping the push itself opens the chat, so Tomorrow takes Open's place when it can be made
            side = phone_link(ai.CONFIG, f"/p/{s}") if status == "done" and ai.sessions.ahead_of_main(folder) > 0 else None
            later = tomorrow_action(ai, job.get("chat")) if status != "running" else None
            actions = ([] if later else [{"action": "view", "label": "Open", "url": page}])
            if side:
                actions.append({"action": "view", "label": "Merge or drop…", "url": side + "#side"})
            actions.append({"action": "view", "label": "Reply", "url": with_query(page, reply="1")})
            if later:
                actions.append(later)
        message["actions"] = actions[:3]
    return message


def tomorrow_action(ai, chat: str | None, q: str = "") -> dict | None:
    """The push's Tomorrow button (remind me at 9 tomorrow), sent in the background like an answer; None when no key
    or address can be made."""
    if not chat:
        return None
    code = remind_code(chat, q)
    url = answer_url(ai.CONFIG, code, "/remind") if code else None
    return {"action": "http", "label": "Tomorrow", "url": url, "method": "POST", "clear": True} if url else None


def answer_action(ai, chat: str | None, page: str, q: str, answer: str) -> dict:
    """One answer's button: it posts the answer in the background (ntfy runs the request; the push clears), or,
    for an answer that wants his words, or when no key or address can be made, opens the chat with it ready."""
    label = short_label(answer)
    if chat and not re.search(r"(…|\.\.\.)$", answer.strip()):
        code = answer_code(chat, q, answer)
        url = answer_url(ai.CONFIG, code) if code else None
        if url:
            return {"action": "http", "label": label, "url": url, "method": "POST", "clear": True}
    return {"action": "view", "label": label, "url": with_query(page, answer=answer, q=q)}


def question_key(question: str) -> str:
    """A short fingerprint of a question (FNV-1a over its letters and digits, lower case), the same as the app's
    questionKey(), so an answer link only works for the question it was sent for."""
    h = 0x811C9DC5
    for ch in "".join(c for c in question.lower() if c.isascii() and c.isalnum()):
        h = ((h ^ ord(ch)) * 0x01000193) & 0xFFFFFFFF
    return format(h, "08x")


def short_label(text: str, most: int = 28) -> str:
    """A button's words: ntfy shows a short label best."""
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def with_query(url: str, **extra) -> str:
    """The same link with more of its query (what the app should get ready when it opens)."""
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(extra)


def long_run_message(ai, folder: Path, job: dict, hours: float) -> dict:
    """The push for a job still running past your time: what it is doing, with Open and Stop. Stop only opens the
    chat with Stop ready; one more tap there stops it after its current step."""
    chat = job.get("title") or job.get("topic")
    where = ai.project_label(job.get("moved_to") or folder)
    name = f"{where} · {chat}" if chat else where
    span = f"{hours:.0f}h" if hours >= 1 else f"{hours * 60:.0f}m"
    what = (ai.job_status(folder) or {}).get("what") or ai.sessions.summary_line(job, 200) or "working"
    message = {"title": f"{name} · still running after {span}", "message": f"Still working: {what}", "priority": 3, "tags": ["hourglass"],
               "_meta": {"project": where, "chat": chat or "", "why": "still running", "chat_id": job.get("chat") or ""}}
    page = phone_link(ai.CONFIG, f"/c/{job['chat']}" if job.get("chat") else f"/p/{ai.slug(folder)}")
    if page:
        message["click"] = page
        message["actions"] = [{"action": "view", "label": "Open", "url": page},
                              {"action": "view", "label": "Stop", "url": with_query(page, stop="1")}]
    return message


def notify_long_run(ai, folder: Path, job: dict, hours: float) -> bool:
    """Send the still-running push. False when it can't go now (no topic, or you're at the Mac), so it is tried again."""
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return True  # never will: don't keep trying
    if at_the_mac() and not config.get("phone_when_at_mac"):
        return False
    try:
        send_out(ai, long_run_message(ai, folder, job, hours))
    except Exception as exc:
        print(f"phone notification failed: {exc}", file=sys.stderr)
    return True


def stuck_message(ai, folder: Path, job: dict, stuck: dict) -> dict:
    """The push for a step that looks frozen (agent.py's stuck watch), with Open: the chat has the note and a button
    that tells the job to move on."""
    chat = job.get("title") or job.get("topic")
    where = ai.project_label(job.get("moved_to") or folder)
    name = f"{where} · {chat}" if chat else where
    what = str(stuck.get("what") or "its current step")
    message = {"title": f"{name} · may be stuck",
               "message": f"{what}: no CPU and nothing happening for {stuck.get('minutes', '?')} min",
               "priority": 4, "tags": ["hourglass"], "_meta": {"project": where, "chat": chat or "", "why": "may be stuck",
                                                              "chat_id": job.get("chat") or ""}}
    page = phone_link(ai.CONFIG, f"/c/{job['chat']}" if job.get("chat") else f"/p/{ai.slug(folder)}")
    if page:
        message["click"] = page
        message["actions"] = [{"action": "view", "label": "Open", "url": page}]
    return message


def notify_stuck(ai, folder: Path, job: dict, stuck: dict) -> None:
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return
    if at_the_mac() and not config.get("phone_when_at_mac"):
        return  # at the Mac: its own notification shows
    try:
        send_out(ai, stuck_message(ai, folder, job, stuck))
    except Exception as exc:
        print(f"phone notification failed: {exc}", file=sys.stderr)


def notify_allow(ai, folder: Path, job: dict, card: dict) -> None:
    """The push for an allow card (allowask.py): a step waits for his OK, at most 10 minutes. Sent whether or not he's
    at the Mac (a missed card costs the step), never from a quiet test chat."""
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return
    try:
        chat = job.get("title") or job.get("topic")
        where = ai.project_label(job.get("moved_to") or folder)
        name = f"{where} · {chat}" if chat else where
        bits = ", ".join(f"{i.get('kind')} {i.get('scope') or 'in ' + str(i.get('where') or i.get('name'))}"
                         for i in card.get("items") or [] if isinstance(i, dict))
        act = "run a command" if (card.get("action") or "run") == "run" else "write a script"
        message = {"title": f"{name} · {card.get('who') or 'It'} asks to {act}",
                   "message": f"{str(card.get('command') or '')[:160]} ({bits}). Allow it in the chat within "
                              f"{__import__('allowask').minutes_left(card)} min.",
                   "priority": 4, "tags": ["lock"], "_meta": {"project": where, "chat": chat or "", "why": "allow card",
                                                             "chat_id": job.get("chat") or ""}}
        page = phone_link(ai.CONFIG, f"/c/{job['chat']}" if job.get("chat") else f"/p/{ai.slug(folder)}")
        if page:
            message["click"] = page
            message["actions"] = [{"action": "view", "label": "Open", "url": page}]
        send_out(ai, message)
    except Exception as exc:
        print(f"phone notification failed: {exc}", file=sys.stderr)


def notify_phone(ai, folder: Path, job: dict) -> None:
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):  # quiet: for test runs
        return
    if at_the_mac() and not config.get("phone_when_at_mac"):
        return  # you're at the Mac: its own notification shows; the phone stays quiet
    try:  # nothing here may stop ai's queue
        send_out(ai, phone_message(ai, folder, job))
    except Exception as exc:
        print(f"phone notification failed: {exc}", file=sys.stderr)


def notify_digest(ai, title: str, body: str) -> None:
    config = ai.CONFIG
    topic = ntfy_topic(config)
    if not topic or not config.get("phone_remote") or (os.environ.get("AI_QUIET_PHONE") or os.environ.get("AI_QUIET")):
        return
    message = {"title": title, "message": body, "priority": 3, "tags": ["sunny"]}
    try:
        page = phone_link(config, "/digest")
        if page:
            message["click"] = page
            message["actions"] = [{"action": "view", "label": "Open", "url": page}]
        send_out(ai, message)
    except Exception as exc:
        print(f"phone digest failed: {exc}", file=sys.stderr)


# ---------- the pages ----------

STYLE = """
:root{--bg:#0e0d1a;--panel:#17152b;--line:#2a2748;--text:#e9e8f5;--dim:#9a97b8;--accent:#a78bfa;--ok:#4ade80;
--warn:#fbbf24;--bad:#f87171;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:16px/1.5 -apple-system,BlinkMacSystemFont,system-ui,sans-serif}main{max-width:720px;margin:0 auto;padding:18px 16px 40px}
h1{font-size:22px;margin:0 0 4px}.dim{color:var(--dim)}a{color:var(--accent)}
.card{display:block;background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:14px 16px;margin:10px 0;
text-decoration:none;color:var(--text)}.card b{font-size:17px}.pill{font-size:12px;padding:3px 9px;border-radius:999px;
background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent);margin-left:6px}
.pill.running{color:#67e8f9;background:#0e3a44}.pill.done{color:var(--ok);background:#12301f}
.pill.failed,.pill.crashed{color:var(--bad);background:#3a1515}
pre{background:#08070f;border:1px solid var(--line);border-radius:12px;padding:12px;white-space:pre-wrap;word-break:break-word;
font:12px/1.45 ui-monospace,Menlo,monospace;max-height:55vh;overflow:auto;color:#cfcde6}
textarea{width:100%;min-height:84px;background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:12px;
padding:12px;font:inherit}.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
button{flex:1;min-width:90px;border:0;border-radius:12px;padding:13px 10px;font:600 15px system-ui;color:#fff;background:#4c3fa3}
button.urgent{background:#8a5a12}button.stop{background:#7a2323}button.go{background:#1f6b45}
#msg{min-height:1.5em;margin-top:8px}
.head{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}.count{font-size:14px;font-weight:600}
.count.run{color:#67e8f9}.count.need{color:#e879f9}
h2.group{font-size:12px;letter-spacing:.08em;margin:22px 4px 6px;color:var(--dim)}h2.need{color:#e879f9}
h2.run{color:#67e8f9}h2.pin{color:var(--warn)}h2.merge{color:var(--ok)}
a.chat{padding:11px 14px;margin:6px 0}.chat .top{display:flex;gap:8px;align-items:baseline}
.chat .name{flex:1;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chat .when{font-size:13px;color:var(--dim);white-space:nowrap}.chat.running .when{color:var(--ok);font-weight:700}
.chat.need .when,.chat.need .name{color:#f0abfc}.chat .sub{font-size:13px;color:var(--dim);margin-top:2px;
overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tag{font-weight:700}.tag.app{color:#e07a52}.tag.ai{color:#67e8f9}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#e879f9}
.spin{display:inline-block;width:10px;height:10px;border-radius:50%;border:2px solid #67e8f9;border-right-color:transparent;
animation:sp 1s linear infinite}.spin.app{border-color:#e07a52;border-right-color:transparent}@keyframes sp{to{transform:rotate(1turn)}}
details.new{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:12px 16px;margin:14px 0}
details.new summary{font-weight:700;color:var(--accent);cursor:pointer}select{width:100%;background:#0b0a16;color:var(--text);
border:1px solid var(--line);border-radius:12px;padding:11px;font:inherit;margin:8px 0}
.you{background:#2b2560;border-radius:16px 16px 4px 16px;padding:9px 13px;margin:12px 0 12px 15%;white-space:pre-wrap;
word-break:break-word}.claude{margin:10px 0;white-space:pre-wrap;word-break:break-word}.step{font-size:13px;color:var(--dim);
margin:4px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.step:before{content:"⏺ ";color:#4c3fa3}
.claude code{background:#08070f;border-radius:6px;padding:1px 5px;font:13px ui-monospace,Menlo,monospace}
.claude pre{white-space:pre;overflow-x:auto}img.shot{max-width:100%;border-radius:12px;border:1px solid var(--line);margin:8px 0}
.meter{height:8px;border-radius:99px;background:var(--line);overflow:hidden;margin:6px 0 4px}.meter div{height:100%;border-radius:99px}.small{font-size:13px;margin:2px 0}
.note{background:#2a2010;border:1px solid #5a4510;border-radius:12px;padding:10px 12px;margin:10px 0;font-size:14px}
"""


def _page(title: str, body: str) -> bytes:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>{STYLE}</style>'
            f'</head><body><main>{body}</main></body></html>').encode("utf-8")


ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")


GROUP_CLASS = {"Needs you": "need", "Running": "run", "Pinned": "pin", "Ready to merge": "merge"}
TIME_GROUP_SHOWN = 25  # chats shown in each of Today, Yesterday, This week, Older


def _md(text: str) -> str:
    """Claude's markdown, lightly: code blocks, `code`, **bold**, headings as bold lines, bullets."""
    out = []
    for i, part in enumerate(re.split(r"```[^\n]*\n(.*?)```", text, flags=re.S)):
        if i % 2:
            out.append(f"<pre>{html.escape(part.rstrip())}</pre>")
            continue
        s = html.escape(part)
        s = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", s)
        s = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"(?m)^#{1,6} +(.+)$", r"<b>\1</b>", s)
        s = re.sub(r"(?m)^(\s*)[-*] ", r"\1• ", s)
        out.append(s.strip("\n"))
    return "".join(out)


def chat_card(ai, view: dict, t: str) -> str:
    g, st = view.get("_group"), view.get("_state")
    app = view.get("kind") == "app"
    running = st == "running"
    cls = "running" if running else ("need" if g == "Needs you" else "")
    mark = (f'<span class="spin{" app" if app else ""}"></span>' if running else
            '<span class="dot"></span>' if g == "Needs you" else "★" if g == "Pinned" else "")
    when = ai.sessions.reason(view, st) if g == "Needs you" and st else ai.chat_when(view)
    tag = '<span class="tag app">Claude app</span>' if app else '<span class="tag ai">ai</span>'
    sub = f'{tag} · {html.escape(ai.project_name(view))}'
    summary = ai.sessions.summary_line(view, 120) if not running and view.get("summary") else ""
    if summary:
        sub += f' · {html.escape(summary)}'
    cid = urllib.parse.quote(view["chat"])
    return (f'<a class="card chat {cls}" href="/c/{cid}?t={t}"><div class="top">{mark}<span class="name">'
            f'{html.escape(ai.job_name(view))}</span><span class="when">{html.escape(when)}</span></div>'
            f'<div class="sub">{sub}</div></a>')


def chats_list_html(ai, t: str) -> tuple[str, int, int]:
    """(the grouped list, running count, needs-you count)."""
    parts, running, need = [], 0, 0
    for group, views in ai.arranged_chats():
        if group == "Running":
            running = len(views)
        if group == "Needs you":
            need = len(views)
        shown = views[:TIME_GROUP_SHOWN] if group in ai.sessions.TIME_GROUPS else views
        parts.append(f'<h2 class="group {GROUP_CLASS.get(group, "")}">{html.escape(group.upper())}</h2>')
        parts.extend(chat_card(ai, v, t) for v in shown)
        if len(views) > len(shown):
            parts.append(f'<p class="dim">… and {len(views) - len(shown)} older</p>')
    return "".join(parts) or '<p class="dim">No chats yet.</p>', running, need


def counts_html(running: int, need: int) -> str:
    out = []
    if running:
        out.append(f'<span class="count run">● {running} running</span>')
    if need:
        out.append(f'<span class="count need">● {need} need{"s" if need == 1 else ""} you</span>')
    return " ".join(out)


def recent_projects(ai) -> list[Path]:
    """Projects, the ones used most recently first."""
    used: dict = {}
    for v in ai.chat_views():
        name = Path(v["folder"]).name
        used[name] = max(used.get(name, 0), ai.sessions.last_used(v) or 0)
    return sorted(ai.projects(), key=lambda p: (-used.get(p.name, 0), p.name.lower()))


def meter_html(ai) -> str:
    """The credit meter as a bar and two lines (the terminal's text bar shows as boxes on a phone)."""
    import apicredits
    st = apicredits.status(ai)
    line = apicredits.meter_text(ai, st)
    if not st or not st["monthly"] or not line:
        return ""
    monthly, used = st["monthly"], st["used"]
    share = max(0.0, min(used / monthly, 1.0))
    left = monthly - used
    tone = "var(--ok)" if left > monthly * 0.3 else ("var(--warn)" if left > monthly * 0.1 else "var(--bad)")
    plain = re.sub(r"\[/?[^\]]*\]", "", line).replace("█", "").replace("░", "").strip()  # rich's tags and its bar
    return (f'<div class="meter"><div style="width:{share * 100:.1f}%;background:{tone}"></div></div>'
            + "".join(f'<p class="dim small">{html.escape(part.strip())}</p>' for part in plain.split("\n")))


def home_page(ai, t: str, secret: str) -> bytes:
    listing, running, need = chats_list_html(ai, t)
    meter = meter_html(ai)
    options = "".join(f'<option value="{html.escape(ai.slug(p))}">{html.escape(p.name)}</option>'
                      for p in recent_projects(ai))
    models = "".join(f'<option value="{m}"{" selected" if m == ai.DEFAULTS["model"] else ""}>'
                     f'{html.escape(ai.chats.MODEL_NAMES.get(m, m))}</option>' for m in ai.models())
    body = f"""<div class="head"><h1>ai</h1><span id="counts">{counts_html(running, need)}</span></div>{meter}
<details class="new" id="new"><summary>＋ New job</summary>
<select id="folder">{options}</select>
<textarea id="task" placeholder="What should it do?"></textarea>
<select id="model">{models}</select>
<div class="row"><button class="go" onclick="startJob()">Start</button></div><p id="msg" class="dim" style="margin-bottom:0"></p></details>
<div id="list">{listing}</div>
<script>
const T={json.dumps(secret)};
async function refresh(){{try{{const r=await fetch(`/part/list?t=${{encodeURIComponent(T)}}`);const j=await r.json();
document.getElementById('list').innerHTML=j.list;document.getElementById('counts').innerHTML=j.counts;}}catch(e){{}}}}
async function startJob(){{const task=document.getElementById('task').value.trim();const msg=document.getElementById('msg');
if(!task){{msg.textContent='Type what it should do first.';return}}msg.textContent='Starting…';
const r=await fetch(`/new?t=${{encodeURIComponent(T)}}`,{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},
body:new URLSearchParams({{folder:document.getElementById('folder').value,task,model:document.getElementById('model').value}})}});
const j=await r.json().catch(()=>({{msg:'Something went wrong.'}}));msg.textContent=j.msg;if(j.go)location.href=j.go;}}
setInterval(refresh,5000);
</script>"""
    return _page("ai", body)


def chat_page(ai, view: dict, t: str, secret: str) -> bytes:
    folder = ai.job_folder(view)  # the lane this chat's job runs in
    app = view["kind"] == "app"
    state = ai.state_of(view)
    state = "" if state == "?" else state  # a chat with nothing run in it yet
    job = ai.read_job(folder) or {}
    live_run = bool(view.get("live") and ai.running(job))
    busy_other = False  # another chat working in the project no longer holds this one back (ai's lanes)
    before = job.get("started") if live_run else None  # the running job's own turn shows in its live log below
    items, dropped = ai.chats.transcript(view.get("session"), 60, before=before)
    lines = []
    if dropped:
        lines.append(f'<p class="dim">{dropped} earlier message{"" if dropped == 1 else "s"} not shown</p>')
    for n_item, (who, text) in enumerate(items):
        if who == "you":
            lines.append(f'<div class="you">{html.escape(text)}</div>')
        elif who == "claude":
            lines.append(f'<div class="claude">{_md(text)}</div>')
        elif who == "step":
            lines.append(f'<div class="step">{html.escape(text)}</div>')
        elif who == "ask":  # a question card: on this page as the question and its numbered answers
            try:
                card = json.loads(text)
            except ValueError:
                card = {"question": text, "options": []}
            answered = any(w in ("you", "ask") for w, _ in items[n_item + 1:])  # replied to, or a newer card
            if answered:  # an answered or older card: just what was asked
                lines.append(f'<div class="step">Claude asked: {html.escape(card.get("question") or "")}</div>')
            else:
                more = list(card.get("details") or []) + [""] * 3
                opts = "".join(f"<li>{html.escape(o)}" + (f' <span class="dim">{html.escape(more[i])}</span>' if more[i] else "")
                               + "</li>" for i, o in enumerate(card.get("options") or []))
                lines.append(f'<div class="claude"><p><b>? {html.escape(card.get("question") or "")}</b></p>'
                             f'<ol>{opts}</ol><p class="dim">Reply with its number, or your own answer.</p></div>')
        elif who == "note":  # ai's own line, e.g. the receipt under a message Claude read mid-run
            lines.append(f'<div class="step">{html.escape(text)}</div>')
        elif who == "image":
            lines.append(f'<img class="shot" loading="lazy" src="/shot?p={urllib.parse.quote(text)}&t={t}">')
        elif who == "video":
            lines.append(f'<video class="shot" controls playsinline preload="metadata" src="/shot?p={urllib.parse.quote(text)}&t={t}"></video>')
    if not items and not live_run:
        first = view.get("task") or ""
        lines.append(f'<div class="you">{html.escape(first)}</div>' if first else '<p class="dim">Nothing said yet.</p>')
    s = ai.slug(folder)
    tag = '<span class="tag app">Claude app</span>' if app else '<span class="tag ai">ai</span>'
    cost = ""
    if app:
        est = ai.chats.estimate_cost(view.get("session"))
        cost = f" · ≈ {ai.money(est)} at API prices" if est else ""
    else:
        on = " · on plan" if view.get("billing") == "plan" else " · on credits"
        spent = f" · {ai.money(view['total_cost'])} on credits" if view.get("total_cost") else ""
        used = f" · ≈ {ai.money(view['plan_cost'])} of plan use" if view.get("plan_cost") else ""
        cost = on + spent + used
    extras = []
    if view.get("report") and view.get("live"):
        extras.append(f'<a href="/p/{s}/report?t={t}">Open the report →</a>')
    if view.get("live") and job.get("status") == "done" and ai.sessions.ahead_of_main(folder) > 0:
        extras.append(f'<a href="/p/{s}?t={t}#side">Merge or drop the side copy →</a>')
    notes = []
    if busy_other:
        other = ai.chats.load(ai.RUNS, job.get("chat")) or {}
        name = other.get("title") or other.get("topic") or ai.one_line(other.get("task") or "", 40) or "another chat"
        notes.append(f'<div class="note">{html.escape(folder.name)} is busy with <b>{html.escape(name)}</b> right now; '
                     f'a project runs one job at a time, so you can reply here once it ends.</div>')
    if app:
        notes.append('<div class="note">A Claude app chat: a reply here carries it on in ai as a copy (the Claude app\'s '
                     'own chat is left as it is).</div>' if state != "running" else
                     '<div class="note">The Claude app is still working on this chat. A reply here starts a copy in ai '
                     'from where it is now.</div>')
    if live_run:
        controls = """<pre id="log">loading…</pre>
<textarea id="text" placeholder="Steer it while it works"></textarea>
<div class="row"><button onclick="send('auto')">Send</button><button class="urgent" onclick="send('urgent')">Urgent</button>
<button class="go" onclick="send('auto','go ahead')">Go ahead</button><button class="stop" onclick="send('stop')">Stop</button></div>"""
    else:
        controls = f"""<textarea id="text" placeholder="{'Carry it on in ai' if app else 'Reply'}"{' disabled' if busy_other else ''}></textarea>
<div class="row"><button onclick="send('auto')"{' disabled' if busy_other else ''}>Send</button></div>"""
    body = f"""<p><a href="/?t={t}">← chats</a></p><h1>{html.escape(ai.job_name(view))}</h1>
<p class="dim">{tag} · {html.escape(folder.name)}{' · ' if state else ''}<b id="state">{html.escape(state)}</b>{html.escape(cost)}</p>
{''.join(notes)}<div id="talk">{''.join(lines)}</div>{'<p>' + ' · '.join(extras) + '</p>' if extras else ''}
{controls}<p id="msg" class="dim"></p>
<script>
const T={json.dumps(secret)}, S={json.dumps(s)}, C={json.dumps(view["chat"])}, LIVE={json.dumps(live_run)};
async function poll(){{if(!LIVE)return;try{{const r=await fetch(`/p/${{S}}/log?t=${{encodeURIComponent(T)}}`);const j=await r.json();
if(j.state!=='running'){{location.reload();return}}const el=document.getElementById('log');
const atEnd=el.scrollTop+el.clientHeight>=el.scrollHeight-40;el.textContent=j.log||'(starting…)';if(atEnd)el.scrollTop=el.scrollHeight;}}catch(e){{}}}}
async function send(mode,text){{const box=document.getElementById('text');text=text??box.value.trim();const msg=document.getElementById('msg');
if(!text&&mode!=='stop'){{msg.textContent='Type something first.';return}}msg.textContent='Sending…';
const r=await fetch(`/c/${{encodeURIComponent(C)}}/send?t=${{encodeURIComponent(T)}}`,{{method:'POST',
headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:new URLSearchParams({{mode,text}})}});
const j=await r.json().catch(()=>({{msg:'Something went wrong.'}}));msg.textContent=j.msg;if(r.ok)box.value='';
if(j.go)setTimeout(()=>location.href=j.go,700);else poll();}}
window.scrollTo(0,document.body.scrollHeight);if(LIVE){{poll();setInterval(poll,3000);}}
</script>"""
    return _page(ai.job_name(view), body)


def _his_message(ai, chat: str | None) -> None:
    """His words reached the chat (the old phone page, the project page): its own wake-ups count from none in a row
    again (wakeups.his_message; the web page does it in webapp._send, a new run in ai.start)."""
    if not chat:
        return
    try:
        import wakeups
        wakeups.his_message(ai.RUNS, chat)
    except Exception as exc:  # noqa: BLE001  (never in the way of his message)
        print(f"resetting the chat's wake-ups in a row failed: {exc}", flush=True)


def send_to_chat(ai, view: dict, mode: str, text: str, t: str) -> tuple[int, dict]:
    import aside
    import webapp
    if mode != "stop" and aside.question(text) is not None:  # "/btw ...": a side question, never a steer (aside.py)
        return webapp.ask_aside(ai, view, {"text": text})
    code, reply = _send_to_chat(ai, view, mode, text, t)
    if mode != "stop":  # the old phone page's send: his message clears the chat's notification, as webapp.send does
        webapp.answered(ai, view, code)
    if code == 200:  # and a chat parked while he was away is his again (phonequeue.py)
        webapp.unpark(ai, view)
    return code, reply


def _send_to_chat(ai, view: dict, mode: str, text: str, t: str) -> tuple[int, dict]:
    """A message from the phone's chat page: steer or stop the job running in it, or carry the chat on."""
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    live_run = bool(view.get("live") and ai.running(job))
    if mode == "stop":
        if not live_run:
            if view.get("kind") == "ai" and ai.stop_beside(view.get("chat")):  # only the review beside his answer
                return 200, {"msg": "Stopped the teammate's review."}
            return 200, {"msg": "Nothing is running in this chat."}
        ai.stop(folder)
        return 200, {"msg": f"Stopped.", "go": f"/c/{urllib.parse.quote(view['chat'])}?t={t}"}
    if not text:
        return 400, {"msg": "Empty message."}
    if view.get("kind") == "ai":  # a message from him: its own wake-ups count from none in a row again (wakeups.py)
        _his_message(ai, view.get("chat"))
    if live_run:
        ai.say(folder, text, quiet=True, urgent=(mode == "urgent"))
        return 200, {"msg": "Sent as urgent: it stops its current step and reads it now." if mode == "urgent"
                     else "Sent: it reads it after its current step."}
    opts = {"model": view.get("model") or ai.DEFAULTS["model"],
            "effort": view["effort"] if view.get("model") else ai.DEFAULTS["effort"],
            "budget": ai.DEFAULTS["budget"], "mode": ai.DEFAULTS["mode"]}
    if view["kind"] == "app":
        started = ai.start(folder, text, False, opts, foreground=False, fork_from=view["session"])
    else:
        started = ai.start(folder, text, True, opts, foreground=False, chat=view["chat"])
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": "Started. You'll get a notification when it's done.",
                 "go": f"/c/{urllib.parse.quote(started['chat'])}?t={t}"}


def project_send(ai, folder: Path, mode: str, text: str) -> tuple[int, str]:
    """The project page's send (/p/<slug>/send): merge or drop a side copy, stop the project's job, steer it, or start
    a follow-up. (Pulled out of the handler, 2026-11-24, unchanged but for the wake-ups: his Stop drops them in
    ai.stop, his words reset the count in a row.)"""
    job = ai.read_job(folder) or {}
    try:
        if mode in ("merge", "drop"):
            import io
            captured = io.StringIO()
            real, ai.con = ai.con, ai.Console(file=captured, force_terminal=False, width=200, highlight=False)
            try:
                (ai.merge_side if mode == "merge" else ai.drop_side)(folder)
            finally:
                ai.con = real
            return 200, " ".join(captured.getvalue().split()) or "Done."
        if mode == "stop":
            if not ai.running(job):
                return 200, "Nothing is running there."
            ai.stop(folder)
            return 200, f"Stopped {folder.name}."
        if not text:
            return 400, "Empty message."
        import aside
        if aside.question(text) is not None:  # a side question needs its chat: never sent to the job
            return 400, "Ask an aside (/btw) from the chat itself."
        if ai.running(job):
            _his_message(ai, job.get("chat"))
            ai.say(folder, text, quiet=True, urgent=(mode == "urgent"))
            return 200, ("Sent as urgent: it stops its current step and reads it now." if mode == "urgent"
                         else "Sent: it reads it after its current step.")
        opts = {k: job.get(k, ai.DEFAULTS[k]) for k in ("model", "effort", "budget", "mode")}
        ai.start(folder, text, ai.has_session(folder), opts, foreground=False)
        return 200, "Started a follow-up. You'll get a notification when it's done."
    except SystemExit as exc:
        return 409, str(exc)


def new_job(ai, folder: Path, task: str, model: str, t: str) -> tuple[int, dict]:
    if not task:
        return 400, {"msg": "Type what it should do first."}
    opts = dict(ai.DEFAULTS)
    if model in ai.models():
        opts["model"] = model
    started = ai.start(folder, task, False, opts, foreground=False)
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": f"Started in {ai.project_label(folder)}.", "go": f"/c/{urllib.parse.quote(started['chat'])}?t={t}"}


def serve(ai) -> None:
    config = ai.CONFIG
    ip = tailscale_ip(config)
    if not ip:
        sys.exit("No Tailscale address on this Mac, so the phone remote can't start.")
    secret = token()
    # the cookie a link with the token leaves on the https address: not the token itself, and __Host- so no other
    # site (another of your tailnet's ts.net names) can set or change it
    COOKIE = "__Host-ai_t"
    cookie_value = hmac.new(secret.encode(), b"ai cookie", "sha256").hexdigest()
    last_seen = [time.time()]
    try:  # ai's copies of a phone's screenshots go on time, by themselves (phoneshots.keep_tidy)
        import phoneshots
        threading.Thread(target=phoneshots.keep_tidy, args=(ai.images.PASTED,), daemon=True).start()
    except Exception:
        pass
    try:  # the chat list read once at the start (the Mac just started: its first read took 17 s, 2026-12-01)
        threading.Thread(target=lambda: (ai.chat_views(fresh=True), ai.archived_views()), daemon=True).start()
    except Exception:
        pass
    try:  # ai cloud: its newer box scripts (idle stop, phone pings) in place, as this starts at boot
        import cloudbox
        threading.Thread(target=cloudbox.install_box_scripts, args=(Path(__file__).resolve().parent,), daemon=True).start()
    except Exception:
        pass

    def project_from(s: str) -> Path | None:
        if s == ai.NOT_SURE_SLUG:
            return ai.not_sure()
        if s == ai.ASK_SLUG:  # Ask both: ai's own folder, no project
            return ai.ask_folder()
        for p in ai.projects():
            if ai.slug(p) == s:
                return p
        return None

    inflight = [0]  # requests being answered right now: a restart on new code waits for them (below)
    inflight_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet: no tokens in logs
            pass

        def _ok(self) -> bool:
            good = self._auth()
            if good:
                note_person(self.headers, self.command == "POST")
                note_zone(self.headers)
            return good

        def _auth(self) -> bool:
            """The token in the link, or (on the https address) the cookie a link with the token left behind: an app
            installed on a phone starts at plain "/", so no secret goes into its manifest."""
            self._remember = self._by_cookie = self._by_code = self._by_tailscale = False
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            given = (q.get("t") or [""])[0]
            if given:
                good = hmac.compare_digest(given.encode(), secret.encode())
                self._remember = good
                return good
            code = (q.get("c") or [""])[0]
            if code and self.command == "GET" and code_ok(code):  # a notification's link code: opening a page only
                self._remember = self._by_code = True
                return True
            if tailscale_says_owner(ai.CONFIG, self.client_address[0], self.headers):  # his own device (trust_tailscale)
                self._by_tailscale = True  # (vouched for on every request his browser sends, another site's too)
                return True
            kept = ""
            for part in (self.headers.get("Cookie") or "").split(";"):  # by hand: SimpleCookie drops the lot at one odd cookie
                name, _, value = part.strip().partition("=")
                if name == COOKIE:
                    kept = value.strip()
            self._by_cookie = bool(kept) and hmac.compare_digest(kept.encode(), cookie_value.encode())
            return self._by_cookie

        def _send(self, code: int, data: bytes, kind: str = "text/html; charset=utf-8", cors: bool = False,
                  cache: str = ""):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            # never inside another site's frame (clickjacking); the page's own side panel shows ai's pages, so 'self'
            self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if cors:  # a draft board's files: a draft's sandboxed frame has origin "null", and fonts need CORS to load
                self.send_header("Access-Control-Allow-Origin", "*")
            # a project's icon (the only SVG sent) may be kept an hour: the list redraws every few seconds
            self.send_header("Cache-Control", cache or ("private, max-age=3600" if kind == "image/svg+xml" else "no-store"))
            self.send_header("Referrer-Policy", "no-referrer")
            if getattr(self, "_remember", False):  # Secure: browsers keep it only over https (the Tailscale address)
                self.send_header("Set-Cookie", f"{COOKIE}={cookie_value}; Path=/; Max-Age=31536000; Secure; HttpOnly; SameSite=Lax")
            self.end_headers()
            self.wfile.write(data)

        def _send_range(self, target: Path, kind: str):
            """A video, in the parts the player asks for (it needs ranges to seek; Safari won't play without them)."""
            size = target.stat().st_size
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
            start, end = 0, size - 1
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
                else:  # the last n bytes
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", kind)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if m:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Cache-Control", "private, max-age=86400")
            self.end_headers()
            try:
                with open(target, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left:
                        chunk = f.read(min(left, 1 << 20))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the player moved on (seeked, or the page closed)

        def do_GET(self):
            last_seen[0] = time.time()
            self._remember = False
            path = urllib.parse.urlparse(self.path).path
            if path == "/health":
                return self._send(200, b"ok", "text/plain")
            if path in ("/icon.png", "/apple-touch-icon.png", "/icon-192.png"):  # app icons only: fetched without the token
                # "app_icon": another look for a second ai, e.g. "cloud" serves web/icon-cloud.png (the cloud box)
                look = re.sub(r"[^a-z0-9]", "", str(ai.CONFIG.get("app_icon") or "").lower())
                stem = f"icon-{look}" if look else "icon"
                icon = Path(__file__).resolve().parent / "web" / (f"{stem}-192.png" if path == "/icon-192.png" else f"{stem}.png")
                if not icon.is_file():
                    return self._send(404, b"Not found.", "text/plain")
                return self._send(200, icon.read_bytes(), "image/png")
            m_board = re.fullmatch(r"/d/([0-9a-f]{16})/f/(.+)", path)
            if m_board:  # a draft board's files (drafts.py): its unguessable id is the key, so a draft's sandboxed frame
                # (no cookies) loads its own scripts and pictures; the board page, picks and Send need the sign-in
                import drafts
                f = drafts.file_of(ai.RUNS, m_board.group(1), urllib.parse.unquote(m_board.group(2)))
                if not f:
                    return self._send(404, b"Not found.", "text/plain")
                import mimetypes
                kind = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                # a draft page first gets drafts.SHIM, so it can draw the board's pictures inside its sealed frame
                return self._send(200, drafts.served(f), kind + ("; charset=utf-8" if kind.startswith("text/") or kind.endswith("javascript") else ""),
                                  cors=True)
            if path in ("/sw.js", "/badge.png"):  # ai's own notifications (webpush.py): no secret in either
                f = Path(__file__).resolve().parent / "web" / path.lstrip("/")
                if not f.is_file():
                    return self._send(404, b"Not found.", "text/plain")
                return self._send(200, f.read_bytes(), "text/javascript" if path == "/sw.js" else "image/png")
            if path == "/app.webmanifest":  # what makes Android browsers offer Install (https only); no secret in it
                # "app_name": a second ai (the cloud box, 2026-11-13) installs as its own app beside the Mac's "ai"
                app_name = str(ai.CONFIG.get("app_name") or "ai")
                manifest = {"name": app_name, "short_name": app_name, "id": "/", "start_url": "/", "scope": "/",
                            "display": "standalone", "background_color": "#120f1d", "theme_color": "#120f1d",
                            # "maskable": the picture fills the launcher's shape (its >_ sits inside the safe middle).
                            # Without it Android shrank it into a circle of its own, small and ringed (2026-11-01).
                            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                                      {"src": "/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                                      {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
                                      {"src": "/icon.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}
                return self._send(200, json.dumps(manifest).encode(), "application/manifest+json")
            if not self._ok():
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                there = board_elsewhere(ai.CONFIG, path, self.headers.get("Host") or "")
                if there:  # a board link on the plain http address, which can't keep a sign-in (2026-11-21): the
                    # https one, where his phone is signed in
                    self.send_response(302)
                    self.send_header("Location", there)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.end_headers()
                    return
                if (q.get("c") or [""])[0]:  # a notification's link code that is too old (or not from this Mac)
                    why = ("This link has expired: links in notifications work for two days, and only until a browser "
                           "is signed in.\n\nTo sign this browser in for good, open the full link once (the https one "
                           "with ?t=, from `ai remote` on the Mac). After that this address opens without it. "
                           "Opening the http://100… link doesn't count: each address signs in on its own.")
                elif (q.get("t") or [""])[0]:
                    why = "That ?t= link isn't this Mac's current one. Run `ai remote` on the Mac for the right link."
                else:
                    why = ("This browser isn't signed in to ai yet.\n\nOn a phone or laptop that is: open this page, tap "
                           "Settings, then Get link under Devices, and send that link here. Open it once and this address "
                           "opens without it from then on.\n\n(Or the full https link with ?t=, from `ai remote` on the "
                           "machine running ai.)")
                return self._send(403, why.encode(), "text/plain; charset=utf-8")
            if self._by_code and path != "/api/icon.png":  # signed in by a notification's code: the same page again
                # without it, cookie set (a notification's icon is fetched by the phone itself: served as it is)
                parsed = urllib.parse.urlparse(self.path)
                rest = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(parsed.query) if k != "c"])
                self.send_response(303)
                self.send_header("Location", parsed.path + (f"?{rest}" if rest else ""))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Set-Cookie", f"{COOKIE}={cookie_value}; Path=/; Max-Age=31536000; Secure; HttpOnly; SameSite=Lax")
                self.end_headers()
                return
            # the token goes into a page's links only if it came in the link: a page reached by the cookie never shows it
            t = urllib.parse.quote(secret) if self._remember else ""
            shown = secret if self._remember else ""  # what a page's own script may know
            import webapp  # the ai window as an app: its page at / and /c/<chat>, and its data under /api
            if path in ("/api/phoneshot", "/api/phoneshot/thumb"):  # a fresh screenshot on the phone that asks (phoneshots.py)
                import phoneshots
                ip = phoneshots.caller_ip(self.client_address[0], self.headers)
                if path == "/api/phoneshot":
                    return self._send(200, json.dumps(webapp.phoneshot_offer(ai, ip)).encode(), "application/json")
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                return self._send(*webapp.phoneshot_thumb(ai, ip, (q.get("id") or [""])[0][:40]))
            answer = webapp.get(ai, path, urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
            if answer:
                return self._send(*answer)
            if path == "/digest":
                latest = ai.RUNS / "digests" / "latest.html"
                if not latest.is_file():
                    return self._send(404, b"No digest yet.", "text/plain")
                data = latest.read_bytes().replace(b'href="file://', b'data-file="')  # report links are Mac-only
                return self._send(200, data)
            if path == "/":
                return self._send(200, home_page(ai, t, shown))
            if path == "/part/list":
                listing, running_n, need = chats_list_html(ai, t)
                return self._send(200, json.dumps({"list": listing, "counts": counts_html(running_n, need)}).encode(),
                                  "application/json")
            if path == "/shot":  # a picture or video from a conversation: ai's own picture folders, or one an answer
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)  # links to inside your projects
                asked = (q.get("p") or [""])[0]
                target = Path(asked).expanduser().resolve()
                allowed = [(ai.RUNS / "shots").resolve(), Path(ai.ROOT).expanduser().resolve()]
                if not any(a in target.parents for a in allowed) or not target.is_file():
                    target = ai.images.linked_copy(asked)  # a picture an answer linked from /tmp, kept (keep_linked)
                    if target is None:
                        return self._send(404, b"Not found.", "text/plain")
                kind = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                        ".gif": "image/gif"}.get(target.suffix.lower())
                video = {v: k for k, v in ai.images.VIDEO_KINDS.items()}.get(target.suffix.lower())
                if video:
                    return self._send_range(target, video)
                if not kind:
                    return self._send(403, b"Not allowed.", "text/plain")
                # ai's own kept copies are written once under a new name (images.keep): kept by the browser, so the
                # chat's redraw every ~2 s doesn't fetch them again and they don't lose and regain their height under
                # what he reads (2026-11-25). A picture inside a project may change under the same name: not kept.
                kept = (ai.RUNS / "shots").resolve() in target.parents
                return self._send(200, target.read_bytes(), kind, cache="private, max-age=86400, immutable" if kept else "")
            mc = re.fullmatch(r"/c/([A-Za-z0-9-]+)", path)
            if mc:
                view = ai.find_view(mc.group(1))
                if not view:
                    return self._send(404, _page("Not found", f'<p><a href="/?t={t}">← chats</a></p><p>That chat is gone.</p>'))
                if view["kind"] == "ai":
                    ai.mark_chat_seen(view["chat"])  # read on the phone: it leaves "Needs you"
                    if view.get("live"):
                        ai.mark_seen(ai.job_folder(view))
                return self._send(200, chat_page(ai, view, t, shown))
            m = re.fullmatch(r"/p/([a-z0-9]+)(/log|/report(/.*)?)?", path)
            if not m or not (folder := project_from(m.group(1))):
                return self._send(404, b"Not found.", "text/plain")
            job = ai.read_job(folder) or {}
            if m.group(2) is None or (m.group(2) or "").startswith("/report"):
                ai.mark_seen(folder)  # read on the phone: it leaves "Needs you"
            if m.group(2) == "/log":
                text = ai.log_file(folder).read_text(errors="replace") if ai.log_file(folder).exists() else ""
                state = ai.state_of(job) if job else "none"
                return self._send(200, json.dumps({"state": state, "log": ANSI.sub("", text)[-20000:]}).encode(),
                                  "application/json")
            if m.group(2) and m.group(2).startswith("/report"):
                page = Path(job.get("report") or "")
                if not page.is_file():
                    return self._send(404, b"No report yet.", "text/plain")
                rest = (m.group(3) or "/").lstrip("/") or "index.html"
                target = (page.parent / rest).resolve()
                if page.parent.resolve() not in target.parents and target != page.resolve():
                    return self._send(403, b"Not allowed.", "text/plain")
                kind = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                        ".gif": "image/gif"}.get(target.suffix.lower(), "text/html; charset=utf-8")
                data = target.read_bytes()
                if target.suffix == ".html":  # images are relative: keep the token on them
                    data = re.sub(rb'src="([^"/][^"]*)"', lambda mm: b'src="/p/' + m.group(1).encode() + b"/report/"
                                  + mm.group(1) + b"?t=" + t.encode() + b'"', data)
                return self._send(200, data, kind)
            s = ai.slug(folder)
            report = f'<a href="/p/{s}/report?t={t}">Open the report →</a>' if job.get("report") else ""
            summary = ai.sessions.summary_line(job, 300) if job.get("ended") else ""
            summary_html = f'<p><b>{html.escape(summary)}</b></p>' if summary else ""
            ahead = ai.sessions.ahead_of_main(folder) if job.get("status") == "done" else 0
            side_html = ""
            if ahead:
                try:
                    main_name = ai.main_of(folder).name
                except Exception:
                    main_name = "the main project"
                side_html = (f'<div class="card" id="side"><b>Side copy</b><p class="dim">{ahead} commit{"" if ahead == 1 else "s"} '
                             f'not in {html.escape(main_name)} yet. Dropping keeps the work on its branch.</p>'
                             f'<div class="row"><button class="go" onclick="side(\'merge\')">Merge into {html.escape(main_name)}</button>'
                             f'<button class="stop" onclick="side(\'drop\')">Drop the copy</button></div></div>')
            body = f"""<p><a href="/?t={t}">← chats</a></p><h1>{html.escape(job.get('title') or folder.name)}</h1>
<p class="dim" id="task">{html.escape(ai.one_line(job.get('task', ''), 200))}</p>
{summary_html}<p>State: <b id="state">…</b> · {report}</p>{side_html}
<pre id="log">loading…</pre>
<textarea id="text" placeholder="Reply, or steer it while it works"></textarea>
<div class="row"><button onclick="send('auto')">Send</button><button class="urgent" onclick="send('urgent')">Urgent</button>
<button class="go" onclick="go()">Go ahead</button><button class="stop" onclick="send('stop')">Stop</button></div>
<p id="msg" class="dim"></p>
<script>
const T={json.dumps(shown)}, S={json.dumps(s)};
async function poll(){{try{{const r=await fetch(`/p/${{S}}/log?t=${{encodeURIComponent(T)}}`);const j=await r.json();
document.getElementById('state').textContent=j.state;const el=document.getElementById('log');const atEnd=el.scrollTop+el.clientHeight>=el.scrollHeight-40;
el.textContent=j.log||'(empty)';if(atEnd)el.scrollTop=el.scrollHeight;}}catch(e){{}}}}
async function send(mode,text){{text=text??document.getElementById('text').value.trim();
if(!text&&mode!=='stop'){{document.getElementById('msg').textContent='Type something first.';return}}
const r=await fetch(`/p/${{S}}/send?t=${{encodeURIComponent(T)}}`,{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},
body:new URLSearchParams({{mode,text}})}});document.getElementById('msg').textContent=await r.text();
if(r.ok)document.getElementById('text').value='';poll();}}
function go(){{send('auto','go ahead')}}
function side(mode){{if(!confirm(mode==='merge'?'Merge this side copy into the main project?':'Drop this side copy? Its work stays on its branch.'))return;send(mode,'-')}}
poll();setInterval(poll,3000);
</script>"""
            return self._send(200, _page(folder.name, body))

        def _voice(self):
            """The mic button. A whole clip in, its words out; or, while you speak (?live=<id>&at=<bytes sent before>
            &from=<seconds already final>, &final=1 for the last piece), the next piece in and the words so far out
            ({"live": true, "text", "cut", "tail"}); or ?warm=1 when the mic is tapped, to load the model early."""
            import tempfile
            import voice
            say = lambda code, msg: self._send(code, json.dumps({"msg": msg}).encode(), "application/json")
            ask = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            arg = lambda name: (ask.get(name) or [""])[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if arg("warm"):
                if 0 < length <= voice.MAX_BYTES:
                    self.rfile.read(length)
                voice.warm()
                return self._send(200, b'{"warm": true}', "application/json")
            rid = arg("live")
            if not (0 < length <= voice.MAX_BYTES) and not (rid and arg("final") and length == 0):
                return say(413, "That recording is empty or too long.")
            data = self.rfile.read(length) if length else b""  # read whatever the answer, so the browser gets it rather than a reset
            kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            suffix = {"audio/webm": ".webm", "video/webm": ".webm", "audio/mp4": ".m4a", "video/mp4": ".m4a",
                      "audio/x-m4a": ".m4a", "audio/aac": ".m4a", "audio/ogg": ".ogg", "audio/wav": ".wav",
                      "audio/mpeg": ".mp3"}.get(kind) or (".audio" if kind.startswith("audio/") else None)
            if not suffix:
                return say(415, "That browser recorded in a format I can't read.")
            if rid:
                try:
                    path = voice.live_add(rid, int(arg("at") or 0), data, suffix)
                    start = float(arg("from") or 0)
                except ValueError:
                    return say(409, "That recording got out of step.")
                before = urllib.parse.unquote(self.headers.get("X-Voice-Before") or "")
                try:
                    got = voice.transcribe_live(path, start, bool(arg("final")), before,
                                                full=self.headers.get("X-Voice-Full") == "1")  # (a page that takes "full")
                except RuntimeError as exc:
                    return say(503, str(exc))
                except Exception as exc:
                    return say(500, f"Couldn't turn that into text ({type(exc).__name__}).")
                return self._send(200, json.dumps({"live": True, **got}).encode(), "application/json")
            with tempfile.NamedTemporaryFile(suffix=suffix, prefix="ai-voice-") as f:
                f.write(data)
                f.flush()
                try:
                    text = voice.transcribe(Path(f.name))
                except RuntimeError as exc:
                    return say(503, str(exc))
                except Exception as exc:  # anything else: still an answer, never a dropped connection
                    return say(500, f"Couldn't turn that into text ({type(exc).__name__}).")
            return self._send(200, json.dumps({"text": text}).encode(), "application/json")

        def _alarmy_pair(self):
            """The Alarmy remote page hands ai his sign-in (alarmy.py): its one-time code from Settings is its whole
            permission; answered for that page's origin only (no cookie is sent or set)."""
            self._remember = self._by_cookie = self._by_code = self._by_tailscale = False
            import alarmy
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)) or b"{}")
            except ValueError:
                body = {}
            code, reply = alarmy.pair(body if isinstance(body, dict) else {})
            data = json.dumps(reply).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", alarmy.ORIGIN)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _explain_cors(self) -> str | None:
            """The study page's origin when it may call /explain (Rohit's rohit-*.pages.dev sites, or a local copy)."""
            import explain
            origin = self.headers.get("Origin")
            return origin if explain.allowed_origin(origin) else None

        def do_OPTIONS(self):
            # A study site's ✦ Explain asks first (a cross-site POST with a token header): only /explain answers yes.
            origin = self._explain_cors() if urllib.parse.urlparse(self.path).path == "/explain" else None
            self.send_response(204 if origin else 403)
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "POST")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")  # Chrome's local network check
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Vary", "Origin")
            self.end_headers()

        def _explain(self):
            """POST /explain from a study site: Claude explains a passage on Rohit's plan (explain.py, its own process,
            started with a clean environment; it checks the plan sign-in itself and refuses rather than bill credits).
            Allowed only from one of his study sites' exact origins (browsers set Origin; a page can't fake it) and only
            for him, through Tailscale's https address from his own account. No token: the remote token opens all of ai
            and has no place in a web page (review, 2026-12-06). At most 2 at once and 60 an hour. The answer streams
            back as server-sent events, with a comment line straight away and every 5 s so the page knows the Mac is
            there and a closed panel is noticed quickly."""
            origin = self._explain_cors()
            if not origin or not tailscale_says_owner(ai.CONFIG, self.client_address[0], self.headers):
                return self._explain_refuse(origin, 403, "Not allowed: open the study site on a device signed in to your tailnet")
            try:
                length = int(self.headers.get("Content-Length") or "")
            except ValueError:
                length = -1
            if not 0 < length <= 250_000:
                return self._explain_refuse(origin, 413, "That request is too large")
            now = time.time()
            with explain_lock:
                explain_times[:] = [t for t in explain_times if now - t < 3600]
                if len(explain_times) >= 60:
                    return self._explain_refuse(origin, 429, "Explain's hourly limit on the Mac (60) is used up")
                if not explain_slots.acquire(blocking=False):
                    return self._explain_refuse(origin, 429, "Two answers are already running on the Mac; try again in a moment")
                explain_times.append(now)
            try:
                body = self.rfile.read(length)
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(b": started\n\n")
                self.wfile.flush()
                import planauth
                env = planauth.clean_env()
                env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
                err = open(STATE / "runs" / "explain.err", "ab") if (STATE / "runs").is_dir() else subprocess.DEVNULL
                # Its own process group, so stopping it also stops the claude CLI it starts; never longer than 5 minutes.
                proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve().parent / "explain.py")], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=err, env=env, start_new_session=True)

                def stop():
                    try:
                        os.killpg(proc.pid, 9)  # the group, even after explain.py itself has ended (its CLI may not have)
                    except (ProcessLookupError, PermissionError):
                        pass

                guard = threading.Timer(300, stop)
                guard.start()
                ended = [False]
                beat_stop = threading.Event()
                write_lock = threading.Lock()

                def heartbeat():
                    while not beat_stop.wait(5):
                        try:
                            with write_lock:
                                self.wfile.write(b": still working\n\n")
                                self.wfile.flush()
                        except OSError:
                            stop()  # the page is gone: stop the answer now, not after 5 minutes
                            return

                threading.Thread(target=heartbeat, daemon=True).start()
                try:
                    proc.stdin.write(body)
                    proc.stdin.close()
                    for line in iter(proc.stdout.readline, b""):
                        if line.startswith(b"data: {\"done\"") or line.startswith(b"data: {\"error\""):
                            ended[0] = True
                        with write_lock:
                            self.wfile.write(line)
                            self.wfile.flush()
                    if not ended[0]:  # ended without saying why (crashed, killed by the guard): say so
                        with write_lock:
                            self.wfile.write(b'data: {"error": "The answer stopped on the Mac (see runs/explain.err)"}\n\n')
                except OSError:
                    pass  # the page closed the panel
                finally:
                    beat_stop.set()
                    guard.cancel()
                    stop()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                    if err is not subprocess.DEVNULL:
                        err.close()
            finally:
                explain_slots.release()

        def _explain_refuse(self, origin, code: int, msg: str):
            self.send_response(code)
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(json.dumps({"error": msg}).encode())

        def do_POST(self):
            last_seen[0] = time.time()
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/explain":  # a study site's ✦ Explain: its own token check and origin check
                return self._explain()
            if parsed.path == "/ping":  # a notification's "Try a button": proves a tap reaches ai, sends nothing anywhere
                key = (urllib.parse.parse_qs(parsed.query).get("a") or [""])[0]
                rec = take_answer_code(key)
                if not rec or not rec.get("ping"):
                    return self._send(403, b"That button has been used already, or is too old.", "text/plain")
                push(ai, {"title": "Buttons work", "message": "Your tap reached ai on the Mac. Answer buttons on ai's "
                          "notifications send the same way.", "priority": 2, "click": phone_link(ai.CONFIG, "/") or "/",
                          "_meta": {"away_ok": True}})
                return self._send(200, b"ok", "text/plain")
            if parsed.path == "/api/alarmy/pair":  # the Alarmy page hands ai his sign-in: its one-time code is its permission
                return self._alarmy_pair()
            if parsed.path == "/phone":  # the phone queue's Go ahead / Wait 10 min, away's I'm back: its one-time key
                self._remember = self._by_cookie = self._by_code = self._by_tailscale = False
                key = (urllib.parse.parse_qs(parsed.query).get("a") or [""])[0]
                rec = take_answer_code(key)
                import phonequeue
                code, msg = phonequeue.push_button(ai, rec) if rec and rec.get("phone_act") else \
                    (403, "That button has been used already, or is too old.")
                return self._send(403 if code == 403 else 200, msg.encode("utf-8"), "text/plain; charset=utf-8")
            if parsed.path in ("/answer", "/remind"):  # a push's answer or Tomorrow button: its one-time key is its whole permission
                self._remember = self._by_cookie = self._by_code = self._by_tailscale = False
                key = (urllib.parse.parse_qs(parsed.query).get("a") or [""])[0]
                code, msg = (answer_from_push if parsed.path == "/answer" else remind_from_push)(ai, key)
                # a refusal the receipt push explains still answers 200, so ntfy clears the push it came from
                # (it clears only after a 2xx); only a bad or used-up key is an error
                return self._send(403 if code == 403 else 200, msg.encode("utf-8"), "text/plain; charset=utf-8")
            if not self._ok():
                return self._send(403, b"Not allowed.", "text/plain")
            # let in by the cookie or by Tailscale alone: only from the page itself, never a form on some other site
            # (review, 2026-11-14: Tailscale's identity skipped this, so a page he opened could start a job on the box)
            if (self._by_cookie or self._by_tailscale) \
                    and self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self._send(403, b"Not allowed.", "text/plain")
            parsed = urllib.parse.urlparse(self.path)
            t = urllib.parse.quote(secret) if self._remember else ""  # (as in do_GET)
            if parsed.path.startswith("/api/plan/reset/") and not reset_request_allowed(self.headers):
                return self._send(403, b"Open the reset confirmation in ai first.", "text/plain")
            if parsed.path == "/api/voice":  # the mic button: a clip in, its words out (Whisper on this Mac)
                return self._voice()
            if parsed.path == "/api/memory/export":  # Settings: a ChatGPT or Claude data export, streamed to disk
                import memimport
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                name = urllib.parse.unquote(self.headers.get("X-File-Name") or "")
                code, reply = memimport.save_upload(name, length, self.rfile.read)
                if code == 200:
                    memimport.start(reply["job"], sys.executable, Path(__file__).resolve().parent / "ai.py")
                else:
                    self.close_connection = True
                return self._send(code, json.dumps(reply).encode(), "application/json")
            if parsed.path == "/api/upload":  # a video from the + button, streamed to disk before it is sent
                import webapp
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                code, reply = webapp.save_video(ai, kind, length, self.rfile.read)
                if code != 200:
                    self.close_connection = True  # whatever of the upload is still unread isn't read as a request
                return self._send(code, json.dumps(reply).encode(), "application/json")
            if parsed.path.startswith("/api/"):
                import webapp
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                except ValueError:
                    body = {}
                if parsed.path == "/api/phoneshot/take":  # his tap on the chip: the file comes off the phone that asks
                    import phoneshots
                    ip = phoneshots.caller_ip(self.client_address[0], self.headers)
                    code, reply = webapp.phoneshot_take(ai, ip, str((body if isinstance(body, dict) else {}).get("id") or "")[:40])
                    return self._send(code, json.dumps(reply).encode(), "application/json")
                answer = webapp.post(ai, parsed.path, body if isinstance(body, dict) else {}, project_from)
                return self._send(*answer) if answer else self._send(404, b"Not found.", "text/plain")
            if parsed.path == "/new" or re.fullmatch(r"/c/[A-Za-z0-9-]+/send", parsed.path):
                length = int(self.headers.get("Content-Length") or 0)
                form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8")) if length else {}
                field = lambda k, d="": ((form.get(k) or [d])[0]).strip()
                try:
                    if parsed.path == "/new":
                        folder = project_from(field("folder"))
                        if not folder:
                            code, reply = 404, {"msg": "That project isn't there any more."}
                        else:
                            code, reply = new_job(ai, folder, field("task"), field("model"), t)
                    else:
                        view = ai.find_view(parsed.path.split("/")[2])
                        if not view:
                            code, reply = 404, {"msg": "That chat is gone."}
                        else:
                            code, reply = send_to_chat(ai, view, field("mode", "auto"), field("text"), t)
                except SystemExit as exc:  # ai.start refused (the project is busy, or gone)
                    code, reply = 409, {"msg": str(exc).split(" Watch it:")[0]}  # the terminal commands don't apply here
                except Exception as exc:  # never leave the phone with an empty reply
                    import traceback
                    traceback.print_exc()
                    code, reply = 500, {"msg": f"Something went wrong on the Mac: {exc}"}
                return self._send(code, json.dumps(reply).encode(), "application/json")
            m = re.fullmatch(r"/p/([a-z0-9]+)/send", parsed.path)
            if not m or not (folder := project_from(m.group(1))):
                return self._send(404, b"Not found.", "text/plain")
            length = int(self.headers.get("Content-Length") or 0)
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8")) if length else {}
            query = urllib.parse.parse_qs(parsed.query)
            mode = ((form.get("mode") or query.get("mode") or ["auto"])[0])
            text = ((form.get("text") or query.get("text") or [""])[0]).strip()
            code, said = project_send(ai, folder, mode, text)
            return self._send(code, said.encode(), "text/plain")

    class CountingServer(ThreadingHTTPServer):
        """Counts a connection from the moment it is accepted (here, before its thread starts) until it is answered and
        closed, so a restart decided in between still sees it."""
        def process_request(self, request, client_address):
            with inflight_lock:
                inflight[0] += 1
            try:
                super().process_request(request, client_address)
            except BaseException:
                with inflight_lock:
                    inflight[0] -= 1
                raise

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                with inflight_lock:
                    inflight[0] -= 1

    server = CountingServer((ip, PORT), Handler)
    server.timeout = 60
    print(f"phone remote on http://{ip}:{PORT} (Tailscale only)", flush=True)
    # The same page on this Mac's own loopback, for Tailscale's https address (`tailscale serve --https=8443
    # http://127.0.0.1:47615`): Tailscale can't reach the Mac's own 100.x address from inside, so a proxy to it hung.
    # Only this Mac can connect there, and the token is still needed.
    local = None
    try:
        local = CountingServer(("127.0.0.1", PORT), Handler)
        threading.Thread(target=local.serve_forever, daemon=True).start()
    except OSError as exc:
        print(f"no loopback listener ({exc}): the https address won't work", flush=True)
    code_dir = Path(ai.__file__).resolve().parent
    reminded = [0.0]
    real_server = False  # his own server: not a quiet test copy, nor one on another port (idle compaction too)
    try:  # the phone queue and away mode (phonequeue.py): its own thread, so a glow's adb never holds a request. Only
        # in his real server: a quiet test server or one on another port would hide his glow and wake his chats
        import phonequeue
        real_server = phonequeue.should_tick(PORT, REAL_PORT)
        if real_server:
            phonequeue.start_ticker(ai)
        else:
            print("phone queue: not run in this server (quiet, or not the real port)", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"phone queue didn't start: {exc}", flush=True)
    limit_tick = None  # which chats this server starts when a plan limit resets (limitwait.tick_scope): all only in his
    try:  # real server, as the phone queue; a loopback or worktree copy would run its own ai.py on his chat
        import limitwait
        limit_tick = limitwait.tick_scope(real_server)
        if limit_tick != "all":
            print(f"plan-limit wakes: {'test chats only' if limit_tick else 'not run'} in this server (quiet, or not "
                  "the real port)", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"plan-limit wakes didn't start: {exc}", flush=True)
    compacted = [time.time()]  # the first idle-compaction look comes a minute after the server starts
    linked = [time.time() - 540, False]  # chat history (history.py): first pass a minute after start; [1]: one running
    alarmed = [time.time() - 3300, False]  # plan-reset alarms (alarmy.py): first look five minutes after start, then hourly
    limited = [time.time() - 120, False]  # a weekly limit at 97% (alarmy.limit_pass): every five minutes
    signed = [time.time() - 540, False]  # Claude Code's sign-in ending or gone (signin.py): a minute after start, then every 10 min
    scanned = [time.time() - 900]
    catalog_at = [0.0]  # the first look a moment after the server starts, then every few hours
    gemini_at = [0.0]  # Gemini's list (refresh_gemini): the first look a moment after the start, then every 10 minutes
    revived_at = [time.time() - 30]  # the first look half a minute after the server starts, then every minute
    reviving = threading.Lock()

    def revive_jobs():
        if not reviving.acquire(blocking=False):
            return
        try:
            import revive
            for chat in revive.sweep(ai):
                print(f"auto-resume: carried on chat {chat} after its run stopped unexpectedly", flush=True)
            import procs
            for pid in procs.expire(ai.RUNS, float(ai.settings.load().get("server_hours") or procs.KEEP_HOURS)):
                print(f"stopped a server a job left running more than its hours ago (pid {pid})", flush=True)
            import previews  # preview links and recorders chats set up as launchd services: gone after a day
            gone = previews.sweep(hours=float(ai.settings.load().get("preview_hours") or previews.HOURS))
            if gone:
                print(f"removed preview services: {previews.describe(gone)}", flush=True)
        except Exception as exc:  # never take the page down over it
            print(f"auto-resume check failed, carrying on: {exc}", flush=True)
        finally:
            reviving.release()

    def refresh_models():
        """New Claude models into the pickers, without a restart (chats.refresh_claude_catalog, apply_catalog)."""
        try:
            found = ai.chats.refresh_claude_catalog(ai.STATE / "api-key")
            moved = ai.chats.apply_catalog(ai.MODEL_ALIASES, found) if found else []
            if moved:
                print(f"new Claude model(s) in the pickers: {', '.join(moved)}", flush=True)
            import codex_agent  # ChatGPT's: Codex's own model/list (2026-11-18)
            new = codex_agent.refresh_gpt_catalog()
            if new:
                print(f"new ChatGPT model(s) in the pickers: {', '.join(new)}", flush=True)
        except Exception as exc:  # never take the page down over the model list
            print(f"model list check failed, carrying on: {exc}", flush=True)  # the first scan for repeated corrections five minutes after it starts, then every 20

    def refresh_gemini():
        """Gemini's: agy's own list, asked again once it is 50 minutes old (agy_server.refresh_catalog, 2026-11-23:
        Gemini 4 Carbon reached his plan and the pickers kept the morning's list until a restart)."""
        try:
            import agy_server
            new = agy_server.refresh_catalog()
            if new:
                print(f"new Gemini model(s) in the pickers: {', '.join(new)}", flush=True)
        except Exception as exc:  # never take the page down over the model list
            print(f"Gemini model list check failed, carrying on: {exc}", flush=True)
    while True:
        server.handle_request()
        if ai.code_changed():  # ai was updated (a commit): start again on the new code (a running job is unaffected)
            # but not in the middle of answering someone: a new chat started at that moment (2026-11-02) began its job
            # and its reply never reached the phone, which put the message back and said the Mac couldn't be reached
            waited = time.time()
            while (inflight[0] or CLEARING[0]) and time.time() - waited < 60:  # and clears being sent (clear_push)
                time.sleep(0.05)
            print(f"ai's code changed: restarting on the new version"
                  f"{f' (waited {time.time() - waited:.1f} s for {inflight[0] or 'the'} request(s) under way)' if time.time() - waited > 0.1 else ''}", flush=True)
            server.server_close()
            if local:
                local.server_close()
            os.execv(sys.executable, [sys.executable, "-I", str(code_dir / "ai.py"), "_serve"])
        if time.time() - reminded[0] > 30:  # the loop turns once per request (the window polls): look twice a minute
            reminded[0] = time.time()
            try:
                ai.fire_reminders()
            except Exception as exc:  # a reminder must never take the page down
                print(f"reminders failed, carrying on: {exc}", flush=True)
            try:  # a chat that waited for another chat's reply wakes when it comes (peers.due_wakes, 2026-11-22)
                wake_waiting(ai, code_dir)
            except Exception as exc:  # noqa: BLE001
                print(f"waking waiting chats failed, carrying on: {exc}", flush=True)
            if limit_tick:  # a chat a plan limit stopped carries on when that limit resets (limitwait.py, 2026-11-24)
                try:
                    import limitwait
                    limitwait.wake_due(ai, code_dir, only_test=limit_tick != "all")
                except Exception as exc:  # noqa: BLE001
                    print(f"carrying on after a limit reset failed, carrying on: {exc}", flush=True)
            if real_server:  # a chat's own wake-up (wake_me, wakeups.py, 2026-11-24): only his real server, as the
                try:  # limit wakes and idle compaction (a test copy sharing his state would wake his chats with its code)
                    wake_own(ai, code_dir)
                except Exception as exc:  # noqa: BLE001
                    print(f"chats' own wake-ups failed, carrying on: {exc}", flush=True)
            if time.time() - revived_at[0] > 60:  # a job that died carries on by itself (revive.py, 2026-11-18)
                revived_at[0] = time.time()
                threading.Thread(target=revive_jobs, daemon=True).start()
            if time.time() - catalog_at[0] > ai.chats.CATALOG_MAX_AGE:  # Anthropic's model list: new Claude models
                catalog_at[0] = time.time()
                threading.Thread(target=refresh_models, daemon=True).start()
            if time.time() - gemini_at[0] > 600:  # Gemini's: a look every 10 minutes, agy asked within the hour
                gemini_at[0] = time.time()
                threading.Thread(target=refresh_gemini, daemon=True).start()
            if time.time() - scanned[0] > 1200 and ai.settings.load().get("suggest_rules", True):
                scanned[0] = time.time()  # his repeated corrections, as suggested rules (lessons.py): its own process
                try:
                    import lessons
                    lessons.start_scan(sys.executable, code_dir / "ai.py")
                except Exception as exc:
                    print(f"lessons scan didn't start: {exc}", flush=True)
            if time.time() - linked[0] > 600 and not linked[1]:  # chat history links (history.py): every 10 minutes
                linked[0] = time.time()

                def link_pass():
                    linked[1] = True
                    try:
                        import history
                        history.refresh_all(budget=120)
                    except Exception as exc:
                        print(f"chat history pass failed: {exc}", flush=True)
                    finally:
                        linked[1] = False
                threading.Thread(target=link_pass, daemon=True).start()
            if time.time() - alarmed[0] > 3600 and not alarmed[1]:  # plan-reset alarms on his phone (alarmy.py)
                alarmed[0] = time.time()

                def alarm_pass():
                    alarmed[1] = True
                    try:
                        import alarmy
                        if alarmy.connected():
                            import plan
                            import webapp
                            import consolecredits
                            cached = consolecredits.current(ai.STATE, ai.RUNS) or {}
                            wallet = None if cached.get("failed") else cached.get("wallet")
                            for d in alarmy.reset_pass(plan.usage(), webapp.chatgpt_status(), wallet=wallet):
                                print(f"reset alarm: {d['title']} at {time.ctime(d['when'])}: {d.get('status')} "
                                      f"{d.get('message') or ''}", flush=True)
                    except Exception as exc:  # never take the page down over an alarm
                        print(f"reset alarm pass failed: {exc}", flush=True)
                    finally:
                        alarmed[1] = False
                threading.Thread(target=alarm_pass, daemon=True).start()
            if time.time() - limited[0] > 300 and not limited[1]:  # a weekly limit at 97%: an alarm (alarmy.limit_pass)
                limited[0] = time.time()

                def limit_alarm_pass():
                    limited[1] = True
                    try:
                        import alarmy
                        if alarmy.connected():
                            import plan
                            import webapp
                            # ChatGPT's reading redone at most every 30 min here: every 5 min started a Codex
                            # status process all day (2026-11-21 review)
                            for d in alarmy.limit_pass(plan.usage(), webapp.chatgpt_status(refresh_after=1800)):
                                print(f"limit alarm: {d['title']} at {time.ctime(d['when'])}: {d.get('status')} "
                                      f"{d.get('message') or ''}", flush=True)
                    except Exception as exc:  # never take the page down over an alarm
                        print(f"limit alarm pass failed: {exc}", flush=True)
                    finally:
                        limited[1] = False
                threading.Thread(target=limit_alarm_pass, daemon=True).start()
            if time.time() - signed[0] > 600 and not signed[1] and real_server:
                signed[0] = time.time()

                def signin_pass():  # (2026-11-29, Rohit: "Yes warn day before": the sign-in ended unannounced)
                    signed[1] = True
                    try:
                        import signin
                        told = signin.check(ai)
                        if told:
                            print(f"sign-in notice: {told}", flush=True)
                    except Exception as exc:  # never take the page down over it
                        print(f"sign-in check failed: {exc}", flush=True)
                    finally:
                        signed[1] = False
                threading.Thread(target=signin_pass, daemon=True).start()
            if time.time() - compacted[0] > 60 and real_server:
                compacted[0] = time.time()  # every minute, his real server only: a big idle chat compacts before its cache ends
                try:
                    ai.compact_idle()
                except Exception as exc:
                    print(f"background compaction failed, carrying on: {exc}", flush=True)
        try:
            busy = any(ai.running(ai.read_job_file(f)) for f in ai.RUNS.glob("*.json"))
            if not busy and limit_tick == "all":  # a chat waiting for a plan limit's reset: nothing else would start it
                import limitwait
                busy = limitwait.pending()
        except Exception as exc:  # never let a check take the phone page down
            print(f"check failed, carrying on: {exc}", flush=True)
            busy = True
        if not busy and time.time() - last_seen[0] > IDLE_QUIT and not os.environ.get("AI_SERVE_KEEP"):  # `ai app` keeps it
            print("idle for two hours: quitting", flush=True)
            return
