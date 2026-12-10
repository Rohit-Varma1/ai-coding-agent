"""Your Claude plan's usage, as Claude shows it.

Claude's own numbers come first: the same request Claude Code's /usage makes (GET /api/oauth/usage, signed with the
Claude login Claude Code keeps in the macOS keychain). It returns the limits the plan has right now, so the card shows
those and nothing else (on 2026-10-31 a Max 20x plan had a weekly limit and no 5-hour one). The route is not
documented, so everything else here is the fallback for when it can't be reached.

The fallback is an estimate worked out from what the Claude app saved: every reply in its chats (and their helper
agents) over the last week, priced at list API prices (chats.PRICES). ai's own jobs are left out when they run on your
API key (their replies say "sdk-py"), and counted when their chat is set to the plan: agent.py lists those runs in
runs/plan-runs.jsonl. Dollars only become a % against Claude's limits, which aren't published, so you give ai
Claude's real numbers once (`ai plan 41 23`); ai works out the limits from them.

The 5-hour window is taken as Claude Code counts it: it starts with the first message after the last window ended,
and resets five hours later. The week is the last 7 days, or, once you give its reset (\"Thu 09:00\"), the week since."""

import datetime
import glob
import http.client
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import chats

PROJECTS = Path.home() / ".claude" / "projects"
FILE = Path.home() / ".config" / "claude-agent" / "runs" / "plan.json"
WINDOW = 5 * 3600
WEEK = 7 * 86400
PLAN_ENTRYPOINTS = ("claude-desktop", "cli")  # chats on your plan; ai's SDK jobs say "sdk-py"
PLAN_RUNS = FILE.parent / "plan-runs.jsonl"  # ai's runs on the plan: {"session", "from", "to"} (to: None while running)

_LOCK = threading.Lock()
_FILES: dict = {}   # path -> {"offset", "plan" (a Claude app or Claude Code chat)}
_SEEN: set = set()  # reply ids already counted (one reply is written over several lines)
_REPLIES: list = []  # (when, dollars, model), the last week


def _plan_runs() -> dict:
    """{session: [(from, to)]}: when ai ran each conversation on the plan (to: still running, so now)."""
    runs: dict = {}
    try:
        lines = PLAN_RUNS.read_text().splitlines()
    except OSError:
        return runs
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        spans = runs.setdefault(r.get("session"), {})
        spans[r.get("from")] = r.get("to") or spans.get(r.get("from"))  # the end line, once written, wins
    out = {}
    for session, spans in runs.items():
        starts = sorted(f for f in spans if f)
        # A run whose end was never written (killed, power cut) ends where the next run began, or after a day at most,
        # so later credit replies in that conversation are never counted as plan use.
        out[session] = [(f, spans[f] or min([n for n in starts if n > f] + [f + 86400])) for f in starts]
    return out


def _session_of(path: Path) -> str:
    return path.parent.parent.name if path.parent.name == "subagents" else path.stem


def _counts(path: Path) -> bool:
    """Whether a chat file is on your plan (the Claude app or Claude Code), from its own entrypoint."""
    main = path
    if path.parent.name == "subagents":  # a helper agent belongs to its chat
        main = path.parent.parent.with_suffix(".jsonl")
    try:
        with open(main, "rb") as fh:
            head = fh.read(300_000)
    except OSError:
        return False
    m = re.search(rb'"entrypoint":"([^"]+)"', head)
    return bool(m) and m.group(1).decode() in PLAN_ENTRYPOINTS


def _read(path: Path, since: float, runs: dict) -> None:
    st = path.stat()
    hit = _FILES.get(str(path))
    if hit is None:
        hit = _FILES[str(path)] = {"offset": 0, "plan": _counts(path)}
    spans = runs.get(_session_of(path))
    if st.st_size < hit["offset"]:
        hit["offset"] = 0
    # an ai chat is only read once one of its runs is on the plan, then from the start (only those runs count)
    if not (hit["plan"] or spans) or st.st_size <= hit["offset"]:
        return
    with open(path, "rb") as fh:
        fh.seek(hit["offset"])
        data = fh.read()
    complete, _, rest = data.rpartition(b"\n")
    for line in complete.split(b"\n"):
        if b'"usage"' not in line or b'"type":"assistant"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        m = d.get("message") or {}
        key = m.get("id") or d.get("uuid")
        if not m.get("usage") or key in _SEEN:
            continue
        when = chats._when(d.get("timestamp") or "")
        # Each reply says who made it: the Claude app or Claude Code (the plan), or ai ("sdk-py": the plan only
        # during a run ai made on the plan; a copy of a Claude app chat also holds the app's replies, counted there).
        made_by = d.get("entrypoint")
        on_plan = made_by in PLAN_ENTRYPOINTS if made_by and made_by != "sdk-py" else \
            bool(when and spans and any(f <= when <= t for f, t in spans))
        if made_by is None:
            on_plan = hit["plan"] or on_plan
        if not on_plan:
            continue
        _SEEN.add(key)
        if when and when >= since:
            _REPLIES.append((when, chats._usage_cost(m.get("model"), m["usage"]), m.get("model")))
    hit["offset"] = st.st_size - len(rest)


def scan() -> list:
    """Every plan reply of the last week (the first call reads a week of files, a few seconds; later ones only
    what was added)."""
    since = time.time() - WEEK - WINDOW
    runs = _plan_runs()
    with _LOCK:
        for f in glob.glob(str(PROJECTS / "*" / "*.jsonl")) + glob.glob(str(PROJECTS / "*" / "*" / "subagents" / "*.jsonl")):
            try:
                if os.path.getmtime(f) >= since:
                    _read(Path(f), since, runs)
            except OSError:
                continue
        _REPLIES.sort()
        while _REPLIES and _REPLIES[0][0] < since:
            _REPLIES.pop(0)
        return list(_REPLIES)


def load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def _week_start(now: float, reset: str | None) -> float:
    """When the plan week began: the last "Thu 09:00" (its reset) before now, else 7 days ago."""
    m = re.fullmatch(r"\s*(mon|tue|wed|thu|fri|sat|sun)\w*\s+(\d{1,2}):(\d{2})\s*", (reset or "").lower())
    if not m:
        return now - WEEK
    day = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].index(m.group(1))
    t = datetime.datetime.fromtimestamp(now)
    at = t.replace(hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0)
    at -= datetime.timedelta(days=(at.weekday() - day) % 7)
    if at > t:
        at -= datetime.timedelta(days=7)
    return at.timestamp()


def _plus_week(t: float) -> float:
    """The same clock time a week later (a week across a clock change is not 7 x 24 hours)."""
    return (datetime.datetime.fromtimestamp(t) + datetime.timedelta(days=7)).timestamp()


def estimate(now: float | None = None) -> dict:
    now = now or time.time()
    replies = scan()
    cal = load()
    start = None
    for when, _, _ in replies:  # windows: each starts with the first message after the last one ended
        if when > now:
            break
        if start is None or when >= start + WINDOW:
            start = when
    live = start is not None and now < start + WINDOW
    five = sum(c for w, c, _ in replies if live and start <= w <= now)
    wstart = _week_start(now, cal.get("week_reset"))
    week = sum(c for w, c, _ in replies if wstart <= w <= now)
    pct = lambda cost, limit: round(100 * cost / limit, 1) if limit else None
    return {"five": {"cost": round(five, 2), "pct": pct(five, cal.get("five_limit")),
                     "start": start if live else None, "resets": (start + WINDOW) if live else None},
            "week": {"cost": round(week, 2), "pct": pct(week, cal.get("week_limit")), "start": wstart,
                     "resets": _plus_week(wstart) if cal.get("week_reset") else None},
            "calibrated": bool(cal.get("five_limit") or cal.get("week_limit")), "week_reset": cal.get("week_reset"),
            "last": (cal.get("history") or [None])[-1]}


_FILE_LOCK = threading.RLock()  # calibrate() and real() both rewrite plan.json


def _save(cal: dict) -> None:
    """Write plan.json whole (a reader never sees half a file)."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_name(f"{FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(cal, indent=1))
    os.replace(tmp, FILE)


def calibrate(five_pct: float | None, week_pct: float | None, week_reset: str | None = None) -> dict:
    """Claude's real numbers: how far off ai's guess was, then new limits worked out from them."""
    with _FILE_LOCK:
        cal = load()
        if week_reset:
            cal["week_reset"] = week_reset.strip()
            _save(cal)
        before = estimate()
        entry = {"when": time.time(), "claude": {"five": five_pct, "week": week_pct},
                 "ours": {"five": before["five"]["pct"], "week": before["week"]["pct"]},
                 "cost": {"five": before["five"]["cost"], "week": before["week"]["cost"]}}
        if five_pct and before["five"]["cost"] > 0:
            cal["five_limit"] = before["five"]["cost"] / (five_pct / 100)
        if week_pct and before["week"]["cost"] > 0:
            cal["week_limit"] = before["week"]["cost"] / (week_pct / 100)
        cal["history"] = (cal.get("history") or [])[-49:] + [entry]
        _save(cal)
        return {"entry": entry, "now": estimate()}


# ---------- Claude's own numbers ----------

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
REAL_EVERY = 120        # ask Anthropic at most this often (the window asks the server every 15 s)
RETRY_AFTER = 60        # after a failed ask
SLOW_DOWN_AFTER = 600   # after Anthropic says too many requests
KEYCHAIN_REST = 900     # after the keychain didn't answer (locked, or asking you): leave it alone this long
LAST_GOOD_FOR = 1800    # a real answer this old is still shown, with its time, while Anthropic can't be reached
_REAL = {"next": 0.0, "slow_until": 0.0, "early_for": None, "asking": False, "good": None, "good_at": 0.0,
         "good_resets": None, "why": None, "keychain_rest_until": 0.0, "renew_next": 0.0, "at": 0.0}
_REAL_LOCK = threading.Lock()
_ASKED = threading.Condition(_REAL_LOCK)
# Shared by every ai process on this Mac (the server, a restarted server, `ai plan`, a test server): when to ask
# next, the slow-down after a 429, the last answer, and who is asking right now. Each process kept its own before,
# so every restart asked at once and Anthropic answered "slow down" (2026-10-31).
SHARED = FILE.with_name("plan-usage.json")
# Every real reading of Claude's numbers (at most one every 20 minutes unless a % moved, 8 days kept), so the pace
# line can lean on how fast you've used it lately, as the Claude app's seems to (2026-11-01).
READINGS = FILE.with_name("plan-readings.jsonl")
READING_EVERY = 1200
READINGS_KEPT = 8 * 86400
SHARED_LOCK = FILE.with_name("plan-usage.lock")
ASK_CLAIM = 25  # seconds another process leaves an ask to the one that claimed it (an ask gives up within ~15 s)
# The login lasts about 8 hours and only Claude Code renews it. With no Claude chat on the Mac for a while the card
# fell back to the estimate, which has no Fable row and no resets (Rohit, 2026-11-14: "all of a sudden... is this a
# bug"). So when it has expired, ai has Claude Code renew it: one tiny Haiku question, nothing saved (about $0.001 of
# plan use, 2 s). Only while someone is looking at the card, and at most once every RENEW_EVERY across ai's processes.
EXPIRED = "the Claude login has expired; Claude Code renews it the next time it runs"
RENEW_EVERY = 900
RENEW_TIMEOUT = 45
RENEW_DIR = FILE.with_name("plan-renew")  # where that question runs: no project, no settings of its own
RENEW_LOG = FILE.with_name("plan-renew.log")


class _SharedLock:
    """An exclusive lock on SHARED across processes (flock); held only to read or write a few hundred bytes."""
    def __enter__(self):
        import fcntl
        SHARED_LOCK.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(SHARED_LOCK, "a+")
        try:  # at most about a second: a process stopped while holding it must not hang the server
            for _ in range(20):
                try:
                    fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except BlockingIOError:
                    time.sleep(0.05)
            raise OSError("the shared plan file is busy")
        except BaseException:
            self.fh.close()
            raise

    def __exit__(self, *exc):
        import fcntl
        try:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()


def _read_shared() -> dict:
    try:
        d = json.loads(SHARED.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_shared(d: dict) -> None:
    tmp = SHARED.with_name(f"{SHARED.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(d))
        os.replace(tmp, SHARED)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else 0.0


def _pull(d: dict) -> None:
    """Take what other processes learnt (call with _REAL_LOCK held): the later of each wait, the newer answer."""
    for k in ("next", "slow_until", "keychain_rest_until"):
        _REAL[k] = max(_REAL[k], _num(d.get(k)))
    _REAL["renew_next"] = max(_num(_REAL.get("renew_next")), _num(d.get("renew_next")))
    if d.get("early_for") is not None:  # reset times only grow: never go back to an older one
        _REAL["early_for"] = max(_num(_REAL["early_for"]), _num(d["early_for"])) or None
    if _num(d.get("at")) > _REAL["at"]:  # a newer ask's outcome, from wherever it ran
        _REAL["at"], _REAL["why"] = _num(d["at"]), d.get("why")
        _REAL["ask_started"] = _num(d.get("ask_started"))
        if isinstance(d.get("good"), list) and _num(d.get("good_at")) > _REAL["good_at"]:
            _REAL["good"], _REAL["good_at"] = d["good"], _num(d["good_at"])
            _REAL["good_resets"] = d.get("good_resets")  # older processes/files have no balance
            _REAL["good_started"] = _num(d.get("good_started"))


def _remember_reading(rows: list, now: float) -> None:
    """Keep one reading (call with the shared lock held)."""
    try:
        lines = READINGS.read_text(errors="replace").splitlines() if READINGS.exists() else []
    except OSError:
        lines = []
    snap = [{"name": r.get("name"), "pct": r.get("pct"), "resets": r.get("resets")} for r in rows if isinstance(r, dict)]
    try:
        last = json.loads(lines[-1]) if lines else None
    except ValueError:
        last = None
    if isinstance(last, dict) and now - _num(last.get("t")) < READING_EVERY:
        return  # one every 20 minutes is plenty for a pace over a day or two (the 5-hour % moves on every ask)
    lines.append(json.dumps({"t": round(now, 1), "rows": snap}))
    keep = []
    for line in lines:
        try:
            d = json.loads(line)
            if isinstance(d, dict) and now - _num(d.get("t")) < READINGS_KEPT:
                keep.append(line)
        except ValueError:
            continue  # a damaged line is dropped
    tmp = READINGS.with_name(f"{READINGS.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text("\n".join(keep) + "\n")
        os.replace(tmp, READINGS)
    except OSError:
        pass


def readings() -> list:
    """[(time, [rows])] oldest first."""
    out = []
    try:
        for line in READINGS.read_text(errors="replace").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and isinstance(d.get("rows"), list):  # anything else in the file is skipped
                out.append((_num(d.get("t")), [r for r in d["rows"] if isinstance(r, dict)]))
    except OSError:
        pass
    return out


def _push(asking_until: float = 0.0) -> None:
    """Write this process's view for the others (call with _REAL_LOCK and the shared lock held)."""
    _write_shared({**{k: _REAL.get(k) for k in ("next", "slow_until", "early_for", "good", "good_at", "good_resets", "why",
                                            "good_started", "ask_started",
                                            "keychain_rest_until", "renew_next", "at")}, "asking_until": asking_until})


def _login() -> tuple[str | None, str | None]:
    """(token, why not): the Claude login Claude Code keeps (macOS keychain, else ~/.claude/.credentials.json).
    Only read: renewing it from here would replace the login Claude Code holds and could sign it out."""
    raw, why = None, "no Claude login found on this Mac"
    if time.time() < _REAL["keychain_rest_until"]:
        return None, "the keychain didn't give ai the Claude login (locked?); trying again later"
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            raw = r.stdout
    except subprocess.TimeoutExpired:  # a locked keychain or a prompt: don't ask again every minute
        _REAL["keychain_rest_until"] = time.time() + KEYCHAIN_REST
        why = "the keychain didn't give ai the Claude login (locked?); trying again later"
    except (OSError, subprocess.SubprocessError):
        pass
    if raw is None:
        try:
            raw = (Path.home() / ".claude" / ".credentials.json").read_text()
        except OSError:
            return None, why
    try:
        login = json.loads(raw).get("claudeAiOauth") or {}
    except (ValueError, AttributeError):
        return None, "couldn't read the Claude login"
    token = login.get("accessToken") if isinstance(login, dict) else None
    if not isinstance(token, str) or not token.strip():
        return None, "no Claude login found on this Mac"
    expires = login.get("expiresAt")
    if isinstance(expires, (int, float)) and expires / 1000 < time.time() + 30:
        return None, EXPIRED
    return token.strip(), None


def _renew() -> bool:
    """Have Claude Code renew its expired login by asking Haiku one tiny question (see EXPIRED). ai never renews it
    itself: that would replace the login Claude Code holds. True when Claude Code ran and answered."""
    now = time.time()
    with _REAL_LOCK:
        try:
            with _SharedLock():
                _pull(_read_shared())
                if now < _num(_REAL.get("renew_next")):
                    return False  # tried a few minutes ago, here or in another ai process
                _REAL["renew_next"] = now + RENEW_EVERY
                _push(asking_until=now + RENEW_TIMEOUT + ASK_CLAIM)  # the others leave the ask, and the renewing, to us
        except OSError:
            if now < _num(_REAL.get("renew_next")):
                return False
            _REAL["renew_next"] = now + RENEW_EVERY
    _REAL["renew_tried"] = True  # (not when another ai process is renewing, or it tried a few minutes ago)
    cli, ok, note = shutil.which("claude"), False, "Claude Code isn't installed"
    if cli:
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        try:
            RENEW_DIR.mkdir(parents=True, exist_ok=True)
            r = subprocess.run([cli, "-p", "Reply with: ok", "--model", "haiku", "--no-session-persistence", "--tools", "",
                                "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "project"],
                               cwd=RENEW_DIR, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=RENEW_TIMEOUT)
            ok = r.returncode == 0
            note = "Claude Code ran" if ok else f"Claude Code ended with {r.returncode}: {(r.stderr or r.stdout).strip()[:200]}"
        except subprocess.TimeoutExpired:
            note = f"Claude Code didn't answer in {RENEW_TIMEOUT} s"
        except (OSError, subprocess.SubprocessError) as e:
            note = f"couldn't run Claude Code ({type(e).__name__})"
    _renew_log(f"{note} ({time.time() - now:.1f} s)")
    return ok


RENEW_MOST = 6 * 3600


def _renew_outcome(good: bool) -> None:
    """After a renewal: each failed one in a row waits twice as long before the next (15 min, 30, 1 h… at most 6 h), so a login
    Claude Code can't renew isn't asked about every 15 minutes for ever (review, 2026-11-14); a good one starts again."""
    _REAL["renew_fails"] = 0 if good else int(_REAL.get("renew_fails") or 0) + 1
    if good:
        return
    wait = min(RENEW_EVERY * 2 ** (_REAL["renew_fails"] - 1), RENEW_MOST)
    with _REAL_LOCK:
        _REAL["renew_next"] = max(_num(_REAL.get("renew_next")), time.time() + wait)
        try:
            with _SharedLock():
                shared = _read_shared()
                _pull(shared)
                _REAL["renew_next"] = max(_num(_REAL.get("renew_next")), time.time() + wait)
                _push(asking_until=_num(shared.get("asking_until")))  # the ask under way keeps its claim
        except OSError:
            pass
    _renew_log(f"next try in {wait // 60} min")


def _renew_log(text: str) -> None:
    try:
        with open(RENEW_LOG, "a") as fh:
            fh.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} {text}\n")
    except OSError:
        pass


def _when(iso) -> float | None:
    """A reset time, to the nearest minute: Claude's comes a fraction of a second either side of it (09:59:59.97)."""
    try:
        return round(datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() / 60) * 60.0
    except (TypeError, ValueError, OverflowError):
        return None


def _pct(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _limit_name(limit: dict) -> str:
    kind, group = str(limit.get("kind") or ""), str(limit.get("group") or "")
    if "five" in kind or "session" in kind or group in ("five_hour", "session"):
        name = "5-hour"
    elif group == "weekly" or "week" in kind:
        name = "Week"
    elif group in ("daily", "monthly"):
        name = {"daily": "Day", "monthly": "Month"}[group]
    else:
        name = (group or kind or "Limit").replace("_", " ").capitalize()
    scope = limit.get("scope") if isinstance(limit.get("scope"), dict) else {}
    for part in ("model", "surface"):
        x = scope.get(part)
        label = x.get("display_name") if isinstance(x, dict) else x if isinstance(x, str) else None
        if isinstance(label, str) and label.strip():
            return f"{name} · {label.strip()}"
    return name


def limits(answer: dict) -> list:
    """The limits Claude reports as in force: [{"name", "pct", "resets"}], 5-hour first, then the week, then
    any limited to one model. From its "limits" list; the older per-limit fields only when there is no list."""
    rows = []
    listed = answer.get("limits")
    if isinstance(listed, list):
        for limit in listed:
            if not isinstance(limit, dict):
                continue
            pct = _pct(limit.get("percent"))
            if pct is not None and (limit.get("is_active") or pct > 0):
                rows.append({"name": _limit_name(limit), "pct": pct, "resets": _when(limit.get("resets_at"))})
    else:
        for key, name in (("five_hour", "5-hour"), ("seven_day", "Week"),
                          ("seven_day_opus", "Week · Opus"), ("seven_day_sonnet", "Week · Sonnet")):
            x = answer.get(key)
            pct = _pct(x.get("utilization")) if isinstance(x, dict) else None
            if pct is not None:
                rows.append({"name": name, "pct": pct, "resets": _when(x.get("resets_at"))})
    order = lambda r: (0 if r["name"].startswith("5-hour") else 1 if r["name"].startswith("Week") else 2, r["name"])
    return sorted(rows, key=order)


def _usage_agent() -> str:
    """The reset read needs Claude CLI's versioned client header. Identify ai too; never renew the login.
    Read the installed version with each ask (normally every 2 minutes), so an update isn't stuck on an old version.
    If unavailable, ordinary usage still works with ai's header; the reset balance may be unknown."""
    cli = shutil.which("claude")
    if cli:
        try:
            r = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=2)
            m = re.fullmatch(r"(\d+\.\d+\.\d+) \(Claude Code\)\s*", r.stdout)
            if r.returncode == 0 and m:
                return f"claude-cli/{m[1]} (external, cli, client-app/ai)"
        except (OSError, subprocess.SubprocessError):
            pass
    return "ai (claude-agent)"


def reset_grants(answer: dict) -> list | None:
    """Only the balance fields from Claude's cedar_ember read. None means unknown, [] means none owned.
    The label/type alone is misleading: Fable grants currently have type 'full'. Use their cleared limits."""
    block = answer.get("cedar_ember")
    if not isinstance(block, dict) or block.get("eligible") is not True or not isinstance(block.get("grants"), list):
        return None
    out, seen = [], set()
    for g in block["grants"]:
        if not isinstance(g, dict):
            return None
        key, count, clears = g.get("id"), g.get("resets_left"), g.get("clears")
        if not isinstance(key, str) or not key or type(count) is not int or count < 0 or not isinstance(clears, list):
            return None
        if key in seen:
            continue
        seen.add(key)
        dates = {}
        for src, dest in (("starts_at", "starts"), ("ends_at", "expires")):
            value = g.get(src)
            try:
                dates[dest] = datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() if value else None
            except (AttributeError, TypeError, ValueError, OverflowError):
                return None  # don't turn a bad expiry into a reset that lasts forever
        name = ("Weekly" if "seven_day" in clears else "Fable" if "seven_day_overage_included" in clears
                else "Session" if g.get("type") == "session" else "Full" if g.get("type") == "full" else "Other")
        out.append({"name": name, "count": count, **dates, "paused": g.get("paused") is True})
    return out


def reset_balance(grants: list | None, now: float) -> dict | None:
    """Recheck time boundaries on every page read, even while the shared answer is cached."""
    if not isinstance(grants, list):
        return None
    groups = {}
    for g in grants:
        if not isinstance(g, dict) or type(g.get("count")) is not int or not isinstance(g.get("name"), str):
            return None
        count, end, start = g["count"], _num(g.get("expires")), _num(g.get("starts"))
        if count <= 0 or g.get("paused") or (end and end <= now) or (start and start > now):
            continue
        group = groups.setdefault(g["name"], {"name": g["name"], "count": 0, "expires": None})
        group["count"] += count
        if end:
            group["expires"] = min(group["expires"] or end, end)
    rows = sorted(groups.values(), key=lambda g: (g["name"] != "Fable", g["name"]))
    return {"count": sum(g["count"] for g in rows), "groups": rows}


def _ask() -> None:
    """One ask of Anthropic, on its own thread. Whatever happens, it ends by clearing "asking"."""
    rows, grants, why, status = None, None, None, None
    started = time.time()
    try:
        token, why = _login()
        if not token and why == EXPIRED:
            if _renew():
                token, why = _login()
                _renew_log("the login is good again" if token else f"the login still can't be used: {why}")
            elif _REAL.get("renew_tried"):
                token = None  # Claude Code ran and failed
            if _REAL.pop("renew_tried", False):
                _renew_outcome(bool(token))
        if token:
            req = urllib.request.Request(USAGE_URL + "?cedar_ember=1", headers={"Authorization": "Bearer " + token,
                                                             "anthropic-beta": "oauth-2025-04-20",
                                                             "User-Agent": _usage_agent()})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    answer = json.loads(r.read())
                rows = limits(answer) if isinstance(answer, dict) else None
                grants = reset_grants(answer) if isinstance(answer, dict) else None
                if rows is None:
                    why = "Anthropic's answer wasn't what ai expected"
            except urllib.error.HTTPError as e:
                status = e.code
                why = {401: "Anthropic didn't take the Claude login; Claude Code renews it the next time it runs",
                       403: "Anthropic refused the request", 429: "Anthropic asked ai to slow down"}.get(
                           e.code, f"Anthropic answered {e.code}")
            except (OSError, ValueError, http.client.HTTPException):
                why = "couldn't reach Anthropic"
    except Exception as e:  # never let an ask take the server's request down with it
        rows, why = None, f"ai couldn't read Claude's numbers ({type(e).__name__})"
    now = time.time()
    import plan_resets
    if started < plan_resets.fence("claude", FILE.parent / "plan-resets"):
        rows, why = None, "a reset was requested while these numbers were being read; refreshing"
    names = None
    with _REAL_LOCK:
        _REAL["ask_started"] = started
        if rows is not None:
            _REAL.update(good=rows, good_resets=grants, good_at=now, good_started=started, why=None, next=now + REAL_EVERY)
            names = sorted({r["name"] for r in rows})
        else:
            _REAL["why"] = why or "couldn't reach Anthropic"
            _REAL["next"] = now + RETRY_AFTER
            if status == 429:
                _REAL["slow_until"] = _REAL["next"] = now + SLOW_DOWN_AFTER
        _REAL["at"] = now
        try:
            with _SharedLock():  # every other ai process now knows, and won't ask again before "next"
                _pull({k: v for k, v in _read_shared().items() if k in ("slow_until", "keychain_rest_until")})
                _push()
                if rows is not None:
                    try:
                        _remember_reading(rows, now)
                    except Exception:  # a reading not kept must never stop the asking
                        pass
        except OSError:
            pass
        _REAL["asking"] = False
        _ASKED.notify_all()
    if names is not None:
        with _FILE_LOCK:
            cal = load()
            if cal.get("real_names") != names:  # what the fallback shows if Anthropic can't be reached later
                cal["real_names"] = names
                try:
                    _save(cal)
                except OSError:
                    pass


def remember_usage(answer: dict, started: float) -> None:
    """A reset's explicit read updates the same cache; a late pre-reset read cannot replace it."""
    import plan_resets
    if started < plan_resets.fence("claude", FILE.parent / "plan-resets"):
        return
    rows = limits(answer)
    if rows is None:
        return
    with _REAL_LOCK, _SharedLock():
        _pull(_read_shared())
        now = time.time()
        _REAL.update(good=rows, good_resets=reset_grants(answer), good_at=now, good_started=started,
                     ask_started=started, why=None, next=now + REAL_EVERY, at=now)
        _push()


def real(wait: float = 3.0) -> dict:
    """Claude's numbers as last read: {"good": rows or None, "good_at", "why": why the last ask failed, or None}.
    Asks Anthropic (on its own thread) at most every REAL_EVERY seconds, and once more when a shown limit's reset
    time has passed; never inside a 429's slow-down. Waits up to `wait` seconds for the ask when it has no answer
    yet (a fresh start) or a limit has just reset, so the card shows Claude's number rather than the estimate."""
    now = time.time()
    import plan_resets
    reset_at = plan_resets.fence("claude", FILE.parent / "plan-resets")
    held = now < plan_resets.refresh_hold("claude", FILE.parent / "plan-resets")
    with _REAL_LOCK:
        elsewhere = False  # another ai process is asking right now
        try:
            with _SharedLock():
                shared = _read_shared()
                _pull(shared)
                passed = [r["resets"] for r in _REAL["good"] or [] if isinstance(r, dict) and r.get("resets") and r["resets"] <= now]
                early = bool(passed) and _REAL["early_for"] != min(passed)
                elsewhere = _num(shared.get("asking_until")) > now
                if not held and not _REAL["asking"] and not elsewhere and now >= _REAL["slow_until"] and (now >= _REAL["next"] or early or reset_at > _num(_REAL.get("ask_started"))):
                    if early:
                        _REAL["early_for"] = min(passed)
                    _REAL["asking"] = True
                    # an ask cut short (`ai plan` exits after 3 s) never writes its outcome: no one asks again before this
                    _REAL["next"] = max(_REAL["next"], now + RETRY_AFTER)
                    _push(asking_until=now + ASK_CLAIM)  # claimed: the others leave this ask to us
                    threading.Thread(target=_ask, daemon=True).start()
        except OSError:  # the shared file can't be used: ask as this process alone would
            passed = [r["resets"] for r in _REAL["good"] or [] if isinstance(r, dict) and r.get("resets") and r["resets"] <= now]
            early = bool(passed) and _REAL["early_for"] != min(passed)
            if not held and not _REAL["asking"] and now >= _REAL["slow_until"] and (now >= _REAL["next"] or early or reset_at > _num(_REAL.get("ask_started"))):
                if early:
                    _REAL["early_for"] = min(passed)
                _REAL["asking"] = True
                threading.Thread(target=_ask, daemon=True).start()
        # numbers too old to show (the login expired hours ago and is being renewed) wait too, or the page's first
        # look after a long gap gets the estimate, with no Fable row, until its next poll
        old = _REAL["good"] is not None and now - _REAL["good_at"] >= LAST_GOOD_FOR
        if _REAL["asking"] and (_REAL["good"] is None or early or old) and wait > 0:
            _ASKED.wait_for(lambda: not _REAL["asking"], timeout=wait)
        elif elsewhere and _REAL["good"] is None and wait > 0:  # a fresh start while another asks: take its answer
            end = time.time() + wait
            while time.time() < end and _REAL["good"] is None:
                _REAL_LOCK.release()
                try:
                    time.sleep(0.3)
                finally:
                    _REAL_LOCK.acquire()
                try:
                    with _SharedLock():
                        _pull(_read_shared())
                except OSError:
                    break
        result = {k: _REAL[k] for k in ("good", "good_at", "good_resets", "why")}
        if reset_at > _num(_REAL.get("good_started")):
            result.update(good=[], good_resets=None, good_at=now,
                          why="a reset was requested; waiting for fresh usage", reset_pending=True)
        return result


def _shape_for_old_pages(out: dict) -> dict:
    """The old card read "five" and "week": a page opened before an update keeps polling, so it gets them too."""
    for key, name in (("five", "5-hour"), ("week", "Week")):
        x = next((r for r in out["rows"] if r["name"] == name), None)
        out[key] = {"pct": x["pct"] if x else None, "cost": (x or {}).get("cost") or 0, "resets": x["resets"] if x else None}
    out.setdefault("calibrated", True)
    return out


LENGTHS = {"5-hour": 5 * 3600, "Week": WEEK, "Day": 86400}


RECENT_SPAN = 48 * 3600   # "lately": the readings of the last two days
RECENT_MIN = 24 * 3600    # a full day of them at least (a few busy hours alone overshoot), or the week's average alone
RECENT_WEIGHT = 0.7       # how much lately counts against the whole window so far


RESET_DROP = 3  # a fall of this many points or more in one window: a reset was used (rounding wobbles by 1)


def _points(row: dict, history: list | None, since: float = 0.0) -> list:
    """[(time, %)] of this limit in this same window from `since`, oldest first."""
    pct, resets, name = row.get("pct"), row.get("resets"), row.get("name")
    out = []
    for t, rows in history or []:
        if t < since:
            continue
        x = next((r for r in rows if isinstance(r, dict) and r.get("name") == name), None)
        then = _pct(x.get("pct")) if x else None
        if then is None or abs(_num(x.get("resets")) - _num(resets)) > 120:
            continue  # another window (its own reset since), or not this limit
        out.append((t, then))
    return out


def _used(points: list) -> float:
    """Points actually used along these readings. A used reset (2026-11-15: Week 82% to 37% in one window) takes
    points away, not the usage: a fall starts counting again from the lower number, and only rises add up. A wobble
    of a point or two down isn't a reset: what comes back after it isn't counted twice."""
    used, top = 0.0, None
    for _, p in points:
        if top is None:
            top = p
        elif p <= top - RESET_DROP:
            top = p
        elif p > top:
            used += p - top
            top = p
    return used


def _resets_used(points: list) -> int:
    top, n = None, 0
    for _, p in points:
        if top is not None and p <= top - RESET_DROP:
            n += 1
            top = p
        elif top is None or p > top:
            top = p
    return n


def _recent_rate(row: dict, now: float, history: list | None) -> float | None:
    """% per second over the readings of the last two days in this same window, or None if they span too little.
    Counts only rises, so a reset used in between (a fall) doesn't make the pace look slower or negative."""
    pct = row.get("pct")
    points = _points(row, history, now - RECENT_SPAN)
    start = next(((t, p) for t, p in points if t <= now - RECENT_MIN), None)  # the earliest, a full day back at least
    if start is None or pct is None:
        return None
    later = [(t, p) for t, p in points if start[0] <= t <= now] + [(now, pct)]
    return _used(later) / (now - start[0])


def _window_used(row: dict, now: float, history: list | None, length: float) -> float:
    """What this window has used so far: its % now, plus what any reset used in it took away (the % just before
    each fall, minus where it fell to)."""
    pct = row.get("pct")
    points = _points(row, history, row["resets"] - length) + [(now, pct)]
    if not _resets_used(points):
        return pct
    return points[0][1] + _used(points)  # what it had at the first reading, then every rise since


def when_words(t: float, now: float) -> str:
    """When, as the Claude app says it: "this afternoon", "tonight", "tomorrow night", "on Monday night". Midnight to
    5 AM is the night before."""
    def part(d: datetime.datetime) -> tuple[datetime.date, str]:
        if d.hour < 5:
            return d.date() - datetime.timedelta(days=1), "night"
        return d.date(), "morning" if d.hour < 12 else "afternoon" if d.hour < 17 else "evening" if d.hour < 21 else "night"
    day, bit = part(datetime.datetime.fromtimestamp(t))
    # the calendar day, as the Claude app counts it: at 01:10 on Sunday it called Monday night "tomorrow night"
    diff = (day - datetime.datetime.fromtimestamp(now).date()).days
    if diff <= 0:
        return "tonight" if bit == "night" else f"this {bit}"
    if diff == 1:
        return f"tomorrow {bit}"
    return f"{'next' if diff >= 7 else 'on'} {day.strftime('%A')} {bit}"


def pace(row: dict, now: float | None = None, history: list | None = None) -> dict | None:
    """Where this limit is heading, like the Claude app's "On track" line: {"state": "ok" | "close" | "out",
    "at_reset": % expected when it resets, "runs_out": when 100% is reached, "when": that in words, "basis"}.
    The pace leans on the last two days of readings (RECENT_WEIGHT) with the rest from the window's average so far;
    without a full day of readings in this window, the average alone. None when it can't be told: no reset time, a
    window of unknown length, or under a tenth of the window gone."""
    now = now or time.time()
    length = LENGTHS.get(row.get("name", "").split(" · ")[0])
    pct, resets = row.get("pct"), row.get("resets")
    if pct is None or not resets or resets <= now:
        return None
    if pct >= 100:  # reached, however early in the window
        return {"state": "out", "at_reset": round(pct), "runs_out": now, "when": "now"}
    gone = now - (resets - length) if length else 0
    if gone < (length or 0) / 10 or not length:
        return None
    average = _window_used(row, now, history, length) / gone  # % per second over the window so far
    recent = _recent_rate(row, now, history)
    rate = RECENT_WEIGHT * recent + (1 - RECENT_WEIGHT) * average if recent is not None else average
    basis = "recent" if recent is not None else "week"
    at_reset = round(pct + rate * (resets - now))
    if at_reset < 100:
        return {"state": "ok" if at_reset < 90 else "close", "at_reset": at_reset, "runs_out": None, "basis": basis, "per_hour": round(rate * 3600, 2)}
    runs_out = now + (100 - pct) / rate
    if runs_out >= resets - 60:  # lands on the reset itself: as good as reaching it
        return {"state": "close", "at_reset": 99, "runs_out": None, "basis": basis, "per_hour": round(rate * 3600, 2)}
    return {"state": "out", "at_reset": at_reset, "runs_out": runs_out, "when": when_words(runs_out, now), "basis": basis, "per_hour": round(rate * 3600, 2)}


def usage(wait: float = 3.0) -> dict:
    """What the usage card shows. {"source": "claude" or "estimate", "rows": [{"name", "pct", "resets", "cost"?}],
    "as_of", "why"}; for an estimate also "calibrated", "week_reset" and "last_real"."""
    r, now = real(wait), time.time()
    if r["good"] is not None and now - r["good_at"] < LAST_GOOD_FOR:
        # a limit whose reset has passed since that answer has a new number Claude hasn't given yet: left out
        rows = [x for x in r["good"] if not (x["resets"] and x["resets"] <= now)]
        history = readings()
        rows = [{**x, "pace": pace(x, r["good_at"], history)} for x in rows]  # its % was read then
        if rows or not r["good"]:
            return _shape_for_old_pages({"source": "claude", "rows": rows, "as_of": r["good_at"], "why": r["why"],
                                        "resets": reset_balance(r.get("good_resets"), now),
                                        **({"reset_pending": True} if r.get("reset_pending") else {})})
    e = estimate(now)
    names = load().get("real_names")
    if names is None:
        names = ["5-hour", "Week"]  # Claude not read yet: both, as before
    rows = []
    if any(n.startswith("5-hour") for n in names):
        rows.append({"name": "5-hour", "pct": e["five"]["pct"], "resets": e["five"]["resets"], "cost": e["five"]["cost"]})
    if any(n.startswith("Week") for n in names):
        rows.append({"name": "Week", "pct": e["week"]["pct"], "resets": e["week"]["resets"], "cost": e["week"]["cost"]})
    return _shape_for_old_pages({"source": "estimate", "rows": rows, "as_of": now,
                                 "why": r["why"] or "still asking Claude for them", "last_real": r["good_at"] or None,
                                 "calibrated": e["calibrated"], "week_reset": e["week_reset"]})
