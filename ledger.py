"""The task ledger: what a chat is for, kept outside the conversation so a compaction can't summarise it away
(Rohit, 2026-11-18, item 1 of the robustness list: compaction dropping his latest instructions is the most reported
failure of both Claude Code and Codex).

One file per chat, runs/ledgers/<chat>.json: the goal (the chat's first message), his messages word for word (the
latest few), and the files the chat changed. When the conversation is compacted, the runner hands the agent the
ledger as a note at once (Claude: a message read at its next step; ChatGPT: a steer into the turn), with the project's
rules re-read and the goal said back in one line before its next change.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

HEAD = "ai: your conversation was just compacted. This is the chat's task ledger"
TAIL = "If the summary disagrees with the ledger, the ledger wins."
NOTE_SHOWN = "📒 ai handed it your task ledger after the compaction: your goal and latest messages, word for word"
KEEP_SAID = 3        # his latest messages, word for word
MAX_SAID = 2500      # characters of each kept message
MAX_GOAL = 2500
MAX_FILES = 40


def runs_dir() -> Path:
    return Path(os.environ.get("AI_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")


def path(chat: str, runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / "ledgers" / f"{chat}.json"


def load(chat: str, runs: Path | None = None) -> dict:
    try:
        d = json.loads(path(chat, runs).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(chat: str, d: dict, runs: Path | None = None) -> None:
    f = path(chat, runs)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, indent=1))
    os.replace(tmp, f)


def _internal(text: str) -> bool:
    """ai's own turns (Ask both's steps, checkpoints, reminders) aren't his words."""
    t = (text or "").lstrip()
    return not t or t.startswith(("/", "[ai]", "ai:", "(ai)")) or t.startswith("<")


# ai's own notes after his words in a job's task (ai.start), from the first to the end: the phone note ("Rohit's default
# device…"), "(ai: …" notes (seen before, this chat's loose ends, a carried-over conversation) and "(From ai: …" ones.
# Only their own openings, so a paragraph of his in brackets stays his (the medium review, 2026-11-22).
AI_NOTES = re.compile(r"\n\n\((?:[^()\n]{1,40}'s default device\b|ai: |From ai: ).*", re.S)


def his_words(task: str) -> str:
    """His own message inside a job's task: ai's wrappers (Ask both, Both review, planning) taken off; "" for a task
    that is ai's own (Ask both's last step, a checkpoint, a reminder)."""
    import re
    import team
    t = task or ""
    if team.ASK_MERGE_RE.search(t):
        return ""
    for rx in (team.ASK_START_RE, team.BOTH_START_RE, team.PLAN_MORE_RE):
        t = rx.sub("", t, count=1)
    t = t.strip()
    t = AI_NOTES.sub("", t).strip()  # ai's notes after his words (the phone, seen before, his loose ends) aren't his
    return "" if re.match(r"^\(From ai\b", t) else t




def said(chat: str, text: str, runs: Path | None = None) -> None:
    """One of his messages: the chat's first becomes the goal; the latest few are kept word for word."""
    if not chat or _internal(text):
        return
    text = text.strip()
    d = load(chat, runs)
    d.setdefault("goal", text[:MAX_GOAL])
    d.setdefault("since", time.time())
    kept = [x for x in d.get("said") or [] if x.get("text") != text[:MAX_SAID]]
    kept.append({"text": text[:MAX_SAID], "at": time.time()})
    d["said"] = kept[-KEEP_SAID:]
    _save(chat, d, runs)
    try:  # "don't come back until…" (finishbar.py)
        import finishbar
        finishbar.note(chat, text, runs)
    except Exception:  # noqa: BLE001
        pass


def latest(chat: str, runs: Path | None = None) -> str:
    """His latest message in the chat ("" when none is kept)."""
    said = load(chat, runs).get("said") or [] if chat else []
    return said[-1]["text"] if said else ""


def changed(chat: str, file: str, runs: Path | None = None) -> None:
    """A file the chat wrote or edited."""
    if not chat or not file:
        return
    d = load(chat, runs)
    files = [f for f in d.get("files") or [] if f != file] + [file]
    d["files"] = files[-MAX_FILES:]
    _save(chat, d, runs)


def note(chat: str, task: str = "", runs: Path | None = None) -> str:
    """The note handed to the agent right after a compaction ("" when there's nothing kept)."""
    d = load(chat, runs) if chat else {}
    goal = d.get("goal") or (task or "").strip()[:MAX_GOAL]
    if not goal:
        return ""
    lines = [HEAD + ", kept by ai outside the conversation, so the summary can't have changed it. Read it before "
             "your next step:",
             "", "GOAL (his first message in this chat):", goal]
    said_ = [x.get("text") for x in d.get("said") or [] if x.get("text")]
    if said_:
        lines += ["", f"HIS LATEST MESSAGES, word for word (oldest first; the last one is what he wants now):"]
        lines += [f"{i}. {t}" for i, t in enumerate(said_, 1)]
    if d.get("files"):
        lines += ["", "FILES THIS CHAT CHANGED: " + ", ".join(d["files"][-20:])]
    lines += ["", "Re-read the project's rules (AGENTS.md / CLAUDE.md) now: they still apply. Then say his current "
              "goal back in one line, and carry on only if it matches the ledger. " + TAIL]
    return "\n".join(lines)


def split_shown(text: str) -> tuple[bool, str]:
    """A message that starts with the ledger note: (True, what follows it, his own words or ""). The chat shows a
    small note for the ledger, never the ledger as his message."""
    if not (text or "").lstrip().startswith(HEAD):
        return False, text
    i = text.find(TAIL)
    return True, (text[i + len(TAIL):].strip() if i >= 0 else "")


def drop(chat: str, runs: Path | None = None) -> None:
    try:
        path(chat, runs).unlink()
    except OSError:
        pass
