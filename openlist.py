"""Loose ends: what a job leaves for later, kept per project until he ticks it off (2026-11-20).

His words: "Trackpad gestures… separate task if you want it. Yes can we look into these" (a follow-up nearly lost),
"oh where.. i ddint see it being asked", and "make a page so we can keep and tick off" (11-15; the page that was built
lived outside ai and lost its ticks). Every job is told (RULE) to end its answer with a LOOSE END: line for each thing
it leaves for later: a separate bug it noticed, a follow-up it offers, something he said to do later. ai keeps them on
the project's list (runs/loose-ends.json), the page shows each as 📌 in the answer, and the project sheet lists the open
ones: ✓ done, ▶ start a chat from it, ✕ drop. Not for testing he owes (he does those himself).

2026-11-21 (his words: "These loose ends are for me or agent working and do they see it?"): none of 34 had ever been
ticked, and a chat wrote the same one twice in other words, because no job saw the list. Now every job is told the
project's open ones (brief) and ends with LOOSE END FIXED: [id] for one it fixed, which ai ticks off (tick_fixed). ▶ and
the sheet's Do these start one chat for one or several; they stay open, marked as being done there, until it ticks them.

2026-11-22 (Rohit: "how do we make sure old ones are not shown"): a chat's card kept two it knew were out of date, a
fix it had since built (waiting only for his thumb) and a test build replaced by a newer one, because FIXED was the
only way off and neither was fixed. Now each chat is shown its own open ones apart from the rest (brief) and settles
each: FIXED, still open, or LOOSE END GONE: [id] <why> for one replaced, no longer needed or now part of the current
work, which ai takes off (retire). Only its own: one left by it or started in it; another chat's stays. Kept as done,
with the why, so the same words aren't added again, and he can put one back (reopen).
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

LINE_RE = re.compile(r"^[ \t>*_-]*LOOSE END:\**\s*(.+?)\s*$", re.M)
FIXED_RE = re.compile(r"^[ \t>*_-]*(?:\*\*)?LOOSE END FIXED:(?:\*\*)?[ \t]*\[?([0-9a-f]{10})\]?", re.M)
GONE_RE = re.compile(r"^[ \t>*_-]*(?:\*\*)?LOOSE END GONE:(?:\*\*)?[ \t]*\[?([0-9a-f]{10})\]?[ \t]*(.*?)[ \t]*$", re.M)
STILL_RE = re.compile(r"^[ \t>*_-]*(?:\*\*)?LOOSE END STILL OPEN:(?:\*\*)?[ \t]*\[?([0-9a-f]{10})\]?[ \t]*(.*?)[ \t]*$", re.M)
MAX_MINE = 20  # the chat's own open ones it is told (all of them, in practice)
MAX_BRIEF = 20  # the newest open ones a job is told
KEEP_DONE = 30 * 86400  # s a ticked item is kept (so the same thing isn't added again right away)
MAX_OPEN = 60

RULE = """\
Loose ends: when you leave something for later (a separate bug you noticed, a follow-up you offer, something {name} \
said to do later), end your answer with one line per item, exactly: LOOSE END: <what, in plain words, one line>. ai \
keeps them on the project's list for him to tick off or start later. Not for checks or testing he owes, and not for an \
unfinished part of this task, such as a build or change waiting for his verdict (say that plainly instead). No loose \
ends: no such lines."""


def store(runs: Path) -> Path:
    return runs / "loose-ends.json"


def _read(runs: Path) -> dict:
    import safefile
    d = safefile.read_json(store(runs), {})
    return d if isinstance(d, dict) else {}


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split())


def found(text: str) -> list[str]:
    out = []
    for m in LINE_RE.findall(text or ""):
        item = m.strip().strip("*_").strip().strip('"').strip()[:300]
        if item and _norm(item) not in {_norm(x) for x in out}:
            out.append(item)
    return out


def collect(runs: Path, folder: Path | str, text: str, chat: str = "", chat_name: str = "", now: float | None = None) -> list[str]:
    """Keep the LOOSE END: lines of a finished job's answer; the items newly added."""
    items = found(text)
    if not items:
        return []
    now = now or time.time()
    import safefile
    added = []

    def change(d):
        lst = d.setdefault(str(folder), [])
        lst[:] = [x for x in lst if not x.get("done") or now - float(x.get("done") or 0) < KEEP_DONE]
        have = {_norm(x["text"]) for x in lst} | {_norm(x["text"]) for x in d.get("_dropped", {}).get(str(folder), [])
                                                  if now - float(x.get("dropped_at") or 0) < KEEP_DONE}
        for it in items:
            if _norm(it) in have:
                continue
            iid = hashlib.sha1(f"{folder}|{it}|{now}".encode()).hexdigest()[:10]
            lst.append({"id": iid, "text": it, "chat": chat, "chat_name": chat_name, "at": now, "done": None})
            have.add(_norm(it))
            added.append(it)
        opened = [x for x in lst if not x.get("done")]
        if len(opened) > MAX_OPEN:  # the oldest open ones go first
            drop = {x["id"] for x in opened[:len(opened) - MAX_OPEN]}
            lst[:] = [x for x in lst if x["id"] not in drop]
    safefile.update_json(store(runs), change)
    return added


REVIEW_TAG = " (from the review)"


def _words(text: str) -> set:
    return set(_norm(re.sub(r"\s*\(from [^)]*review\)\s*$", "", text)).split())


def similar(a: str, b: str) -> bool:
    """Two items saying the same thing in other words (a review's later point raised again in its next round, or by
    the second opinion): most of the shorter one's words are in the other."""
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.7


def from_review(runs: Path, folder: Path | str, points: list[str], chat: str = "", chat_name: str = "",
                now: float | None = None) -> list[str]:
    """A review's later points on the project's list (team.later_points: small or rare, not fixed now; 2026-11-25),
    each once: one already open there in other words isn't added again. The items newly added."""
    have = [x["text"] for x in open_items(runs, folder)]
    fresh = []
    for p in points:
        if not any(similar(p, h) for h in have + fresh):
            fresh.append(p)
    if not fresh:
        return []
    return collect(runs, folder, "\n".join(f"LOOSE END: {p}{REVIEW_TAG}" for p in fresh), chat, chat_name, now)


def open_items(runs: Path, folder: Path | str) -> list[dict]:
    return [x for x in _read(runs).get(str(folder), []) if not x.get("done")]


def gone_lately(runs: Path, folder: Path | str, now: float | None = None, days: float = KEEP_DONE / 86400) -> list[dict]:
    """The ones chats took off as out of date, newest first, for as long as their words are kept from coming back
    (KEEP_DONE): the sheet's ↺ Put back, in case a chat was wrong (retire)."""
    now = now or time.time()
    lst = [x for x in _read(runs).get(str(folder), []) if x.get("done") and x.get("gone")
           and now - float(x["gone"].get("at") or 0) < days * 86400]
    return sorted(lst, key=lambda x: -float(x["gone"].get("at") or 0))[:10]


def act(runs: Path, folder: Path | str, iid: str, action: str, now: float | None = None) -> dict | None:
    """✓ done or ✕ drop one item, or reopen it (the sheet's Undo; a dropped one is kept aside for it); the item, or
    None when it isn't there. 2026-11-21: two taps meant for ▶ landed on ✓ beside it and ticked items off unseen."""
    now = now or time.time()
    import safefile
    hit = {}

    def change(d):
        lst = d.get(str(folder), [])
        for x in lst:
            if x["id"] == iid:
                hit.update(x)
                if action == "done":
                    x["done"] = now
                elif action == "drop":
                    lst.remove(x)
                    x["dropped_at"] = now  # its words are kept from coming back for KEEP_DONE (collect)
                    aside = d.setdefault("_dropped", {}).setdefault(str(folder), [])
                    aside[:] = (aside + [x])[-20:]
                elif action == "reopen":
                    x["done"] = None
                    if x.pop("gone", None):  # he put back one a chat took off: chats leave it now (retire)
                        x["kept"] = now
                break
        else:
            if action == "reopen":  # a dropped one: back on the list
                aside = d.get("_dropped", {}).get(str(folder), [])
                for x in aside:
                    if x["id"] == iid:
                        aside.remove(x)
                        x.pop("dropped_at", None)
                        lst.append(x)
                        d[str(folder)] = lst
                        hit.update(x)
                        break
    safefile.update_json(store(runs), change)
    return hit or None


def item(runs: Path, folder: Path | str, iid: str) -> dict | None:
    return next((x for x in _read(runs).get(str(folder), []) if x["id"] == iid), None)


SETTLE = ("Before you end, settle each of these from what you already know or did in this turn (no extra builds, phone "
          "steps or checks just to settle them):\n"
          "- fixed and checked: a line, exactly: LOOSE END FIXED: [<id>] <what>\n"
          "- out of date (replaced by a newer one, done another way, no longer needed): a line, exactly: LOOSE END GONE: "
          "[<id>] <why, in a few words>; ai takes it off his list\n"
          "- about a build or change waiting for {name}'s verdict (uncommitted, to commit or remove once he decides): "
          "LOOSE END GONE: [<id>] <why> too, and say where it stands in your answer. That is never a loose end, so never "
          "write it as a new LOOSE END: line, not even an updated one\n"
          "- still a real thing for later: leave it. If unsure, leave it: don't take one off just to clear the card.\n"
          "When you write a new LOOSE END: that replaces one of these, take the old one off with LOOSE END GONE.")


def turn_note(runs: Path, folder: Path | str, chat: str, name: str, also: tuple | list = ()) -> str:
    """This chat's own open loose ends, added to each of its turns' messages (ai.start). Not in the instructions: a
    carried-on conversation keeps its first turn's instructions in both engines (2026-11-22, a test chat's second
    turn still quoted only the list its first turn was given), so a loose end left after the first turn was never
    seen by the chat that left it, and none was ever settled. "" when it has none."""
    mine = [x for x in open_items(runs, folder) if _mine(x, chat, also)][-MAX_MINE:]
    if not mine:
        return ""
    return ("(ai: this chat's open loose ends on ai's list (most show on the card under your answer):\n"
            + "\n".join(_row(x, name) for x in mine) + "\n" + SETTLE.format(name=name) + ")")


def _mine(x: dict, chat: str, also: tuple | list = ()) -> bool:
    """A loose end this chat left, or one it was started on (Do it here, ▶): the ones it settles itself. One started
    in another chat (▶ New chat) is that chat's alone, so the chat that left it can't take it off while it's worked on.
    also: the chat it carries on (the pricey warning's New chat: continued_from), which never runs again."""
    owners = {c for c in (chat, *also) if c}
    if not chat:
        return False
    started = (x.get("started") or {}).get("chat")
    return started in owners if started else x.get("chat") in owners


def _row(x: dict, name: str) -> str:
    return f"- [{x['id']}] {x['text']}" + (f" ({name} put this back on the list: leave it unless you fix it)"
                                           if x.get("kept") else "")


def brief(runs: Path, folder: Path | str, name: str, chat: str = "", also: tuple | list = (), own: bool = True) -> str:
    """What a job is told about the project's open loose ends, so it can tick off what it fixes and not repeat one.
    Its own chat's come first, apart, each to settle before it ends: fixed, still open, or gone (out of date).
    own=False: only the other chats' (turnnotes.py: a carried-on chat gets its own with each message, turn_note)."""
    items = open_items(runs, folder)
    mine = [x for x in items if _mine(x, chat, also)][-MAX_MINE:] if own else []
    rest = [x for x in items if not _mine(x, chat, also)][-MAX_BRIEF:]
    if not mine and not rest:
        return ""
    row = lambda x: _row(x, name)  # noqa: E731
    out = []
    if mine:
        out.append("Loose ends this chat left earlier (or was asked to do), still open on ai's list and shown on its card "
                   f"under your answer:\n" + "\n".join(row(x) for x in mine) + "\n" + SETTLE.format(name=name))
    if rest:
        out.append(f"The project's open loose ends, on ai's list (left by earlier chats; not your task unless {name} asks):\n"
                   + "\n".join(row(x) + (f" (from «{x['chat_name']}»)" if x.get("chat_name") else "") for x in rest)
                   + "\nIf what you did in this chat fixes one of them, and you checked it, end your answer with a line "
                   "for it, exactly: LOOSE END FIXED: [<id>] <what, in a few words>. ai ticks it off. Taking one off as "
                   "out of date (LOOSE END GONE) is for the chat it belongs to, which ai tells about its own.")
    out.append("Don't write a LOOSE END: line for something already on this list, even in other words.")
    return "\n".join(out)


def fixed_ids(text: str) -> list[str]:
    out = []
    for iid in FIXED_RE.findall(text or ""):
        if iid not in out:
            out.append(iid)
    return out


def tick_fixed(runs: Path, folder: Path | str, text: str, chat: str = "", now: float | None = None) -> list[dict]:
    """Tick off the open loose ends a finished job's answer says it fixed (LOOSE END FIXED: [id]); those ticked."""
    ids = fixed_ids(text)
    if not ids:
        return []
    now = now or time.time()
    import safefile
    ticked = []

    def change(d):
        for x in d.get(str(folder), []):
            if x["id"] in ids and not x.get("done"):
                x["done"] = now
                x["done_by"] = chat
                ticked.append(dict(x))
    safefile.update_json(store(runs), change)
    return ticked


def gone_lines(text: str) -> list[tuple[str, str]]:
    """The LOOSE END GONE: [id] <why> lines of an answer: (id, why), each id once."""
    out, seen = [], set()
    for iid, why in GONE_RE.findall(text or ""):
        if iid not in seen:
            seen.add(iid)
            out.append((iid, why.strip().strip("*_").strip()[:200]))
    return out


def retire(runs: Path, folder: Path | str, text: str, chat: str, now: float | None = None, chat_name: str = "",
           also: tuple | list = ()) -> list[dict]:
    """Take off the loose ends a finished job's answer says are out of date (LOOSE END GONE: [id] <why>): only this
    chat's own (left by it or started in it), kept as done with the why so the same words aren't added again and he
    can put one back (act reopen). Those taken off."""
    lines = dict(gone_lines(text))
    if not lines or not chat:
        return []
    now = now or time.time()
    restated = {_norm(t) for t in found(text)}  # the same words written again in this answer: kept, not taken off
    import safefile
    gone = []

    def change(d):
        for x in d.get(str(folder), []):
            if (x["id"] in lines and not x.get("done") and _mine(x, chat, also) and not x.get("kept")
                    and _norm(x["text"]) not in restated):
                x["done"] = now
                x["gone"] = {"why": lines[x["id"]], "by": chat, "at": now, **({"by_name": chat_name} if chat_name else {})}
                gone.append(dict(x))
    safefile.update_json(store(runs), change)
    return gone


def mark_started(runs: Path, folder: Path | str, ids: list[str], chat: str, now: float | None = None) -> None:
    """The items a ▶ or Do these chat is working on: still open (it ticks them), shown as being done there."""
    now = now or time.time()
    import safefile

    def change(d):
        for x in d.get(str(folder), []):
            if x["id"] in ids:
                x["started"] = {"chat": chat, "at": now}
    safefile.update_json(store(runs), change)


def here_prompt(it: dict | list[dict]) -> str:
    """The message a loose end becomes in the chat that left it (Do it here): that chat already has the context.
    Several (the card's ticks, Do these here, 2026-12-06): one message for them all."""
    if isinstance(it, list) and len(it) > 1:
        return ("Do these loose ends you left earlier in this chat, now:\n"
                + "\n".join(f"{n}. [{x['id']}] {x['text']}" for n, x in enumerate(it, 1))
                + "\n\n(For each one you fix and check, end your answer with LOOSE END FIXED: [<id>] <what>; ai ticks it "
                "off. One that's out of date (already done another way, replaced, or no longer needed): don't redo it, say "
                "so and end with LOOSE END GONE: [<id>] <why>. One you can't do stays open: say why.)")
    it = it[0] if isinstance(it, list) else it
    return (f"{it['text']}\n\n(A loose end you left earlier in this chat, id {it['id']}: do it now. When it's fixed and "
            f"checked, end your answer with LOOSE END FIXED: [{it['id']}] <what>; ai ticks it off. If it's out of date "
            f"(already done another way, replaced, or no longer needed), don't redo it: say so and end with LOOSE END "
            f"GONE: [{it['id']}] <why>. If you can't, say why.)")


def check_prompt(items: list[dict]) -> str:
    """The message the card's 🔍 Still current? sends into the chat that left them (2026-12-06, Rohit: "do i know if all
    of them are current"): it looks at each against the project as it is now and settles it, fixing nothing. A fixed
    or out-of-date one comes off his list (tick_fixed, retire); one that still applies is marked checked with what's
    still missing (mark_checked), which the card shows with the time."""
    rows = "\n".join(f"{n}. [{x['id']}] {x['text']}" for n, x in enumerate(items, 1))
    one = len(items) == 1
    # "from this chat", not "you left": a review's points are put on the list by ai (from_review), and a lead told it left
    # them answered "I didn't leave these" first (the real run, 2026-12-06)
    return (("Is this loose end from this chat still current?" if one else
             f"Are these {len(items)} loose ends from this chat still current?")
            + f"\n{rows}\n\n(Check {'it' if one else 'each'} against the project as it is now: read the code, the files, git log "
            "and this chat; no builds, installs, phone steps or changes. Fix nothing in this turn. This message asks you to "
            "look, so ai's usual note to settle loose ends only from what you already know doesn't hold you back here. Then "
            "say in one plain line "
            f"each what you found, and end your answer with one line {'for it' if one else 'per item'}, exactly:\n"
            "- already done (you can see it in the project now): LOOSE END FIXED: [<id>] <where you saw it>\n"
            "- out of date (replaced, done another way, or no longer needed): LOOSE END GONE: [<id>] <why, in a few words>\n"
            "- still applies: LOOSE END STILL OPEN: [<id>] <what is still missing, in a few words>\n"
            "If you can't tell, say why and use STILL OPEN.)")


def still_lines(text: str) -> list[tuple[str, str]]:
    """The LOOSE END STILL OPEN: [id] <why> lines of an answer: (id, why), each id once."""
    out, seen = [], set()
    for iid, why in STILL_RE.findall(text or ""):
        if iid not in seen:
            seen.add(iid)
            out.append((iid, why.strip().strip("*_").strip()[:200]))
    return out


def mark_checking(runs: Path, folder: Path | str, ids: list[str], chat: str, now: float | None = None,
                  off: bool = False) -> None:
    """The ones a Still current? message asked this chat to check (projectsheet.loose): only these can be marked checked
    when its answer ends (mark_checked). off: the send was refused, so none is being checked."""
    now = now or time.time()
    import safefile

    def change(d):
        for x in d.get(str(folder), []):
            if x["id"] in ids:
                if off:
                    x.pop("checking", None)
                else:
                    x["checking"] = {"chat": chat, "at": now}
    safefile.update_json(store(runs), change)


def mark_checked(runs: Path, folder: Path | str, text: str, chat: str, now: float | None = None,
                 also: tuple | list = ()) -> list[dict]:
    """A finished job's LOOSE END STILL OPEN: [id] <why> lines (check_prompt): each open one its Still current? asked it to
    check (mark_checking) is marked checked, with when and what's still missing, for the card and the sheet. Only those:
    the per-turn note lists all of the chat's own and asks it to settle each from what it knows, and one it wrote STILL
    OPEN for without looking would read as checked (the xhigh review, 2026-12-06). Its job's end clears what it was
    asked, marked or not. Those marked."""
    owners = {c for c in (chat, *also) if c}
    if not chat:
        return []
    lines = dict(still_lines(text))
    now = now or time.time()
    import safefile
    marked = []

    def change(d):
        for x in d.get(str(folder), []):
            asked = (x.get("checking") or {}).get("chat") in owners
            if asked and x["id"] in lines and not x.get("done") and _mine(x, chat, also):
                x["checked"] = {"at": now, "why": lines[x["id"]], "by": chat}
                marked.append(dict(x))
            if asked:
                x.pop("checking", None)
    safefile.update_json(store(runs), change)
    return marked


def from_chat(runs: Path, folder: Path | str, chat: str) -> list[dict]:
    """The open loose ends a chat left that nothing is doing yet: the card under its answer (Do it here / New chat)."""
    return [x for x in open_items(runs, folder) if x.get("chat") == chat and not (x.get("started") or {}).get("chat")]


def start_prompt(it: dict | list[dict]) -> str:
    """The first message of a chat that does one loose end (▶) or several (the sheet's Do these)."""
    items = it if isinstance(it, list) else [it]
    where = lambda x: f" (from «{x['chat_name']}», chat {x['chat']})" if x.get("chat") else ""  # noqa: E731
    if len(items) == 1:
        x = items[0]
        head = (f"{x['text']}\n\n(A loose end ai kept on this project's list{where(x)}, id {x['id']}.")
    else:
        head = ("Do these loose ends from this project's list, together:\n"
                + "\n".join(f"{n}. [{x['id']}] {x['text']}{where(x)}" for n, x in enumerate(items, 1)) + "\n\n(")
    return (head + (" " if len(items) == 1 else "") + "If you need what an earlier chat found, ask it with ask_earlier_chat. "
            "For each one you fix and check, end your answer with LOOSE END FIXED: [<id>] <what>; ai ticks it off. "
            "One that turns out to be out of date (already done, replaced or no longer needed): LOOSE END GONE: [<id>] "
            "<why>. One you can't do stays open: say why.)")
