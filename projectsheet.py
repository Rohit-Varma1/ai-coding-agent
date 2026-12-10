"""The project sheet: one place per project for what needs his eye beyond a single chat (2026-11-20).

Opened from the 📁 chip in a chat's header. It shows the project's rule file when it has grown too big (rulefile.py),
with Tidy it up, and grows with the project's ship state and loose ends.
"""

from __future__ import annotations

from pathlib import Path

import rulefile


def folder_of(ai, slug: str) -> Path | None:
    for p in ai.projects():
        if ai.slug(p) == slug:
            return p
    return None


def running_here(ai, folder: Path) -> list[dict]:
    """The chats working in this folder right now."""
    out = []
    for v in ai.chat_views():
        if str(v.get("folder") or "") == str(folder) and ai.state_of(v) == "running":
            out.append(v)
    return out


def phones(ai) -> list[dict]:
    """His online phones and tablets (devices.py), to ask which build of the app each has."""
    try:
        import devices
        return [{"serial": d["serial"], "name": d["name"]} for d in devices.refresh(ai.RUNS, ai.PHONE)
                if d["online"] and d["kind"] in ("phone", "tablet")]
    except Exception:  # noqa: BLE001
        return []


def ship(ai, folder: Path, fresh: bool = False) -> dict:
    import shipstate
    st = shipstate.state(folder, Path(ai.ROOT).expanduser(), phones(ai), fresh=fresh)
    return {**st, "words": shipstate.words(st), "running": [ai.job_name(v) for v in running_here(ai, folder)][:3]}


def payload(ai, folder: Path) -> dict:
    info = rulefile.check(folder)
    rule = None
    if info:
        rule = {**info, "words": rulefile.words(info), "limit": rulefile.LIMIT}
    return {"name": ai.project_label(folder), "slug": ai.slug(folder), "rule": rule,
            "tidy": rulefile.status(ai.RUNS, folder), "ship": ship(ai, folder),
            "loose": __import__("openlist").open_items(ai.RUNS, folder),
            "gone": __import__("openlist").gone_lately(ai.RUNS, folder)}  # taken off by chats as out of date: ↺ Put back


def start_ship(ai, folder: Path) -> tuple[int, dict]:
    """Ship: one chat that gathers the other chats' finished work, commits, pushes and releases (shipstate.SHIP_PROMPT)."""
    import shipstate
    st = ship(ai, folder, fresh=True)
    text = shipstate.ship_prompt(ai.project_label(folder), st, ai.settings.load()["name"])
    started = ai.start(folder, text, False, dict(ai.DEFAULTS), foreground=False, team=False)
    chat = started.get("chat") or ""
    try:
        view = ai.find_view(chat)
        if view:
            ai.set_chat(view, title=f"Ship {ai.project_label(folder)}")
    except Exception:  # noqa: BLE001
        pass
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": "Started: shipping.", "go": chat}


def badge(ai, folder: Path) -> int:
    """How many things in the sheet want his eye (the chip's number)."""
    info = rulefile.check(folder)
    n = 1 if info and info["over"] else 0
    st = rulefile.status(ai.RUNS, folder)
    if st and st.get("missing"):
        n += 1
    import openlist
    return n + len(openlist.open_items(ai.RUNS, folder))


def loose(ai, folder: Path, iid: "str | list[str]", action: str) -> tuple[int, dict]:
    """A loose end's ✓ (done), ✕ (drop) or ▶ (start a chat from it); "start" with several ids is the sheet's Do these;
    "here" sends it into the chat that left it (2026-11-22, Rohit: "maybe we should also give do it here in same chat"),
    exactly as if he typed it there. A started item stays open, marked as being done in that chat, until the chat ticks
    it (LOOSE END FIXED)."""
    import openlist
    if action in ("here", "check"):
        # here: into the chat that left it, as his next message (several: the card's Do these here, 2026-12-06); check:
        # the card's 🔍 Still current?, the same chat looks at each against the project now and settles it, fixing
        # nothing, so they stay on the card (not started) unless found done or out of date (openlist.check_prompt)
        ids = [i for i in (iid if isinstance(iid, list) else [iid]) if i]
        items = [it for it in (openlist.item(ai.RUNS, folder, i) for i in ids) if it and not it.get("done")]
        if not items or len(items) < len(ids):
            return 404, {"msg": "That loose end is gone." if len(ids) == 1 else "Some of them are gone; look again."}
        if len({it.get("chat") or "" for it in items}) > 1:
            return 400, {"msg": "Those came from different chats: pick ones from one chat, or use ▶ New chat."}
        view = ai.find_view(items[0].get("chat") or "")
        if not view:
            return 404, {"msg": "The chat it came from is gone: use ▶ New chat."}
        import webapp
        ids = [it["id"] for it in items]
        if action == "check":
            # never into a running job: "fix nothing" would land mid-work and could stop its build (both reviews: the card
            # is up to a poll old, 7 s on an idle chat); nor into the chat a limit takeover carries on, which doesn't own
            # them, so its findings would be refused and the card would wait for nothing (the xhigh review)
            if view.get("live") and ai.running(ai.read_job(ai.job_folder(view)) or {}):
                return 409, {"msg": "This chat is working now: ask once it ends."}
            if view.get("kind") == "ai" and webapp._limit_redirect(ai, view, ai.chats.load(ai.RUNS, view["chat"]) or {}):
                return 409, {"msg": "This chat handed its work to another chat at its plan limit: ask once the limit resets."}
            openlist.mark_checking(ai.RUNS, folder, ids, view["chat"])
        text = openlist.check_prompt(items) if action == "check" else openlist.here_prompt(items)
        try:
            code, reply = webapp.send(ai, view, {"text": text})
        except SystemExit as exc:  # ai.start refused (the project is busy, or gone)
            code, reply = 409, {"msg": str(exc).split(" Watch it:")[0]}
        if code != 200:
            if action == "check":
                openlist.mark_checking(ai.RUNS, folder, ids, view["chat"], off=True)
            return code, reply
        if action == "here":
            openlist.mark_started(ai.RUNS, folder, ids, view["chat"])
        ai._VIEWS["at"] = 0.0
        return 200, {**reply, "go": view["chat"]}
    if action == "start":
        ids = [i for i in (iid if isinstance(iid, list) else [iid]) if i]
        items = [it for it in (openlist.item(ai.RUNS, folder, i) for i in ids) if it and not it.get("done")]
        if not items or len(items) < len(ids):
            return 404, {"msg": "That loose end is gone." if len(ids) == 1 else "Some of them are gone; look again."}
        started = ai.start(folder, openlist.start_prompt(items if len(items) > 1 else items[0]), False, dict(ai.DEFAULTS),
                           foreground=False)
        openlist.mark_started(ai.RUNS, folder, [x["id"] for x in items], started.get("chat") or "")
        ai._VIEWS["at"] = 0.0
        return 200, {"msg": "Started a chat for it." if len(items) == 1 else f"Started one chat for {len(items)}.",
                     "go": started.get("chat") or ""}
    if action not in ("done", "drop", "reopen") or isinstance(iid, list):
        return 400, {"msg": "Done, drop, undo, start, here or check."}
    it = openlist.act(ai.RUNS, folder, iid, action)
    words = {"done": "Ticked off.", "drop": "Dropped.", "reopen": "Back on the list."}[action]
    return (200, {"msg": words, "undo": action != "reopen"}) if it else (404, {"msg": "That loose end is gone."})


def tidy(ai, folder: Path) -> tuple[int, dict]:
    """Tidy it up: keep a copy of the rule file, then start a chat that splits it (rulefile.SPLIT_PROMPT)."""
    info = rulefile.check(folder)
    if not info:
        return 404, {"msg": "This project has no AGENTS.md or CLAUDE.md."}
    busy = running_here(ai, folder)
    if busy:
        names = ", ".join(ai.job_name(v) for v in busy[:3])
        return 409, {"msg": f"Another chat is working here ({names}). Tidy it once that finishes, so none of its notes "
                            f"are lost."}
    copy = rulefile.snapshot(ai.RUNS, folder)
    owner = ai.settings.load()["name"]
    text = rulefile.split_prompt(folder, copy, owner)
    opts = dict(ai.DEFAULTS)
    started = ai.start(folder, text, False, opts, foreground=False, team=False)
    chat = started.get("chat") or ""
    rulefile.note_tidy(ai.RUNS, folder, copy, chat, info["bytes"])
    try:
        view = ai.find_view(chat)
        if view:
            ai.set_chat(view, title=f"Tidy {info['file']}")
    except Exception:
        pass
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": f"Started: tidying {info['file']}.", "go": chat}


def recover(ai, folder: Path) -> tuple[int, dict]:
    rec = rulefile.records(ai.RUNS).get(str(folder))
    if not rec or not Path(rec["snapshot"]).is_file():
        return 404, {"msg": "There's no kept copy of the old file to take lines from."}
    n = rulefile.recover(Path(rec["snapshot"]), folder)
    rulefile._CACHE.pop(str(folder), None)
    return 200, {"msg": f"Put back {n} line{'s' if n != 1 else ''} in {rulefile.NOTES}/{rulefile.RECOVERED}." if n
                 else "Nothing was missing."}
