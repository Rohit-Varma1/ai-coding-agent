"""A recap when he comes back to a chat (2026-11-24, gap G10 of the harness comparison).

Catch me up (catchup.py) gives five bullets when he asks. This one comes by itself: when he opens a chat that ran while
he was away from it (a run ended after he last looked at that chat) and he was away at least recap_after_minutes (20),
the chat shows a small card above the box, "While you were away · 1 h 20 m", with one or two short sentences: what
happened, and what it waits on him for. More opens Catch me up; ✕ hides it.

When he last looked at a chat: runs/looked.json {chat: time}, kept across server restarts. The page's ask for the
recap (an open, or coming back to the app with the chat on screen) sets it, and so do its polls while he is using the
page (visible, touched lately), at most once a minute per chat; a hidden page or a Mac window left alone doesn't. For a
chat from before this file, the chat's seen time (ai.mark_chat_seen) stands in, copied in the moment the chat is opened
(seed), before opening it moves that seen time on.

Written by Haiku 5.5 from Catch me up's material with its own short system prompt; kept per chat and stamp in
runs/recaps.json, so a second open is instant and free.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

MODEL = "claude-haiku-5-5"
THROTTLE = 60       # seconds between two writes of one chat's looked time from the page's polls
DEFAULT_MINUTES = 20

SYSTEM = """\
{name} is back in one of his ai chats after {away} away. Tell him in one or two short sentences, 40 words at most, \
plain simple words, no headings, no bullets: what the chat did while he was away, and what it waits on him for \
(say "Waiting on you: nothing, it's working" or "Waiting on you: nothing" when so). Only what the record shows; \
never guess."""

_MEM: dict = {}  # chat -> the looked time last written (the server's own memory: spares a read per poll)


def _file(runs: Path) -> Path:
    return runs / "looked.json"


def looked(runs: Path, chat: str) -> float | None:
    import safefile
    v = safefile.read_json(_file(runs), {}).get(chat)
    return float(v) if isinstance(v, (int, float)) else None


def note_looked(runs: Path, chat: str | None, now: float | None = None, force: bool = False) -> None:
    """He is looking at the chat now. From a poll (not force): written at most once a THROTTLE per chat."""
    if not chat:
        return
    now = now or time.time()
    if not force and now - _MEM.get(chat, 0) < THROTTLE:
        return
    import safefile
    _MEM[chat] = now
    safefile.update_json(_file(runs), lambda d: d.update({chat: now}), indent=None)


def seed(runs: Path, chat: str | None, seen) -> None:
    """A chat opened for the first time since this file began: its seen time stands in, copied before the open
    moves it on (webapp's open). Never over a time already kept."""
    if not chat:
        return
    import safefile

    def put(d):
        if chat not in d:
            d[chat] = float(seen or 0)
    safefile.update_json(_file(runs), put, indent=None)


def last_looked(runs: Path, rec: dict) -> float:
    """When he last looked at the chat: the kept time, else its seen time, else when it was made."""
    kept = looked(runs, rec.get("id") or rec.get("chat") or "")
    if kept:
        return kept
    return float(rec.get("seen") or 0) or float(rec.get("created") or 0)


def minutes(cfg: dict) -> float:
    try:
        return min(240.0, max(5.0, float(cfg.get("recap_after_minutes") or DEFAULT_MINUTES)))
    except (TypeError, ValueError):
        return float(DEFAULT_MINUTES)


def due(view: dict, last: float, now: float, cfg: dict, his_turns: int, running: bool) -> dict | None:
    """{"away", "ended"} when the chat gets a recap card now, else None: it ran while he was away (its last run ended
    after he last looked), he was away long enough, and it isn't running, archived, a Claude app chat or brand new."""
    if not cfg.get("recap", True) or view.get("kind") != "ai" or view.get("archived") or running:
        return None
    ended = float(view.get("ended") or 0)
    if not ended or ended <= last or his_turns < 2:
        return None
    away = now - last
    if away < minutes(cfg) * 60:
        return None
    return {"away": away, "ended": ended}


def away_words(secs: float) -> str:
    """1 h 20 m, 45 m, 3 h, 2 d 4 h."""
    m = max(1, int(round(secs / 60)))
    if m < 60:
        return f"{m} m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m} m" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} d {h} h" if h else f"{d} d"


def _stamp(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def write(runs: Path, chat: dict, said: list[tuple[str, str]], name: str, away: float, ended: float, ask=None,
          now: float | None = None, only_cached: bool = False, **extra) -> dict:
    """{"text", "cached"}: the recap, from the cache while the chat hasn't changed since. only_cached: never ask for
    it ("" when it isn't kept): the page's first ask answers at once, and a second one writes it (the card says
    "Writing a short recap…" meanwhile)."""
    import catchup
    import safefile
    stamp = _stamp(chat.get("id"), len(said), said[-1] if said else "", extra.get("state"), extra.get("device"), ended)
    cache = runs / "recaps.json"
    hit = safefile.read_json(cache, {}).get(chat["id"]) or {}
    if hit.get("stamp") == stamp and hit.get("text"):
        return {"text": hit["text"], "cached": True}
    if only_cached:
        return {"text": "", "cached": False}
    if ask is None:
        import lessons
        ask = lessons.ask
    now = now or time.time()
    material = catchup.material(chat, said, **extra) + (
        f"\n\nHe was away from this chat for {away_words(away)}; its last run ended {away_words(now - ended)} ago.")
    text = " ".join((ask(material, SYSTEM.format(name=name, away=away_words(away)), MODEL, 0.2, 60) or "").split())
    text = text.replace("`", "").replace("**", "")  # the card shows plain words (the real run's had `dock.css`)
    if text:
        safefile.update_json(cache, lambda d: d.update({chat["id"]: {"stamp": stamp, "text": text, "at": now}}))
    return {"text": text, "cached": False}
