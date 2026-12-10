"""Every finished job's evidence, kept after its lane is reused.

2026-11-15: the Audio Router ChatGPT chat on ai cloud crashed mid-task and nothing was left to say why. A project
lane keeps one log (runs/<key>.log) and the next job in that lane wiped it; ai's own job process and Codex's
app-server wrote their errors nowhere. Before a lane is reused, its files are copied to
runs/joblogs/<chat>/<start time>-<status>/ with job.json, the reason it ended.
"""
import json
import os
import re
import shutil
import time
import traceback
from pathlib import Path

KEEP = 400  # kept jobs in all; the oldest go first
MAX_BYTES = 20 * 1024 * 1024  # a log bigger than this keeps its last 20 MB
# the lane's files worth keeping, as runs/<key><suffix>: the log the chat's terminal view shows, its last status
# (activity, context, cost), ai's own job process's errors, Codex's app-server errors, and a crash's traceback
SUFFIXES = (".log", ".status", ".job.err", ".codex.log", ".crash.txt")
FIELDS = ("chat", "folder", "lane", "engine", "model", "effort", "status", "why", "killed", "exit_code", "started", "ended",
          "summary", "result", "task", "session", "cost", "steps", "seconds", "workdir", "team", "billing")


def root(runs: Path) -> Path:
    return Path(runs) / "joblogs"


def _name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or "")).strip("-")[:60] or "unknown"


def _copy_tail(src: Path, dest: Path) -> None:
    size = src.stat().st_size
    if size <= MAX_BYTES:
        shutil.copyfile(src, dest)
        return
    with open(src, "rb") as fin, open(dest, "wb") as fout:
        fin.seek(size - MAX_BYTES)
        fout.write(f"[the first {size - MAX_BYTES} bytes left out: kept the last {MAX_BYTES}]\n".encode())
        shutil.copyfileobj(fin, fout)


def _short(value, n: int = 4000):
    return value[:n] + "…" if isinstance(value, str) and len(value) > n else value


def keep(runs: Path, key: str, job: dict | None) -> Path | None:
    """Copy lane `key`'s files, which belong to `job` (the job that last ran there), into its own folder. Returns that
    folder, or None when there was nothing to keep. Never raises: a failure is noted in joblogs/errors.txt, and the job
    that wants the lane starts anyway."""
    try:
        runs = Path(runs)
        if not isinstance(job, dict) or not job.get("started"):
            return None
        files = [(runs / f"{key}{s}", s) for s in SUFFIXES]
        files = [(f, s) for f, s in files if f.is_file() and f.stat().st_size]
        if not files:
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(float(job["started"])))
        dest = root(runs) / _name(job.get("chat") or key) / f"{stamp}-{_name(job.get('status'))}"
        if (dest / "job.json").exists():
            return dest  # kept already
        dest.mkdir(parents=True, exist_ok=True)
        for f, suffix in files:
            _copy_tail(f, dest / ("job" + suffix))
        info = {k: _short(job.get(k)) for k in FIELDS if job.get(k) is not None}
        info.update(lane_key=key, host=os.uname().nodename, kept=time.time())
        (dest / "job.json").write_text(json.dumps(info, indent=1, default=str))
        prune(runs)
        return dest
    except Exception:
        note_error(runs, f"keeping {key}")
        return None


def prune(runs: Path, keep_n: int = KEEP) -> None:
    jobs = [d for d in root(runs).glob("*/*") if d.is_dir()]
    if len(jobs) <= keep_n:
        return
    jobs.sort(key=lambda d: (d / "job.json").stat().st_mtime if (d / "job.json").exists() else d.stat().st_mtime)
    for d in jobs[:len(jobs) - keep_n]:
        shutil.rmtree(d, ignore_errors=True)
        try:
            d.parent.rmdir()  # its chat's folder, once empty
        except OSError:
            pass


def note_error(runs: Path, what: str) -> None:
    try:
        root(runs).mkdir(parents=True, exist_ok=True)
        with open(root(runs) / "errors.txt", "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + what + "\n" + traceback.format_exc() + "\n")
    except Exception:
        pass


def write_crash(log_file: str | None) -> None:
    """Called inside an agent's `except`: the full traceback beside the lane's log (runs/<key>.crash.txt). The chat
    shows only the one-line reason."""
    if not log_file:
        return
    try:
        Path(log_file).with_suffix(".crash.txt").write_text(time.strftime("%Y-%m-%d %H:%M:%S\n") + traceback.format_exc())
    except Exception:
        pass


def recent(runs: Path, n: int = 20) -> list[dict]:
    """The latest kept jobs, newest first, each job.json plus "dir": for finding a crash's evidence."""
    out = []
    for j in root(runs).glob("*/*/job.json"):
        try:
            out.append({**json.loads(j.read_text()), "dir": str(j.parent)})
        except (OSError, ValueError):
            continue
    out.sort(key=lambda d: d.get("started") or 0, reverse=True)
    return out[:n]
