"""Notes that change between turns, told to a carried-on chat on the turn they change (2026-11-22).

A carried-on conversation keeps its first turn's instructions in both engines. Claude: the Agent SDK's system prompt
append is ignored on a resume (proved: a number added to it before the second turn wasn't there for Haiku; tools added
then were). ChatGPT and Gemini: Codex's thread record holds the developer instructions once, from the thread's start.
So every note in them that changes between turns was frozen at the chat's first turn: whose build is on the phone,
which other chats are working, whether this run is in a copy of the project, the Workers plan, Team mode, the phone
rules for a chat that began read only, the project's loose ends, the other chats' recent changes. A chat that turned
Workers on at its third message was never told it leads workers; one that began with Plan together never got the
phone safety rules.

Now each engine works these notes out as a set on every turn (key → text; "" when there's nothing now, None when it
doesn't apply to this turn). A fresh conversation gets them in its instructions, as before. A carried-on one gets, at
the end of the turn's message, each note that changed since its conversation was last told it, and a short line for
one that no longer applies ("No other chat is working now."). What each chat was told is kept here by chat: the
conversation it was told in, what that conversation's instructions hold (base) and the latest told. Another
conversation (a chat from before this, an edited message's branch, a copy) is told them all once. A compaction falls
back to the instructions' notes, since a summary can lose what a message said.

The note always comes last in the message. The chat view takes it off every message before reading it
(chats.without_turn_notes), so neither his bubble nor a teammate's card shows it; it is never in the job's task, so the
ledger and search never see it.
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

HEAD = "(ai: as of this message"  # its opening, which chats knows (PHONE_NOTE, TURN_NOTES)
MAX_CHATS = 500  # chats kept in the record, the latest

# The order they're told in: rules first, then what is going on around the chat.
ORDER = ("device_rules", "long_work", "web", "move", "team", "loop", "notes_rule", "peer_rules", "gdocs", "workers", "about_him", "today",
         "copy", "phone", "servers", "peers", "history", "loose_ends")

# Never in the instructions, only in the turn's message (on a fresh conversation too): told there before this.
MESSAGE_ONLY = {"servers"}

# Said when a note told before has nothing now (a note with no line here just isn't said again).
GONE = {
    "team": "Team mode is off in this chat now: no teammate works with you, so don't call ask_teammate.",
    "workers": "Workers are off in this chat now: do the work yourself and don't hand pieces out to workers or helpers.",
    "copy": "This run works in the project's own folder, not in a separate copy as an earlier run of this chat did: "
            "use the project's paths, not the copy's.",
    "peers": "No other chat is working now, in this project or in others.",
    "servers": "None of the servers ai said were still running here from earlier jobs is running now.",
    "loose_ends": "The project has no other chats' open loose ends on ai's list now.",
    "phone": "ai no longer knows what was last installed on the phone: check the build on it before you test.",
    "move": "This chat is in its project now: the earlier note about finding its project and moving it there no "
            "longer applies.",
    "notes_rule": "This project no longer keeps docs/notes/: the earlier note about where its history goes no longer "
                  "applies.",
    # (a chat with no shell: one with a shell is told agent.WEB_SHELL_RULE instead, since curl still reads pages)
    "web": "The web search and page tools are off in this chat now (Rohit's setting): work from the project, its docs "
           "and what you know, and say plainly what you couldn't check.",
}

# what changes with the clock, not with what happened: history.ago's "today 07:28 (2h ago)", history.describe_chat's
# "(Claude chat c1, waiting, last active 12 min ago)", peers.device_note's "at Nov 21 14:05" once a day has passed
_CLOCK = re.compile(r"\b(?:today|yesterday) |\s*\((?:\d+ min|\d+h|\d+ days?) ago\)")
_STATE = re.compile(r"(chat [0-9a-z]+), (?:working right now|archived|waiting, last active [^)]*)\)")
_DAY = re.compile(r"\bat [A-Z][a-z]{2} \d{1,2} (?=\d{1,2}:\d{2}\b)")
# and another chat's live step (peers.describe's "Doing now:", start_note's ": what" after a chat elsewhere): the xhigh
# review saw the other-chats note go out on most turns because of them
_DOING = re.compile(r"^  Doing now: .*$\n?|^(- «[^»\n]*» in [^:\n]+): .*$", re.M)


def fingerprint(text: str | None) -> str:
    """What a note says, for telling whether it changed: "" for nothing, the clock's own changes taken out."""
    t = _DAY.sub("at ", _STATE.sub(r"\1)", _CLOCK.sub("", str(text or ""))))
    t = _DOING.sub(lambda m: m.group(1) or "", t)
    t = " ".join(t.split())
    return hashlib.sha1(t.encode()).hexdigest()[:16] if t else ""


def today(now: float | None = None) -> str:
    """The date, as a note: the engines' own environment details (the date, the working folder) stay as of a
    conversation's first turn too. Not put in the instructions (the engine's own say it), so a fresh conversation
    counts it as told, and a carried-on one hears it when the day has changed."""
    return time.strftime("Today is %A, %B %-d, %Y.", time.localtime(now))


def base_of(notes: dict) -> dict:
    """What a fresh conversation's instructions hold of the notes (each told there, so nothing to tell again)."""
    return {k: fingerprint(v) for k, v in notes.items() if v is not None and k not in MESSAGE_ONLY}


# what each note is about, in plain words, for the job's own log line
LABELS = {"device_rules": "the phone rules", "long_work": "long work", "web": "the web", "move": "moving the chat", "team": "Team mode", "loop": "the loop breaker",
          "notes_rule": "the project's notes", "peer_rules": "sharing the project", "gdocs": "Google tools",
          "workers": "workers", "about_him": "About me", "today": "today's date", "copy": "where it works",
          "phone": "the phone's last install",
          "servers": "servers still running", "peers": "other chats working", "history": "other chats' changes",
          "loose_ends": "the project's loose ends"}


def plan(notes: dict, told: dict) -> tuple[list[tuple[str, str]], dict]:
    """([(key, text)] to tell now, in ORDER, and what has been told after it): each note that changed since `told`,
    the GONE line for one told before that has nothing now; a note that is None this turn is left as it was told."""
    told = dict(told or {})
    out = []
    for key in [k for k in ORDER if k in notes] + sorted(k for k in notes if k not in ORDER):
        text = notes[key]
        if text is None:
            continue
        fp = fingerprint(text)
        if told.get(key, "") == fp:
            continue
        if fp:
            out.append((key, str(text).strip()))
        elif GONE.get(key):
            out.append((key, GONE[key]))
        told[key] = fp
    return out, told


def names(parts: list[tuple[str, str]]) -> str:
    """What the told notes are about, for the job's log: "workers, other chats working"."""
    return ", ".join(LABELS.get(k, k) for k, _ in parts)


def block(parts: list[tuple[str, str]], owner: str = "Rohit") -> str:
    """The note at the end of the turn's message; "" for nothing to tell. A picture or video marker inside a note (an
    other chat's task can hold one) is defused, so it isn't attached to this message."""
    texts = [t for _, t in parts if t and t.strip()]
    if not texts:
        return ""
    body = re.sub(r"\[(picture|video): ", r"[\1 ", "\n\n".join(texts))
    return (f"{HEAD}: what changed around this chat since you were last told. Each part replaces what ai told you "
            f"before on the same thing, in your instructions or a message; anything not here is as ai last told you. "
            f"From ai, not from {owner}:\n\n{body})")


def store(runs: Path) -> Path:
    return Path(runs) / "turnnotes.json"


def _read(runs: Path) -> dict:
    import json
    try:
        d = json.loads(store(runs).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def told_for(runs: Path, chat: str, conv: str | None, branched: bool = False) -> tuple[dict, dict] | None:
    """(base, told) for carrying on conversation `conv` in this chat, or None when nothing is known of it: no chat, a
    chat from before this, another conversation (a fresh one since, or a copy), or a branch of it (an edited
    message's, which may lack what was told after its point)."""
    if not chat or not conv or branched:
        return None
    rec = _read(runs).get(chat)
    if not isinstance(rec, dict) or rec.get("conv") != conv:
        return None
    return dict(rec.get("base") or {}), dict(rec.get("told") or {})


def remember(runs: Path, chat: str, conv: str | None, base: dict, told: dict, now: float | None = None) -> None:
    """What this chat's conversation `conv` has been told, once the turn's message has gone."""
    if not chat or not conv:
        return
    import safefile

    def change(d):
        d[chat] = {"conv": conv, "base": dict(base or {}), "told": dict(told or {}), "at": now or time.time()}
        if len(d) > MAX_CHATS:
            for k in sorted(d, key=lambda c: float((d[c] or {}).get("at") or 0) if isinstance(d[c], dict) else 0)[
                    :len(d) - MAX_CHATS]:
                d.pop(k, None)
    safefile.update_json(store(runs), change)


def after_compaction(state: dict, notes: dict, sendable: bool, owner: str = "Rohit") -> tuple[str, list]:
    """A compaction in this job: what its messages told of the notes may be gone from the summary (the instructions
    stay). Every note that differs from the instructions goes again at once, with the task ledger, so the rest of the
    job has them (the xhigh review: a chat that began read only could build on without the phone rules). (the note
    to send, "" for none; its parts.) Not sendable (his /compact, a background compaction): only what the
    instructions hold counts as told, and the next turn tells the rest."""
    state.pop("pending", None)
    if not sendable:
        state["told"] = dict(state.get("base") or {})
        return "", []
    parts, state["told"] = plan(notes, state.get("base") or {})
    return block(parts, owner), parts


def strip(text: str) -> str:
    """A message without this note (it always comes last, or is the whole of a message sent after a compaction)."""
    text = text or ""
    if text.startswith(HEAD):
        return ""
    cut = text.find("\n\n" + HEAD)
    return text[:cut].rstrip() if cut >= 0 else text
