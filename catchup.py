"""Catch me up: five plain bullets on where a long chat stands (2026-11-20).

His words: "I want eli5 version of events bulleted… where do we stand today", "It is so much confusing now"; 22
"confused" messages in three weeks. The chat's ⋯ menu has Catch me up: ai gives Sonnet the chat's goal and his latest
messages (the task ledger), its latest turns, the build last put on his phone, and the project's loose ends, and shows
five bullets: what he asked, what's done (and what's verified), what's open, what's on which device, what it waits on
him for. Kept per chat until the chat changes, so a second tap is instant and free.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

MODEL = "claude-sonnet-5-5"
MAX_TURNS = 40
MAX_CHARS = 24_000

SYSTEM = """\
You catch {name} up on one of his ai chats, which he finds confusing after many turns. Write exactly five bullets, \
plain simple words, short (the whole thing under 120 words), no headings, no jargon, no file paths unless he needs one:
- **You asked:** the goal, in his terms, including the latest change of direction.
- **Done:** what is finished, saying what was really checked (on his phone, by a test) and what wasn't.
- **Open:** what isn't done or isn't working yet.
- **On your devices:** which build or state is on which phone or watch now (say "nothing changed" if so).
- **Waiting on you:** what the chat needs from him now, or "nothing: it's working" / "nothing".
Only what the record below shows. If something isn't known, say so in a few words; never guess."""


def _stamp(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def material(chat: dict, said: list[tuple[str, str]], ledger_note: str = "", device: str = "", loose: list[str] = (),
             state: str = "") -> str:
    turns = said[-MAX_TURNS:]
    body = "\n\n".join(f"[{who}] {text[:2500]}" for who, text in turns)
    if len(body) > MAX_CHARS:
        body = body[-MAX_CHARS:]
    out = [f"Chat: «{chat.get('name', '')}» in {chat.get('project', '')}. Right now it is: {state or 'idle'}."]
    if ledger_note:
        out.append("Task ledger (his goal and latest messages, word for word):\n" + ledger_note[:5000])
    if device:
        out.append("Last install on his phone: " + device)
    if loose:
        out.append("The project's open loose ends: " + "; ".join(loose[:8]))
    out.append("The chat's latest turns, oldest first:\n" + body)
    return "\n\n".join(out)


def _cache(runs: Path) -> Path:
    return runs / "catchups.json"


def get(runs: Path, chat_id: str, stamp: str) -> str | None:
    try:
        hit = json.loads(_cache(runs).read_text()).get(chat_id) or {}
    except (OSError, ValueError):
        return None
    return hit.get("text") if hit.get("stamp") == stamp else None


def put(runs: Path, chat_id: str, stamp: str, text: str) -> None:
    import safefile
    safefile.update_json(_cache(runs), lambda d: d.update({chat_id: {"stamp": stamp, "text": text, "at": time.time()}}))


def catch_up(runs: Path, chat: dict, said: list[tuple[str, str]], name: str, ask=None, **extra) -> dict:
    """{"text", "cached"}: the five bullets, from the cache when the chat hasn't changed since."""
    stamp = _stamp(chat.get("id"), len(said), said[-1] if said else "", extra.get("state"), extra.get("device"))
    hit = get(runs, chat["id"], stamp)
    if hit:
        return {"text": hit, "cached": True}
    if ask is None:
        import lessons
        ask = lessons.ask
    text = ask(material(chat, said, **extra), SYSTEM.format(name=name), MODEL, 0.5, 120)
    text = (text or "").strip()
    if text:
        put(runs, chat["id"], stamp, text)
    return {"text": text, "cached": False}
