"""ai search <words>: find any past job across projects.

It looks through runs/archive.jsonl (every job that finished since 0.2.6: task, answer, summary, name)
and the report pages ai keeps (the last 20 per project, each with its task and answer), newest first.
Every word must appear somewhere in the job; the task and the chat's name count most."""

import json
import re
import time
from pathlib import Path


def archive_file(runs: Path) -> Path:
    return runs / "archive.jsonl"


def remember(runs: Path, folder: Path, job: dict) -> None:
    """Keep a finished job for search (called as each job ends)."""
    record = {"when": job.get("ended") or time.time(), "project": folder.name, "folder": str(folder),
              "task": job.get("task", ""), "answer": job.get("result") or "", "summary": job.get("summary") or "",
              "topic": job.get("title") or job.get("topic") or "", "status": job.get("status"),
              "cost": job.get("cost"), "billing": job.get("billing"), "report": job.get("report")}
    try:
        with open(archive_file(runs), "a") as f:
            f.write(json.dumps(record) + "\n")
    except OSError:
        pass


def records(runs: Path) -> list[dict]:
    """Every job we know about, newest first (archive first; report pages fill in older ones)."""
    out, seen = [], set()
    try:
        for line in archive_file(runs).read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            out.append(r)
            seen.add((r.get("project", "").lower(), round(r.get("when") or 0)))
    except OSError:
        pass
    reports = runs / "reports"
    if reports.exists():
        for meta in reports.glob("*/*/job.json"):
            try:
                j = json.loads(meta.read_text())
            except (OSError, ValueError):
                continue
            when = meta.stat().st_mtime
            key = (str(j.get("project", "")).lower(), round(when))
            if any(k[0] == key[0] and abs(k[1] - key[1]) < 120 for k in seen):
                continue  # already in the archive
            out.append({"when": when, "project": j.get("project") or meta.parent.parent.name, "task": j.get("task", ""),
                        "answer": str(j.get("answer") or ""), "summary": "", "topic": "", "status": j.get("status"),
                        "cost": j.get("cost"), "report": str(meta.parent / "index.html")})
    return sorted(out, key=lambda r: -(r.get("when") or 0))


def find(runs: Path, query: str, limit: int = 20) -> list[tuple[dict, str]]:
    """[(record, snippet)] for jobs holding every word of the query, best first within newest-first order."""
    words = [w for w in re.findall(r"\w[\w.\-]*", query.lower()) if w]
    if not words:
        return []
    hits = []
    for r in records(runs):
        head = " ".join([r.get("project", ""), r.get("topic", ""), r.get("task", ""), r.get("summary", "")]).lower()
        body = (r.get("answer") or "").lower()
        if not all(w in head or w in body for w in words):
            continue
        score = sum(3 if w in head else 1 for w in words)
        hits.append((score, r))
    hits.sort(key=lambda h: (-h[0], -(h[1].get("when") or 0)))
    return [(r, snippet(r, words)) for _, r in hits[:limit]]


def snippet(r: dict, words: list[str], width: int = 150) -> str:
    """A bit of the answer (or task) around the first match."""
    for text in (r.get("answer") or "", r.get("task") or ""):
        flat = " ".join(text.split())
        low = flat.lower()
        at = min((low.find(w) for w in words if w in low), default=-1)
        if at >= 0:
            start = max(0, at - width // 3)
            piece = flat[start:start + width]
            return ("…" if start else "") + piece + ("…" if start + width < len(flat) else "")
    return ""
