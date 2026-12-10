"""What ChatGPT and Claude know about him, from their data exports (Rohit, 2026-11-17: "nothing like auto import?...
Build it. I requested both export of data").

Neither app lets another read its memory, but both email a zip of all his chats (ChatGPT: Settings > Data controls >
Export data; Claude: Settings > Privacy > Export data). He gives ai the zip in Settings; ai reads only his own messages
(newest first, up to a budget), an engine lists the lasting facts about him in them, and Settings shows them to tick
before they join Ask both's memory (team.import_facts). A memory list inside the export, if there is one, is taken as
it is. The zip is deleted once read; only the facts are kept, and only those he keeps.

Runs in its own process (`ai _memimport <job>`), so a long read never holds up the page; Settings polls its status file.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

STATE = Path.home() / ".config" / "claude-agent"
DIR = STATE / "imports"
MAX_ZIP = 4 * 1024 ** 3  # ChatGPT's zip carries every picture he made or sent; only the chat files are read from it
PART_CHARS = 60_000      # his messages per engine call
TOTAL_CHARS = 420_000    # in all: about 7 calls, newest chats first
MSG_CHARS = 1_500        # one message, cut to this
CLAUDE_MODEL = "claude-sonnet-5-5"
FACTS_MAX = 300          # facts offered from one export

EXTRACT_RULES = (
    "You read messages one person wrote to an AI assistant over months, and list the lasting facts about that person "
    "they show. Lasting: where they live, family and pets, work, health and diet, what they own (devices, car, home), "
    "budgets, tastes and preferences, routines, plans and goals. Not one-off tasks, not what they asked about once, "
    "not guesses, and nothing about other people beyond how they relate to them. When facts conflict, keep the newest "
    "(messages are newest first). Write each fact as a short plain sentence without a subject (\"Lives in Portland, "
    "Oregon\", \"Has two cats, Olive and Pip\"), one per line, each line starting with \"- \". Nothing else: no headings, "
    "no comments. If there are none, answer \"- none\".")


# ---------- reading an export ----------

def _text_parts(parts) -> str:
    out = []
    for p in parts or []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict) and isinstance(p.get("text"), str):
            out.append(p["text"])
    return "\n".join(x for x in out if x.strip())


def _when(value) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _chatgpt_chat(c: dict) -> dict | None:
    said = []
    for node in (c.get("mapping") or {}).values():
        m = (node or {}).get("message") or {}
        if ((m.get("author") or {}).get("role")) != "user":
            continue
        content = m.get("content") or {}
        if content.get("content_type") not in (None, "text", "multimodal_text"):
            continue
        text = _text_parts(content.get("parts")).strip()
        if text:
            said.append((_when(m.get("create_time")), text))
    if not said:
        return None
    said.sort()
    return {"title": str(c.get("title") or ""), "at": _when(c.get("update_time") or c.get("create_time")) or said[-1][0],
            "said": [t for _, t in said]}


def _claude_chat(c: dict) -> dict | None:
    said = []
    for m in c.get("chat_messages") or []:
        if not isinstance(m, dict) or m.get("sender") != "human":
            continue
        text = (m.get("text") or "").strip() or _text_parts(m.get("content")).strip()
        if text:
            said.append((_when(m.get("created_at")), text))
    if not said:
        return None
    said.sort()
    return {"title": str(c.get("name") or ""), "at": _when(c.get("updated_at") or c.get("created_at")) or said[-1][0],
            "said": [t for _, t in said]}


def _strings(value, out: list) -> None:
    if isinstance(value, str):
        if len(value.strip()) > 3:
            out.append(value.strip())
    elif isinstance(value, list):
        for v in value:
            _strings(v, out)
    elif isinstance(value, dict):
        for k, v in value.items():
            if k not in ("uuid", "id", "created_at", "updated_at", "account_uuid"):
                _strings(v, out)


def read_export(path: Path) -> dict:
    """{"source": "chatgpt" | "claude" | "", "chats": [{"title", "at", "said": [his messages]}] newest first,
    "memories": [lines from a memory file in the export]}. Raises ValueError for a file that isn't an export."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("That isn't a zip file. Upload the zip ChatGPT or Claude emailed you, as it came.")
    with z:
        names = [n for n in z.namelist() if not n.endswith("/") and "__MACOSX" not in n]
        convs = [n for n in names if re.fullmatch(r"(?:.*/)?conversations(?:[-_]\d+)?\.json", n)]
        mems = [n for n in names if re.search(r"memor", n.rsplit("/", 1)[-1], re.I) and n.endswith(".json")]
        if not convs and not mems:
            raise ValueError("No chats found in that zip (no conversations.json). Is it the data export from "
                             "ChatGPT or Claude?")
        source, chats = "", []
        for n in convs:
            try:
                data = json.loads(z.read(n))
            except ValueError:
                continue
            for c in data if isinstance(data, list) else []:
                if not isinstance(c, dict):
                    continue
                if "mapping" in c:
                    source, chat = "chatgpt", _chatgpt_chat(c)
                elif "chat_messages" in c:
                    source, chat = "claude", _claude_chat(c)
                else:
                    continue
                if chat:
                    chats.append(chat)
        memories: list[str] = []
        for n in mems:
            try:
                _strings(json.loads(z.read(n)), memories)
            except ValueError:
                continue
    chats.sort(key=lambda c: c["at"], reverse=True)
    lines = []
    for m in memories:  # a memory block ("He lives in... He has...") becomes its lines
        lines += [x.strip(" -•*\t") for x in re.split(r"\n+", m) if len(x.strip(" -•*\t")) > 3]
    return {"source": source, "chats": chats, "memories": lines[:200]}


def parts(chats: list[dict], part_chars: int = PART_CHARS, total: int = TOTAL_CHARS) -> list[str]:
    """His messages, newest chats first, in pieces of about part_chars for the engine, up to total in all."""
    out, cur, used = [], [], 0
    size = 0
    for c in chats:
        day = time.strftime("%Y-%m-%d", time.localtime(c["at"])) if c.get("at") else ""
        block = [f"## {c['title'] or 'Untitled chat'}{f' ({day})' if day else ''}"]
        for s in c["said"]:
            s = re.sub(r"\n{3,}", "\n\n", s.strip())
            if len(s) < 12:
                continue
            block.append("- " + (s[:MSG_CHARS] + " …" if len(s) > MSG_CHARS else s))
        if len(block) == 1:
            continue
        text = "\n".join(block)
        if used + len(text) > total:
            break
        if cur and size + len(text) > part_chars:
            out.append("\n\n".join(cur))
            cur, size = [], 0
        cur.append(text[:part_chars])
        size += len(text)
        used += len(text)
    if cur:
        out.append("\n\n".join(cur))
    return out


# ---------- the job ----------

def status_file(job: str) -> Path:
    return DIR / f"{job}.json"


def status(job: str) -> dict:
    try:
        return json.loads(status_file(job).read_text())
    except (OSError, ValueError):
        return {}


def _write(job: str, **fields) -> dict:
    d = {**status(job), **fields, "updated": time.time()}
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = status_file(job).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(status_file(job))
    return d


def latest() -> dict:
    """The newest import job's status (Settings shows it after a reload), or {} when none is waiting on him."""
    jobs = sorted(DIR.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True) if DIR.is_dir() else []
    for f in jobs[:1]:
        d = status(f.stem)
        if d and d.get("state") != "closed":
            return {**d, "job": f.stem}
    return {}


def save_upload(name: str, length: int, read) -> tuple[int, dict]:
    """The zip from Settings, streamed to disk; its job id."""
    if not 0 < length <= MAX_ZIP:
        return 413, {"msg": "That file is empty or over 4 GB."}
    DIR.mkdir(parents=True, exist_ok=True)
    for old in DIR.glob("*.zip"):  # one at a time: an earlier upload left behind
        if time.time() - old.stat().st_mtime > 3600:
            old.unlink(missing_ok=True)
    job = time.strftime("%Y%m%d-%H%M%S")
    out = DIR / f"{job}.zip"
    left = length
    try:
        with open(out, "wb") as f:
            while left:
                chunk = read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
    except OSError as exc:
        out.unlink(missing_ok=True)
        return 500, {"msg": f"Couldn't save it on the Mac ({exc.strerror or exc})."}
    if left:
        out.unlink(missing_ok=True)
        return 400, {"msg": "The file didn't arrive in full. Try again."}
    _write(job, state="queued", file=str(name or "")[:200], bytes=length, started=time.time())
    return 200, {"job": job}


def start(job: str, python: str, ai_path: Path) -> None:
    log = DIR / f"{job}.log"
    with open(log, "a") as fh:
        subprocess.Popen([python, "-I", str(ai_path), "_memimport", job], stdout=fh, stderr=fh,
                         stdin=subprocess.DEVNULL, start_new_session=True)


def _engine() -> str:
    import team
    return "chatgpt" if team.claude_tight() else "claude"


def _ask(ai, engine: str, text: str) -> str:
    prompt = "His messages, newest chats first:\n\n" + text
    if engine == "claude":
        import lessons
        return lessons.ask(prompt, EXTRACT_RULES, CLAUDE_MODEL, budget=1.5, timeout=300, forget=True)
    import asyncio
    import team
    found = asyncio.run(team.consult("chatgpt", ai.ask_folder(), prompt, ai.gpt_default(), "low", None,
                                     lambda line: None, "him", "claude", rules=EXTRACT_RULES, read_only=True))
    forget_codex(found.get("session"))
    if found.get("error"):
        raise RuntimeError(found["error"])
    return found.get("text") or ""


def forget_codex(thread: str | None) -> None:
    """Codex's transcript of a read (it holds his chats from another app): deleted, like the zip."""
    if not thread:
        return
    import codex_agent
    home = Path(os.environ.get("AI_CODEX_HOME") or codex_agent.CODEX_HOME)
    for f in (home / "sessions").glob(f"*/*/*/rollout-*{thread}.jsonl"):
        f.unlink(missing_ok=True)


def run(job: str, ai=None, ask_fn=None, engine: str | None = None) -> dict:
    """Read the zip, ask the engine part by part, and leave the facts for Settings. The zip is deleted at the end."""
    import team
    zip_path = DIR / f"{job}.zip"
    engine = engine or _engine()
    ask_fn = ask_fn or (lambda text: _ask(ai, engine, text))
    try:
        _write(job, state="reading")
        exp = read_export(zip_path)
        pieces = parts(exp["chats"])
        said = sum(len(c["said"]) for c in exp["chats"])
        _write(job, state="finding", source=exp["source"], chats=len(exp["chats"]), messages=said,
               parts=len(pieces), done_parts=0, engine=engine, from_memory=len(exp["memories"]))
        found = list(exp["memories"])
        for i, piece in enumerate(pieces):
            try:
                answer = ask_fn(piece)
            except Exception as exc:  # one part failing doesn't lose the rest
                _write(job, part_errors=status(job).get("part_errors", 0) + 1, last_error=str(exc)[:300])
                continue
            found += [f for f in team.import_lines(answer) if f.lower().strip(". ") != "none"]
            _write(job, done_parts=i + 1)
        facts = team.import_lines("\n".join("- " + f for f in found), limit=FACTS_MAX)
        have = team.learned()
        items = [{"fact": f, "known": any(team._covered(team._norm(f), m["fact"]) for m in have)} for f in facts]
        if not items and status(job).get("part_errors"):
            return _write(job, state="failed", error="Couldn't read the facts out of it: " +
                          str(status(job).get("last_error") or "the engine failed"))
        return _write(job, state="done", items=items)
    except ValueError as exc:
        return _write(job, state="failed", error=str(exc))
    except Exception as exc:
        return _write(job, state="failed", error=f"Something went wrong reading it: {exc}"[:400])
    finally:
        zip_path.unlink(missing_ok=True)  # his chats aren't kept: only the facts he ticks


def close(job: str) -> None:
    if status(job):
        _write(job, state="closed", items=[])


def main(ai, argv: list[str]) -> None:
    run(argv[0], ai)
