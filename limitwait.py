"""Carry on after a plan limit resets (G1, Rohit 2026-11-24: "make it the best harness").

A job that hits a plan limit (Claude's 5-hour or weekly, ChatGPT's Codex limit, Gemini's 5-hour or weekly) used to end
with "wait for the plan to reset" and sit until he noticed. Now its chat waits and carries on by itself when that limit
resets: the chat shows "⏳ Carries on at 21:50, when Claude's 5-hour limit resets" with Carry on now and Don't, and at
the reset his real server's ticker (remote.serve; tick_scope: never a quiet or other-port copy) starts it again with a
short note, as a chat woken by another chat's reply is (ai.wake_chat). Hit again right after that wake (REHIT_WITHIN),
it waits once more, then stops; a woken job that worked on and later hit a new limit starts a fresh count.

The wait lives on the chat's record as "limit_wait":
  {"state": "waiting", "engine", "name", "resets", "set", "tries"}   the reset still to come
  {"state": "woke", ..., "woke", "how": "reset" | "now"}             started again (one wake per chat per reset)
  {"state": "gave_up", "engine", "name", "at", "tries", "why"}       still hit after the reset, waited once more, stopped
  {"state": "unknown", "engine", "at"}                               hit, but when it resets can't be told: no wait
A waiting one may also carry "retry_at" and "refused" (a start at the reset was refused: tried again), "refused_how"
"now" (his Carry on now was refused: it still waits for the reset) and "soon_n"/"passed" (the limit was still in force
just after the reset its message names: looked at again in a few minutes, at most SOON_TRIES times).
Never on API credits by itself (a Claude chat switched to credits meanwhile isn't started: the wait was for the plan);
his message, a Stop, an archive, Don't, or handing the chat on (a takeover, Plan together's build) drops the wait
(webapp.unpark, ai.start, webapp.takeover/handoff); a test chat's wake runs with AI_QUIET. Times it says in the log and
the notification are in his own zone (the one his page last sent: remote.note_zone), as ai cloud runs on UTC.
"""
import datetime
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import chats

WAKE_AFTER = 60       # seconds after the reset before it starts: Claude's reset comes a fraction either side of the minute
MAX_TRIES = 2         # resets waited for: the first, then once more if the limit is still hit at it
RETRY_EVERY = 120     # a start refused at the reset (every lane busy): tried again this often...
RETRY_FOR = 3600      # ...for up to an hour after the reset
FAR = 8 * 86400       # a reset further away than this isn't believed (a weekly limit is the longest)
JUST = 1800           # a reset time its message names that passed less than this ago: just reset, still in force
SOON = 300            # ...so it's looked at again this soon (not rolled to tomorrow: the xhigh review 2026-11-24)
SOON_TRIES = 3        # ...at most this many times, then it stops and says so
STALE_WOKE = 300      # woken this long ago and no job of the chat started since: that start never happened
LATE_MAX = 12 * 3600  # ai wasn't running at the reset (the Mac or ai cloud off) and comes back later than this: it
                      # doesn't start the chat days late by itself, it says so (the medium review 2026-11-24)
REHIT_WITHIN = 900    # a woken job stopped by a limit this soon after its wake was "still hit at the reset" (counted
                      # toward MAX_TRIES); later than this it worked on and hit a new limit: a fresh wait, counted from 1
                      # (the second xhigh review 2026-11-24: a 4-hour job's next limit counted as a re-hit)
ZONE_FILE = Path.home() / ".config" / "claude-agent" / "zone"  # his zone as his page last sent it (remote.note_zone)
BOX_FLAG = Path("/usr/local/bin/ai-idle-stop")  # on ai cloud (cloudbox.install_box_scripts looks for the same)
IDLE_MINUTES_FILE = Path("/etc/ai-idle-minutes")  # ai cloud switches itself off after this many idle minutes
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
FULL = 99.5           # % used that counts as the limit reached

# Claude Code's limit messages: "5-hour limit reached ∙ resets 3pm", "You've hit your session limit · resets 3pm
# (Europe/London)", "Weekly limit reached ∙ resets Oct 6, 3pm", and the old "Claude AI usage limit reached|1754089200"
_EPOCH = re.compile(r"limit reached\|(\d{9,11})\b", re.I)
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_RESETS = re.compile(r"resets\s+(?:at\s+)?(?:(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<day>\d{1,2})"
                     r"(?:st|nd|rd|th)?,?\s+(?:at\s+)?)?(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*(?P<ap>am|pm)?"
                     r"(?:\s*\((?P<tz>[A-Za-z_]+(?:/[A-Za-z_+-]+)*)\))?", re.I)
# "try again in 2 hours 13 minutes" / "Try again in 3 days 4 hours" (an older wording; Codex 0.167 doesn't use it)
_AGAIN_IN = re.compile(r"try again in\s+((?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m)\b[\s,and]*)+)", re.I)
_UNIT = re.compile(r"(\d+)\s*(day|d|hour|hr|h|minute|min|m)", re.I)
# Gemini's (agy, 2026-11-25): "Individual quota reached. ... Resets in 2h31m40s." (seconds left over are dropped)
_RESETS_IN = re.compile(r"resets?\s+in\s+((?:\d+\s*(?:d|h|m|s)\s*)+)\b", re.I)
# Codex 0.167's own (its binary's "or try again at", "Try again at", "%-I:%M %p" and "%b %-d<st|nd|rd|th>, %Y %-I:%M
# %p"): "You've hit your usage limit. Upgrade to Plus ..., or try again at 9:32 PM." when it resets today, "...Try
# again at Nov 25th, 2026 3:14 PM." on another day, in the local time of the machine Codex runs on: this one (the
# second xhigh review 2026-11-24: neither was read, so a limit not at 100% in codex-limits.json had no wait)
_AGAIN_AT = re.compile(r"try again at\s+(?:(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
                       r"(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+(?:(?P<year>\d{4})\s+)?)?(?P<h>\d{1,2}):(?P<m>\d\d)\s*"
                       r"(?P<ap>am|pm)", re.I)


def _zone(name):
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001  (a zone this machine doesn't know: its own clock)
        return None


def his_zone():
    """His own time zone: the one his page last sent (remote.note_zone writes it), so "carries on at 21:50" in the
    notification and the log is his 21:50 on ai cloud too, which runs on UTC (the reviews 2026-11-24). None (this
    machine's own clock) before his page has said it."""
    try:
        return _zone(ZONE_FILE.read_text().strip()[:64])
    except OSError:
        return None


def name_from_text(text: str) -> str:
    t = (text or "").lower()
    # one model's weekly limit, as Claude Code 2.1.330 names it: "You've hit your Opus limit · resets Nov 27, 9am",
    # "Sonnet limit", "Fable limit" (seven_day_opus / _sonnet / _overage_included; the second xhigh review 2026-11-24)
    m = re.search(r"\b(opus|sonnet|fable) limit\b", t)
    if m:
        return f"Week · {m.group(1).capitalize()}"
    if "week" in t:
        m = re.search(r"\b(opus|sonnet|fable|haiku)\b[^.∙·]{0,12}week|week[^.∙·]{0,12}\b(opus|sonnet|fable|haiku)\b", t)
        model = (m.group(1) or m.group(2)) if m else ""
        return "Week" + (f" · {model.capitalize()}" if model else "")
    if "5-hour" in t or "five" in t or "session" in t:
        return "5-hour"
    if "daily" in t:
        return "Day"
    return ""


def reset_from_text(text: str, now: float | None = None) -> float | None:
    """When the limit a message names resets, from its own words; None when it doesn't say (or the time it gives has
    just passed: passed_reset)."""
    got = _said_reset(text, time.time() if now is None else now)
    return got[1] if got and got[0] == "at" else None


def passed_reset(text: str, now: float | None = None) -> float | None:
    """The reset time a message names when it passed less than JUST ago: the limit is still in force just after its
    reset (Claude's lags a little, and ai wakes a minute after it). Not tomorrow's (the xhigh review 2026-11-24: a
    "resets 3pm" read at 15:01 used to become tomorrow 15:00)."""
    got = _said_reset(text, time.time() if now is None else now)
    return got[1] if got and got[0] == "passed" else None


def _said_reset(text: str, now: float) -> tuple[str, float] | None:
    text = text or ""
    m = _EPOCH.search(text)
    if m:
        t = float(m.group(1))
        return ("at", t) if now < t < now + FAR else ("passed", t) if now - JUST <= t <= now else None
    m = _AGAIN_IN.search(text)
    if m:
        secs = 0
        for n, unit in _UNIT.findall(m.group(1)):
            u = unit.lower()
            secs += int(n) * (86400 if u.startswith("d") else 3600 if u.startswith("h") else 60)
        return ("at", round((now + secs) / 60) * 60.0) if secs else None
    m = _AGAIN_AT.search(text)
    if m:
        return _again_at(m, now)
    m = _RESETS_IN.search(text)
    if m:
        secs = 0
        for n, unit in re.findall(r"(\d+)\s*([dhms])", m.group(1), re.I):
            secs += int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit.lower()]
        return ("at", round((now + secs) / 60) * 60.0 + 60) if secs else None  # (a minute late: never before it)
    m = _RESETS.search(text)
    if not m or (not m.group("ap") and not m.group("m")):  # "resets 3" alone isn't a time
        return None
    h, mins = int(m.group("h")), int(m.group("m") or 0)
    ap = (m.group("ap") or "").lower()
    if ap:
        if not 1 <= h <= 12:
            return None
        h = (h % 12) + (12 if ap == "pm" else 0)
    if h > 23 or mins > 59:
        return None
    tz = _zone(m.group("tz"))
    here = datetime.datetime.fromtimestamp(now, tz)
    if m.group("mon"):
        mon, day = _MONTHS[m.group("mon").lower()[:3]], int(m.group("day"))
        for year in (here.year, here.year + 1):
            try:
                t = here.replace(year=year, month=mon, day=day, hour=h, minute=mins, second=0, microsecond=0).timestamp()
            except ValueError:
                return None
            if t > now:
                return ("at", t) if t < now + FAR else None
            if now - t <= JUST:
                return "passed", t
        return None
    t = here.replace(hour=h, minute=mins, second=0, microsecond=0)
    if t.timestamp() <= now:
        if now - t.timestamp() <= JUST:
            return "passed", t.timestamp()
        t += datetime.timedelta(days=1)
    return "at", t.timestamp()


def _again_at(m, now: float) -> tuple[str, float] | None:
    """Codex's "try again at 9:32 PM" (today) or "at Nov 25th, 2026 3:14 PM", in this machine's own time (Codex's
    Local). A time today that has passed is the reset just gone by (Codex names the day of any other), never tomorrow."""
    h, mins = int(m.group("h")), int(m.group("m"))
    if not 1 <= h <= 12 or mins > 59:
        return None
    h = (h % 12) + (12 if m.group("ap").lower() == "pm" else 0)
    here = datetime.datetime.fromtimestamp(now)
    try:
        if m.group("mon"):
            year = int(m.group("year") or here.year)
            t = here.replace(year=year, month=_MONTHS[m.group("mon").lower()[:3]], day=int(m.group("day")), hour=h,
                             minute=mins, second=0, microsecond=0).timestamp()
            if not m.group("year") and t < now - JUST:  # (a date with no year, past: next year's)
                t = here.replace(year=year + 1, month=_MONTHS[m.group("mon").lower()[:3]], day=int(m.group("day")),
                                 hour=h, minute=mins, second=0, microsecond=0).timestamp()
        else:
            t = here.replace(hour=h, minute=mins, second=0, microsecond=0).timestamp()
    except ValueError:
        return None
    if now < t < now + FAR:
        return "at", t
    return ("passed", t) if now - JUST <= t <= now else None


def _latest_full(rows: list, now: float) -> dict | None:
    """Of the limits at 100% with a reset to come, the one that frees last: the chat can't carry on before that."""
    full = [r for r in rows if isinstance(r, dict) and isinstance(r.get("pct"), (int, float)) and r["pct"] >= FULL
            and isinstance(r.get("resets"), (int, float)) and now < r["resets"] < now + FAR]
    return max(full, key=lambda r: r["resets"]) if full else None


def claude_reset(rows: list | None, text: str = "", now: float | None = None) -> dict | None:
    """{"name", "resets"} of the Claude limit that stopped the job: the time its own message gives ("resets 9:50pm",
    the freshest word on which limit it was), else Claude's numbers (plan.real) where one reads 100%: the whole
    plan's limits before one model's (a full weekly Opus limit doesn't stop a Sonnet job). None when neither says."""
    now = time.time() if now is None else now
    rows = [r for r in rows or [] if isinstance(r, dict)]
    said = reset_from_text(text, now)
    if said:
        match = next((r for r in rows if isinstance(r.get("resets"), (int, float)) and abs(r["resets"] - said) <= 120), None)
        return {"name": (match or {}).get("name") or name_from_text(text) or "plan", "resets": said}
    row = _latest_full([r for r in rows if " · " not in str(r.get("name") or "")], now) or _latest_full(rows, now)
    if row:
        return {"name": row.get("name") or "plan", "resets": float(row["resets"])}
    passed = passed_reset(text, now)
    if passed:  # its time has just passed and nothing else is full: still in force a little after it; look again soon
        return {"name": name_from_text(text) or "plan", "resets": now + SOON, "soon": passed}
    return None


def codex_reset(snap: dict | None, text: str = "", now: float | None = None, gemini: bool = False) -> dict | None:
    """The same for ChatGPT's Codex limits (codex-limits.json's snapshot: primary and secondary windows), or Gemini's
    (agy's buckets put in that shape: gemini_snap)."""
    now = time.time() if now is None else now
    rows = []
    for key in ("primary", "secondary"):
        w = (snap or {}).get(key) or {}
        if w.get("usedPercent") is None:
            continue
        mins = int(w.get("windowDurationMins") or 0)
        name = "Week" if mins >= 10000 else "Day" if mins >= 1400 else f"{mins // 60}-hour" if mins >= 60 else "plan"
        try:
            rows.append({"name": name, "pct": float(w["usedPercent"]), "resets": float(w["resetsAt"]) if w.get("resetsAt") else None})
        except (TypeError, ValueError):
            continue
    row = _latest_full(rows, now)
    if row:
        return {"name": row["name"], "resets": row["resets"]}
    # Gemini: its own words only in agy's "Resets in 2h31m40s" form (the plan's numbers above come first)
    said = (reset_from_text(text, now) if _RESETS_IN.search(text or "") else None) if gemini else reset_from_text(text, now)
    if said:
        return {"name": name_from_text(text) or "plan", "resets": said}
    passed = None if gemini else passed_reset(text, now)
    if passed:  # "try again at 9:32 PM" read at 9:33: still in force just after it, as for Claude: look again soon
        return {"name": name_from_text(text) or "plan", "resets": now + SOON, "soon": passed}
    return None


def gemini_snap(usage: dict | None) -> dict:
    """agy's /usage reading (agy_server.usage) as a Codex-shaped snapshot: weekly is primary, 5-hour secondary."""
    import agy_server
    snap = {}
    for b in agy_server.gemini_buckets(usage or {}):
        key = "primary" if b.get("window") == "weekly" else "secondary"
        snap[key] = {"usedPercent": b.get("used"), "windowDurationMins": 10080 if key == "primary" else 300,
                     "resetsAt": b.get("resets")}
    return snap


def limit_words(w: dict) -> str:
    """"Claude's 5-hour limit", "ChatGPT's weekly limit", "Claude's weekly Opus limit"."""
    who = NAMES.get(w.get("engine") or "", "The plan")
    name = str(w.get("name") or "plan")
    base, _, model = name.partition(" · ")
    kind = {"Week": "weekly", "Day": "daily", "Month": "monthly", "plan": "plan"}.get(base, base.lower() if base[:1].isalpha() else base)
    return f"{who}'s {kind}{' ' + model if model else ''} limit"


def clock(t: float, now: float | None = None, zone=None) -> str:
    """21:50 today, "tomorrow 09:00", "Mon 09:00" within the week, in his own zone (his_zone; the page says it in the
    device's own)."""
    now = time.time() if now is None else now
    z = zone if zone is not None else his_zone()
    d, today = datetime.datetime.fromtimestamp(t, z), datetime.datetime.fromtimestamp(now, z).date()
    hm = d.strftime("%H:%M")
    days = (d.date() - today).days
    if days < 0:  # (a reset already gone: the late wake's note)
        return f"yesterday {hm}" if days == -1 else f"{d.strftime('%a')} {hm}"
    return hm if days == 0 else f"tomorrow {hm}" if days == 1 else f"{d.strftime('%a')} {hm}"


def summary(w: dict | None, now: float | None = None) -> str:
    """The line the notification and the log say: "carries on at 21:50, when Claude's 5-hour limit resets"."""
    if not isinstance(w, dict):
        return ""
    if w.get("state") == "waiting":
        return f"carries on at {clock(w['resets'], now)}, when {limit_words(w)} resets"
    if w.get("state") == "gave_up":
        return w.get("why") or f"{limit_words(w)} was still reached after the reset, so it stopped waiting"
    if w.get("state") == "unknown":
        return f"{limit_words(w)} is reached and ai can't tell when it resets, so it won't carry on by itself"
    return ""


def note(w: dict, how: str = "reset") -> str:
    """ai's note that starts the chat again (the job reads it as its next message)."""
    what = limit_words(w)
    if how == "now":
        return (f"(From ai, not from Rohit: {what} stopped your last turn. He tapped Carry on now before it was due to "
                f"reset at {clock(w.get('resets') or time.time())}, so it may still be in force. Carry on with what you "
                "were doing when it stopped you.)")
    return (f"(From ai, not from Rohit: {what} stopped your last turn, and it has reset now, so ai started this chat "
            "again by itself. Carry on with what you were doing when it stopped you.)")


def hit_limit(job: dict, result: dict | None, engine: str) -> bool:
    """The job ended on a plan limit: Claude on the plan (agent.py's limit_text), ChatGPT or Gemini (codex_agent.py's
    error_kind "plan_limit")."""
    result = result if isinstance(result, dict) else {}
    if job.get("status") != "failed" or not result.get("error"):
        return False
    if engine == "claude":
        return bool(result.get("limit_text")) and (job.get("billing") == "plan" or result.get("billing") == "plan")
    return result.get("error_kind") == "plan_limit"


def find_reset(engine: str, result: dict, now: float | None = None) -> dict | None:
    """When the limit that stopped this job resets: {"name", "resets"}, or None. Reads the plan's numbers as the usage
    card does (plan.real for Claude, codex-limits.json for ChatGPT, agy /usage for Gemini). Of the words, only the
    limit's own (limit_text: Claude Code's limit message, Codex's turn error), never the agent's answer: a "try again in
    2 hours" it quoted mustn't set the wake (the xhigh review 2026-11-24)."""
    now = time.time() if now is None else now
    text = str((result or {}).get("limit_text") or "")
    try:
        if engine == "claude":
            import plan
            rows = plan.real(wait=3).get("good") or []
            return claude_reset(rows, text, now)
        if engine == "gemini":
            import agy_server
            return codex_reset(gemini_snap(agy_server.usage(120)), text, now, gemini=True)
        import codex_agent
        import json
        try:
            snap = json.loads(codex_agent.LIMITS_FILE.read_text()).get("limits") or {}
        except (OSError, ValueError, AttributeError):
            snap = {}
        return codex_reset(snap, text, now)
    except Exception as exc:  # noqa: BLE001  never spoil a job's ending over a reading
        print(f"limit reset not read: {type(exc).__name__}: {exc}", file=sys.stderr)
        return codex_reset({}, text, now, gemini=engine == "gemini") if engine != "claude" else claude_reset([], text, now)


def after_job(runs: Path, job: dict, result: dict, engine: str, now: float | None = None, reset=None) -> dict | None:
    """A job of this chat ended (ai.run_job): if it hit a plan limit, the chat waits for the reset (or, still hit after
    the reset it was woken at and the one after, stops and says so); any other ending drops a wait. The record's new
    limit_wait (None when there's none). reset: (tests) {"name", "resets"} instead of reading the plan."""
    chat = job.get("chat")
    if not chat:
        return None
    result = result if isinstance(result, dict) else {}  # (a job with no result: an ending like any other)
    now = time.time() if now is None else now
    rec = chats.load(runs, chat) or {}
    prev = rec.get("limit_wait") if isinstance(rec.get("limit_wait"), dict) else {}
    if not hit_limit(job, result, engine):
        if prev:
            chats.update(runs, chat, limit_wait=None)
        return None
    if prev.get("state") == "woke" and now - float(prev.get("woke") or 0) >= REHIT_WITHIN:
        # the woken job worked on for a while and then a new limit stopped it: not "still hit at the reset", so a new
        # wait counted from 1 (its "still in force" count too); a long job carries on at every reset
        prev = {}
    tries = 1
    if prev.get("state") == "woke":
        tries = int(prev.get("tries") or 1) + (1 if prev.get("how") == "reset" else 0)
    elif prev.get("state") == "waiting":  # a follow-up of his late message hit it too: the same wait
        tries = int(prev.get("tries") or 1)
    found = reset if reset is not None else find_reset(engine, result, now)
    if found and not (now < float(found.get("resets") or 0) < now + FAR):
        found = None
    if found and found.get("soon"):  # still in force just after the reset its message names: looked at again soon,
        # not counted as a reset waited for (prev's count stays), at most SOON_TRIES times
        soon_n = (int(prev.get("soon_n") or 0) if prev.get("state") in ("woke", "waiting") else 0) + 1
        tries = int(prev.get("tries") or 1) if prev.get("state") in ("woke", "waiting") else 1
        name = prev.get("name") if prev.get("state") in ("woke", "waiting") and prev.get("name") else found.get("name")
        if soon_n > SOON_TRIES:
            w = {"state": "gave_up", "engine": engine, "name": name or "plan", "at": now, "tries": tries}
            w["why"] = (f"{limit_words(w)} was still in force {max(1, round((now - float(found['soon'])) / 60))} minutes "
                        f"after it should have reset ({clock(float(found['soon']), now)}), so ai stopped carrying this "
                        "chat on by itself")
        else:
            w = {"state": "waiting", "engine": engine, "name": name or "plan", "resets": float(found["resets"]),
                 "set": now, "tries": tries, "soon_n": soon_n, "passed": float(found["soon"])}
        chats.update(runs, chat, limit_wait=w)
        return w
    if tries > MAX_TRIES:
        w = {"state": "gave_up", "engine": engine, "name": (found or prev).get("name") or prev.get("name"), "at": now,
             "tries": MAX_TRIES}
        w["why"] = (f"{limit_words(w)} was still reached after waiting for {MAX_TRIES} resets, so ai stopped carrying "
                    "this chat on by itself")
    elif found is None:
        w = {"state": "unknown", "engine": engine, "at": now}
    elif prev.get("state") == "woke" and prev.get("how") == "reset" and abs(float(found["resets"]) - float(prev.get("resets") or 0)) < 120:
        # the numbers still give the reset it was woken at (not read again yet): it can't be waited for twice
        w = {"state": "unknown", "engine": engine, "at": now}
    else:
        w = {"state": "waiting", "engine": engine, "name": found.get("name") or "plan", "resets": float(found["resets"]),
             "set": now, "tries": tries}
    chats.update(runs, chat, limit_wait=w)
    return w


# Handing the work on (Rohit, 2026-11-25: "Gemini quota done .. when this happens ... automatically give it to
# teammate"): a job a plan limit stopped is carried on by the chat's teammate, when that engine is set up and its own
# plan isn't at a limit. Team on: at once, by itself (setting limit_handover); Team off: the limit note offers it.

def room(engine: str, now: float | None = None) -> bool:
    """Whether this engine's plan has room now, as far as its numbers say: no limit at 100% with a reset to come
    (plan.real for Claude, codex-limits.json for ChatGPT, agy /usage for Gemini). Numbers that can't be read: room
    (it's tried; a limit hit there waits as any other)."""
    now = time.time() if now is None else now
    try:
        if engine == "claude":  # the numbers last read (no ask from here: a job's end mustn't start one and die)
            import plan
            rows = [r for r in plan._read_shared().get("good") or [] if isinstance(r, dict)]
            return _latest_full([r for r in rows if " · " not in str(r.get("name") or "")], now) is None
        import json
        if engine == "gemini":  # agy's last /usage reading as kept (asking agy again can take a minute)
            import agy_server
            return codex_reset(gemini_snap(json.loads(agy_server.USAGE_FILE.read_text())), "", now, gemini=True) is None
        import codex_agent
        snap = json.loads(codex_agent.LIMITS_FILE.read_text()).get("limits") or {}
        return codex_reset(snap, "", now) is None
    except Exception:  # noqa: BLE001  never stop a hand-over over a reading
        return True


def hand_to(runs: Path, chat: str, engine: str, unavailable=None) -> str | None:
    """The engine that can carry this chat's work on after `engine` hit its limit: the chat's teammate engine (the one
    its teammate picker shows), when it's set up (ai.engine_unavailable says "") and has room. None otherwise."""
    try:
        import team
        mate = team.mate_engine(runs, chat, engine)
    except Exception:  # noqa: BLE001
        return None
    if not mate or mate == engine:
        return None
    if unavailable is None:
        import ai
        unavailable = ai.engine_unavailable
    if unavailable(mate) or not room(mate):
        return None
    return mate


def note_hand(runs: Path, chat: str, engine: str | None) -> dict | None:
    """The limit note offers handing the work to `engine` (webapp.limit_takeover): the record's new limit_wait."""
    rec = chats.load(runs, chat) or {}
    w = rec.get("limit_wait") if isinstance(rec.get("limit_wait"), dict) else None
    if not w:
        return None
    w = {k: v for k, v in w.items() if k != "hand_to"}
    if engine:
        w["hand_to"] = engine
    chats.update(runs, chat, limit_wait=w)
    return w


def cancel(runs: Path, chat: str) -> bool:
    """He messaged, stopped or archived the chat, or tapped Don't: it won't be started by itself."""
    if not chat:
        return False
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        if rec and rec.get("limit_wait"):
            rec["limit_wait"] = None
            chats.save(runs, rec)
            return True
    return False


def _swap(runs: Path, chat: str, was: dict, new: dict | None) -> bool:
    """Write new as the chat's wait only if it's still the one read (was), under the chats lock as take() is: his
    Don't, message, stop or archive, or another caller's take meanwhile is never written over (the medium review
    2026-11-24: read and written outside the lock, a cancel in between came back as a wait)."""
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        if rec is None or rec.get("limit_wait") != was:
            return False
        rec["limit_wait"] = new
        chats.save(runs, rec)
        return True


def handed_on(rec: dict, w: dict) -> bool:
    """He handed the chat on (a takeover, Plan together's build: webapp "handed") after this wait was set: the new chat
    carries the work, so this one isn't started (the xhigh review 2026-11-24)."""
    h = rec.get("handed") if isinstance(rec.get("handed"), dict) else {}
    try:
        return bool(h) and float(h.get("at") or 0) >= float(w.get("set") or 0)
    except (TypeError, ValueError):
        return False


def wake_at(w: dict) -> float:
    """When a waiting chat is started: its retry, else a minute after the reset."""
    return float(w.get("retry_at") or (float(w.get("resets") or 0) + WAKE_AFTER))


def due(runs: Path, running: set, now: float | None = None, started: dict | None = None,
        only_test: bool = False) -> list[dict]:
    """The chats to start now: waiting, its reset (and a minute) passed, not running. An archived, moved or handed-on
    chat's wait is dropped; one whose reset passed more than LATE_MAX ago (ai wasn't running) stops and says so; a
    "woke" whose start never came (the process died, the box stopped: STALE_WOKE) is taken as a refused start. Each
    change is written only if the wait is still the one read (_swap): his Don't or message meanwhile stands.
    started: {chat: the latest start of a job of it} from the job files (wake_due). only_test: test chats alone (a
    quiet test server's ticker: tick_scope)."""
    now = time.time() if now is None else now
    out = []
    for rec in chats.all_records(runs):
        w = rec.get("limit_wait")
        if not isinstance(w, dict) or w.get("state") not in ("waiting", "woke"):
            continue
        if only_test and not rec.get("test"):
            continue
        if rec.get("archived") or rec.get("moved") or handed_on(rec, w):
            _swap(runs, rec["id"], w, None)
            continue
        if w.get("state") == "woke":
            woke = float(w.get("woke") or 0)
            if rec["id"] in running or now - woke < STALE_WOKE:
                continue
            ran = max(float((rec.get("last") or {}).get("started") or 0), float((started or {}).get(rec["id"]) or 0))
            if ran >= woke - 1:  # its job did start (and ended without its wait being updated): it carried on
                _swap(runs, rec["id"], w, None)
            else:
                start_failed(runs, rec["id"], "its start never came (ai or the computer stopped before it began)", now)
            continue
        at = wake_at(w)
        if now - float(w.get("resets") or now) > LATE_MAX:  # (a retry too: they end an hour after the reset)
            day, _, hm = clock(float(w["resets"]), now).rpartition(" ")
            said = f"at {hm}" if not day else f"yesterday at {hm}" if day == "yesterday" else f"on {day} at {hm}"
            _swap(runs, rec["id"], w, {
                "state": "gave_up", "engine": w.get("engine"), "name": w.get("name"), "at": now, "tries": w.get("tries"),
                "why": f"{limit_words(w)} reset {said}, but ai wasn't running then (the Mac or ai cloud was off), so it "
                       "didn't carry this chat on by itself this late"})
            continue
        if at > now or rec["id"] in running:
            continue
        out.append(rec)
    return out


def take(runs: Path, chat: str, how: str = "reset", now: float | None = None) -> dict | None:
    """Mark the chat's wait as woken, once: the wait as it was, or None when it's not waiting any more (his message,
    Don't, or another caller took it first)."""
    now = time.time() if now is None else now
    with chats.locked(runs):
        rec = chats.load(runs, chat) or {}
        w = rec.get("limit_wait")
        if not isinstance(w, dict) or w.get("state") != "waiting":
            return None
        rec["limit_wait"] = {**w, "state": "woke", "woke": now, "how": how}
        rec["limit_wait"].pop("retry_at", None)
        chats.save(runs, rec)
        return w


def start_failed(runs: Path, chat: str, why: str, now: float | None = None) -> dict | None:
    """The start was refused (every lane busy, the project gone...) or never came. At the reset: tried again in two
    minutes, up to an hour after the reset; then it stops and says why. His Carry on now before the reset: it goes back
    to waiting for the reset, saying the tap couldn't start it (never retried early with a note that it has reset: the
    xhigh review 2026-11-24). Read and written under the chats lock, so his Don't, message or archive in between is
    never undone by a new wait (the medium review 2026-11-24)."""
    now = time.time() if now is None else now
    with chats.locked(runs):
        rec = chats.load(runs, chat) or {}
        w = rec.get("limit_wait")
        if not isinstance(w, dict) or w.get("state") != "woke":
            return None
        resets = float(w.get("resets") or now)
        if w.get("how") == "now" and resets + WAKE_AFTER > now:
            new = {**w, "state": "waiting", "refused": why[:200], "refused_how": "now"}
            for k in ("woke", "how", "retry_at"):
                new.pop(k, None)
        elif now - resets > RETRY_FOR:
            new = {"state": "gave_up", "engine": w.get("engine"), "name": w.get("name"), "at": now, "tries": w.get("tries"),
                   "why": f"{limit_words(w)} has reset, but ai couldn't start this chat again for an hour: {why}"}
        else:
            new = {**w, "state": "waiting", "retry_at": max(now + RETRY_EVERY, resets + WAKE_AFTER), "refused": why[:200],
                   "refused_how": "reset"}
            for k in ("woke", "how"):
                new.pop(k, None)
        rec["limit_wait"] = new
        chats.save(runs, rec)
    return new


def tick_scope(real_server: bool) -> str | None:
    """Which chats this server's ticker may start at a reset (remote.serve, the reviews 2026-11-24): every chat only in
    his real server (phonequeue.should_tick: not quiet, the real port), as the phone queue and idle compaction are; a
    loopback or worktree copy sharing his state would otherwise win take() and run its own unmerged ai.py on his chat.
    A quiet test server with AI_TEST_PLAN_LIMIT set (the real-run tests) wakes test chats alone; any other, none."""
    if real_server:
        return "all"
    if os.environ.get("AI_QUIET") and os.environ.get("AI_TEST_PLAN_LIMIT"):
        return "test"
    return None


def wake_due(ai, code_dir: Path, now: float | None = None, only_test: bool = False) -> list[str]:
    """Called by the server about twice a minute (remote.serve, when tick_scope allows): each chat whose limit has
    reset starts again, in its own process (ai.py _carryon), quiet when it's a test chat. The chats started.
    only_test: test chats alone."""
    running, started = set(), {}
    for f in ai.RUNS.glob("*.json"):
        if "." in f.stem:
            continue
        j = ai.read_job_file(f)
        if isinstance(j, dict) and j.get("folder") and j.get("chat"):
            started[j["chat"]] = max(float(started.get(j["chat"]) or 0), float(j.get("started") or 0))
            if ai.running(j):
                running.add(j.get("chat"))
    woken = []
    for rec in due(ai.RUNS, running, now, started, only_test=only_test):
        if spawn(ai, code_dir, rec, "reset") == "started":
            woken.append(rec["id"])
    if not only_test:  # (his real server's: a test server never writes ai cloud's limit-wake)
        note_next_wake(ai.RUNS)
    return woken


def next_wake(runs: Path) -> float | None:
    """The soonest a waiting chat is started (any chat), or None."""
    ats = [wake_at(r["limit_wait"]) for r in chats.all_records(runs)
           if isinstance(r.get("limit_wait"), dict) and r["limit_wait"].get("state") == "waiting"
           and not r.get("archived") and not r.get("moved")]
    return min(ats) if ats else None


_NEXT = [None]  # the soonest wake as the last tick found it (pending), so the server's idle check reads no records


def pending() -> bool:
    """A chat waits for a reset, as this server's last tick found: the server mustn't quit for being idle then, or
    nothing starts it at the reset (remote.serve's idle quit; the xhigh review 2026-11-24: a server ensure_running
    started, without AI_SERVE_KEEP, quit after 2 hours with a 5-hour wait pending)."""
    return _NEXT[0] is not None


def note_next_wake(runs: Path) -> None:
    """For ai cloud's idle switch-off (cloud/ai-idle-stop reads <state>/limit-wake): it stays on for a wake due within
    its idle minutes, so a chat carries on at the reset instead of when the box is next started (the medium review
    2026-11-24). Written only when it changes; gone when nothing waits. Kept for pending() too."""
    f = Path(runs).parent / "limit-wake"
    at = next_wake(runs)
    _NEXT[0] = at
    try:
        if at is None:
            f.unlink(missing_ok=True)
        elif not f.exists() or f.read_text().strip() != str(int(at)):
            f.write_text(f"{int(at)}\n")
    except OSError:
        pass


def idle_minutes() -> int:
    try:
        return int(IDLE_MINUTES_FILE.read_text().strip() or 30)
    except (OSError, ValueError):
        return 30


def spawn(ai, code_dir: Path, rec: dict, how: str) -> str:
    """Take the wait (once) and start the chat in its own process: "started", "taken" (not waiting any more: another
    caller took it first, or it was dropped) or "failed" (its process didn't start: back to waiting, start_failed, with
    the reason on the wait's "refused"). The page tells them apart (the review 2026-11-24: both said "already
    carrying on")."""
    if take(ai.RUNS, rec["id"], how) is None:
        return "taken"
    env = {**os.environ, **({"AI_QUIET": "1"} if rec.get("test") else {})}
    try:
        with open(ai.RUNS / "wake.log", "a") as log:  # (a start that fails says why here, never silently)
            subprocess.Popen([sys.executable, "-I", str(Path(code_dir) / "ai.py"), "_carryon", rec["id"], how],
                             env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        print(f"carrying on chat {rec['id']} ({how}): {limit_words(rec.get('limit_wait') or {})}", flush=True)
        return "started"
    except OSError as exc:
        start_failed(ai.RUNS, rec["id"], f"its process didn't start ({exc})")
        print(f"carrying on chat {rec['id']} failed: {exc}", flush=True)
        return "failed"


def tap_how(w: dict, now: float | None = None) -> str:
    """How his Carry on now starts the chat: "now" before the reset (the note says the limit may still be in force; not
    counted as a reset waited for), "reset" once the reset has passed (a refused start's retry pending, or a "still in
    force" look again soon): the note says it has reset and the reset counts (the reviews 2026-11-24: it said "before it
    was due to reset" and one reset went uncounted)."""
    now = time.time() if now is None else now
    return "reset" if w.get("soon_n") or now >= float(w.get("resets") or 0) else "now"


def for_page(w: dict | None, now: float | None = None) -> dict | None:
    """What the chat shows (webapp): a wait to come, its start under way ("woke"), or why it stopped waiting. None when
    there's nothing to say. On ai cloud, a reset further off than its idle minutes says the box may be off then."""
    if not isinstance(w, dict) or w.get("state") not in ("waiting", "woke", "gave_up", "unknown"):
        return None
    now = time.time() if now is None else now
    out = {"state": w["state"], "what": limit_words(w), "engine": w.get("engine"),
           **({"hand_to": w["hand_to"]} if w.get("hand_to") in NAMES else {})}
    if w["state"] == "waiting":
        out.update(resets=w.get("resets"), tries=w.get("tries") or 1, refused=w.get("refused") or "",
                   retry_at=w.get("retry_at"), refused_now=w.get("refused_how") == "now", soon=bool(w.get("soon_n")))
        if BOX_FLAG.is_file() and wake_at(w) - now > idle_minutes() * 60:
            out["box_off"] = idle_minutes()
    elif w["state"] == "woke":
        out.update(how=w.get("how") or "reset")
    else:
        out["why"] = summary(w)
    return out


def test_limit(job: dict, result: dict | None, rec: dict, now: float | None = None) -> dict | None:
    """AI_TEST_PLAN_LIMIT=<seconds> (real runs only): a quiet test chat's job that ended is taken as stopped by a 5-hour
    limit resetting that many seconds from now, so the wait, the wake and the second wait run for real with a real
    engine. Never for one of his chats (AI_QUIET and a test chat both needed)."""
    secs = os.environ.get("AI_TEST_PLAN_LIMIT")
    if not isinstance(result, dict) or not secs or not os.environ.get("AI_QUIET") or not rec.get("test") \
            or job.get("status") not in ("done", "failed"):
        return None
    try:
        secs = float(secs)
    except ValueError:
        return None
    job["status"] = "failed"
    result.update(error=True, error_kind="plan_limit", billing="plan",
                  limit_text="(test) You've hit your session limit · AI_TEST_PLAN_LIMIT")
    return {"name": "5-hour", "resets": (time.time() if now is None else now) + secs}
