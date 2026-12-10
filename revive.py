"""Auto-resume: a job whose process died carries on by itself (Rohit, 2026-11-18, robustness item 3: "Lets do it but
lets not do move to remote yet").

Before, ai.settle_dead_job marked such a job "stopped unexpectedly", linked its conversation and waited for him. Now
the page's server looks every minute (remote.serve): a job that died within the last few hours (its process killed, a
crash, the Mac restarted) is settled as before, then carried on in the same chat with a note to check what's already
done before redoing anything, plus the task ledger (ledger.py). At most twice per chat in six hours, so a job that keeps
dying stops being restarted and waits for him. Not for Ask both's or Both review's own steps (their flow restarts from
his next message), a background compaction, or a test chat. Settings: auto_resume (on by default).

Also: keep_awake. Each job holds `caffeinate -i -w <its pid>` (ai.run_job), so the Mac doesn't idle-sleep under a
running job; closing the lid still sleeps it.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

MAX_AGE = 3 * 3600          # a job that died longer ago than this isn't picked up again by itself
MAX_PER_CHAT = 2            # restarts per chat ...
WINDOW = 6 * 3600           # ... in this long
PREFIX = "(From ai: your last run in this chat stopped unexpectedly"
SHOWN = "🔁 ai carried this chat on by itself: its last run stopped unexpectedly"
NOTE = ("(From ai: your last run in this chat stopped unexpectedly: {why}. Carry on from where you stopped. First check "
        "what is already done (git status, the files you changed, your task list) so nothing is redone or doubled, "
        "then finish what he asked and tell him in one line that you carried on after the stop. If you can't tell "
        "what's left, ask him with ask_rohit.)")


def revived_file(runs: Path) -> Path:
    return runs / "revived.json"


def _attempts(runs: Path) -> dict:
    try:
        d = json.loads(revived_file(runs).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def eligible(ai, job: dict, record: dict | None, attempts: dict, now: float | None = None) -> str:
    """"" when this settled job should be carried on now, else why not (for the log and tests)."""
    now = now or time.time()
    if job.get("status") != "stopped unexpectedly":
        return "not a dead job"
    key = f"{job.get('chat')}:{job.get('started')}"
    if key in attempts.get("done", {}):
        return "already carried on"
    if (job.get("ended") or 0) < now - MAX_AGE:
        return "died too long ago"
    if not job.get("chat") or not record:
        return "no chat"
    if record.get("test") and not os.environ.get("AI_REVIVE_TESTS"):  # (set only by a test that runs a sweep itself)
        return "a test chat"
    if record.get("archived"):
        return "archived"
    if job.get("both") or job.get("background_compact") or ai.is_ask(Path(job.get("folder") or "")):
        return "an Ask both / Both review step or a compaction"
    recent = [t for t in attempts.get("chats", {}).get(job["chat"], []) if t > now - WINDOW]
    if len(recent) >= MAX_PER_CHAT:
        return f"restarted {len(recent)} times in {WINDOW // 3600} h already"
    if not (job.get("session") or record.get("session")):
        return "no conversation to carry on"
    return ""


def sweep(ai, now: float | None = None) -> list[str]:
    """Settle dead jobs and carry on the ones that should be. The chats carried on."""
    import ledger
    import safefile
    runs = ai.RUNS
    if not ai.settings.load().get("auto_resume", True):
        return []
    jobs = []
    for f in runs.glob("*.json"):
        try:
            job = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(job, dict) and "folder" in job and "status" in job:
            jobs.append(job)
    dead = [j for j in jobs if ai.dead_job(j)]
    if dead:
        with ai.chats.locked(runs):
            for j in dead:
                j.update(ai.settle_dead_job(j))
    attempts = _attempts(runs)
    started = []
    for job in jobs:
        record = ai.chats.load(runs, job.get("chat")) if job.get("chat") else None
        why_not = eligible(ai, job, record, attempts, now)
        if why_not:
            continue
        folder = Path(job["folder"])
        key = f"{job['chat']}:{job['started']}"

        def mark(d):
            d.setdefault("done", {})[key] = time.time()
            d.setdefault("chats", {}).setdefault(job["chat"], []).append(time.time())
            d["done"] = dict(sorted(d["done"].items(), key=lambda kv: kv[1])[-200:])
        attempts = safefile.update_json(revived_file(runs), mark)
        task = NOTE.format(why=job.get("why") or "its process ended without a word")
        kept = ledger.note(job["chat"], job.get("task") or "")
        if kept:
            task += "\n\n" + kept.replace("your conversation was just compacted", "this is a restart, not a compaction")
        opts = {k: job.get(k) or ai.DEFAULTS[k] for k in ("model", "effort", "budget", "mode")}
        try:
            ai.start(folder, task, True, opts, foreground=False, chat=job["chat"], billing=job.get("billing"))
        except SystemExit as exc:  # the project is gone, the chat is busy, no sign-in: leave it to him
            print(f"auto-resume of {job['chat']} skipped: {exc}", flush=True)
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"auto-resume of {job['chat']} failed: {exc}", flush=True)
            continue
        started.append(job["chat"])
        try:
            ai.notify(folder, {**job, "status": "carried on after a stop",
                               "result": f"Its run stopped ({job.get('why')}); ai started it again in the same chat."})
        except Exception:  # noqa: BLE001
            pass
    return started


def keep_awake(pid: int) -> None:
    """caffeinate for as long as this job's process lives (macOS; nothing elsewhere)."""
    import shutil
    import subprocess
    import sys
    if sys.platform != "darwin" or not shutil.which("caffeinate"):
        return
    try:
        subprocess.Popen(["caffeinate", "-i", "-w", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass
