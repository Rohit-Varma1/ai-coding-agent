"""Claude Code's sign-in on this Mac, and a warning a day before it ends (Rohit, 2026-11-29: "Why this alert message came
not signed into claude all of a sudden" ... "Yes warn day before").

Claude Code keeps two things in the keychain ("Claude Code-credentials", claudeAiOauth): a short login it swaps for a
fresh one about every 8 hours (plan.py has it renew that one), and the sign-in that the swaps need, which ends on a date
of its own (refreshTokenExpiresAt) and only a new `claude auth login --claudeai` renews. On 2026-11-28 it ended at 8:38
PM; at 1:20 AM the nightly renewal found it gone ("OAuth session expired and could not be refreshed") and Claude Code
cleared itself; he learned at 6:30 AM, when a message to a plan chat was refused.

So the server looks every 10 minutes (remote.serve): one notice, Mac and phone, when the end is a day away or less, and
one when the sign-in is already gone. Each once per sign-in. Only read: nothing here ever writes the login."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

WARN_BEFORE = 24 * 3600
LOGIN_CMD = "claude auth login --claudeai"


def read_login() -> dict | None:
    """Claude Code's claude.ai login as stored ({} when there is none at all), or None when it couldn't be read (a
    locked keychain: say nothing then rather than a false alarm)."""
    raw = None
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            raw = r.stdout
        elif r.returncode != 44:  # 44: no such item; anything else (locked, refused) is "can't tell"
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    if raw is None:
        try:
            raw = (Path.home() / ".claude" / ".credentials.json").read_text()
        except OSError:
            return {}
    try:
        login = json.loads(raw).get("claudeAiOauth")
    except (ValueError, AttributeError):
        return None
    return login if isinstance(login, dict) else {}


def state_of(login: dict | None, now: float) -> tuple[str, float | None]:
    """("ok" | "ending" | "ended" | "lost" | "unknown", when the sign-in ends, in seconds).
    lost: no usable sign-in (Claude Code cleared it, or never signed in); ended: its end has passed but the current short
    login may still work for a few hours; ending: a day or less left."""
    if login is None:
        return "unknown", None
    if not str(login.get("refreshToken") or "").strip():
        return "lost", None
    try:
        end = float(login.get("refreshTokenExpiresAt")) / 1000
    except (TypeError, ValueError):
        return "ok", None  # no end date stored: nothing to warn about
    if end <= now:
        return "ended", end
    if end - now <= WARN_BEFORE:
        return "ending", end
    return "ok", end


def when_words(end: float, now: float) -> str:
    """"tonight at 8:38 PM", "tomorrow at 8:38 PM", "at 8:38 PM" (today), or a day and date further off."""
    t, n = time.localtime(end), time.localtime(now)
    clock = time.strftime("%I:%M %p", t).lstrip("0")
    days = (time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)) -
            time.mktime((n.tm_year, n.tm_mon, n.tm_mday, 0, 0, 0, 0, 0, -1))) / 86400
    if round(days) == 0:
        return ("tonight at " if t.tm_hour >= 18 else "today at ") + clock
    if round(days) == 1:
        return "tomorrow at " + clock
    return time.strftime("%a %b %d at ", t).replace(" 0", " ") + clock


def message(kind: str, end: float | None, now: float) -> tuple[str, str] | None:
    """(title, body) for a notice, or None when there's nothing to say."""
    fix = f"On the Mac, run `{LOGIN_CMD}` and approve the claude.ai page that opens."
    if kind == "ending" and end:
        return (f"Claude sign-in ends {when_words(end, now)}",
                f"After that, ai's chats on your Claude plan stop until you sign in again. {fix}")
    if kind == "ended" and end:
        return ("Claude sign-in has ended",
                f"It ended {time.strftime('%I:%M %p', time.localtime(end)).lstrip('0')}; your Claude plan chats stop "
                f"within a few hours. {fix}")
    if kind == "lost":
        return ("Claude Code on your Mac is signed out",
                f"ai's chats on your Claude plan are refused until you sign in again (ChatGPT and Gemini still work). {fix}")
    return None


def _state_file(runs: Path) -> Path:
    return Path(runs) / "signin-warned.json"


def check(ai, now: float | None = None, login=...) -> str | None:
    """One look (the server's pass). Returns what it told him ("ending" / "ended" / "lost") or None."""
    now = time.time() if now is None else now
    login = read_login() if login is ... else login
    kind, end = state_of(login, now)
    f = _state_file(ai.RUNS)
    try:
        told = json.loads(f.read_text())
    except (OSError, ValueError):
        told = {}
    if kind in ("ok", "unknown"):
        if kind == "ok" and told.get("lost"):  # signed in again: a later loss is told again
            told.pop("lost", None)
            _save(f, told)
        return None
    # once per sign-in: an end date is told once as ending and once as ended; a loss once until he signs in again
    if kind == "lost":
        if told.get("lost"):
            return None
    elif told.get(kind) == int(end or 0):
        return None
    said = message(kind, end, now)
    if not said:
        return None
    tell(ai, *said)
    told[kind] = True if kind == "lost" else int(end or 0)
    _save(f, told)
    return kind


def _save(f: Path, told: dict) -> None:
    try:
        f.write_text(json.dumps(told))
    except OSError as exc:
        print(f"sign-in notice state not saved: {exc}", file=sys.stderr)


def tell(ai, title: str, body: str) -> None:
    """Mac (ai.mac_notify) and phone (remote.send_out, as the digest's), never in a test run."""
    if os.environ.get("AI_QUIET"):
        return
    try:
        ai.mac_notify(title, body)
    except Exception as exc:  # noqa: BLE001
        print(f"Mac sign-in notice failed: {exc}", file=sys.stderr)
    try:
        import remote
        config = ai.CONFIG
        if remote.ntfy_topic(config) and config.get("phone_remote"):
            remote.send_out(ai, {"title": title, "message": body, "priority": 4, "tags": ["key"]})
    except Exception as exc:  # noqa: BLE001
        print(f"phone sign-in notice failed: {exc}", file=sys.stderr)
