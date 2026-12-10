"""Claude API credits as Anthropic counts them (Rohit, 2026-11-21: the menu bar said "$110.80 of $200 used this cycle,
refreshes 24 Nov" while the Claude Console said "$1.71 of $200 limit, resets Dec 1" and $284.57 credits left).

What went wrong: ai counted its own credit jobs from a reset day of the 24th, so October's $110 still counted, and it
can't see spending outside its own jobs. What it does now:
- The month starts on the 1st, as Anthropic's monthly spend limit does (the Console: "resets Dec 1").
- Anthropic's own figure for the month when an Admin API key is saved in ~/.config/claude-agent/anthropic-admin-key
  (Console → Settings → Admin keys; it reads usage and cost, it can't send messages). Asked at most once an hour, in
  the background, and kept in runs/anthropic-spend.json, so the menu bar and the page never wait on it. Anthropic's
  data lands within about 4 hours (up to 24).
- The credit balance: Anthropic has no API for it, so ai keeps the balance Rohit last read in the Console
  (config "credits_balance" and "credits_balance_at") and takes off what was spent since."""
from __future__ import annotations

import datetime
import json
import threading
import time
from pathlib import Path

MAX_AGE = 3600  # seconds between asks: the data itself moves only every few hours
_lock = threading.Lock()
_busy = {"on": False}


SIDE_FILE = "side-costs.jsonl"  # ai's small Claude calls on the key: chat names, the digest, lessons (not jobs)


def note(cost, what: str, runs: Path | None = None) -> None:
    """Count one of ai's small Claude calls made on the API key (a chat's name line, the morning digest, a lesson),
    so the meter counts every cent ai spends, not only its jobs (2026-11-21: Anthropic said $1.71 for November,
    ai's jobs $0.64)."""
    import sys
    if runs is None and "unittest" in sys.modules:
        return  # a test run never writes to his real records
    if not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost <= 0:
        return
    runs = Path(runs) if runs else Path.home() / ".config" / "claude-agent" / "runs"
    try:
        runs.mkdir(parents=True, exist_ok=True)
        with (runs / SIDE_FILE).open("a") as f:
            f.write(json.dumps({"when": time.time(), "cost": round(float(cost), 6), "what": what}) + "\n")
    except OSError:
        pass


def spent_since(runs: Path, since: float) -> float:
    """Credits ai spent since then: its jobs not on the plan (history.jsonl) and its small calls on the key."""
    total = 0.0
    for name, skip_plan in (("history.jsonl", True), (SIDE_FILE, False)):
        try:
            lines = (Path(runs) / name).read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("when", 0) >= since and not (skip_plan and entry.get("billing") == "plan"):
                total += float(entry.get("cost") or 0)
    return total


def key_file(config_dir: Path) -> Path:
    return Path(config_dir) / "anthropic-admin-key"


def cache_file(runs: Path) -> Path:
    return Path(runs) / "anthropic-spend.json"


def month_start(now: float | None = None) -> datetime.datetime:
    """The 1st of this month, midnight UTC: where Anthropic's month (and its monthly spend limit) begins."""
    d = datetime.datetime.fromtimestamp(now if now is not None else time.time(), datetime.timezone.utc)
    return d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_reset(now: float | None = None) -> datetime.date:
    start = month_start(now).date()
    return (start.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def read_cache(runs: Path, now: float | None = None) -> dict | None:
    """The last answer from Anthropic for THIS month, or None."""
    try:
        got = json.loads(cache_file(runs).read_text())
    except (OSError, ValueError):
        return None
    if got.get("month") != month_start(now).strftime("%Y-%m"):
        return None  # last month's figure: the limit has reset since
    return got


def _client(key: str):
    import anthropic
    return anthropic.Anthropic(api_key=key, max_retries=1, timeout=30)


def fetch(key: str, since: float | None = None, now: float | None = None, client=None) -> dict:
    """Ask Anthropic: this month's spend (USD, after discounts, before credits), the organization's monthly spend
    limit when the key may read it, and what was spent since `since` (for the balance) when that is within 31 days."""
    client = client or _client(key)
    org = client.beta.organization
    start = month_start(now)
    out: dict = {"month": start.strftime("%Y-%m"), "at": time.time() if now is None else now, "error": None}

    def spend(from_dt) -> tuple[float, str | None]:
        page = org.analytics.cost.list(starting_at=from_dt.isoformat().replace("+00:00", "Z"), limit=1000)
        cents = 0.0
        refreshed = getattr(page, "data_refreshed_at", None)
        for item in page:  # with no group_by and no bucket width: one row for the whole range
            cents += float(item.cost.amount or 0)
        return cents / 100, refreshed.isoformat() if refreshed else None

    out["spent"], out["refreshed"] = spend(start)
    out["limit"], out["since_asked"] = None, since
    try:
        for lim in org.spend_limits.list(scope_type=["organization"]):
            if lim.amount is not None and lim.period == "monthly" and lim.is_enabled:
                out["limit"] = int(lim.amount) / 100
                break
    except Exception:
        pass  # spend limits are an early-access preview for Console organizations: use the limit in ai's settings
    if since:
        since_dt = datetime.datetime.fromtimestamp(since, datetime.timezone.utc).replace(minute=0, second=0, microsecond=0)
        if since_dt >= start:
            out["since"], out["since_from"] = spend(since_dt)[0], since
        elif time.time() - since < 30 * 86400:
            # the balance was read last month: last month's part plus this month's
            out["since"], out["since_from"] = spend(since_dt)[0], since
    return out


def refresh(config_dir: Path, runs: Path, since: float | None = None, client=None) -> dict | None:
    """Ask Anthropic now and keep the answer. A failure keeps the last figures and notes the error."""
    try:
        key = key_file(config_dir).read_text().strip()
    except OSError:
        return None
    if not key:
        return None
    old = read_cache(runs) or {}
    try:
        got = fetch(key, since, client=client)
    except Exception as exc:
        got = dict(old, at=time.time(), since_asked=since, error=f"{type(exc).__name__}: {str(exc)[:160]}")
        got.setdefault("month", month_start().strftime("%Y-%m"))
    path = cache_file(runs)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(got))
    tmp.replace(path)
    return got


def current(config_dir: Path, runs: Path, since: float | None = None, background: bool = True) -> dict | None:
    """Anthropic's figures as last read (None without a key or before the first answer). When they are over an hour
    old, a background thread asks again; callers never wait for the network."""
    if not key_file(config_dir).exists():
        return None
    got = read_cache(runs)
    stale = not got or time.time() - float(got.get("at") or 0) > MAX_AGE or got.get("since_asked") != since
    if stale and background:
        with _lock:
            if not _busy["on"]:
                _busy["on"] = True

                def run():
                    try:
                        refresh(config_dir, runs, since)
                    finally:
                        _busy["on"] = False
                threading.Thread(target=run, daemon=True, name="anthropic-spend").start()
    return got


def balance_left(config: dict, anthropic: dict | None, spent_by_ai_since) -> dict | None:
    """The credits left: the balance Rohit read in the Console minus what was spent since. Anthropic's own figure when
    ai has it, else ai's own credit jobs (which miss spending outside ai, so it says 'about')."""
    try:
        balance = float(config.get("credits_balance"))
        at = float(config.get("credits_balance_at"))
    except (TypeError, ValueError):
        return None
    if anthropic and anthropic.get("since_from") == at and anthropic.get("since") is not None:
        return {"left": round(balance - anthropic["since"], 2), "exact": True, "at": at, "balance": balance}
    return {"left": round(balance - spent_by_ai_since(at), 2), "exact": False, "at": at, "balance": balance}


# The meters. They take the `ai` module and use only what it has had for weeks (STATE, RUNS, CONFIG, money,
# burn_rate): the phone server keeps the ai.py it started with and reloads the other modules, so a new ai
# function called from usage.py or remote.py broke the Usage page until the server restarted (2026-11-21).

def _config(ai) -> dict:
    """The settings as saved now: the server's ai.CONFIG is the one it started with."""
    try:
        import settings
        return settings.load()
    except Exception:
        return dict(ai.CONFIG)


def status(ai) -> dict | None:
    """This month's spend against the monthly limit (Anthropic's figure when ai has its Admin API key, else ai's own
    credit jobs), the reset day, and the credits left from the balance last read in the Console."""
    config = _config(ai)
    monthly = float(config.get("credits") or 0)
    try:
        since = float(config.get("credits_balance_at"))
    except (TypeError, ValueError):
        since = None
    real = current(ai.STATE, ai.RUNS, since)
    if real and real.get("limit"):
        monthly = float(real["limit"])
    if not monthly and not real:
        return None
    ours = spent_since(ai.RUNS, month_start().timestamp())
    exact = bool(real and real.get("spent") is not None)
    used = float(real["spent"]) if exact else ours
    import consolecredits
    console = consolecredits.current(ai.STATE, ai.RUNS) or {}
    reset = next_reset()
    return {"monthly": monthly, "used": round(used, 2), "left": round(max(monthly - used, 0), 2) if monthly else None,
            "exact": exact, "ai_used": round(ours, 2), "reset": reset.isoformat(),
            "days": (reset - datetime.date.today()).days, "refreshed": (real or {}).get("refreshed"),
            "asked": (real or {}).get("at"), "error": (real or {}).get("error"),
            "balance": console.get("wallet") or balance_left(config, real, lambda at: spent_since(ai.RUNS, at)),
            "console_failed": console.get("failed", False), "console_error": console.get("error"),
            "admin_key": real is not None or key_file(ai.STATE).exists()}


def meter_text(ai, st: dict | None = None) -> str | None:
    """The meter as one line in rich's markup (the menu bar, the list, the phone page take its first line)."""
    st = st or status(ai)
    if not st or not st["monthly"]:
        return None
    money = ai.money
    monthly, used, left = st["monthly"], st["used"], st["left"]
    nxt = datetime.date.fromisoformat(st["reset"])
    filled = min(int(round(20 * used / monthly)), 20)
    bar = "█" * filled + "░" * (20 - filled)
    tone = "green" if left > monthly * 0.3 else ("yellow" if left > monthly * 0.1 else "red")
    whose = "this month" if st["exact"] else "this month by ai's jobs"
    line = (f"[{tone}]{bar}[/] [bold]{money(used) or '$0'}[/] [dim]of ${monthly:g} used {whose} ·[/] "
            f"[bold {tone}]{money(left)} left[/] [dim]· resets {nxt.day} {nxt.strftime('%b')} ({st['days']} days)[/]")
    bal = st["balance"]
    if bal:
        line += f" [dim]·[/] [bold]{'' if bal['exact'] else '≈'}{money(bal['left']) or '$0'}[/] [dim]credits left[/]"
    pace = ai.burn_rate()
    if pace and left > 0:
        today = datetime.date.today()
        runs_out = today + datetime.timedelta(days=left / pace)
        if runs_out < nxt:
            warn = "red" if (runs_out - today).days < 5 else "yellow"
            line += f"\n[{warn}]~{money(pace)}/day at this week's pace: runs out {runs_out.strftime('%d %b')}[/]"
        else:
            line += f"\n[dim]~{money(pace)}/day at this week's pace: lasts to the reset[/]"
    return line


def set_balance(ai, amount) -> dict | None:
    """The credits left as he reads them in the Console (the usage card's box): the meter counts down from there."""
    import settings
    amount = round(float(str(amount).replace("$", "").replace(",", "").strip()), 2)
    if not 0 <= amount < 1_000_000:
        raise ValueError(amount)
    saved = settings.save({"credits_balance": amount, "credits_balance_at": int(time.time())})
    try:
        ai.CONFIG.update(saved)
    except Exception:
        pass
    return status(ai)
