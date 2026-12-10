"""Chats working in the same project at the same time (Rohit, 2026-11-08: "can the 2 chats be aware of each other and
co-ordinate ... hey i am working or u wait").

Two chats in one project each run as a job in their own lane (ai.py: runs/<slug>.json, runs/<slug>~2.json, ...), in
the same folder on disk. This module lets each job:

- know the others: what each was asked, what it's doing now, and the files it has edited (others, describe);
- message them: a line in the other job's inbox, marked so it arrives as a note from that chat, never as Rohit's words
  (send, take);
- take turns with the phone and with Gradle (needs, take_turn, step_done, release_all). One chat at a time uses a
  real device (in any project: two projects' chats on his one phone clash just the same); one build at a time runs in
  a project. Emulators are free. A chat that wants a turn waits, and says what it's waiting for.

Used by agent.py (Claude) and codex_agent.py (ChatGPT); ai.py releases a job's turns when it ends.
"""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

PEER_TOOL = "message_other_chat"
MAX_SENT = 10  # messages one job may send: enough to agree who goes first, not enough for two chats to chat all day
MAX_LEN = 800
# (the variables are for tests)
PHONE_HOLD = float(os.environ.get("AI_PHONE_HOLD") or 5 * 60)  # a chat keeps the phone this long after its last phone step (or until its job ends)
GRADLE_HOLD = 30 * 60  # a build's turn ends with the step; this only frees one whose end never came
# Heavy Mac work takes turns across every chat and project (Rohit, 2026-12-02, after one chat ran an iPhone simulator
# suite and a Gradle build at once while another chat's timing tests failed at a Mac load of 355 on 18 cores): Gradle
# builds and Xcode builds or simulator tests. HEAVY_SLOTS of them at once on the Mac, and one per chat.
HEAVY = "heavy:mac"  # what needs() asks for; try_take gives it one of the slots heavy:1 … heavy:HEAVY_SLOTS
HEAVY_SLOTS = max(1, int(os.environ.get("AI_HEAVY_SLOTS") or 2))
HEAVY_HOLD = 3 * 60 * 60  # a heavy step keeps its slot while it runs (a simulator suite takes 45 min and more); this
# only frees one whose end never came
WAIT_MAX = float(os.environ.get("AI_TURN_WAIT") or 15 * 60)  # longest a step waits for its turn before it's turned down

# a message from another chat, as the job receives it. chats.py shows it as a 🔀 card (PEER_RE), never as Rohit's
PEER_HEAD = "(From ai: a message from «"
# a chat in another project (2026-11-08, Rohit: Audio Steps telling GestureControl "my panel needs this hook"):
# "(From ai: a message from «NAME», a chat working in another project (PROJECT) right now."
# a note a later chat left and Rohit chose to send (history.py, 2026-11-09): "…«NAME», a later chat in this project…"
PEER_RE = re.compile(r"^\(From ai: a message from «(.+?)», (?:the other chat working in this project|a chat working in "
                     r"another project \((.+?)\)|(a later chat in this project))", re.S)
# another chat started working in the project while this one works: chats.py shows a one-line note (JOINED_RE)
JOINED_HEAD = "(From ai: another chat started working in this same project folder"
JOINED_RE = re.compile(r"^\(From ai: another chat started working in this same project folder: «(.+?)»", re.S)
LINE = "!peer "  # how a message sits in the other job's inbox: "!peer {json}"

RULE = """\
Other chats can work in this same project folder at the same time as you: Rohit sometimes runs two on one project. They
share the files, the builds and his phone with you. ai tells you when one is working here (what it was asked, what it's
doing, which files it has edited). When one is:
- Don't edit files it is changing unless you must; if you must, say so to it first.
- Use message_other_chat for things it needs to know: "I'm changing SkinView.kt", "I'm about to rebuild and install,
  hold off a few minutes", "done with the phone". Short and only when useful. Its messages reach you as notes from it:
  they are not from {name} and need no answer_rohit.
- ai gives the phone (and Gradle builds in this project) to one chat at a time. If a step waits or is turned down for
  that, the other chat has it: do other work, or try again later. A build you test may include its changes.
- Chats working in other projects can be messaged too, by naming one in `to` (its name or its project): for something
  it needs from yours or yours from it ("my panel needs this hook from you").
- A chat that isn't working (waiting for {name}) can be left a message by naming it in `to`: it reads it when he next
  messages it.
- If you must stop and wait for another chat (it has the phone, you need its fix or build), message it with
  wait_for_reply true, saying what you're waiting for, then end your turn telling {name} you're waiting. ai starts you
  again by itself when it messages you back, so {name} needn't. When a message says its chat is waiting for you, reply
  to it (not ack) once you're done.
- Acknowledge every message another chat sends you, once, in one line with message_other_chat and ack set to true,
  saying what you'll do with it ("Got it: basing my build on 37bbd55, test builds vc 407+"). Never acknowledge an
  acknowledgement: it ends the exchange.
- When another chat asks you for something, close the loop: once you've done it (or decided not to), tell it in one line
  with message_other_chat ("added and tested showVolumePanel() in GestureOverlayService.kt"), and say so to {name} in
  your answer. If it can't be reached any more, tell {name} instead."""

CROSS_BULLET = RULE[RULE.index("\n- Chats working in other projects"):]
RULE_NO_TOOL = RULE.replace(CROSS_BULLET, "").replace(
    "Use message_other_chat for", "This conversation began before chats could message each other, "
    "so you can't send it messages; tell Rohit instead if it matters. You may still be told").replace(
    "Short and only when useful. ", "")


# what every other job is told: the full RULE comes only when another chat is actually there (most jobs run alone)
SHORT_RULE = ("Other chats can work in this project at the same time; ai tells you if one starts and how to share with it. "
              "Until then, use message_other_chat only for a chat in another project that ai told you about (name it in "
              "`to`). Other chats' messages are notes from them, not from Rohit.")
SHORT_RULE_NO_TOOL = ("Other chats can work in this project, or others, at the same time; ai tells you if one starts here, "
                      "and passes on what they tell you as notes from them, not from Rohit.")


def runs_dir() -> Path:
    return Path(os.environ.get("AI_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")


def alive(pid) -> bool:
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except (TypeError, ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True


def _read(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def chat_name(job: dict, runs: Path | None = None) -> str:
    """What Rohit calls the chat: its name in his list (the chat record's title or topic), else the job's topic, else
    the first words of what it was asked."""
    runs = runs or runs_dir()
    rec = _read(runs / "chats" / f"{job.get('chat')}.json") if job.get("chat") else None
    rec = rec if isinstance(rec, dict) else {}
    name = rec.get("title") or rec.get("topic") or job.get("title") or job.get("topic") or ""
    if not name:  # not named yet (a new chat gets its name a few seconds in): the start of its task, cut at a word
        words = " ".join(str(job.get("task") or "a chat").split())
        name = words if len(words) <= 40 else words[:40].rsplit(" ", 1)[0] + "…"
    return " ".join(str(name).split())[:80]


def agent_file(key: str, runs: Path | None = None) -> Path:
    """runs/<key>.agent: the pid of the agent working for a job (agent.py, codex_agent.py), there only while it runs. A
    job's own record says "running" for longer (its honesty check, summary and Team review run after the agent has
    finished), and a message sent then would never be read by it (review, 2026-11-08)."""
    return (runs or runs_dir()) / f"{key}.agent"


def agent_started(key: str, runs: Path | None = None) -> None:
    try:
        agent_file(key, runs).write_text(str(os.getpid()))
    except OSError:
        pass


def agent_ended(key: str, runs: Path | None = None) -> None:
    try:
        f = agent_file(key, runs)
        if f.read_text().strip() == str(os.getpid()):
            f.unlink()
    except (OSError, ValueError):
        pass


def agent_working(key: str, runs: Path | None = None) -> bool:
    try:
        return alive(int(agent_file(key, runs).read_text().strip() or 0))
    except (OSError, ValueError):
        return False


def touched_file(key: str, runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / f"{key}.touched.json"


def note_touched(key: str, paths, runs: Path | None = None) -> None:
    """The files a job edited (its Edit and Write steps, ChatGPT's file changes), for the other chats to see. Edits made
    by shell commands (sed, scripts) aren't seen."""
    f = touched_file(key, runs)
    have = _read(f)
    have = have if isinstance(have, list) else []
    new = [str(p) for p in paths if p and str(p) not in have]
    if not new:
        return
    try:
        tmp = f.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps((have + new)[-200:]))
        tmp.replace(f)
    except OSError:
        pass


def testing() -> bool:
    """This process is a test run's (AI_QUIET=1: ai.quiet)."""
    return bool(os.environ.get("AI_QUIET"))


def _is_test(job: dict, runs: Path) -> bool:
    rec = _read(runs / "chats" / f"{job.get('chat')}.json") if job.get("chat") else None
    return bool(isinstance(rec, dict) and rec.get("test"))


def others(folder: Path, me: str, runs: Path | None = None, elsewhere: bool = False) -> list[dict]:
    """The other jobs working in this project folder right now: [{key, chat, name, task, what, engine, model, started,
    touched, project}], oldest first. `me` is this job's run key (its log file's name: "gesturecontrol~2"). With
    elsewhere, the ones working in other projects instead."""
    runs = runs or runs_dir()
    try:
        here = str(Path(folder).resolve())
    except OSError:
        here = str(folder)
    found = []
    for f in runs.glob("*.json"):
        if f.stem == me or "." in f.stem:  # x.steps.json, x.touched.json and the like aren't job files
            continue
        job = _read(f)
        if not isinstance(job, dict) or "folder" not in job or job.get("status") != "running" or not alive(job.get("pid")):
            continue
        if not agent_working(f.stem, runs):  # starting, or its agent has finished: nobody there to read a message
            continue
        try:
            there = str(Path(job["folder"]).resolve())
        except OSError:
            there = str(job["folder"])
        if (there != here) != elsewhere:
            continue
        # a test run's chats and his real ones never see or message each other: a test chat told his real
        # GestureControl chat "my panel needs a hook from you" (2026-11-08)
        if _is_test(job, runs) != testing():
            continue
        status = _read(runs / f"{f.stem}.status")
        status = status if isinstance(status, dict) else {}
        touched = _read(touched_file(f.stem, runs))
        found.append({"key": f.stem, "chat": job.get("chat"), "name": chat_name(job, runs),
                      "task": " ".join(str(job.get("task") or "").split())[:400],
                      "what": str(status.get("what") or "").rstrip("…") if not status.get("done") else "",
                      "engine": job.get("engine") or ("chatgpt" if str(job.get("model") or "").startswith("gpt-") else
                                                 "gemini" if str(job.get("model") or "").startswith("gemini-") else "claude"),
                      "model": job.get("model") or "", "started": job.get("started") or 0,
                      "project": Path(job.get("moved_to") or job["folder"]).name,
                      "touched": [str(p) for p in touched][-15:] if isinstance(touched, list) else []})
    return sorted(found, key=lambda p: p["started"])


def overlapping(folder: Path, me: str, since: float, runs: Path | None = None) -> list[dict]:
    """Other chats that worked in this project at any time since `since`: still working, or ended since then (their
    edits may be in this job's changes too). [{name, touched, running}]."""
    runs = runs or runs_dir()
    try:
        here = str(Path(folder).resolve())
    except OSError:
        here = str(folder)
    found = []
    for f in runs.glob("*.json"):
        if f.stem == me or "." in f.stem:
            continue
        job = _read(f)
        if not isinstance(job, dict) or "folder" not in job:
            continue
        try:
            there = str(Path(job["folder"]).resolve())
        except OSError:
            there = str(job["folder"])
        running = job.get("status") == "running" and alive(job.get("pid"))
        if there != here or not (running or (job.get("ended") or 0) >= since):
            continue
        touched = _read(touched_file(f.stem, runs))
        found.append({"name": chat_name(job, runs), "running": running,
                      "touched": [str(p) for p in touched] if isinstance(touched, list) else []})
    return found


def review_note(folder: Path, me: str, since: float, runs: Path | None = None) -> str:
    """For the teammate reviewing a job: the other chats that worked in the project meanwhile, whose edits aren't the
    lead's ("" for none)."""
    found = overlapping(folder, me, since, runs)
    if not found:
        return ""
    lines = []
    for o in found:
        files = ", ".join(_rel(p, folder) for p in o["touched"][:20]) or "none seen (edits by shell commands aren't seen)"
        lines.append(f"- «{o['name']}» ({'still working' if o['running'] else 'finished'}); files it edited: {files}")
    return ("NOTE FROM ai: another chat worked in this same project folder while the lead worked, so the changes above "
            "can include its edits. Changes to the files below are most likely that chat's, not the lead's: don't count "
            "them for or against the lead unless they break what the lead was asked to do.\n" + "\n".join(lines))


def _rel(path: str, folder: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(folder).resolve()))
    except (OSError, ValueError):
        return path


def describe(peer: dict, folder: Path) -> str:
    """One chat, as a job is told about it."""
    engine = {"chatgpt": "ChatGPT", "gemini": "Gemini"}.get(peer["engine"], "Claude")
    lines = [f"«{peer['name']}» ({engine}), started {time.strftime('%H:%M', time.localtime(peer['started']))}.",
             f"  Rohit asked it: {peer['task'][:300] or '(not known)'}"]
    if peer.get("what"):
        lines.append(f"  Doing now: {peer['what'][:160]}")
    if peer.get("touched"):
        lines.append("  Files it has edited: " + ", ".join(_rel(p, folder) for p in peer["touched"]))
    else:
        lines.append("  Files it has edited: none seen yet (edits by shell commands aren't seen)")
    return "\n".join(lines)


NONE_HERE = "No other chat is working in this project now."  # (turnnotes: before a list of chats elsewhere only)


def start_note(folder: Path, me: str, runs: Path | None = None) -> str:
    """Added to a job's instructions when it starts: the chats already working in its project, in full, and the ones
    working in other projects, a line each ("" for none)."""
    found, away = others(folder, me, runs), others(folder, me, runs, elsewhere=True)[:5]
    parts = []
    if found:
        parts.append("Right now, as you start, " + ("another chat is" if len(found) == 1 else f"{len(found)} other chats are")
                     + " working in this project:\n" + "\n".join(describe(p, folder) for p in found))
    if away:
        parts.append("Working now in other projects (message one with message_other_chat, naming it in `to`, only if "
                     "it needs to know something or you need something from it):\n"
                     + "\n".join(f"- «{p['name']}» in {p['project']}" + (f": {p['what'][:100]}" if p.get("what") else "")
                                  for p in away))
    return "\n\n".join(parts)


def joined_note(peer: dict, folder: Path, can_send: bool = True, owner: str = "Rohit", rules: bool = True) -> str:
    """Sent to a working job when another chat starts in its project, with the rules for sharing it the first time
    (a job alone at its start was told only SHORT_RULE)."""
    return (f"{JOINED_HEAD}: «{peer['name']}». It shares the files, builds and phone with you. This is not from {owner} "
            f"and needs no answer_rohit; carry on with your work, keeping out of its way."
            + (" Tell it with message_other_chat if you're in the middle of something it could break." if can_send else "")
            + ")\n" + describe(peer, folder)
            + ("\n\n" + (RULE if can_send else RULE_NO_TOOL).format(name=owner) if rules else ""))


def send(folder: Path, me: str, me_name: str, text: str, to: str | None = None, runs: Path | None = None,
         ack: bool = False, told: dict | None = None, wait: bool = False) -> tuple[bool, str]:
    """message_other_chat: (sent, what to tell the sender). `to` picks one chat by name when there are several. `ack`:
    it only acknowledges a message (the other chat isn't asked to reply). `told` gets who it reached (owed_acks).
    `wait`: the sender will stop and wait for the reply; ai starts it again when that chat messages it (wait_for)."""
    runs = runs or runs_dir()
    wait = bool(wait) and not ack
    mine = _read(runs / f"{me}.json")
    my_chat = (mine.get("chat") if isinstance(mine, dict) else None) or ""
    told = told if told is not None else {}
    text = " ".join(str(text or "").split())
    if not text:
        return False, "Write the message."
    if len(text) > MAX_LEN:
        return False, f"Keep it under {MAX_LEN} characters: one or two sentences."
    here_chats, away = others(folder, me, runs), others(folder, me, runs, elsewhere=True)
    label = lambda p: f"«{p['name']}» in {p['project']}"
    # a reply to a chat that stopped to wait for this one (wait_for) goes there, not nowhere (two real runs, 2026-11-22:
    # ChatGPT replied with no `to`, then with the waiting chat's old name, and both times was told nobody matched)
    import safefile
    waiters = [c for c, w in (safefile.read_json(wake_file(runs), {}).get("waits") or {}).items()
               if my_chat and w.get("on_chat") == my_chat and c not in {p.get("chat") for p in here_chats + away}]

    def to_waiter():
        name = chat_name({"chat": waiters[0]}, runs)
        save_for(waiters[0], [{"from": me_name, "from_key": me, "from_chat": my_chat, "text": text, "at": time.time(),
                               "from_project": Path(folder).name, **({"ack": True} if ack else {}),
                               **({"wake": True} if wait else {})}], runs)
        told.update(key="", name=name, at=time.time())
        if wait:
            wait_for(my_chat, waiters[0], "", name, runs)
        return True, (f"Saved for «{name}», which stopped to wait for you: " +
                      ("an acknowledgement doesn't wake it. Carry on." if ack else
                       "ai starts it again now with your message. Carry on."))
    if not to:
        if len(waiters) == 1 and not here_chats:
            return to_waiter()
        if waiters and here_chats:
            return False, ("More than one chat could get this: say which with `to`: " + ", ".join(
                [f"«{chat_name({'chat': c}, runs)}» (waiting for you)" for c in waiters] + [f"«{p['name']}»" for p in here_chats]))
    if to:  # by its name or its project, this project's chats first
        want = " ".join(str(to).split()).lower().strip("«»\"' ")
        cut = want.rstrip("…").rstrip(".").strip() if want.endswith(("…", "...")) else ""  # a name shown cut short
        pick = []
        for test in (lambda p: p["name"].lower() == want, lambda p: p["project"].lower() == want,
                     lambda p: want in p["name"].lower(), lambda p: want in p["project"].lower()):
            pick = [p for p in here_chats if test(p)] or [p for p in away if test(p)]
            if pick:
                break
        if not pick:  # not working now: kept for a chat that's waiting, read when Rohit next messages it
            idle = waiting_chats(me, runs)
            for test in (lambda p: p["name"].lower() == want, lambda p: want in p["name"].lower(),
                         lambda p: bool(cut) and p["name"].lower().startswith(cut),
                         lambda p: p["project"].lower() == want):
                hits = [p for p in idle if test(p)]
                if hits:
                    break
            if not hits and len(waiters) == 1 and _old_name(waiters[0], want, cut, runs):
                return to_waiter()  # its name from when it wrote (it was named since): the chat waiting for this one
            if len(hits) == 1:
                save_for(hits[0]["chat"], [{"from": me_name, "from_key": me, "from_chat": my_chat, "text": text,
                                            "at": time.time(), "from_project": Path(folder).name,
                                            **({"ack": True} if ack else {}), **({"wake": True} if wait else {})}], runs)
                told.update(key=hits[0].get("key"), name=hits[0]["name"], at=time.time())
                if wait and my_chat:
                    wait_for(my_chat, hits[0]["chat"], hits[0].get("key") or "", hits[0]["name"], runs)
                return True, (f"Saved for «{hits[0]['name']}» in {hits[0]['project']}: it isn't working now, so it "
                              f"reads this when Rohit next messages it." + (WAIT_SAID if wait and my_chat else " Carry on."))
            if len(hits) > 1:
                return False, "More than one waiting chat matches; say which by name: " + ", ".join(label(p) for p in hits[:8])
        if len(pick) != 1:
            every = here_chats + away
            return False, ("No chat working now matches that. " if not pick else "More than one matches. ") + \
                ("Say which: " + ", ".join(label(p) for p in every) if every else "No other chat is working now. Carry on.")
        found = pick
    elif len(here_chats) == 1:
        found = here_chats
    elif here_chats:
        return False, "More than one chat is working here; say which with `to`: " + ", ".join(f"«{p['name']}»" for p in here_chats)
    elif away:
        return False, ("No other chat is working in this project. To message a chat in another project, name it in "
                       "`to`: " + ", ".join(label(p) for p in away[:8]))
    else:
        return False, "No other chat is working now, so there's nobody to tell. Carry on."
    peer = found[0]
    cross = peer in away
    line = LINE + json.dumps({"from": me_name, "from_key": me, "from_chat": my_chat, "text": text, "at": time.time(),
                              **({"from_project": Path(folder).name} if cross else {}), **({"ack": True} if ack else {}),
                              **({"wake": True} if wait else {})})
    try:
        import safefile
        safefile.append_line(runs / f"{peer['key']}.inbox", line)
    except OSError as exc:
        return False, f"Couldn't deliver it: {exc}"
    told.update(key=peer["key"], name=peer["name"], at=time.time())
    if wait and my_chat and peer.get("chat"):
        wait_for(my_chat, peer["chat"], peer["key"], peer["name"], runs)
    return True, (f"Sent to «{peer['name']}»{' in ' + peer['project'] if cross else ''}. It reads it after its current "
                  f"step, if it's still working then; any reply comes to you as a note."
                  + (WAIT_SAID if wait and my_chat and peer.get("chat") else " Carry on."))


# ---------- saved for a chat that isn't working (Rohit, 2026-11-08: "message the skin one: now they can go ahead") ----
SAVED_DAYS = 3  # a waiting chat can be messaged if it was active this recently


def saved_file(chat_id: str, runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / "peer-saved" / f"{chat_id}.json"


def _old_name(chat: str, want: str, cut: str, runs: Path) -> bool:
    """`to` is this chat's earlier name: how its first message began (a chat is named after a while), cut or whole."""
    rec = _read(runs / "chats" / f"{chat}.json")
    first = " ".join(str((rec or {}).get("task") or "").split()).lower()
    return bool(first) and ((cut and first.startswith(cut)) or (len(want) >= 12 and first.startswith(want)))


def save_for(chat_id: str, msgs: list[dict], runs: Path | None = None) -> None:
    """Keep messages for a chat until its next run (it reads them then). Under the turns lock: two chats may save at once."""
    if not msgs or not chat_id:
        return
    runs = runs or runs_dir()
    f = saved_file(chat_id, runs)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        with _locked(runs):
            have = _read(f)
            have = have if isinstance(have, list) else []
            tmp = f.with_suffix(f".tmp{os.getpid()}")
            tmp.write_text(json.dumps((have + [{k: m.get(k) for k in ("from", "from_key", "from_chat", "from_project", "text",
                                                                      "at", "ack", "shared", "wake")}
                                                for m in msgs if m.get("text")])[-20:]))
            tmp.replace(f)
    except OSError:
        pass


def saved(chat_id: str, runs: Path | None = None) -> list[dict]:
    got = _read(saved_file(chat_id, runs)) if chat_id else None
    return got if isinstance(got, list) else []


def queued(saved_msgs: list[dict], folder: Path, can_send: bool = True) -> list[dict]:
    """Saved messages as a starting job's pending notes (passed on at its first step, like any other)."""
    here = Path(folder).name
    out = []
    for m in saved_msgs:
        m = {**m, "from_project": None if m.get("from_project") == here else m.get("from_project")}
        out.append({"note": message_note([m], can_send), "from": m.get("from"), "project": m.get("from_project"),
                    "text": m.get("text"), "at": m.get("at"), "from_key": m.get("from_key"), "ack": bool(m.get("ack")),
                    **({"shared": True} if m.get("shared") else {})})
    return out


# Messages left for a chat while it waited go in ahead of his next message, in the same turn (2026-11-09): passed on
# at the first step instead, they never reached a chat that answered him without taking a step ("where do things
# stand?"), and a note he chose to send waited a run more. The window splits them off again (split_lead).
LEAD_MARK = "(From ai: those were left for you while you waited, and are not from Rohit. His message follows.)"


def with_lead(task: str, saved_msgs: list[dict], folder: Path, can_send: bool = True) -> str:
    """His message with the messages left for the chat ahead of it."""
    if not saved_msgs:
        return task
    return "\n\n".join(q["note"] for q in queued(saved_msgs, folder, can_send)) + f"\n\n{LEAD_MARK}\n\n{task}"


def split_lead(text: str) -> tuple[str, str]:
    """(the messages left for it, his own message) of a turn that began with_lead; ("", text) for any other."""
    cut = text.find(f"\n\n{LEAD_MARK}\n\n") if text.startswith(PEER_HEAD) else -1
    if cut < 0:
        return "", text
    return text[:cut], text[cut + len(LEAD_MARK) + 4:]


def pending_entry(m: dict, can_send: bool = True) -> dict:
    """A message from another chat as a job holds it until it's passed on (and remembers it for owed_acks)."""
    return {"note": message_note([m], can_send), "from": m.get("from"), "project": m.get("from_project"),
            "text": m["text"], "at": time.time(), "from_key": m.get("from_key"), "from_chat": m.get("from_chat"),
            "ack": bool(m.get("ack")), **({"wake": True} if m.get("wake") else {}),
            **({"shared": True} if m.get("shared") else {})}


def owed_acks(got: list[dict], sent: list[dict]) -> list[dict]:
    """Messages passed on to this job that it never answered: no message_other_chat to their sender after they came
    (Rohit, 2026-11-08: a chat told "done, the phone is yours" said nothing back). Acknowledgements need none."""
    owed, seen = [], set()
    for g in got:
        # a note Rohit sent from a later chat (history.py) is answered to him, not to that chat, which has usually ended
        if not g.get("text") or g.get("ack") or g.get("shared"):
            continue
        name = " ".join(str(g.get("from") or "").split()).casefold()
        if any(((s.get("key") and s["key"] == g.get("from_key")) or (name and str(s.get("name") or "").casefold() == name))
               and (s.get("at") or 0) >= (g.get("at") or 0) - 1 for s in sent):
            continue
        if (name, g.get("text")) not in seen:
            seen.add((name, g.get("text")))
            owed.append(g)
    return owed


def given_note(got: list[dict]) -> str:
    """For the honesty check: the messages other chats sent this job (in its first message or between steps), which
    back what it says they told it. No tool shows them (a woken chat's "it replied that…" was flagged, 2026-11-22)."""
    lines = [f"- «{' '.join(str(g.get('from') or 'another chat').split())[:80]}»: {' '.join(str(g['text']).split())[:MAX_LEN]}"
             for g in got or [] if g.get("text")]
    return ("(Messages other chats sent the agent during this job, as ai passed them on; they back what it says those "
            "chats told it:)\n" + "\n".join(lines[-12:])) if lines else ""


def ack_note(owed: list[dict]) -> str:
    """ai's reminder before a job ends with messages from other chats it never answered (hidden in the window)."""
    lines = []
    for g in owed[:6]:
        name = " ".join(str(g.get("from") or "another chat").split())[:80]
        where = f" in {g['project']}" if g.get("project") else ""
        lines.append(f"- «{name}»{where} (to: \"{name}\"): {' '.join(str(g['text']).split())[:300]}")
    return ("(Before you finish, from ai: these messages from other chats have no reply from you yet. Acknowledge each "
            "now with message_other_chat, ack true, naming the chat in `to`: one line saying what you did or will do "
            "with it. If one can't be reached any more, skip it. Don't ask Rohit anything or change your answer to "
            "him; then end your turn.)\n" + "\n".join(lines))


def keep_unread(chat_id: str, pending: list[dict], runs: Path | None = None) -> None:
    """A job ending with messages it never passed on: kept for the chat's next run, not dropped."""
    # who it's from too: a reply kept here must still wake a chat that waits for it (the review, 2026-11-22)
    save_for(chat_id, [{"from": p.get("from"), "from_project": p.get("project"), "text": p.get("text"), "at": p.get("at"),
                        "from_key": p.get("from_key"), "from_chat": p.get("from_chat"),
                        **({"ack": True} if p.get("ack") else {}), **({"wake": True} if p.get("wake") else {}),
                        **({"shared": True} if p.get("shared") else {})}
                       for p in pending if p.get("text")], runs)


def take_saved(chat_id: str, runs: Path | None = None) -> list[dict]:
    """The messages kept for this chat, taken (its run has started and reads them now)."""
    if not chat_id:
        return []
    runs = runs or runs_dir()
    f = saved_file(chat_id, runs)
    try:
        with _locked(runs):
            got = _read(f)
            f.unlink(missing_ok=True)
    except OSError:
        return []
    return got if isinstance(got, list) else []


def waiting_chats(me: str, runs: Path | None = None) -> list[dict]:
    """Chats not working now that were active in the last SAVED_DAYS: the ones a message can be saved for."""
    runs = runs or runs_dir()
    working = {j.get("chat") for f in runs.glob("*.json") if "." not in f.stem
               for j in [_read(f)] if isinstance(j, dict) and j.get("status") == "running" and alive(j.get("pid"))}
    mine = _read(runs / f"{me}.json")
    mine = mine.get("chat") if isinstance(mine, dict) else None
    out = []
    for f in (runs / "chats").glob("*.json"):
        rec = _read(f)
        if not isinstance(rec, dict) or rec.get("kind") not in (None, "ai") or rec.get("archived"):
            continue
        if rec.get("id") in working or rec.get("id") == mine or bool(rec.get("test")) != testing():
            continue
        if time.time() - (rec.get("updated") or 0) > SAVED_DAYS * 86400:
            continue
        out.append({"chat": rec["id"], "name": chat_name({"chat": rec["id"], "task": rec.get("task")}, runs),
                    "project": Path(rec.get("folder") or "").name, "updated": rec.get("updated") or 0})
    return sorted(out, key=lambda c: -c["updated"])


# ---------- a chat that stopped to wait for another chat wakes when it replies (Rohit, 2026-11-22: "Should a stopped
# chat wake up by itself when the chat it's waiting on messages it?" "yes build it") ----------
WAIT_SAID = (" ai noted that you're waiting for its reply: when you stop now, ai starts you again by itself when it "
             "messages you (not for an acknowledgement). Tell Rohit in your answer that you're waiting for it.")
WAKE_HOURS = 12  # a wait no reply came for in this long is dropped
MAX_WAKES = 3  # wakes per chat in WAKE_WINDOW: two chats waiting on each other can't wake each other all day
WAKE_WINDOW = 6 * 3600
WAKE_NOTE = ("(From ai, not from Rohit: «{name}» replied to the message you stopped to wait for; its message is above. "
             "Carry on with what you were waiting to do, and tell Rohit in your answer what happened. If it hasn't "
             "done what you're waiting for yet (\"on it\"), message it again with wait_for_reply true and end your turn: "
             "ai wakes you again. If its reply doesn't let you go on, say so to him and stop.)")


def wake_file(runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / "peerwake.json"


def wait_for(waiter: str, on_chat: str, on_key: str, on_name: str, runs: Path | None = None) -> None:
    """The chat `waiter` waits for a reply from `on_chat`: woken when one is saved for it after it stops (due_wakes)."""
    import safefile

    def add(d):
        d.setdefault("waits", {})[waiter] = {"on_chat": on_chat, "on_key": on_key, "on_name": on_name, "since": time.time()}
    safefile.update_json(wake_file(runs), add)


def wake_clear(chat: str, runs: Path | None = None) -> None:
    """Drop the chat's wait: a new run of it began (his message, or the wake itself)."""
    import safefile
    if chat and chat in (safefile.read_json(wake_file(runs), {}).get("waits") or {}):
        def drop(d):
            (d.get("waits") or {}).pop(chat, None)
        safefile.update_json(wake_file(runs), drop)


def _from(m: dict, w: dict) -> bool:
    return bool((m.get("from_chat") and m.get("from_chat") == w.get("on_chat"))
                or (not m.get("from_chat") and w.get("on_key") and m.get("from_key") == w.get("on_key")))


def wake_done(chat: str, got: list[dict], runs: Path | None = None) -> None:
    """A run ends: if it already got the reply it waited for (not an acknowledgement), the wait is over."""
    import safefile
    w = (safefile.read_json(wake_file(runs), {}).get("waits") or {}).get(chat)
    if w and any(_from(g, w) and not g.get("ack") and (g.get("at") or 0) >= w.get("since", 0) - 1 for g in got or []):
        wake_clear(chat, runs)


def due_wakes(running: set, runs: Path | None = None, now: float | None = None) -> list[dict]:
    """The waits to act on now: the chat isn't running and a reply (not an acknowledgement) from the chat it waits on
    was saved for it since it began waiting. Old waits are dropped. [{chat, on_name, ...}]"""
    import safefile
    runs = runs or runs_dir()
    now = now or time.time()
    d = safefile.read_json(wake_file(runs), {})
    waits = d.get("waits") or {}
    stale = [c for c, w in waits.items() if now - (w.get("since") or 0) > WAKE_HOURS * 3600]
    if stale:
        def drop(x):
            for c in stale:
                (x.get("waits") or {}).pop(c, None)
        safefile.update_json(wake_file(runs), drop)
    out = []
    for chat, w in waits.items():
        if chat in stale or chat in running:
            continue
        if not any(_from(m, w) and m.get("text") and not m.get("ack") and (m.get("at") or 0) >= (w.get("since") or 0) - 1
                   for m in saved(chat, runs)):
            continue
        recent = [t for t in (d.get("woken") or {}).get(chat, []) if now - t < WAKE_WINDOW]
        if len(recent) >= MAX_WAKES:
            continue
        out.append({"chat": chat, **w})
    return out


def woke(chat: str, runs: Path | None = None) -> None:
    """Note a wake (MAX_WAKES) and end the wait."""
    import safefile
    now = time.time()

    def mark(d):
        (d.get("waits") or {}).pop(chat, None)
        woken = d.setdefault("woken", {})
        woken[chat] = [t for t in woken.get(chat, []) if now - t < WAKE_WINDOW] + [now]
    safefile.update_json(wake_file(runs), mark)


def is_line(line: str) -> bool:
    """A message from another chat, as it sits in an inbox: never one of Rohit's (ai.leftover_messages, webapp)."""
    return line.startswith(LINE)


def take(lines: list[str]) -> tuple[list[str], list[dict]]:
    """(the other inbox lines, the messages from other chats among them)."""
    rest, got, _ = take_all(lines)
    return rest, got


URGENT_LINE = LINE + json.dumps({"urgent": True})  # his ⚡ Make urgent on a waiting message from another chat (webapp)
URGENT_TAIL = ("\n\n(Rohit marked this message from the other chat urgent: it stopped your current step only so you would "
               "see it now. If that step is still needed, run it again; a step whose result says it was rejected was ai "
               "stopping it, not Rohit refusing it.)")


def take_all(lines: list[str]) -> tuple[list[str], list[dict], bool]:
    """(the other inbox lines, the messages from other chats among them, whether he made the waiting ones urgent)."""
    rest, got, urgent = [], [], False
    for line in lines:
        if line.startswith(LINE):
            try:
                msg = json.loads(line[len(LINE):])
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("urgent") and not msg.get("text"):
                urgent = True
            elif isinstance(msg, dict) and str(msg.get("text") or "").strip():
                got.append(msg)
            continue
        rest.append(line)
    return rest, got, urgent


def wait_file(key: str, runs: Path | None = None) -> Path:
    """runs/<key>.peerwait.json: messages from other chats this job has but hasn't passed on yet, for the window to show
    as waiting cards with ⚡ Make urgent (Rohit, 2026-11-08)."""
    return (runs or runs_dir()) / f"{key}.peerwait.json"


def write_waiting(key: str, pending: list[dict], runs: Path | None = None) -> None:
    f = wait_file(key, runs)
    msgs = [{"from": p.get("from"), "project": p.get("project"), "text": p.get("text"), "at": p.get("at")}
            for p in pending if p.get("text")]
    try:
        if not msgs:
            f.unlink(missing_ok=True)
            return
        tmp = f.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(msgs))
        tmp.replace(f)
    except OSError:
        pass


def read_at_end(state: dict, ended: str, already_ended: bool = False) -> bool:
    """Another chat's messages passed on during a step are read when that step ends, whatever kind of step it was
    (a command, an edit, asking the teammate...). True when they are read now: the caller rewrites the waiting cards.
    already_ended: the step had ended before the messages were marked as passed on in it (a race), so the next step's
    end counts. Before 2026-11-11 a ChatGPT chat cleared them only after a command, so a message passed on while it
    asked its teammate kept its "Waiting" card for the rest of the run (Double-tap lock OPPO flash, step 136)."""
    step = state.get("unread_step")
    if step is None or not (step == ended or already_ended):
        return False
    state["unread"], state["unread_step"] = [], None
    return True


def waiting(key: str, runs: Path | None = None) -> list[dict]:
    got = _read(wait_file(key, runs))
    return got if isinstance(got, list) else []


def message_note(msgs: list[dict], can_send: bool = True) -> str:
    """What the job receives for messages from another chat."""
    parts = []
    for m in msgs:
        name = " ".join(str(m.get("from") or "another chat").split())[:80]
        if m.get("shared"):  # a later chat's note about this chat's earlier work, sent by Rohit's tap (history.py)
            parts.append(f"{PEER_HEAD}{name}», a later chat in this project, about your earlier work here. Rohit read "
                         f"it and chose to send it to you. It is not from Rohit and needs no answer_rohit; take it into "
                         f"account in what you do next, check it against the code, and if it changes something you told "
                         f"him, say so in your answer.)\n" + str(m["text"])[:1200])
            continue
        project = " ".join(str(m.get("from_project") or "").split())[:60]
        where = (f"a chat working in another project ({project}) right now" if project else
                 "the other chat working in this project right now")
        to = f" (to: \"{project}\")" if project else ""
        # close the loop (Rohit, 2026-11-08): a chat that did what the other asked never told it, nor him, until asked
        if m.get("ack"):  # only acknowledging one of yours: nothing to answer, or the two would never stop
            parts.append(f"{PEER_HEAD}{name}», {where}. It acknowledges your message: don't reply to it.)\n"
                         + str(m["text"])[:MAX_LEN])
            continue
        # acknowledge, and close the loop (Rohit, 2026-11-08: a chat told "done, the phone is yours" said nothing back)
        reply = (f" Acknowledge it once with message_other_chat{to}, ack true: one line saying what you'll do with it. "
                 f"If it asks you for something, tell it again once you've done it or decided not to, and say so to Rohit "
                 f"in your answer; if it can't be reached, tell Rohit. Don't argue.")
        waits = (f" It has stopped, or will, to wait for your reply: when you're done with what it waits for, tell it "
                 f"with message_other_chat (to: \"{name}\", not ack), and ai starts it again." if m.get("wake") else "")
        parts.append(f"{PEER_HEAD}{name}», {where}. It is not from Rohit and needs no answer_rohit."
                     + (reply if can_send else "") + waits + ")\n" + str(m["text"])[:MAX_LEN])
    return "\n\n".join(parts)


# ---------- taking turns: devices and Gradle ----------
NOT_DEVICE = {"devices", "connect", "disconnect", "mdns", "version", "start-server", "kill-server", "pair", "help",
              "reconnect", "keygen", "forward", "reverse"}
# a Gradle task that puts something on a device (installDebug, :app:installFreeRelease, connectedAndroidTest...);
# installDist (the application plugin) builds a folder on the Mac
GRADLE_DEVICE = re.compile(r"(?i)^(?::?[\w-]+:)*(install(?!dist\b)\w*|connected\w*|uninstall\w*)$")
WRAPPERS = {"timeout", "gtimeout", "env", "nohup", "nice", "time", "sudo", "xargs", "caffeinate", "stdbuf", "exec",
            "command", "builtin"}
WRAPPER_VALUE = {"-s", "-k", "-n", "-I", "-P", "-L", "-u", "--signal", "--kill-after"}
SHELL_C = {"sh", "bash", "zsh", "dash"}
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "}", "(", ")"}  # `for x in ...; do adb ...; done`
SCRIPTS = (".sh", ".bash", ".zsh")
EMULATOR = re.compile(r"^(emulator-\d+|localhost:\d+|127\.0\.0\.1:\d+)$")
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")  # (not a <<< here-string)
# Gradle tasks that build nothing (a bare ./gradlew runs "help"; --stop, --version and the like name no task at all)
GRADLE_LIGHT_TASKS = {"tasks", "help", "projects", "properties", "dependencies", "dependencyInsight", "wrapper",
                      "buildEnvironment", "javaToolchains",
                      "outgoingVariants", "resolvableConfigurations"}
# Gradle options followed by a value, which is not a task
GRADLE_VALUE = {"--tests", "--task", "--configuration", "--dependency", "--gradle-version", "--distribution-type", "-p", "--project-dir", "-x", "--exclude-task", "-P", "-D", "--init-script", "-I", "--console",
                "--warning-mode", "--max-workers", "-g", "--gradle-user-home", "--project-cache-dir", "-c",
                "--settings-file", "-b", "--build-file", "--priority", "--include-build", "-M", "--write-verification-metadata"}
# xcodebuild's actions that build or test; with none, it builds the default target unless an option below only prints,
# downloads or exports something
XCODE_ACTIONS = {"build", "test", "test-without-building", "build-for-testing", "archive", "analyze", "install",
                 "installsrc", "docbuild"}
XCODE_LIGHT = re.compile(r"^-(list|version|help|h|usage|license|checkFirstLaunchStatus|runFirstLaunch|find\S*|showsdks|"
                         r"showBuildSettings|showBuildSettingsForIndex|showdestinations|showTestPlans|showComponent|"
                         r"exportArchive|exportLocalizations|importLocalizations|exportNotarizedApp|downloadPlatform|"
                         r"downloadAllPlatforms|downloadComponent|importPlatform|deleteComponent|resolvePackageDependencies|"
                         r"create-xcframework)$")


def heavy_xcode(args: list[str]) -> bool:
    """An xcodebuild call that builds or tests (heavy), not one that only prints, downloads or cleans (-list, -showsdks,
    -resolvePackageDependencies, clean). A build or test action is heavy whatever else it has (-showBuildTimingSummary)."""
    if any(a in XCODE_ACTIONS for a in args):
        return True
    return not any(XCODE_LIGHT.match(a) for a in args) and "clean" not in args


def gradle_tasks(args: list[str]) -> list[str]:
    """The tasks a Gradle command line names (its options and their values left out)."""
    tasks, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a in GRADLE_VALUE:
            skip = True
            continue
        if not a.startswith("-"):
            tasks.append(a)
    return tasks


def heavy_gradle(args: list[str]) -> bool:
    """A Gradle call that builds (heavy): any task but the ones that only print (tasks, help, dependencies...)."""
    return any(t.rsplit(":", 1)[-1] not in GRADLE_LIGHT_TASKS for t in gradle_tasks(args))


def default_serial() -> str:
    """The device a command means when it names none: Rohit's phone (settings "phone"), else whatever adb picks."""
    try:
        import settings
        return str(settings.load().get("phone") or "default")
    except Exception:
        return "default"


def _unwrap(words: list[str], env: dict) -> list[str]:
    """The command itself: without VAR=x before it (kept in env) and wrappers such as timeout 60, env, nohup, xargs -n1."""
    words = [w.lstrip("(`").removeprefix("$(") if k == 0 else w for k, w in enumerate(words)]  # (adb ...), $(adb ...)
    i = 0
    while i < len(words):
        w = words[i]
        if w in KEYWORDS or not w:
            i += 1
            words[i:i + 1] = [words[i].lstrip("(`").removeprefix("$(")] if i < len(words) else []
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            k, v = w.split("=", 1)
            env[k] = v
            i += 1
            continue
        name = Path(w).name
        if name not in WRAPPERS:
            break
        if name == "command" and i + 1 < len(words) and words[i + 1] in ("-v", "-V"):
            return []  # command -v gradle: asks where it is, runs nothing
        i += 1
        while i < len(words):
            arg = words[i]
            if arg in WRAPPER_VALUE and i + 1 < len(words):
                i += 2
            elif arg.startswith("-") or (name in ("timeout", "gtimeout") and re.match(r"^\d", arg)):
                i += 1
            elif name == "env" and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", arg):
                k, v = arg.split("=", 1)
                env[k] = v
                i += 1
            else:
                break
    return words[i:]


def _gradle_root(start: Path) -> Path:
    for d in [start, *start.parents]:
        if (d / "gradlew").exists() or (d / "settings.gradle").exists() or (d / "settings.gradle.kts").exists():
            return d
    return start


def needs(command: str, folder: Path, _depth: int = 0) -> list[str]:
    """The turns a shell command needs: "device:<serial>" (adb to a real device, or a Gradle install or device test;
    the serial from -s or ANDROID_SERIAL, else Rohit's phone), "gradle:<project>" (any Gradle build there) and HEAVY
    (heavy Mac work: any Gradle build, an Xcode build or simulator test). Emulators need none. [] for none."""
    import blocks
    want: list[str] = []

    def add(r):
        if r not in want:
            want.append(r)
    segments = []
    ends = None  # inside a here-document's text (cat > run.sh <<'E' … E): words written to a file or fed to python,
    for line in command.replace("\\\n", " ").splitlines():  # not commands this step runs (the review 2026-12-02:
        if ends is not None:                                    # writing a script that names xcodebuild took a slot)
            if line.strip() == ends:
                ends = None
            continue
        doc = HEREDOC.search(line)
        if doc and not re.match(r"\s*(?:\S*/)?(?:ba|z|da)?sh(?:\s+-[A-Za-z]+)*\s*(?:<<|$)", line):  # bash <<E runs it
            ends = doc.group(2)
        if line.strip().startswith("#"):
            continue
        try:
            segments += blocks._segments(line)
        except Exception:
            segments.append(line.split())
    cwd = Path(folder)
    exported: dict = {}
    shell_vars: dict = {}
    for words in segments:
        env = dict(exported)
        words = _unwrap(list(words), env)
        if not words:
            exported.update({k: v for k, v in env.items() if k == "ANDROID_SERIAL"})  # a bare VAR=x
            shell_vars.update(env)  # D=100.64.0.10:5555; adb -s $D … (2026-11-18: read as the device "$D")
            continue
        cmd = Path(words[0]).name
        if cmd == "export":
            for w in words[1:]:
                if w.startswith("ANDROID_SERIAL="):
                    exported["ANDROID_SERIAL"] = w.split("=", 1)[1]
            continue
        if cmd == "cd" and len(words) > 1:
            target = Path(os.path.expanduser(words[1]))
            cwd = target if target.is_absolute() else cwd / target
            continue
        if cmd == "arch" and len(words) > 1:  # arch -arm64 xcodebuild …
            k = 1
            while k < len(words) and words[k].startswith("-"):
                k += 2 if words[k] in ("-arch", "-e", "-d") else 1
            if k < len(words):
                words = words[k:]
                cmd = Path(words[0]).name
        if cmd == "xcrun" and len(words) > 1:  # xcrun [-sdk iphonesimulator] xcodebuild …
            k = 1
            while k < len(words) and words[k].startswith("-"):
                k += 2 if words[k] in ("-sdk", "--sdk", "-toolchain", "--toolchain") else 1
            if any(w in ("-f", "-find", "--find") or w.startswith("--show") for w in words[1:k]):
                continue  # xcrun -f xcodebuild: prints where it is
            if k < len(words) and Path(words[k]).name == "xcodebuild":
                words = words[k:]
                cmd = "xcodebuild"
        if cmd in SHELL_C and _depth < 3:
            flag_c = None  # -c, -lc, -ic: only among the shell's own options, before a script and its arguments
            k = 1  # (bash build.sh -scheme A: -scheme is the script's, the second reviews 2026-12-02)
            while k < len(words):
                w = words[k]
                if not w.startswith(("-", "+")) or w in ("--", "-", "+"):
                    break
                if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w):
                    flag_c = w
                    break
                # an option that takes the next word (-o pipefail, -euo pipefail, -O extglob, --rcfile x): skipped
                k += 2 if (w in ("--rcfile", "--init-file") or re.fullmatch(r"[-+][A-Za-z]*[oO]", w)) else 1
            if flag_c:
                k = words.index(flag_c)
                if k + 1 < len(words):
                    for r in needs(words[k + 1], cwd, _depth + 1):
                        add(r)
                continue
            if len(words) > 1 and Path(words[1]).name.startswith("gradlew"):
                words = words[1:]  # sh ./gradlew ...
                cmd = Path(words[0]).name
            elif len(words) > 1 and not words[1].startswith("-"):
                words = words[1:]  # sh ./scripts/deploy.sh: what the script runs, below
                cmd = Path(words[0]).name
        if _depth < 3 and (cmd.endswith(SCRIPTS)
                           or ("/" in words[0] and cmd not in ("adb", "gradlew", "gradle", "xcodebuild"))):
            script = Path(os.path.expanduser(words[0]))
            script = script if script.is_absolute() else cwd / script
            try:  # a project script that calls adb or Gradle needs those turns too (review, 2026-11-08)
                if script.is_file() and script.stat().st_size < 200_000:
                    text = script.read_text(errors="replace")
                    if "adb" in text or "gradle" in text or "xcodebuild" in text:
                        for r in needs(text, script.parent if "gradlew" not in text else cwd, _depth + 1):
                            add(r)
            except OSError:
                pass
            continue
        if cmd == "adb":
            rest = words[1:]
            serial = env.get("ANDROID_SERIAL")
            emulator = False
            while rest and rest[0].startswith("-"):  # adb's own options: -s SERIAL, -t ID, -d, -e, -H host, -P port
                flag = rest.pop(0)
                if flag in ("-s", "-t", "-H", "-P", "-L") and rest:
                    value = rest.pop(0)
                    if flag == "-s":
                        serial = value
                elif flag == "-e":
                    emulator = True
            if serial and "$" in serial:  # a shell variable: its value from earlier in the command, else his phone
                name = re.sub(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$", r"\1", serial)
                serial = {**shell_vars, **env}.get(name) or (exported.get(name) if name == "ANDROID_SERIAL" else None)
            sub = rest[0] if rest else ""
            if not sub or sub in NOT_DEVICE or emulator or (serial and EMULATOR.match(serial)):
                continue
            add("device:" + (serial or default_serial()))
        elif cmd in ("gradlew", "gradle", "gradlew.bat"):
            script = Path(os.path.expanduser(words[0]))
            if "/" in words[0]:
                root = (script if script.is_absolute() else cwd / script).parent
            else:
                root = _gradle_root(cwd)
            args = words[1:]
            for k, a in enumerate(args):
                if a in ("-p", "--project-dir") and k + 1 < len(args):
                    p = Path(os.path.expanduser(args[k + 1]))
                    root = p if p.is_absolute() else root / p
            try:
                root = root.resolve()
            except OSError:
                pass
            add("gradle:" + str(root))
            if heavy_gradle(args):
                add(HEAVY)
            tasks = gradle_tasks(args)
            serial = env.get("ANDROID_SERIAL")
            if any(GRADLE_DEVICE.match(t) for t in tasks) and not (serial and EMULATOR.match(serial)):
                add("device:" + (serial or default_serial()))
        elif cmd == "xcodebuild" and heavy_xcode(words[1:]):
            add(HEAVY)
    return want


# ---------- the phone ledger: what each chat installed on each device (Rohit, 2026-11-08) ----------
INSTALL = re.compile(r"(?i)\badb\b[^|;&]*\binstall(-multiple)?\b|\bgradlew?\b[^|;&]*\b(:?[\w-]+:)*install(?!dist\b)\w*")
APK = re.compile(r"[\w./@~+-]+\.apk\b")


def ledger_file(runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / "devices.json"


def note_install(command: str, folder: Path, me: str, name: str, project: str, in_copy: bool = False,
                 runs: Path | None = None) -> list[str]:
    """A step that installed something has ended without an error: who put what on which device, for every later job
    to see (a chat tested "the other agent's test build" without knowing whose it was, 2026-11-08). The devices noted."""
    if not INSTALL.search(command or ""):
        return []
    devices = [r[len("device:"):] for r in needs(command, folder) if r.startswith("device:")]
    if not devices:
        return []
    runs = runs or runs_dir()
    apk = (APK.search(command) or [None])[0] if APK.search(command) else None
    entry = {"chat": name, "key": me, "project": project, "copy": in_copy, "command": " ".join(command.split())[:200],
             "apk": Path(apk).name if apk else None, "at": time.time()}
    try:
        with _locked(runs):
            led = _read(ledger_file(runs))
            led = led if isinstance(led, dict) else {}
            for d in devices:
                led[d] = entry
            tmp = ledger_file(runs).with_suffix(f".tmp{os.getpid()}")
            tmp.write_text(json.dumps(led, indent=1))
            tmp.replace(ledger_file(runs))
    except OSError:
        pass
    return devices


def device_note(serial: str, runs: Path | None = None) -> str:
    """What was last installed on a device, for a job that uses it ("" when nothing is known)."""
    led = _read(ledger_file(runs))
    e = (led or {}).get(serial) if isinstance(led, dict) else None
    if not isinstance(e, dict):
        return ""
    when = time.strftime("%H:%M" if time.time() - (e.get("at") or 0) < 86400 else "%b %d %H:%M", time.localtime(e.get("at") or 0))
    what = e.get("apk") or e.get("command") or "an app"
    return (f"Last install on the device {serial}: {what}, at {when}, by «{e.get('chat') or 'a chat'}» in "
            f"{e.get('project') or 'a project'}{' (from its own copy of the project)' if e.get('copy') else ''}. "
            f"If you test on it, make sure that's the build you mean to test, or install yours first.")


def _lock_path(runs: Path) -> Path:
    return runs / "turns.lock"


def _table_path(runs: Path) -> Path:
    return runs / "turns.json"


class _locked:
    def __init__(self, runs: Path):
        self.runs = runs

    def __enter__(self):
        self.runs.mkdir(parents=True, exist_ok=True)
        self.fh = open(_lock_path(self.runs), "a")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        t = _read(_table_path(self.runs))
        self.table = t if isinstance(t, dict) else {}
        self.changed = False
        return self

    def save(self):
        self.changed = True

    def __exit__(self, *exc):
        try:
            if self.changed:
                tmp = _table_path(self.runs).with_suffix(f".tmp{os.getpid()}")
                tmp.write_text(json.dumps(self.table, indent=1))
                tmp.replace(_table_path(self.runs))
        finally:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()


HANDOVER = float(os.environ.get("AI_TURN_HANDOVER") or 60)  # a waiter this long takes a device between the owner's steps


def _waited(table: dict, resource: str, owner: str, now: float) -> bool:
    """Someone other than the owner has waited HANDOVER for this turn (and is still waiting)."""
    for key, w in ((table.get("_waiters") or {}).get(resource) or {}).items():
        if key != owner and now - (w.get("seen") or 0) < 10 and now - (w.get("since") or now) >= HANDOVER:
            return True
    return False


_BOOT: list = []


def boot_time() -> float:
    """When the Mac (or Linux box) last started, 0 if unknown: a turn taken before it belongs to a job that's gone, even
    when a new process has been given its old pid (pids start again low after a restart: the xhigh review 2026-12-02)."""
    if not _BOOT:
        t = 0.0
        try:
            if sys.platform == "darwin":
                import subprocess
                out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
                m = re.search(r"sec\s*=\s*(\d+)", out)
                t = float(m.group(1)) if m else 0.0
            else:
                for line in Path("/proc/stat").read_text().splitlines():
                    if line.startswith("btime "):
                        t = float(line.split()[1])
        except Exception:  # noqa: BLE001
            t = 0.0
        _BOOT.append(t)
    return _BOOT[0]


def _gone(entry: dict, now: float) -> bool:
    """This turn's job is gone: its pid dead, its time up, or taken before the Mac last started."""
    return not alive(entry.get("pid")) or (entry.get("until") or 0) < now \
        or (entry.get("since") or now) < boot_time() - 300  # (a margin: a clock step moves the boot time a little)


def _free(entry: dict | None, me: str, now: float, table: dict | None = None, resource: str = "") -> bool:
    if not entry or _gone(entry, now):
        return True
    idle = not entry.get("steps")  # between its steps: only its few minutes' hold keeps it
    if entry.get("owner") == me:
        # its own turn never blocks it, except that a device it isn't using passes to a chat that has waited a
        # minute: a chat stepping through phone tests kept the phone for its whole job (review, 2026-11-08)
        return not (idle and resource.startswith("device:") and _waited(table or {}, resource, me, now))
    return idle and resource.startswith("device:") and _waited(table or {}, resource, entry.get("owner"), now) \
        and me in ((table or {}).get("_waiters") or {}).get(resource, {})


def holder(resource: str, me: str, runs: Path | None = None) -> dict | None:
    """Who has this turn now (not me), or None."""
    runs = runs or runs_dir()
    t = _read(_table_path(runs))
    t = t if isinstance(t, dict) else {}
    entry = t.get(resource)
    return None if _free(entry, me, time.time(), t, resource) else entry


def try_take(resources: list[str], me: str, name: str, project: str, step: str, runs: Path | None = None,
             pid: int | None = None) -> dict | None:
    """Take every one of these turns at once, or none: None when taken, else the entry holding one of them. All at
    once, so two chats each wanting the phone and a build can't each hold one and wait for the other."""
    runs = runs or runs_dir()
    now = time.time()
    with _locked(runs) as lk:
        waiters = lk.table.setdefault("_waiters", {})
        if HEAVY in resources:
            slot, busy = _heavy_slot(lk.table, me, step, now)
            if busy is not None:
                if not busy.get("own"):  # waiting for a slot: a heavy waiter only. Not for the device it wants too: it
                    # can't take the device until it has a slot, and as a device waiter it locked the phone's idle owner
                    # out of its own phone (the second reviews 2026-12-02)
                    mine = waiters.setdefault(HEAVY, {}).get(me) or {"since": now}
                    waiters[HEAVY][me] = {"since": mine["since"], "seen": now}
                    for w in list(waiters):
                        waiters[w] = {k: v for k, v in waiters[w].items() if now - (v.get("seen") or 0) < 30}
                    lk.save()
                return busy
            resources = [slot if r == HEAVY else r for r in resources]
        for r in resources:
            entry = lk.table.get(r)
            if not r.startswith("heavy:") and not _free(entry, me, now, lk.table, r):  # (the heavy slot: chosen above)
                if (waiters.get(HEAVY) or {}).get(me):  # a slot was free for it, but the phone or a build isn't: it keeps
                    waiters[HEAVY][me]["seen"] = now - 11  # its place in the slot queue, not counted as ahead meanwhile
                for w in [x for x in resources if not x.startswith("heavy:")]:  # waiting: seen, so the owner hands a
                    # device over after HANDOVER. Not as a heavy waiter: a slot is free for it, and a heavy waiter
                    # goes first when a slot frees (it would hold up chats that only wait for a slot)
                    mine = waiters.setdefault(w, {}).get(me) or {"since": now}
                    waiters[w][me] = {"since": mine["since"], "seen": now}
                for w in list(waiters):  # waiters gone quiet (gave up, ended) are dropped
                    waiters[w] = {k: v for k, v in waiters[w].items() if now - (v.get("seen") or 0) < 30}
                lk.save()
                return {**entry, "resource": r}
        for r in resources + ([HEAVY] if any(x.startswith("heavy:") for x in resources) else []):
            (waiters.get(r) or {}).pop(me, None)  # (its place in the slot queue only when this step took a slot)
        for r in resources:
            cur = lk.table.get(r)
            # already this chat's, and its job still here: a dead job of the same lane leaves its steps to nobody (they
            # never end: the slot stayed held and every heavy step after it was refused, the xhigh review 2026-12-02)
            mine = cur if isinstance(cur, dict) and cur.get("owner") == me and not _gone(cur, now) else None
            # held while the step runs (a long install or device test must not lose the phone part way: review,
            # 2026-11-08); GRADLE_HOLD only frees a step whose end never came. The phone's few minutes after it
            # start when the step ends (step_done).
            lk.table[r] = {"owner": me, "pid": pid or os.getpid(), "name": name, "project": project, "step": step,
                           "since": (mine or {}).get("since") or now,
                           "until": now + (HEAVY_HOLD if r.startswith("heavy:") else GRADLE_HOLD),
                           "steps": sorted(set((mine or {}).get("steps", [])) | {step}),
                           "began": {**{k: v for k, v in ((mine or {}).get("began") or {}).items()
                                        if k in (mine or {}).get("steps", [])}, step: now}}
        lk.save()
    return None


def _heavy_slot(table: dict, me: str, step: str, now: float) -> tuple[str, dict | None]:
    """The heavy slot this step can take ("heavy:<n>", None), or ("", the entry it must wait for). A chat's second heavy
    step while its first still runs (a background simulator suite, then a build) is refused at once, marked "own":
    one per chat, and waiting on itself would only hold the chat up for the whole wait. A freed slot goes to the chats
    that have waited longest, not to whichever asks first (the xhigh review 2026-12-02)."""
    slots = [f"heavy:{n}" for n in range(1, HEAVY_SLOTS + 1)]
    for r, entry in table.items():  # its own slot: even one past HEAVY_SLOTS, after the setting went down
        if r.startswith("heavy:") and r != HEAVY and isinstance(entry, dict) and entry.get("owner") == me \
                and not _free_heavy(entry, now):
            if step not in entry["steps"]:
                return "", {**entry, "resource": r, "own": True}
            return r, None
    held = [{**table[r], "resource": r} for r in slots if not _free_heavy(table.get(r), now)]
    free = [r for r in slots if _free_heavy(table.get(r), now)]
    queue = ((table.get("_waiters") or {}).get(HEAVY) or {})
    mine = (queue.get(me) or {}).get("since", now)
    ahead = [k for k, w in queue.items() if k != me and isinstance(w, dict) and now - (w.get("seen") or 0) < 10
             and (w.get("since") or now) < mine]
    if len(free) > len(ahead):
        return free[0], None
    if held:
        return "", min(held, key=lambda e: e.get("since") or now)
    return "", {"resource": free[0] if free else slots[0], "queued": True, "since": now}


def _free_heavy(entry: dict | None, now: float) -> bool:
    return not isinstance(entry, dict) or _gone(entry, now) or not entry.get("steps")


def step_done(me: str, step: str, runs: Path | None = None) -> None:
    """A step that took turns has ended: a build's turn ends now; the phone stays with this chat for PHONE_HOLD more."""
    runs = runs or runs_dir()
    now = time.time()
    with _locked(runs) as lk:
        for r, entry in list(lk.table.items()):
            if r.startswith("_") or not isinstance(entry, dict):
                continue
            if entry.get("owner") != me or step not in entry.get("steps", []):  # only the turns this step took: a
                continue                                                      # build never keeps the phone (review)
            steps = [s for s in entry.get("steps", []) if s != step]
            if r.startswith("device:"):
                try:  # when this ai job used the device: its touches then aren't his (handsoff.py)
                    import handsoff
                    if handsoff.window_wanted(step):  # a script's presses were noted one by one (bin/adb)
                        handsoff.note_step(runs, r[7:], float((entry.get("began") or {}).get(step) or now - 1), now)
                except Exception:  # noqa: BLE001
                    pass
                entry["began"] = {k: v for k, v in (entry.get("began") or {}).items() if k != step}
                entry.update(steps=steps, until=now + PHONE_HOLD if not steps else entry.get("until", now + GRADLE_HOLD))
                if not steps and _waited(lk.table, r, me, now):
                    del lk.table[r]  # someone has waited: theirs now, no hold
            elif steps:
                entry["steps"] = steps
            else:
                del lk.table[r]
            lk.save()


def leave_queue(me: str, runs: Path | None = None) -> None:
    """A step stopped waiting for a heavy slot (turned down, or stopped): its place in the slot queue goes at once, or
    it counted as ahead of the others for 10 s more while a slot sat free."""
    runs = runs or runs_dir()
    try:
        with _locked(runs) as lk:
            if ((lk.table.get("_waiters") or {}).get(HEAVY) or {}).pop(me, None) is not None:
                lk.save()
    except OSError:
        pass


def release_all(me: str, runs: Path | None = None, pid: int | None = None) -> None:
    """The job ended: every turn it had is free. With pid, only that agent's (an old job's late clean-up never frees
    the turns of the next job in the same lane: review, 2026-11-08)."""
    runs = runs or runs_dir()
    try:
        with _locked(runs) as lk:
            for r in [r for r, e in lk.table.items() if not r.startswith("_") and isinstance(e, dict)
                      and e.get("owner") == me and (pid is None or e.get("pid") == pid)]:
                del lk.table[r]
                lk.save()
            for w in (lk.table.get("_waiters") or {}).values():
                if w.pop(me, None) is not None:
                    lk.save()
    except OSError:
        pass


def refused(entry: dict, can_send: bool, same_project: bool) -> str:
    """Why a step that waited for its turn was turned down, for the job."""
    since = max(0, time.time() - (entry.get("since") or time.time()))
    resource = str(entry.get("resource") or "")
    if entry.get("own"):  # its own heavy step still runs: refused at once, no wait
        return (f"Not run: this chat already has heavy Mac work running (a Gradle build, an Xcode build or simulator "
                f"tests, for {int(since // 60)} min). ai runs one heavy step per chat at a time, and {HEAVY_SLOTS} "
                f"across all chats, so the Mac stays usable for the others. Wait for that step to end (you're told "
                f"when a background step ends), then run this; or stop it first if it is no longer needed.")
    if entry.get("queued"):  # a slot was free, but chats that had waited longer went first
        return (f"Not run: other chats were waiting for a heavy-work turn before this step, and ai lets {HEAVY_SLOTS} "
                f"chat{'s' if HEAVY_SLOTS > 1 else ''} run heavy work at a time. Do other work and try it again later.")
    what = what_of([resource or "device:" + default_serial()])
    hold = (f"it keeps it until {int(PHONE_HOLD // 60) or 1} minutes after its last step on it, or until it finishes"
            if resource.startswith("device:") else "its heavy step is still running" if resource.startswith("heavy:")
            else "its build is still running")
    share = (f"ai lets {HEAVY_SLOTS} chat{'s' if HEAVY_SLOTS > 1 else ''} run heavy work at a time"
             if resource.startswith("heavy:") else f"ai gives {what} to one chat at a time")
    waited = f"{int(WAIT_MAX // 60)} minutes" if WAIT_MAX >= 120 else f"{int(WAIT_MAX)} seconds"
    return (f"Not run: another chat, «{entry.get('name') or 'another chat'}»"
            f"{' in ' + entry['project'] if entry.get('project') and not same_project else ''}, has {what} "
            f"(for {int(since // 60)} min; {hold}). {share}, and this step waited "
            f"{waited}. Do other work and try it again later"
            + (", or ask it with message_other_chat when it will be done"
               + ("" if same_project else f" (to: \"{entry.get('project')}\")") + "." if can_send else "."))


def what_of(resources: list[str]) -> str:
    if resources and all(r.startswith("heavy:") for r in resources):
        return f"a heavy-work turn (Gradle builds, Xcode builds and simulator tests: {HEAVY_SLOTS} at a time on the Mac)"
    dev = [r for r in resources if r.startswith("device:")]
    build = any(r.startswith("gradle:") for r in resources)
    name = "the phone" if dev and dev[0] == "device:" + default_serial() else f"the device {dev[0][7:]}" if dev else ""
    return f"{name} and the build" if dev and build else name if dev else "Gradle (a build in this project)"


async def take_turn(resources: list[str], me: str, name: str, project: str, step: str, on_wait=None,
                    wait_max: float | None = None, runs: Path | None = None, pid: int | None = None,
                    cancelled=None) -> dict | None:
    """Wait for these turns and take them: None once taken, else the entry still holding one after wait_max (the step
    is turned down then), or {"cancelled": True} if cancelled() says the step was stopped meanwhile. on_wait(text) is
    called while it waits, to show what it's waiting for."""
    wait_max = WAIT_MAX if wait_max is None else wait_max
    began = time.time()
    told = None
    while True:
        if cancelled and cancelled():
            await asyncio.to_thread(leave_queue, me, runs)
            return {"cancelled": True}
        busy = await asyncio.to_thread(try_take, resources, me, name, project, step, runs, pid)
        if busy is None:
            return None
        if busy.get("own") or time.time() - began >= wait_max:  # its own heavy step: no wait (see _heavy_slot)
            await asyncio.to_thread(leave_queue, me, runs)  # gave up: holds nobody's slot up (the third reviews)
            return busy
        if on_wait:
            text = ("Waiting for a heavy-work turn: chats that asked earlier go first…" if busy.get("queued") else
                    f"Waiting for «{busy.get('name') or 'another chat'}» to finish with {what_of([busy['resource']])}…")
            if text != told:
                told = text
                try:
                    on_wait(text)
                except Exception:
                    pass
        await asyncio.sleep(2)
