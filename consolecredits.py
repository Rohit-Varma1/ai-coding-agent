"""Read the individual Console wallet through CodexBar's Claude Platform provider."""
import datetime
import fcntl
import json
import math
import re
from decimal import Decimal
import subprocess
import threading
import time
from pathlib import Path


def expiries(usage, at):
    """CodexBar formats grant dates in UTC and omits the year for the current year."""
    year = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).year
    amounts = [(usage.get(lane) or {}).get("resetDescription", "") for lane in ("primary", "secondary")]
    for section in usage.get("details", []):
        if section.get("title") == "Other credit grants":
            for row in section.get("rows", []):
                amounts.append(f"{row.get('value')} · {row.get('secondaryValue')}")
    grouped = {}
    for description in amounts:
        match = re.fullmatch(r"\$([\d,]+\.\d{2}) of .+ left · Expires ([A-Z][a-z]{2} \d{1,2})(?:, (\d{4}))? \(UTC\)", description or "")
        if not match:
            continue
        try:
            day = datetime.datetime.strptime(f"{match[2]} {match[3] or year}", "%b %d %Y").date()
        except ValueError:
            continue
        amount = Decimal(match[1].replace(",", ""))
        if amount > 0:
            key = day.isoformat()
            grouped[key] = grouped.get(key, 0) + amount
    return [{"date": day, "amount": float(grouped[day])} for day in sorted(grouped)]


def reading(payload):
    row, = payload
    if row["provider"] != "claudeplatform" or row.get("error"):
        raise ValueError("Console unavailable")
    usage = row["usage"]
    cost = usage["providerCost"]
    amount = cost["balance"]
    if cost["currencyCode"] != "USD" or type(amount) not in (int, float) or not math.isfinite(amount):
        raise ValueError("Invalid Console balance")
    at = datetime.datetime.fromisoformat(usage["updatedAt"].replace("Z", "+00:00")).timestamp()
    return {"left": amount, "balance": amount, "at": at, "exact": True, "console": True,
            "expiries": expiries(usage, at), "grant": (usage.get("primary") or {}).get("resetDescription")}


def current(state, runs):
    cli = Path(state) / "providers/CodexBar.app/Contents/Helpers/CodexBarCLI"
    if not cli.is_file():
        return None
    path = Path(runs) / "console-credits.json"
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        cached = {}
    if (cached.get("failed") or "expiries" in (cached.get("wallet") or {})) and time.time() - cached.get("attempt", 0) < (300 if cached.get("failed") else 900):
        return cached
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return cached

    def refresh():
        with lock:
            result = dict(cached, attempt=time.time(), failed=True)
            try:
                response = subprocess.run([str(cli), "usage", "--provider", "claude-platform",
                                           "--source", "web", "--json"], capture_output=True, timeout=40)
                payload = json.loads(response.stdout)
                message = str((payload[0].get("error") or {}).get("message", "")).lower()
                if "keychain" in message or "cookie" in message or "session" in message:
                    result["error"] = "Reconnect Claude Console in Chrome on your Mac."
                else:
                    result["error"] = "Could not read the Console. Retrying in five minutes."
                result.update(wallet=reading(payload), failed=False, error=None)
            except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError, AttributeError, IndexError):
                pass
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result))
            tmp.replace(path)

    threading.Thread(target=refresh, daemon=True, name="console-credits").start()
    return cached
