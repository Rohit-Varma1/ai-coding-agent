"""Plan-reset alarms on Rohit's phone through his Alarmy app (Rohit, 2026-11-20: "when any reset is ending 2 days
ago..create alarm... via Alarmy remote").

His plans' free limit resets expire (Claude's weekly and Fable resets, ChatGPT's full reset: the plan card's ↻). Two
days before one runs out, ai sets a one-time Alarmy alarm on his phone, named for it, so it gets used.

How it reaches the phone: the same way the Alarmy remote page (alarmy-remote.pages.dev) does. ai writes a "create"
command to Firestore under his account (users/{uid}/remoteCommands/{id}; Alarmy's rules allow only him) and asks the
relay (/api/wake) to wake the phone with a push; the phone sets the alarm and answers in the same document. Signed in
as him: once, in the remote page, he taps Allow on "ai on your Mac asks to set alarms" (opened from ai's Settings with
a one-time code), and the page hands ai his Firebase refresh token for that project, kept owner-only here.
"""

from __future__ import annotations

import datetime
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

STATE = Path.home() / ".config" / "claude-agent"
AUTH_FILE = STATE / "alarmy.json"  # {uid, refreshToken, apiKey, projectId, at}: owner-only
PAIR_FILE = STATE / "runs" / "alarmy-pair.json"  # the one-time code Settings made: {code, at}
MADE_FILE = STATE / "runs" / "alarmy-alarms.json"  # {key: {at, when, title, status, message}}
REMOTE = "https://alarmy-remote.pages.dev"
ORIGIN = REMOTE  # the only page that may hand ai his sign-in (webapp: /api/alarmy/pair)
PAIR_TTL = 15 * 60
LEAD = 2 * 86400  # two days before a reset runs out
RING_AT = (10, 0)  # at 10:00 that day, his time
_TOKEN: dict = {}


# ---------- pairing ----------

def new_pair_code() -> str:
    code = secrets.token_urlsafe(18)
    PAIR_FILE.parent.mkdir(parents=True, exist_ok=True)
    PAIR_FILE.write_text(json.dumps({"code": code, "at": time.time()}))
    return code


def connect_url(ai_base: str) -> str:
    """The remote page, asked to let ai set alarms (the page checks ai_base is his Tailscale address)."""
    return f"{REMOTE}/?" + urllib.parse.urlencode({"ai": new_pair_code(), "to": ai_base})


def pair(body: dict) -> tuple[int, dict]:
    """The remote page's hand-over: a one-time code from Settings, then his sign-in, kept owner-only."""
    try:
        want = json.loads(PAIR_FILE.read_text())
    except (OSError, ValueError):
        want = {}
    code = str(body.get("code") or "")
    if not want.get("code") or not secrets.compare_digest(code, str(want["code"])) or \
            time.time() - float(want.get("at") or 0) > PAIR_TTL:
        return 403, {"msg": "That link has run out. Open Settings › Connect Alarmy in ai again."}
    token, uid = str(body.get("refreshToken") or ""), str(body.get("uid") or "")
    api_key, project = str(body.get("apiKey") or ""), str(body.get("projectId") or "")
    if not (token and uid and api_key and project):
        return 400, {"msg": "Something was missing from the page."}
    PAIR_FILE.unlink(missing_ok=True)
    saved = {"uid": uid, "refreshToken": token, "apiKey": api_key, "projectId": project, "at": time.time()}
    try:
        _id_token(saved, force=True)  # proves the sign-in works before keeping it
    except Exception as exc:  # noqa: BLE001
        return 400, {"msg": f"ai couldn't sign in with it: {exc}"}
    _write_auth(saved)
    return 200, {"msg": "ai will set an alarm two days before a plan's reset runs out."}


def _write_auth(saved: dict) -> None:
    AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(AUTH_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(saved, fh)


def auth() -> dict | None:
    try:
        d = json.loads(AUTH_FILE.read_text())
        return d if d.get("refreshToken") and d.get("uid") else None
    except (OSError, ValueError):
        return None


def connected() -> bool:
    return auth() is not None


def disconnect() -> None:
    AUTH_FILE.unlink(missing_ok=True)


# ---------- signed in as him ----------

# Cloudflare (the relay, /api/wake) refuses Python's own user agent ("error code: 1010": the first real wake, 2026-11-20)
UA = "Mozilla/5.0 (Macintosh) ai-alarms/1.0"


def _post(url: str, data: bytes, headers: dict, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, data=data, headers={"user-agent": UA, **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw or b"{}")


def _id_token(saved: dict | None = None, force: bool = False) -> str:
    """A Firebase ID token for his account (an hour long), from the refresh token."""
    saved = saved or auth()
    if not saved:
        raise RuntimeError("Alarmy isn't connected (ai Settings › Connect Alarmy)")
    if not force and _TOKEN.get("uid") == saved["uid"] and time.time() < _TOKEN.get("until", 0) - 120:
        return _TOKEN["id"]
    got = _post(f"https://securetoken.googleapis.com/v1/token?key={urllib.parse.quote(saved['apiKey'])}",
                urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": saved["refreshToken"]}).encode(),
                {"content-type": "application/x-www-form-urlencoded"})
    _TOKEN.update(uid=saved["uid"], id=got["id_token"], until=time.time() + int(got.get("expires_in") or 3600))
    if got.get("refresh_token") and got["refresh_token"] != saved["refreshToken"] and auth():
        _write_auth({**saved, "refreshToken": got["refresh_token"]})
    return got["id_token"]


def _doc_url(saved: dict, path: str) -> str:
    return f"https://firestore.googleapis.com/v1/projects/{saved['projectId']}/databases/(default)/documents/{path}"


def create_alarm(when: float, title: str, wait: float = 90) -> dict:
    """Sets a one-time alarm on his phone at `when` (epoch seconds) named `title`: {"status", "message"}. The phone
    answers in the command's own document ("done", "failed" or "expired"); "pending" if it hasn't within `wait`."""
    saved = auth()
    if not saved:
        return {"status": "failed", "message": "Alarmy isn't connected"}
    token = _id_token(saved)
    cid = "ai_" + secrets.token_urlsafe(18).replace("-", "_")[:24]
    path = f"users/{saved['uid']}/remoteCommands/{cid}"
    name = f"projects/{saved['projectId']}/databases/(default)/documents/{path}"

    def i(v):
        return {"integerValue": str(int(v))}

    def s(v):
        return {"stringValue": str(v)}
    fields = {"schemaVersion": i(1), "action": s("create"), "alarmId": s(""), "occurrenceId": s(""),
              "scheduledAt": i(when * 1000), "revision": i(0), "expectedUpdatedAt": i(0), "expectedEffectiveAt": i(0),
              "minutes": i(0), "title": s(title[:200]), "status": s("pending")}
    body = {"writes": [{"update": {"name": name, "fields": fields}, "currentDocument": {"exists": False},
                        "updateTransforms": [{"fieldPath": "createdAt", "setToServerValue": "REQUEST_TIME"}]}]}
    _post(f"https://firestore.googleapis.com/v1/projects/{saved['projectId']}/databases/(default)/documents:commit",
          json.dumps(body).encode(), {"authorization": f"Bearer {token}", "content-type": "application/json"})
    try:  # wakes the phone; it also reads its commands on its own, so a failed wake isn't the end
        _post(f"{REMOTE}/api/wake", b"", {"authorization": f"Bearer {token}"})
    except Exception:  # noqa: BLE001
        pass
    return _answer(saved, path, token, wait, cid)


def delete_alarm(alarm_id: str, when: float, title: str = "", wait: float = 60) -> dict:
    """Deletes an alarm ai set (its id from the phone's answer, "id:<id>"; a new alarm is revision 1), as the remote
    page's Delete does: {"status", "message"}."""
    saved = auth()
    if not saved:
        return {"status": "failed", "message": "Alarmy isn't connected"}
    token = _id_token(saved)
    cid = "ai_" + secrets.token_urlsafe(18).replace("-", "_")[:24]
    path = f"users/{saved['uid']}/remoteCommands/{cid}"
    name = f"projects/{saved['projectId']}/databases/(default)/documents/{path}"
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    fields = {"schemaVersion": {"integerValue": "1"}, "action": {"stringValue": "delete"},
              "alarmId": {"stringValue": alarm_id}, "occurrenceId": {"stringValue": ""},
              "scheduledAt": {"integerValue": str(int(when * 1000))}, "revision": {"integerValue": "1"},
              "expectedUpdatedAt": {"integerValue": "0"}, "expectedEffectiveAt": {"integerValue": "0"},
              "minutes": {"integerValue": "0"}, "title": {"stringValue": title[:200]},
              "status": {"stringValue": "pending"}, "confirmedAt": {"timestampValue": stamp}}
    body = {"writes": [{"update": {"name": name, "fields": fields}, "currentDocument": {"exists": False},
                        "updateTransforms": [{"fieldPath": "createdAt", "setToServerValue": "REQUEST_TIME"}]}]}
    _post(f"https://firestore.googleapis.com/v1/projects/{saved['projectId']}/databases/(default)/documents:commit",
          json.dumps(body).encode(), {"authorization": f"Bearer {token}", "content-type": "application/json"})
    try:
        _post(f"{REMOTE}/api/wake", b"", {"authorization": f"Bearer {token}"})
    except Exception:  # noqa: BLE001
        pass
    return _answer(saved, path, token, wait, cid)


def _answer(saved: dict, path: str, token: str, wait: float, cid: str) -> dict:
    until = time.time() + wait
    while time.time() < until:
        time.sleep(3)
        try:
            req = urllib.request.Request(_doc_url(saved, path), headers={"authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=15) as r:
                f = (json.loads(r.read()).get("fields") or {})
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        status = (f.get("status") or {}).get("stringValue") or "pending"
        if status != "pending":
            return {"status": status, "message": (f.get("message") or {}).get("stringValue") or "", "id": cid}
    return {"status": "pending", "message": "The phone hasn't answered yet (asleep or offline?)", "id": cid}


def alarm_id(message: str) -> str:
    """The new alarm's id from the phone's answer ("Set “…” for Tue, Dec 8, 10:00 AM. id:<id>")."""
    import re
    m = re.search(r"\bid:([0-9a-f-]{36})", message or "")
    return m.group(1) if m else ""


# ---------- the plans' resets ----------

def resets(plan_view: dict, chatgpt_view: dict) -> list[dict]:
    """Each plan reset that can run out, soonest per kind: {"key", "name", "expires"}."""
    out = []
    for g in ((plan_view or {}).get("resets") or {}).get("groups") or []:
        if g.get("count") and g.get("expires"):
            kind = str(g.get("name") or "")
            name = f"Claude {kind.lower() if kind.lower() == 'weekly' else kind} reset".replace("  ", " ")
            out.append({"key": f"claude:{g.get('name')}:{int(g['expires'])}", "name": name, "expires": float(g["expires"])})
    r = (chatgpt_view or {}).get("resets") or {}
    if r.get("count") and r.get("expires"):
        out.append({"key": f"chatgpt:{r.get('title') or 'reset'}:{int(r['expires'])}", "name": "ChatGPT free reset",
                    "expires": float(r["expires"])})
    return out


def ring_time(expires: float, now: float | None = None, expiry_day: datetime.date | None = None) -> float | None:
    """When its alarm rings: 10:00 his time, two days before it runs out; sooner when that has passed (in 10 minutes,
    if there's still over an hour left); None when it's too late to be of use."""
    now = now or time.time()
    day = (expiry_day or datetime.datetime.fromtimestamp(expires).date()) - datetime.timedelta(days=2)
    at = datetime.datetime.combine(day, datetime.time(*RING_AT)).timestamp()
    if at > now + 120:
        return at
    soon = now + 600
    if soon >= expires - 3600:
        return None
    later = quiet_until(soon)  # his quiet hours, unless the reset would run out before they end (2026-11-21 review)
    return later if later and later < expires - 3600 else soon


def title_for(r: dict) -> str:
    left = datetime.datetime.fromtimestamp(r["expires"])
    return f"Use your {r['name']}: it runs out {left.strftime('%a %b')} {left.day}"


def _made() -> dict:
    try:
        return json.loads(MADE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save_changes(made, did):
    # The weekly-limit and expiry passes run in parallel. Preserve the other pass's records.
    if did:
        import safefile
        changed = {d["key"]: made[d["key"]] for d in did}
        safefile.update_json(MADE_FILE, lambda saved: saved.update(changed))


def _gone(key: str, current: list[dict], plan_view: dict, chatgpt_view: dict) -> bool:
    """Its reset was used (or ran out) before the alarm rang, judged only on clear evidence: the same kind now shows a
    different expiry (the next one), or the plan says none of that kind is left. A plan that couldn't be read (no
    resets in it at all) never counts, so a failed check can't delete his alarms."""
    engine, kind, expires = (key.split(":", 2) + ["", ""])[:3]
    if any(r["key"].startswith(f"{engine}:{kind}:") and r["key"] != key for r in current):
        return True
    if engine == "claude":
        res = (plan_view or {}).get("resets")
        if not isinstance(res, dict) or "count" not in res:
            return False
        group = next((g for g in res.get("groups") or [] if str(g.get("name")) == kind), None)
        return (group is None or not group.get("count")) and isinstance(res.get("groups"), list)
    if engine == "chatgpt":
        view = chatgpt_view or {}
        res = view.get("resets")
        # only a reading that says how many are left counts: "not said" (None) never deletes his alarm (2026-11-21 review)
        return (view.get("signed_in") is True and bool(view.get("rows")) and isinstance(res, dict) and "count" in res
                and not res.get("count"))
    return False


def reset_pass(plan_view: dict, chatgpt_view: dict, send=create_alarm, now: float | None = None,
               remove=None, wallet=None) -> list[dict]:
    """Sets the alarms not set yet (one per reset and expiry), and deletes one whose reset was used before it rang
    (Rohit, 2026-11-20: "not done bhi lets do it"). Returns what it did, for the log and tests."""
    if not connected():
        return []
    import settings
    if not settings.load().get("reset_alarms", True):
        return []
    remove = remove or delete_alarm
    made, did = _made(), []
    current = resets(plan_view, chatgpt_view)
    clock = now or time.time()
    credit_dates = None
    if wallet and wallet.get("console") and "expiries" in wallet and 0 <= clock - wallet["at"] < 7200:
        credit_dates = set()
        for grant in wallet["expiries"]:
            day = datetime.date.fromisoformat(grant["date"])
            # Use the displayed UTC calendar date; the provider only supplies a day.
            expires = datetime.datetime.combine(day, datetime.time(), datetime.timezone.utc).timestamp()
            key = f"credits:expiry:{day.isoformat()}"
            credit_dates.add(key)
            if day > datetime.datetime.fromtimestamp(clock, datetime.timezone.utc).date():
                current.append({"key": key, "expires": expires, "expiry_day": day, "title": f"Claude API credits expire {day:%b} {day.day} UTC · check remaining balance in ai"})
    for key, v in list(made.items()):
        aid = alarm_id(v.get("message") or "")
        if v.get("status") != "done" or not aid or float(v.get("when") or 0) <= clock + 60:
            continue  # (not set, or already rung or ringing: left as it is)
        if key.startswith("credits:expiry:"):
            if credit_dates is None or key in credit_dates:
                continue
        elif not _gone(key, current, plan_view, chatgpt_view):
            continue
        try:
            got = remove(aid, float(v["when"]), v.get("title") or "")
        except Exception as exc:  # noqa: BLE001
            got = {"status": "failed", "message": f"{type(exc).__name__}: {str(exc)[:160]}"}
        if got.get("status") == "done" or "already deleted" in str(got.get("message") or ""):
            made[key] = {**v, "status": "removed", "removed_at": time.time(), "removed": got.get("message") or ""}
        did.append({"key": key, "when": v.get("when"), "title": v.get("title"), "removed": True, **got})
    for r in current:
        if r["key"] in made and made[r["key"]].get("status") in ("done", "pending"):
            continue
        when = ring_time(r["expires"], now, r.get("expiry_day"))
        if when is None:
            continue
        title = r.get("title") or title_for(r)
        try:
            got = send(when, title)
        except Exception as exc:  # noqa: BLE001
            got = {"status": "failed", "message": f"{type(exc).__name__}: {str(exc)[:160]}"}
        made[r["key"]] = {"at": time.time(), "when": when, "title": title, **got}
        did.append({"key": r["key"], "when": when, "title": title, **got})
    _save_changes(made, did)
    return did


# ---------- a weekly limit nearly used up (Rohit, 2026-11-20: "how about when 3% remains alarm as well") ----------
LIMIT_AT = 97.0  # % used: 3% left
# Quiet hours, by the night they start: Monday to Thursday nights from 23:30 to 07:00 the next morning; Friday, Saturday and Sunday
# nights from midnight to 08:00. An alarm due inside them rings when they end.
QUIET_WEEKNIGHT = ((23, 30), (7, 0))  # Mon-Thu nights
QUIET_WEEKEND = ((0, 0), (8, 0))  # Fri, Sat, Sun nights: from midnight
FRESH = 1800  # s: only a reading this recent counts


def _weekly(plan_view: dict, chatgpt_view: dict, now: float) -> list[dict]:
    """The weekly limits with a real, fresh reading: {"key", "name", "pct", "resets"}. 5-hour limits are left out
    (they would ring too often), and so is Claude's estimate when Anthropic couldn't be read."""
    out = []
    pv = plan_view or {}
    if pv.get("source") == "claude" and now - float(pv.get("as_of") or 0) < FRESH:
        for r in pv.get("rows") or []:
            name = str(r.get("name") or "")
            if not name.lower().startswith("week"):
                continue
            label = "Claude Fable" if "fable" in name.lower() else "Claude week"
            out.append({"engine": "claude", "name": label, "pct": float(r.get("pct") or 0), "resets": r.get("resets")})
    cv = chatgpt_view or {}
    if cv.get("signed_in") is True and now - float(cv.get("as_of") or 0) < FRESH:  # a fresh reading only (2026-11-21 review)
        for r in cv.get("rows") or []:
            if str(r.get("name") or "").lower().startswith("week"):
                out.append({"engine": "chatgpt", "name": "ChatGPT week", "pct": float(r.get("pct") or 0),
                            "resets": r.get("resets")})
    for r in out:
        r["key"] = f"limit:{r['name']}:{int(float(r['resets'] or 0))}"
    return out


def quiet_until(at: float) -> float | None:
    """When the quiet hours `at` falls in end, or None when it's outside them."""
    t = datetime.datetime.fromtimestamp(at)
    hm = (t.hour, t.minute)
    if t.weekday() <= 3 and hm >= QUIET_WEEKNIGHT[0]:  # Mon-Thu evening, from 23:30: until 07:00 tomorrow
        end = (t + datetime.timedelta(days=1)).replace(hour=QUIET_WEEKNIGHT[1][0], minute=QUIET_WEEKNIGHT[1][1])
        return end.replace(second=0, microsecond=0).timestamp()
    started = (t - datetime.timedelta(days=1)).weekday()  # the morning part belongs to the night that began yesterday
    stop = QUIET_WEEKNIGHT[1] if started <= 3 else QUIET_WEEKEND[1]
    if hm < stop:
        return t.replace(hour=stop[0], minute=stop[1], second=0, microsecond=0).timestamp()
    return None


def limit_ring_time(now: float) -> float:
    """In two minutes, unless that falls in his quiet hours: then when they end."""
    at = now + 120
    return quiet_until(at) or at


def limit_title(r: dict) -> str:
    back = datetime.datetime.fromtimestamp(float(r["resets"]))
    return f"{r['name']} {round(r['pct'])}% used: about 3% left until {back.strftime('%a')} {back.strftime('%I:%M %p').lstrip('0')}"[:80]


REARM_BELOW = 50.0  # % used: a limit this low again (he used a reset) takes back an alarm not rung yet, and can alarm again


def limit_pass(plan_view: dict, chatgpt_view: dict, send=create_alarm, now: float | None = None, remove=None) -> list[dict]:
    """One alarm when a weekly limit reaches LIMIT_AT, once per limit per week. Returns what it did. When he uses a
    reset (the limit falls below REARM_BELOW from a fresh reading), an alarm not rung yet is deleted and the limit can
    alarm again (2026-11-21: Fable's 98% alarm was set for 08:00, he reset at 07:53, and it stayed)."""
    if not connected():
        return []
    import settings
    if not settings.load().get("limit_alarms", True):
        return []
    now = now or time.time()
    made, did = _made(), []
    remove = remove or delete_alarm
    for r in _weekly(plan_view, chatgpt_view, now):
        old = made.get(r["key"])
        if old and r["pct"] < REARM_BELOW and old.get("status") in ("done", "pending"):
            aid = alarm_id(str(old.get("message") or ""))
            got = {"status": "done", "message": "it had rung already"}
            if aid and float(old.get("when") or 0) > now:
                try:
                    got = remove(aid, float(old["when"]), old.get("title") or "")
                except Exception as exc:  # noqa: BLE001
                    got = {"status": "failed", "message": f"{type(exc).__name__}: {str(exc)[:160]}"}
            if got.get("status") == "done" or "already deleted" in str(got.get("message") or ""):
                made[r["key"]] = {**old, "status": "removed", "removed_at": time.time(), "removed": got.get("message") or ""}
            did.append({"key": r["key"], "when": old.get("when"), "title": old.get("title"), "removed": True, **got})
            continue
        if r["pct"] < LIMIT_AT or not r["resets"] or float(r["resets"]) <= now + 1800:
            continue
        if r["key"] in made and made[r["key"]].get("status") in ("done", "pending"):
            continue
        when = limit_ring_time(now)
        if when >= float(r["resets"]):
            continue  # the week starts again before it would ring
        title = limit_title(r)
        try:
            got = send(when, title)
        except Exception as exc:  # noqa: BLE001
            got = {"status": "failed", "message": f"{type(exc).__name__}: {str(exc)[:160]}"}
        made[r["key"]] = {"at": time.time(), "when": when, "title": title, **got}
        did.append({"key": r["key"], "when": when, "title": title, **got})
    _save_changes(made, did)
    return did


def status_view() -> dict:
    """For Settings: connected or not, and the alarms set."""
    made = _made()
    rows = sorted(({"title": v.get("title"), "when": v.get("when"), "status": v.get("status"), "message": v.get("message")}
                   for v in made.values()), key=lambda x: -(x.get("when") or 0))
    return {"connected": connected(), "alarms": rows[:6]}
