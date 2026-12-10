"""The window's Usage & cost page: what was spent (real money) and what plan use was worth, for a period, by
project, and every chat ranked by what it cost.

Real money: Claude API credits (jobs on credits) and the OpenAI API credit (GPT's honesty checks). Plan use is
priced as if it had been on the API ("≈ $"): your Claude plan and your ChatGPT plan cost nothing per job, but this
shows which chats used the most of them.

Jobs come from runs/history.jsonl (one line per finished job). Lines written before 2026-11-07 don't say which
engine ran the job: those after ChatGPT came in (2026-11-06) are matched to their job report (same project, ended
within a few minutes), whose model names the engine."""

import datetime
import json
import time
from pathlib import Path

CHATGPT_SINCE = 1794020000  # 2026-11-06, before ChatGPT's first job in ai: every job before it ran on Claude
PERIODS = {"week": "Last 7 days", "month": "This month", "all": "All time"}


def period_start(period: str) -> float:
    if period == "week":
        return time.time() - 7 * 86400
    if period == "month":
        today = datetime.date.today()
        return time.mktime(today.replace(day=1).timetuple())
    return 0.0


def _lines(path: Path) -> list[dict]:
    try:
        text = path.read_text()
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _chatgpt_reports(runs: Path) -> list[tuple[str, float]]:
    """(project, time) of every job report from a ChatGPT job, for telling engines apart in old history lines."""
    found = []
    for f in (runs / "reports").glob("*/2026*/job.json"):
        try:
            job = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not str(job.get("model") or "").startswith("ChatGPT"):
            continue
        try:
            when = time.mktime(time.strptime(f.parent.name, "%Y%m%d-%H%M%S"))
        except ValueError:
            continue
        found.append((str(job.get("project") or ""), when))
    return found


def jobs(runs: Path, since: float = 0.0) -> list[dict]:
    """Finished jobs since a moment, each with its engine ("claude" or "chatgpt")."""
    rows = [r for r in _lines(runs / "history.jsonl") if (r.get("when") or 0) >= since]
    reports = None
    for r in rows:
        if r.get("engine") in ("claude", "chatgpt", "gemini"):
            continue
        if (r.get("when") or 0) < CHATGPT_SINCE:
            r["engine"] = "claude"
            continue
        if reports is None:
            reports = _chatgpt_reports(runs)
        # a report is written as the job ends, a little before the history line (the honesty check runs between)
        r["engine"] = "chatgpt" if any(p == r.get("project") and -60 <= r["when"] - t <= 600 for p, t in reports) else "claude"
    return rows


def openai_spend(runs: Path, since: float = 0.0) -> float:
    total = 0.0
    for r in _lines(runs / "openai-usage.jsonl"):
        try:
            when = time.mktime(time.strptime(str(r.get("at"))[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            continue
        if when >= since:
            total += float(r.get("cost") or 0)
    return total


def payload(ai, period: str = "week") -> dict:
    """Everything the page shows for one period."""
    period = period if period in PERIODS else "week"
    since = period_start(period)
    done = jobs(ai.RUNS, since)
    totals = {"credits": 0.0, "claude_plan": 0.0, "chatgpt_plan": 0.0, "gemini_plan": 0.0, "jobs": len(done)}
    projects: dict = {}
    for r in done:
        cost = float(r.get("cost") or 0)
        key = "chatgpt_plan" if r["engine"] == "chatgpt" else "gemini_plan" if r["engine"] == "gemini" else \
            ("credits" if r.get("billing") == "credits" else "claude_plan")
        totals[key] += cost
        p = projects.setdefault(r.get("project") or "?", {"name": r.get("project") or "?", "credits": 0.0, "plan": 0.0, "jobs": 0})
        p["credits" if key == "credits" else "plan"] += cost
        p["jobs"] += 1
    totals["openai"] = openai_spend(ai.RUNS, since)
    import apicredits
    cycle = apicredits.month_start().timestamp()
    api = apicredits.status(ai) or {}  # this month against the spend limit, Anthropic's figure when ai has its key
    budget = float(api.get("monthly") or 0)
    used_cycle = float(api.get("used") or 0)
    chats = []
    for c in ai.chats.all_records(ai.RUNS):
        plan, credits = float(c.get("plan_cost") or 0), float(c.get("total_cost") or 0)
        if plan + credits <= 0:
            continue
        if since and (c.get("updated") or c.get("created") or 0) < since:
            continue  # not used in this period
        chats.append({"id": c["id"], "name": c.get("title") or c.get("topic") or ai.one_line(c.get("task") or "Chat", 60),
                      "project": ai.project_label(c["folder"]), "engine": c.get("engine") or "claude",
                      "billing": c.get("billing") or "credits", "plan": round(plan, 4), "credits": round(credits, 4),
                      "updated": c.get("updated") or 0, "archived": bool(c.get("archived"))})
    chats.sort(key=lambda c: c["plan"] + c["credits"], reverse=True)
    return {"period": period, "periods": PERIODS, "since": since, "totals": {k: round(v, 4) if isinstance(v, float) else v
                                                                            for k, v in totals.items()},
            "credits_cycle": {"used": round(used_cycle, 2), "budget": budget, "since": cycle, "exact": bool(api.get("exact")),
                              "ai_used": api.get("ai_used"), "reset": api.get("reset"), "days": api.get("days"),
                              "refreshed": api.get("refreshed"), "error": api.get("error"),
                              "console_failed": api.get("console_failed", False), "console_error": api.get("console_error"),
                              "admin_key": bool(api.get("admin_key")), "balance": api.get("balance")},
            "projects": sorted(projects.values(), key=lambda p: p["credits"] + p["plan"], reverse=True)[:12],
            "chats": chats[:200], "gemini_limits": _gemini_limits()}


def _gemini_limits() -> list[dict]:
    """His Google AI Pro plan's Gemini limits (agy_server.usage_now: the last read, refreshed in the background)."""
    try:
        import agy_server
        return agy_server.gemini_buckets(agy_server.usage_now())
    except Exception:  # noqa: BLE001
        return []
