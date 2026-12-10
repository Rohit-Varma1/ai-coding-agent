"""Which jobs need you. Every job lands in one group:

  Pinned          the ones you pinned (p), whatever their state
  Needs you       finished since you last looked at it (done, failed, hit the cap...), longest waiting first
  Ready to merge  a side copy that finished, which you've seen, with commits not yet merged back
  Running         working now
  Today, Yesterday, This week, Older   finished and seen, by when you last used them

"Seen" means you opened its window, its answer, its report, its phone page, or peeked at it in `ai`.
A one-line summary of each finished job is written by Haiku when it ends (a fraction of a cent)."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

GROUPS = ["Pinned", "Needs you", "Ready to merge", "Running", "Later", "Today", "Yesterday", "This week", "Older"]
TIME_GROUPS = ("Today", "Yesterday", "This week", "Older")
FINISHED = {"done", "failed", "crashed", "stopped", "hit cap", "stopped unexpectedly"}


def seen_since(runs: Path) -> float:
    """Jobs that ended before this feature arrived count as seen (otherwise everything old would 'need you')."""
    marker = runs / "seen-since"
    try:
        return float(marker.read_text().strip())
    except (OSError, ValueError):
        now = time.time()
        try:
            runs.mkdir(parents=True, exist_ok=True)
            marker.write_text(str(now))
        except OSError:
            pass
        return now


def unseen(job: dict, runs: Path) -> bool:
    ended = job.get("ended") or 0
    if not ended:
        return False
    seen = job.get("seen")
    if seen is None:
        return ended > seen_since(runs)
    return seen < ended


_AHEAD: dict = {}


def ahead_of_main(folder: Path) -> int:
    """Commits a side copy has that its main project doesn't (0 for a normal project). Kept 15 s, since
    the screen redraws twice a second."""
    hit = _AHEAD.get(str(folder))
    if hit and time.time() - hit[0] < 15:
        return hit[1]
    n = _ahead_of_main(folder)
    _AHEAD[str(folder)] = (time.time(), n)
    return n


def _ahead_of_main(folder: Path) -> int:
    try:
        gitdir = subprocess.run(["git", "-C", str(folder), "rev-parse", "--absolute-git-dir"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
        marker = Path(gitdir) / "ai-main"
        if not gitdir or not marker.exists():
            return 0
        main = Path(marker.read_text().strip())
        main_head = subprocess.run(["git", "-C", str(main), "rev-parse", "HEAD"], capture_output=True, text=True,
                                   timeout=5).stdout.strip()
        out = subprocess.run(["git", "-C", str(folder), "rev-list", "--count", f"{main_head}..HEAD"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        return int(out or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def asks_something(job: dict) -> bool:
    """The job asked you with a question card, or its answer ends by asking you a question."""
    if job.get("asked"):
        return True
    tail = (job.get("result") or "").strip()[-220:]
    return bool(tail) and "?" in tail.splitlines()[-1]


def reason(job: dict, state: str) -> str:
    """Why a finished job wants you, in a word or two."""
    flags = (job.get("honesty") or {}).get("flags") or []
    if flags:
        return f"⚠ {len(flags)} unbacked claim{'' if len(flags) == 1 else 's'}"
    if state in ("failed", "crashed", "stopped unexpectedly"):
        return state
    if job.get("looped"):  # the loop breaker stopped it: the same failure kept coming back (loops.py)
        return "⚠ going in circles"
    if state == "hit cap":
        return "hit its cap"
    if asks_something(job):
        return "asks you"
    if state == "stopped":
        return "stopped"
    return "finished"


def when_group(t: float | None) -> str:
    """Today, Yesterday, This week (the last 7 days) or Older, by the calendar."""
    import datetime
    if not t:
        return "Older"
    day = datetime.date.fromtimestamp(t)
    today = datetime.date.today()
    if day >= today:
        return "Today"
    if day == today - datetime.timedelta(days=1):
        return "Yesterday"
    if day > today - datetime.timedelta(days=7):
        return "This week"
    return "Older"


def last_used(job: dict) -> float:
    return job.get("updated") or job.get("ended") or job.get("started") or 0


def needs_you(job: dict, state: str, runs: Path) -> bool:
    """Finished since you last looked at it. A pinned chat stays under Pinned, but still needs you by this rule."""
    if (job.get("remind_at") or 0) > time.time():  # Remind me: out of the way until then
        return False
    if job.get("moved"):  # on ai cloud now (cloudmove.py): it needs him there, not in this Mac's list (2026-11-16)
        return False
    if job.get("checking"):  # its teammate is still checking the turn (ai.review_beside): not finished yet
        return False
    return state != "running" and unseen(job, runs)


def group_of(job: dict, state: str, runs: Path, ahead: int | None = None) -> str:
    if job.get("pinned"):
        return "Pinned"
    if state == "running" or job.get("checking"):  # (checking: the turn ended, its review works beside it)
        return "Running"
    if (job.get("remind_at") or 0) > time.time():
        return "Later"
    if needs_you(job, state, runs):
        return "Needs you"
    if state == "done" and job.get("kind", "ai") == "ai" and job.get("live", True) and not job.get("moved"):
        if ahead is None:
            ahead = ahead_of_main(Path(job["folder"]))
        if ahead > 0:
            return "Ready to merge"
    return when_group(last_used(job))


def arrange(jobs: list[dict], state_of, runs: Path) -> list[tuple[str, list[dict]]]:
    """[(group, jobs)] in screen order, empty groups left out."""
    buckets = {g: [] for g in GROUPS}
    for job in jobs:
        state = state_of(job)
        job["_state"] = state
        job["_group"] = group_of(job, state, runs)
        buckets[job["_group"]].append(job)
    buckets["Needs you"].sort(key=last_used)                # longest waiting first
    buckets["Running"].sort(key=lambda j: j.get("started") or 0)
    buckets["Later"].sort(key=lambda j: j.get("remind_at") or 0)  # soonest first
    for g in ("Pinned", "Ready to merge") + TIME_GROUPS:
        buckets[g].sort(key=last_used, reverse=True)        # newest first
    return [(g, buckets[g]) for g in GROUPS if buckets[g]]


def waiting_count(jobs: list[dict], state_of, runs: Path, except_folder: str | None = None) -> int:
    """How many jobs need you, not counting the one you're looking at."""
    return sum(1 for j in jobs if j.get("folder") != except_folder and state_of(j) != "running" and unseen(j, runs))


_SUMMARY_LOCK = __import__("threading").Lock()  # each call sets or clears the key in os.environ: never two at once


def summarise(task: str, answer: str, status: str, key_file: Path | None, want_topic: bool = False) -> tuple[str, str]:
    with _SUMMARY_LOCK:
        return _summarise(task, answer, status, key_file, want_topic)


def _summarise(task: str, answer: str, status: str, key_file: Path | None, want_topic: bool) -> tuple[str, str]:
    """(one short line on what the job did, a 2-5 word name for the chat) by Haiku, in one call. Empty strings if
    that fails (callers fall back to the answer and the project's name)."""
    if not answer and status == "done":
        return "", ""
    try:
        import asyncio
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
        import planauth
        for name in list(os.environ):
            if name.startswith(("ANTHROPIC_", "CLAUDE")) or name in planauth.LEAKED_SETTINGS:
                del os.environ[name]
        if key_file is not None:  # None: a plan chat's line, made on the Claude plan (its sign-in), never the key
            os.environ["ANTHROPIC_API_KEY"] = key_file.read_text().strip()
        os.environ["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"  # no claude.ai connectors (and no notice that the key outranks them)
        prompt = ("Write two lines about this coding job, for a list of chats.\n"
                  "SUMMARY: at most 12 plain words on what it did or found; if it is waiting on the owner (asks "
                  "something, needs a choice), say what it needs. No full stop.\n"
                  "TOPIC: 2 to 5 words naming what the owner asked about, like a chat title (e.g. \"Quick "
                  "Controls colour drafts\"), taken from the TASK, not from what the answer happened to mention. "
                  "If the task is only a greeting or small talk (hi, hey, what's up), the TOPIC is \"Catch-up\".\n\n"
                  f"STATUS: {status}\nTASK: {task[:600]}\nANSWER: {(answer or '')[-2500:]}")
        out = {"text": ""}

        async def run():
            opts = ClaudeAgentOptions(model="claude-haiku-5-5", tools=[], allowed_tools=[], setting_sources=[],
                                      max_turns=1, max_budget_usd=0.05, system_prompt="You write very short status lines.")
            async for m in query(prompt=prompt, options=opts):
                if isinstance(m, ResultMessage):
                    out["text"] = (m.result or "").strip()
                    if key_file is not None:  # on the API key: count it in the credit meter (apicredits)
                        import apicredits
                        apicredits.note(getattr(m, "total_cost_usd", None), "chat name")

        asyncio.run(asyncio.wait_for(run(), timeout=40))
        found = {}
        for line in out["text"].splitlines():
            m = re.match(r"\s*\**\s*(SUMMARY|TOPIC)\s*\**\s*:\s*(.+)", line, re.IGNORECASE)
            if m:
                found[m.group(1).upper()] = " ".join(m.group(2).split()).strip("\"' .*")
        summary = (found.get("SUMMARY") or "")[:110]
        topic = (found.get("TOPIC") or "")[:40] if want_topic else ""
        return summary, topic
    except Exception:
        return "", ""


def summary_line(job: dict, width: int = 90) -> str:
    text = job.get("summary") or job.get("result") or ""
    text = re.sub(r"[#*`>_]+", "", " ".join(text.split()))
    return text if len(text) <= width else text[: width - 1] + "…"
