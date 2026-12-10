"""Chats: every conversation is its own entry, as in Claude's apps.

A chat is one conversation in one project: its first job starts it fresh, follow-ups carry it on. ai keeps a small
record per chat in runs/chats/<id>.json (project, conversation id, name, last job, seen, pinned). The words themselves
live where the Claude Agent SDK saves every conversation, ~/.claude/projects/<folder>/<conversation id>.jsonl, which is
also where the Claude app keeps its chats: so a chat's whole history can be shown, any chat can be carried on, and the
Claude app's chats are listed too (carried on in ai as a copy, so the original is never touched).

A project still runs one job at a time (its log, steering inbox and job file are per project)."""

import json
import os
import re
import time
import uuid
from pathlib import Path

import gdocs
import gwork
import ledger
import history
import loops
import peers

CLAUDE_PROJECTS = Path.home() / ".claude" / "projects"
# ChatGPT chats (codex_agent.py): Codex keeps its own copy in ~/.codex; ai writes each one out here in Claude Code's
# format, so everything below reads it like a Claude chat. Kept apart from ~/.claude so Claude's apps never list them.
CODEX_CHATS = Path.home() / ".config" / "claude-agent" / "runs" / "codex-chats"
APP_DAYS = 7          # Claude app chats this recent are listed
TRANSCRIPT_TURNS = 40  # a chat's window shows its last this many messages (long Claude app chats run to thousands)
STEP_NAMES = {"Bash": "Ran", "Read": "Read", "Edit": "Edited", "Write": "Wrote", "Grep": "Searched", "Glob": "Listed",
              "WebFetch": "Fetched", "WebSearch": "Searched the web", "Agent": "Asked an agent", "Task": "Asked an agent",
              "update_plan": "Task list", "wrap_up": "Wrap-up", "TodoWrite": "Task list", "TaskCreate": "Task list",
              "TaskUpdate": "Task list", "TaskGet": "Task list", "TaskList": "Task list",
              "move_to_project": "Moved this chat to"}  # a Not sure chat finding its project (agent.py move_tool)
# What agent.py puts before a message sent while a job runs (mail_text), in any of its wordings.
# His messages sent while a job works carry a number, [#2], and Claude replies to each through answer_rohit
# (agent.py, 2026-11-01); ai's reminder before a job ends with one unanswered is not his words.
# (numbers run on across a chat's jobs; a mark counts only at the start of a message or of a "- " line, as agent.py
# writes them, so a "[#5]" he types mid-sentence stays his words)
NUMBERED = re.compile(r"(?m)^(?:- )?\[#(\d+)\] ?")
REMIND_RE = re.compile(r"^\s*\(Before you finish, from ai")
BUMP_RE = re.compile(r"^\s*\(From ai: Rohit marked his messages? (#\d+(?:, #\d+)*) urgent")  # agent.bump_note
BUMP_IN = re.compile(r"\s*\(From ai: Rohit marked his messages? (#\d+(?:, #\d+)*) urgent.*", re.S)


def split_bump(text: str) -> tuple[str, str | None]:
    """(his words, the numbers he marked urgent) for a message that ai's "Make urgent" note arrived glued to: Claude
    takes a message queued mid-step and the note sent after stopping that step in as one."""
    m = BUMP_IN.search(text)
    return (text[:m.start()].strip(), m.group(1)) if m else (text, None)
ASKED_TAIL_RE = re.compile(r"\s*\(From ai: if your teammate named a risk.*?\)\s*$", re.S)  # team.ASKED_TAIL
LATE_ASK_RE = re.compile(r"^\s*\(From ai: \w+'s answer to the question you asked it before ")  # team.LATE_ASK
MOVED_RE = re.compile(r"^\s*\(From ai: Rohit (moved this chat from his Mac to ai cloud|brought this chat back from ai "
                      r"cloud to his Mac)\b")  # cloudmove.MOVE_NOTE, BACK_NOTE
OFFER_RE = re.compile(r"^\s*\(From ai: (your answer offers|the question card you tried|you typed a question)")  # ai asking for a card (agent.py)
# ai carrying a job on at the effort he picked while it worked (ai.run_job): a note, not his words
SWITCH_NOTE = ("(From ai: {name} changed the effort to {effort} while you worked, so you were stopped after your last "
               "step. Carry on from exactly where you were, at the new effort, and answer any of {name}'s messages you "
               "haven't answered yet.)")
SWITCH_RE = re.compile(r"^\s*\(From ai: \S+ changed the effort to ([^)]*?) while you worked[^)]*\)\s*")
# ai starting a turn again after Claude's servers were overloaded (agent.OVERLOAD_NOTE): a note, not his words
_ENGINE_NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
OVERLOAD_RE = re.compile(r"^\s*\(From ai: (Claude's servers were overloaded|(?:ChatGPT|Gemini)'s servers failed)\b[^)]*?(?:\([^)]*\)[^)]*?)?"
                         r"ai waited ([^)]*?) and is starting you again[^)]*\)\s*")


# ai starting a chat again after a plan limit reset, or on his Carry on now (limitwait.note): a note, not his words
LIMIT_RE = re.compile(r"^\s*\(From ai, not from Rohit: ((?:Claude|ChatGPT|Gemini|The plan)'s [^)]*? limit) stopped your last turn"
                      r"(, and it has reset now|\. He tapped Carry on now)[^)]*\)\s*")


def limit_said(text: str) -> str:
    """The chat's line for that note."""
    m = LIMIT_RE.match(text)
    if "Carry on now" in m.group(2):
        return f"⏳ You tapped Carry on now: {m.group(1)} may still be in force"
    return f"⏳ {m.group(1)[:1].upper() + m.group(1)[1:]} reset: ai carried on by itself"


def overload_said(text: str) -> str:
    """The chat's line for that note."""
    m = OVERLOAD_RE.match(text)
    what = "Claude's servers were overloaded" if m.group(1).startswith("Claude") else "ChatGPT's servers failed"
    return f"⟳ {what}: ai waited {m.group(2)} and carried on"


def numbered(text: str) -> dict[int, str]:
    """{number: his words} in a mid-run message (ai's note already taken off)."""
    marks = list(NUMBERED.finditer(text))
    return {int(m.group(1)): text[m.end():(marks[k + 1].start() if k + 1 < len(marks) else len(text))].strip()
            for k, m in enumerate(marks)}


def unnumbered(text: str) -> str:
    return NUMBERED.sub(lambda m: "- " if m.group(0).startswith("- ") else "", text)


class Said(str):
    """His words in a "you" item, knowing which numbered messages they hold, so the window can put each one's
    answer under the right bubble without matching words (the same words can be sent twice)."""
    numbers: tuple = ()


MAIL_NOTE_RE = re.compile(r"^\s*\((?:Sent while you were working|Sent as you finished|Sent after you were paused)[^)]*\)\s*")
# A step ai held back so Claude would answer a mid-run message first (agent.py reply_first): not a step that ran.
HELD_RESULT = re.compile(r"PreToolUse:\S* hook error: Not run yet: .+? sent you a message while you were working "
                         r"and you haven't written to him since")
# the notes ai adds to a job's first message, from the first to the end: the phone note (and the devices list after it)
# on device jobs, and the seen-before note (seenbefore.py) on a bug report or a "which project had…"
# ai's own send-backs at the end of a turn (2026-11-21: shown as a big bubble of his): one small line each
SENT_BACK = ("(From ai: your turn ended, but your answer is a progress note", "(From ai: your turn ended with no answer",
             "(From ai: your turn ended with a command still running",  # agent.background_note
             "(From ai: your turn ended with an app you installed")  # agent.DEBUG_HEAD (debug_builds.py)


def sent_back_line(text: str) -> str:
    if "command still running" in text[:80]:
        return "⏳ ai asked whether it still waits for what runs in the background"
    if "an app you installed" in text[:80]:
        return "📦 ai sent it back to put release builds on your devices"
    return ("⏳ ai sent it back to finish what it was still waiting on" if "progress note" in text[:80]
            else "❔ ai asked it for an answer (it ended with none)")


# ai's note to the lead with a message of his while workers work (workers.Pool.note): not his words. It showed in his
# bubble after his plan court tap in a real run (2026-11-23: "Plan court O2: … (From ai: your workers carry on. task 4, …")
WORKERS_NOTE = re.compile(r"\s*\((?:From ai: your workers (?:carry on|were not stopped with your step)\. .*?that work is not lost\.\)|ai stopped your wait for "
                          r"your workers so you'd see this now; .*?that was ai, not Rohit\.\))", re.S)  # (+ agent.WAITING_NOTE)
# Several waiting things taken in as one message (Rohit, 2026-11-29: "am I supposed to see these messages, sent while you
# were working?"). Claude Code (and ChatGPT's runner) takes everything queued at once, his messages, ai's notes, a
# teammate's take or answer, another chat's note, and saves it as ONE message, a line break between them. Each is read
# by how it starts, so whatever came after the first showed raw as his words: ai's mid-run note with its [#6], the
# urgent note, a teammate's answer. PART_HEAD finds where each of ai's own items starts after a line break; transcript()
# reads every part as if it had come alone. Only items ai queues on their own (each its own message to Claude): never
# a note ai writes inside one of them ("(From ai: compare it with…" under a take stays with the take).
PART_HEAD = re.compile(
    # his messages, mid-run: ai's note with its message number after it (he pasted an old "(Sent while you were
    # working.)" line into a message of his on 2026-11-28: the xhigh review), or ai's two short notes exactly
    r"\n+(?=\(Sent while you were working[^)]*\)\s*(?:- )?\[#\d+\]|\(Sent as you finished\.\)|\(Sent after you were paused\.\)"
    r"|\(From ai: \S+ marked his messages? #\d"  # his Make urgent (agent.bump_note)
    r"|\(From (?:Claude|ChatGPT|Gemini), your teammate in this chat, "  # a teammate's take, review, plan, answer
    r"|\(From ai: \S+ asked (?:Claude|ChatGPT|Gemini), your teammate in this chat: “"  # its answer to his @question
    r"|\(From ai: \w+'s answer to the question you asked it before "  # team.LATE_ASK
    r"|\(From ai: a message from «|\(From ai: another chat started working"  # peers.py
    r"|\(From ai: those were left for you while you waited, and are not from "  # peers.LEAD_MARK: his message follows
    r"|\(Before you finish, from ai"  # agent.REMIND_NOTE
    r"|\(From ai: your turn ended"  # SENT_BACK
    r"|\(From ai: (?:your answer offers|the question card you tried|you typed a question)"  # agent.OFFER/CARD/TYPED_NOTE
    r"|\(From ai: (?:you changed the project, but|you haven't written the joint answer block)"  # agent.gap_note
    r"|\(From ai, chat history: "  # history.NOTE_HEAD
    r"|\(From ai, (?:report check|project checks|your finish bar):"  # reportgate.py, finishbar.py
    r"|\(From ai, not from [^:()]{1,40}: (?:his|her|their) [^:()]{1,80} is free now \("  # phonequeue.FREE_NOTE
    r"|\(From ai, not from [^:()]{1,40}: [^:()]{1,40} is back with (?:his|her|their) )")  # phonequeue.BACK_NOTE


def split_parts(text: str) -> list[str]:
    """The waiting things one message holds, in order: [text] for a message of one. Never cut inside ai's own text that
    quotes earlier words: a takeover or carried-over brief quotes the old chat (its asked answers, his mid-run notes),
    which made a Gemini answer card of the old chat in the new one and cut the brief short (the review, 2026-11-29);
    the compaction ledger quotes his messages word for word, so only heads after its end count."""
    text = text or ""
    if TAKEOVER_RE.match(text) or CARRIED_RE.match(text) or text.startswith("Build this plan. "):  # (webapp.py's briefs)
        return [text]
    floor = 0
    end = text.find(ledger.TAIL)
    if text.lstrip().startswith(ledger.HEAD) or (end >= 0 and "chat's task ledger" in text[:end]):
        # (revive.py's restart note carries the ledger after its own words, opening "this is a restart": the review)
        floor = end + len(ledger.TAIL) if end >= 0 else len(text)
    cuts = [m.start() for m in PART_HEAD.finditer(text) if m.start() >= floor]
    parts = [text[a:b].strip() for a, b in zip([0] + cuts, cuts + [len(text)])]
    return [p for p in parts if p] or [text]


PHONE_NOTE = re.compile(r"\n\n\((?:(?=[^)]*adb -s)|ai: (?:this sounds like something seen before|earlier chats that may be|this chat's earlier conversation can't be carried on|this chat's open loose ends|as of this message)).*", re.S)


def without_turn_notes(text: str) -> str:
    """A turn's message without ai's notes that changed since the conversation last heard (turnnotes.py), taken off
    before anything reads it: a teammate's review or take, Ask both's answer and his own words all read the same; a
    message that was only the note (sent again after a compaction) reads as nothing."""
    import turnnotes
    return turnnotes.strip(text)


def folder_of(runs: Path) -> Path:
    d = runs / "chats"
    d.mkdir(parents=True, exist_ok=True)
    return d


def path(runs: Path, chat_id: str) -> Path:
    return folder_of(runs) / f"{chat_id}.json"


def load(runs: Path, chat_id: str | None) -> dict | None:
    if not chat_id:
        return None
    try:
        return json.loads(path(runs, chat_id).read_text())
    except (OSError, ValueError):
        return None


def save(runs: Path, chat: dict) -> None:
    import threading
    p = path(runs, chat["id"])
    tmp = p.with_name(f".{chat['id']}.{os.getpid()}.{threading.get_ident()}.tmp")  # never shared by two writers
    tmp.write_text(json.dumps(chat, indent=1))
    tmp.replace(p)


import threading as _threading
_held = _threading.local()  # how deep this thread is inside locked()


class locked:
    """One writer at a time across ai's processes (window, list, phone server, jobs) for a read-change-write.
    Re-entrant within a thread: taking it again while this thread holds it passes straight through. (A second flock
    on a new file handle waits on the first one forever: a nested chats.update froze the phone's chats for 8 hours,
    2026-11-08.) Other threads and processes still wait their turn."""
    def __init__(self, runs: Path):
        self.path = folder_of(runs) / ".lock"
        self.fh = None

    def __enter__(self):
        import fcntl
        depth = getattr(_held, "depth", 0)
        if depth == 0:
            self.fh = open(self.path, "a")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        _held.depth = depth + 1
        return self

    def __exit__(self, *exc):
        import fcntl
        _held.depth -= 1
        if self.fh is not None:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None


def update(runs: Path, chat_id: str, **fields) -> dict | None:
    with locked(runs):
        chat = load(runs, chat_id)
        if chat is None:
            return None
        chat.update(fields)
        save(runs, chat)
        return chat


def add_spend(runs: Path, chat_id: str, cost, on_plan: bool, **fields) -> dict | None:
    """A run's or an aside's cost added to the chat's spend as it is at this moment: plan_cost on the plan (what it would
    have cost on the API), total_cost on credits, read again under the lock. A run used to add its cost to the copy of
    the record it read before summing up (a Haiku call, seconds), so an aside's cost added meanwhile was wiped (the F2
    review, 2026-11-24). fields: written in the same step."""
    with locked(runs):
        chat = load(runs, chat_id)
        if chat is None:
            return None
        key = "plan_cost" if on_plan else "total_cost"
        return update(runs, chat_id, **fields, **{key: (chat.get(key) or 0) + (cost or 0)})


CHECKS_KEPT = 40


def _keepable(t) -> bool:
    """A teammate's review worth keeping in the chat: approved, or why it couldn't review. One asking for changes is in
    the conversation already (it went to the lead as a message), and a held one goes with his reply."""
    return isinstance(t, dict) and not t.get("held") and (
        t.get("verdict") == "approved" or (t.get("verdict") == "error" and not t.get("text")))


def kept_checks(record: dict, job: dict) -> list:
    """The chat's past team reviews, with this job's (and the one before, if it wasn't kept yet: chats from before
    2026-11-14) added: [{"at", "check", "result"}]. The page draws each under the answer it checked, so an approved
    review no longer vanishes once he replies (Rohit, 2026-11-14: "chatgpt replied approved ... then i messaged and
    then dont see their response")."""
    out = [c for c in (record.get("team_checks") or []) if isinstance(c, dict)]
    seen = {(c.get("at"), str((c.get("check") or {}).get("text") or "")[:200]) for c in out}
    for src in (record.get("last") or {}, job):
        t = src.get("team_check")
        if not _keepable(t):
            continue
        key = (src.get("ended"), str(t.get("text") or "")[:200])
        if key in seen:
            continue
        seen.add(key)
        sec = t.get("second")  # the second opinion (team.SECOND_ASK): kept when it approved or was skipped; one asking
        if isinstance(sec, dict) and (sec.get("held") or sec.get("verdict") in ("changes", "unclear")):  # for changes
            t = {k: v for k, v in t.items() if k != "second"}  # is in the conversation (or goes with his reply)
        out.append({"at": src.get("ended"), "check": t, "result": str(src.get("result") or "")[-3000:]})
    return out[-CHECKS_KEPT:]


def new(runs: Path, folder: Path, task: str, origin: str | None = None) -> dict:
    now = time.time()
    chat = {"id": uuid.uuid4().hex[:12], "folder": str(folder), "kind": "ai", "session": None, "created": now,
            "updated": now, "task": task, "topic": "", "title": "", "pinned": False, "seen": None, "last": {},
            **({"test": True} if os.environ.get("AI_QUIET") else {}),  # a test run's: kept off his lists (ai.quiet)
            "total_cost": 0.0, "origin": origin}
    save(runs, chat)
    return chat


def all_records(runs: Path) -> list[dict]:
    out = []
    for f in folder_of(runs).glob("*.json"):
        try:
            c = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(c, dict) and c.get("id") and c.get("folder"):
            out.append(c)
    return out


def latest_for(runs: Path, folder: Path) -> dict | None:
    mine = [c for c in all_records(runs) if c["folder"] == str(folder)]
    return max(mine, key=lambda c: c.get("updated") or 0) if mine else None


# ---------- the SDK's saved conversations ----------

_INDEX = {"at": 0.0, "paths": {}}
_HEADS: dict = {}
# head()'s results kept on disk between server starts (2026-12-03: ai's server starts again whenever its code changes,
# and the first chat list after that read the end of every Claude app chat, ~2,200 files, ~10 s on a busy Mac). Keyed
# by path, used only while the file's mtime is unchanged. Never in a test (it would read or write his real cache).
HEADS_FILE = Path.home() / ".config" / "claude-agent" / "app-heads.json"
_HEADS_DISK = {"loaded": False, "fresh": 0, "saved": 0.0}
HEADS_SAVE_EVERY = 120  # seconds: chats change all the time while they work; the file is rewritten at most this often
HEADS_FIRST_MAX = 4000  # characters of a first message kept on disk (a pasted log made the file 23 MB)


def _heads_load() -> None:
    if _HEADS_DISK["loaded"]:
        return
    _HEADS_DISK["loaded"] = True
    if "unittest" in __import__("sys").modules:
        return
    try:
        got = json.loads(HEADS_FILE.read_text())
    except (OSError, ValueError):
        return
    if isinstance(got, dict):
        for k, v in got.items():
            if isinstance(v, dict) and "mtime" in v and k not in _HEADS:
                _HEADS[k] = v


def _heads_save() -> None:
    if not _HEADS_DISK["fresh"] or "unittest" in __import__("sys").modules:
        return
    if time.time() - _HEADS_DISK["saved"] < HEADS_SAVE_EVERY:
        return
    _HEADS_DISK.update(fresh=0, saved=time.time())
    try:
        keep = {k: ({**v, "first": v["first"][:HEADS_FIRST_MAX]} if len(v.get("first") or "") > HEADS_FIRST_MAX else v)
                for k, v in _HEADS.items()}
        tmp = HEADS_FILE.with_name(f"{HEADS_FILE.name}.{os.getpid()}.new")
        tmp.write_text(json.dumps(keep))
        tmp.replace(HEADS_FILE)
    except OSError:
        pass


_WAITING: dict = {}  # per session file: {inode, start, offset, queue}, so a growing log is read only from where it was
URGENT_TAIL = re.compile(r"\s*\(This message stopped your current step only so you would see it now\..*\)\s*$", re.S)


def _queue_step(queue: list, d: dict) -> None:
    op, content = d.get("operation"), d.get("content")
    if op == "enqueue":
        queue.append(content)
    elif op == "dequeue" and queue:
        # Claude Code takes a message of his ahead of its own task notes ("<task-notification>..."): the first one
        # that isn't such a note (a picture's has no content), else the oldest
        i = next((i for i, c in enumerate(queue) if c is None or (isinstance(c, str) and not c.startswith("<"))), 0)
        queue.pop(i)
    elif op == "remove":
        if content in queue:
            queue.remove(content)
        elif queue:
            queue.pop(0)


def waiting(session_id: str | None, since: float = 0.0) -> list[dict]:
    """Messages ai passed to a running job that Claude hasn't read yet: they sit in Claude's queue until its current
    step ends (a queue-operation "enqueue" line in the session log; "remove" or "dequeue" when it reads them), which
    can be minutes during a long step. Only this run's (`since`: when it started; a message left in the queue by an
    earlier run that was stopped is never read) and only ai's own mid-run messages, one entry per message (mail_text
    joins several as "- one\n- two")."""
    f = session_file(session_id)
    try:
        st = f.stat() if f else None
    except OSError:
        st = None
    if not st:
        return []
    key = str(f)
    w = _WAITING.get(key)
    if not w or w["inode"] != st.st_ino or w["start"] != since or st.st_size < w["offset"]:
        w = _WAITING[key] = {"inode": st.st_ino, "start": since, "offset": 0, "queue": []}
    if st.st_size > w["offset"]:
        with open(f, "rb") as fh:
            fh.seek(w["offset"])
            chunk = fh.read(st.st_size - w["offset"])
        end = chunk.rfind(b"\n") + 1  # a last line still being written is read next time
        for raw in chunk[:end].splitlines():
            if b'"queue-operation"' not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if since and (_when(d.get("timestamp") or "") or 0) < since - 2:
                continue
            _queue_step(w["queue"], d)
        w["offset"] += end
    out = []
    for content in w["queue"]:
        if not isinstance(content, str) or not MAIL_NOTE_RE.match(content):
            continue
        body, notes = split_videos(MAIL_NOTE_RE.sub("", WORKERS_NOTE.sub("", content)))
        body = split_bump(body.strip())[0]
        urgent = bool(URGENT_TAIL.search(body))
        text = take_videos(URGENT_TAIL.sub("", body).strip(), notes)[0]
        parts = text[2:].split("\n- ") if text.startswith("- ") and "\n- " in text else [text]
        out += [{"text": unnumbered(p).strip(), "pictures": 0, "urgent": urgent} for p in parts if unnumbered(p).strip()]
    return out


def session_file(session_id: str | None) -> Path | None:
    """Where a conversation is saved (any project folder under ~/.claude/projects)."""
    if not session_id:
        return None
    known = _INDEX["paths"].get(session_id)
    if time.time() - _INDEX["at"] > 10 or not known or not known.exists():  # (a Not sure chat's moves: ai.move_chat)
        paths = {}
        if CLAUDE_PROJECTS.exists():
            for d in CLAUDE_PROJECTS.iterdir():
                if d.is_dir():
                    for f in d.glob("*.jsonl"):
                        paths[f.stem] = f
        if CODEX_CHATS.exists():  # ChatGPT chats, written in the same format by codex_agent.py
            for f in CODEX_CHATS.glob("*.jsonl"):
                paths[f.stem] = f
        _INDEX.update(at=time.time(), paths=paths)
    return _INDEX["paths"].get(session_id)


_PAIRS: dict = {}


def engines_of_file(f: Path) -> tuple[str, str]:
    """(lead, teammate) engines of a conversation file: a Claude chat's own file is Claude's; a mirror in codex-chats is
    ChatGPT's or Gemini's by its model; the teammate is the chat's pick (team.mate_engine), found by the session. For
    the asked-teammate cards and "read this" notes, which said ChatGPT/Claude by where the file lives (the review)."""
    key = str(f)
    if key in _PAIRS:
        return _PAIRS[key]
    lead = "claude"
    if f.parent == CODEX_CHATS:
        lead = "chatgpt"
        try:
            with open(f, errors="replace") as fh:
                for _, line in zip(range(80), fh):
                    if '"model":"gemini-' in line or '"model": "gemini-' in line:
                        lead = "gemini"
                        break
                    if '"model":"gpt-' in line or '"model": "gpt-' in line:
                        break
        except OSError:
            pass
    mate = "chatgpt" if lead == "claude" else "claude"
    try:
        import team
        runs = Path.home() / ".config" / "claude-agent" / "runs"
        rec = next((c for c in all_records(runs) if c.get("session") == f.stem or f.stem in (c.get("sessions") or [])), None)
        mate = team.mate_engine(runs, rec["id"] if rec else None, lead) if rec else team.other(lead)
    except Exception:  # noqa: BLE001
        pass
    _PAIRS[key] = (lead, mate)
    return lead, mate


def forget_session_path(session_id: str) -> None:
    """A conversation's file was moved: look for it again next time."""
    _INDEX["paths"].pop(session_id, None)
    _INDEX["at"] = 0.0


# A note the Claude app puts before his words in the same message (a chat started with no project folder carries
# one): not his words. Taken out, so such a chat is listed and his message shows (2026-11-01: "MacBook battery
# drain investigation" was missing from the list, its first message starting with the note).
SYSTEM_NOTE = re.compile(r"^\s*<system-reminder>.*?</system-reminder>\s*", re.S)


# A video he attached reaches Claude as ai's notes and frames after his words (images.video_blocks): those notes are
# not his words, and the frames are shown as the video itself.
VIDEO_NOTE = re.compile(r"^\[video (\d+): (\S+) · ")
VIDEO_BLOCK = re.compile(r"^\[video \d+(: | at |, what is said)")
VIDEO_FRAME = re.compile(r"^\[video \d+ at [^\]]*\]$")
# A message sent mid-run is saved as one text (queue-operation): its blocks joined, so ai's notes on each video come
# after his words as plain lines and its frames are gone (2026-11-28, «So here I have shared two video recordings»: his
# third video, sent while it worked, showed as "[video 1: /Users/…mp4 · 21.6 s …" text instead of the video).
# The notes come after everything ai sent with it (a glued "Make urgent" note too: agent.py adds it before
# with_pictures), numbered across the whole message, so his videos are the ones whose [video N] is in his own words.
VIDEO_NOTES_TAIL = re.compile(r"\n\[video \d+: \S+ · .*\Z", re.S)
VIDEO_NOTE_LINE = re.compile(r"^\[video (\d+): (\S+) · ", re.M)
VIDEO_MARK = re.compile(r"\s*\[video (\d+)\]")


def split_videos(text: str) -> tuple[str, dict[int, str]]:
    """(the joined message without ai's video notes at its end, {N: the video's file})."""
    m = VIDEO_NOTES_TAIL.search(text or "")
    if not m:
        return text, {}
    return text[:m.start()], {int(n): path for n, path in VIDEO_NOTE_LINE.findall(m.group(0))}


def take_videos(words: str, notes: dict[int, str]) -> tuple[str, list[str]]:
    """(his words without the [video N] marks of these videos, their files in his order). A message that was only a
    video reads "(a video)", also one of several sent together ("[#3]" alone)."""
    if not notes:
        return words, []
    found: list[str] = []

    def swap(m):
        n = int(m.group(1))
        if n not in notes:
            return m.group(0)
        found.append(notes[n])
        return ""
    words = VIDEO_MARK.sub(swap, words).strip()
    if found:
        words = re.sub(r"(?m)^((?:- )?\[#\d+\]|-)[ \t]*$", r"\1 (a video)", words) or "(a video)"
    return words, found


def queued_pictures(blocks, raw: str, words: str) -> list[tuple[int, dict]]:
    """The pictures of his he sent mid-run, from the "queued_command" record Claude Code writes just before it takes the
    message in (its blocks kept apart, unlike the joined text): with_pictures puts them first, numbered [picture N]
    in order; only those whose mark is in his own words (one inside a glued note isn't this message's). A message he
    typed in the Claude app itself carries no marks: all its pictures are his."""
    if not isinstance(blocks, list):
        return []
    texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    if "\n".join(texts).strip() != raw.strip():
        return []  # not the record of this message
    first = next((k for k, b in enumerate(blocks) if isinstance(b, dict) and b.get("type") == "text"), len(blocks))
    pics = [(k, b) for k, b in enumerate(blocks[:first]) if isinstance(b, dict) and b.get("type") == "image"]
    if not MAIL_NOTE_RE.match(raw):
        return pics
    wanted = {int(n) for n in re.findall(r"\[picture (\d+)\]", words)}
    return [kb for i, kb in enumerate(pics, 1) if i in wanted]


def team_plan_start(text: str) -> str:
    """"together" for Plan together's opening (team.TOGETHER_START), "first" for Plan first's (older chats), else ""."""
    import team
    return "together" if team.TOGETHER_START_RE.match(text) else "first" if team.PLAN_START_RE.match(text) else ""


def both_start(text: str, strip: bool = False):
    """Both review's opening instructions (team.BOTH_START): whether the message starts with them, or (strip) his
    words after them."""
    import team
    if strip:
        return PHONE_NOTE.sub("", "\n\n" + team.BOTH_START_RE.sub("", text, count=1)).strip()
    return bool(team.BOTH_START_RE.match(text))


def ask_start(text: str, strip: bool = False):
    """Ask both's opening instructions (team.ASK_START): whether the message starts with them, or (strip) his words."""
    import team
    if strip:
        return PHONE_NOTE.sub("", "\n\n" + team.ASK_START_RE.sub("", text, count=1)).strip()
    return bool(team.ASK_START_RE.match(text))


def ask_missing(text: str) -> str:
    """The note when Ask both's teammate didn't answer, in a line; "" for any other message."""
    import team
    m = team.ASK_MISSING_RE.match(text)
    return f"{m.group(1)}'s own answer didn't come back ({m.group(2)}): the answer is from one of them" if m else ""


def both_missing(text: str) -> str:
    """The note when a Both review's teammate didn't answer, in a line; "" for any other message."""
    m = re.match(r"^\(From ai: Both review: (\w+)'s own review didn't come back \((.*?)\)\.", text)
    return f"{m.group(1)}'s own review didn't come back ({m.group(2)})" if m else ""


def together_missing(text: str) -> str:
    """The note when Plan together's teammate didn't send its plan, in a line; "" for any other message."""
    import team
    m = team.TOGETHER_MISSING_RE.match(text)
    return f"{m.group(1)}'s own plan didn't come back ({m.group(2)}): the joint plan is made from one plan" if m else ""


def team_plan_more(text: str) -> bool:
    import team
    return bool(team.PLAN_MORE_RE.match(text))


def team_plan_strip(text: str) -> str:
    import team
    text = team.TOGETHER_START_RE.sub("", team.PLAN_START_RE.sub("", text, count=1), count=1)
    return team.PLAN_MORE_RE.sub("", text, count=1)


TAKEOVER_ALONE = "on your own: he chose no review"  # (webapp.takeover_brief, Team off in the new chat)
TAKEOVER_ALONE_RE = re.compile(r"on your own: (?:he chose no review|no review this time)")
TAKEOVER_CHECKER_RE = re.compile(r"; (Claude|ChatGPT|Gemini) checks your work \(Team mode\)")
# Start fresh from a summary (webapp.start_fresh, 2026-11-24): the new chat's first message, a folded card
CARRIED_RE = re.compile(r"^Carried over from «(.+?)», a chat of ")
TAKEOVER_RE = re.compile(r"^Take over this work\. .{0,200}? with (Claude|ChatGPT|Gemini) leading and you \((Claude|ChatGPT|Gemini)\)", re.S)


OLD_ASKED_RE = re.compile(r"^\((?:From )?(Claude|ChatGPT|Gemini), your teammate in this chat, who answered the same question on "
                          r"its own: “(.*?)”\)\s*", re.S)


def _team_items(text: str, f: Path) -> list:
    """Team mode (team.py): a message ai sent the lead on its teammate's behalf, as the window's items: the teammate's
    review card, or his "@..." question and the teammate's answer. [] for any other message."""
    import team
    if not text:
        return []
    if team.EARLY_NOTE_RE.match(text):  # ai's word that an early review began, or didn't come back: a note line
        return [("note", text.strip().removeprefix("(From ai: ").removesuffix(")").split(" Don't install")[0]
                 .split(" Reply in one short line")[0])]
    m = CARRIED_RE.match(text)
    if m:  # a fresh chat started from a summary of a big one (webapp.start_fresh): its brief, folded
        return [("partner", json.dumps({"engine": "", "kind": "fresh", "from": m.group(1), "text": text}))]
    m = TAKEOVER_RE.match(text)
    if m:  # the brief a teammate took over with (webapp.takeover): a folded card, not a wall of text from him
        c = TAKEOVER_CHECKER_RE.search(text[:1600])
        return [("partner", json.dumps({"engine": m.group(2).lower(), "kind": "takeover", "from": m.group(1).lower(),
                                        "text": text, **({"alone": True} if TAKEOVER_ALONE_RE.search(text[:1600]) else {}),
                                        **({"checker": c.group(1).lower()} if c else {})}))]
    # the teammate's own take (team.TAKE_HEAD): its card, wherever it sits in the message (alone, mid-task; or after a
    # review's points and his own words, when the lead finished first)
    t = re.search(r"\(From (?:Claude|ChatGPT|Gemini), your teammate in this chat, with its own take on this request", text)
    if t and t.start() > 0:
        before = text[:t.start()].strip()
        return (_team_items(before, f) or ([("you", before)] if before else [])) + _team_items(text[t.start():], f)
    m = team.TAKE_RE.match(text)
    if m:
        body = text[m.end():]
        tail = team.TAKE_TAIL_RE.search(body) or re.search(r"\n\n\(From ai: (?:compare it with what you're doing\.|this arrived after you had answered ).*?\)", body, re.S)
        take, rest = (body[:tail.start()], body[tail.end():]) if tail else (body, "")
        items = [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "take", "text": take.strip()}))]
        rest = PHONE_NOTE.sub("", rest).strip()
        if rest:  # his own words that came with it
            items += _team_items(rest, f) or [("you", rest)]
        return items
    m = team.TEAM_RE.match(text)
    if m:
        body = text[m.end():]
        review, _, after = body.partition("\n\n(From ai:")
        r = re.search(r"round (\d+) of (\d+)", text[:m.end()])
        cp = re.search(r"checkpoint (\d+)", text[:m.end()])  # a review mid-run, while he tested (team.checkpoint_note)
        shown, checked = team.split_checked(review)  # what it says it checked: folded on the card (2026-11-09)
        sec = team.SECOND_RE.search(text[:m.end()])  # the third family's second opinion (2026-11-24), not a round
        said, label = team.review_verdict(review), team.review_label(review)
        if said == "approved" and team.verdict(review) == "changes":  # it went back to the lead under its day's rules
            # (before 2026-11-28 report and rare points sent it back): kept as it was, "report" when it was the report
            said = "changes"
            label = "report" if any(p.get("about") == "report" for p in team.review_points(review)) else "changes"
        items = [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "review", "text": shown,
                                         "verdict": said, "round": int(r.group(1)) if r else None,
                                         "rounds": int(r.group(2)) if r else None, "checked": checked,
                                         "short": team.in_short(review), "label": label,
                                         # the points by what the lead does with them (2026-11-25): counts and headings
                                         **({"groups": team.groups(review), "grouped": team.grouped_text(review)}
                                            if team.groups(review) else {}),
                                         **({"checkpoint": int(cp.group(1))} if cp else {}),
                                         **({"early": True} if team.EARLY_MARK in text[:m.end()] else {}),
                                         **({"second": True, "after": sec.group(1).lower()} if sec else {})}))]
        how = ("decide" if after.startswith(" " + team.DECIDE_NOTE[:40]) or team.DECIDE_NOTE[:40] in after[:400] else
               "keep" if team.KEEP_NOTE[:40] in after[:400] else "")
        if how:  # the points went back at once (2026-11-20): said under the card, so he never waits to say carry on
            items.append(("note", team.CARRYING[how]))
        # his own words sent with it (a reply to the lead's card, or messages sent while the review ran) come after
        # ai's one-paragraph note: shown as his, not dropped (2026-11-07)
        rest = PHONE_NOTE.sub("", "\n\n" + after.partition("\n\n")[2]).strip() if after else ""  # (the note alone, too)
        if rest:
            items.append(("you", rest))
        return items
    m = team.ASKBOTH_RE.match(text)
    if m:  # Ask both: the teammate's own answer, and its view of the lead's; ai's instructions after it
        after = team.ASK_MERGE_RE.search(text[m.end():])
        body = text[m.end():][:after.start()] if after else text[m.end():]
        answer, _, view = body.partition(team.ASK_SPLIT)
        rest = PHONE_NOTE.sub("", text[m.end():][after.end():]).strip() if after else ""
        items = [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "ask", "text": answer.strip(),
                                         "check": view.strip()}))]
        if rest:  # his own words sent while they answered
            items.append(("you", rest))
        return items
    m = team.BOTH_RE.match(text)
    if m:  # Both review: the teammate's own review, and its check of the lead's findings; ai's instructions after it
        body = team.BOTH_MERGE_RE.sub("", text[m.end():])
        review, _, check = body.partition(team.BOTH_CHECK_SPLIT)
        after = team.BOTH_MERGE_RE.search(text[m.end():])
        rest = PHONE_NOTE.sub("", "\n\n" + after.group(0).partition(")\n\n")[2]).strip() if after else ""
        items = [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "both", "text": review.strip(),
                                         "check": check.strip()}))]
        if rest:  # his own words sent while they reviewed
            items.append(("you", rest))
        return items
    m = team.TOGETHER_RE.match(text)
    if m:  # Plan together: the teammate's own plan, and its view of the lead's; ai's merge instructions after it
        after = team.TOGETHER_MERGE_RE.search(text[m.end():])
        body = text[m.end():][:after.start()] if after else text[m.end():]  # (his words sent meanwhile come after it)
        plan, _, view = body.partition(team.TOGETHER_SPLIT)
        rest = PHONE_NOTE.sub("", text[m.end():][after.end():]).strip() if after else ""
        items = [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "together", "text": plan.strip(),
                                         "check": view.strip()}))]
        if rest:  # his own words sent while they planned
            items.append(("you", rest))
        return items
    m = team.PLAN_RE.match(text)
    if m:  # Plan first: the teammate's critique of the lead's plan
        body = text[m.end():]
        crit, _, after = body.partition("\n\n(From ai:")
        shown, checked = team.split_checked(crit)
        items = [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "plan", "text": shown,
                                         "verdict": "agreed" if team.plan_agreed(crit) else "suggestions",
                                         "round": int(m.group(2)), "rounds": int(m.group(3)), "checked": checked}))]
        rest = PHONE_NOTE.sub("", "\n\n" + after.partition("\n\n")[2]).strip() if after else ""  # (the note alone, too)
        if rest:
            items.append(("you", rest))
        return items
    m = OLD_ASKED_RE.match(text)
    if m:  # the same, as ai wrote it before ASK_HEAD (2026-11-17): his message is in the chat already
        body = re.sub(r"^\((?:Their|Its) answer:\)\s*", "", text[m.end():])
        return [("partner", json.dumps({"engine": m.group(1).lower(), "kind": "answer",
                                        "text": body.split("\n\n(From ai:", 1)[0].strip()}))]
    m = team.ASKED_RE.match(text)
    if m:
        body = text[m.end():]
        body = re.sub(r"^\((?:Their|Its) answer:\)\s*", "", body)
        answer = body.split("\n\n(From ai:", 1)[0].strip()
        card = ("partner", json.dumps({"engine": m.group(2).lower(), "kind": "answer", "text": answer}))
        if team.ASKED_MID in body:  # sent while the lead worked (ai.ask_mid): his message is in the chat already
            return [card]
        return [("you", f"@{m.group(2).lower()} {m.group(3)}"), card]
    return []


def _peer_items(text: str) -> list:
    """Two chats in one project (peers.py): a message from the other chat, as a 🔀 card (never as his words), or the
    note that another chat started working there. [] for any other message."""
    import peers
    if not text:
        return []
    if not text.startswith((peers.PEER_HEAD, peers.JOINED_HEAD)):
        return []
    items = []  # several notes can come in one message (passed on together at a step's end)
    for chunk in re.split(r"\n\n(?=\(From ai: (?:a message from «|another chat started working))", text):
        m = peers.PEER_RE.match(chunk)
        if m:
            cut = chunk.find(")\n", m.end())
            body = chunk[cut + 2:].strip() if cut >= 0 else ""
            urgent = peers.URGENT_TAIL.strip() in body  # his ⚡ Make urgent: ai's note after it isn't the chat's words
            body = body.replace(peers.URGENT_TAIL.strip(), "").strip()
            items.append(("peer", json.dumps({"dir": "from", "name": m.group(1), "text": body,
                                              **({"project": m.group(2)} if m.group(2) else {}),
                                              **({"shared": True} if m.group(3) else {})})))
            if urgent:
                items.append(("note", "⚡ You made it urgent: its step was stopped so it read this now"))
            continue
        m = peers.JOINED_RE.match(chunk)
        if m:
            items.append(("note", f"🔀 «{m.group(1)}» started working in this project too"))
    return items


def k_tokens(n: int) -> str:
    """181100 -> "181.1k", as the Claude app writes it."""
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.1f}k" if n >= 1000 else str(n)


IDLE_WORDS = "Compacted while idle, before the prompt cache expired"  # Claude Code's own words for it (2026-11-24)


def compacted_line(meta: dict | None, idle: bool = False) -> str | None:
    """The line above the memory card, as JSON {"text", "saved", "before", "after", "auto"}: "Compacted chat · saved
    181.1k tokens" (the Claude app says "Compacted session"; in ai they're chats). From Claude Code's boundary record
    (preTokens, postTokens). "estimated": the size after is a guess, and the line says "about". idle: ai compacted it
    while he was away, before its prompt cache ran out (ai.compact_idle), and the line says so."""
    if not isinstance(meta, dict) or not meta:
        return None
    head = IDLE_WORDS if idle else "Compacted chat"
    try:
        before, after = int(meta.get("preTokens") or 0), int(meta.get("postTokens") or 0)
    except (TypeError, ValueError):
        return None
    if before <= 0 or after <= 0 or after >= before:
        return json.dumps({"text": head, "auto": meta.get("trigger") == "auto", **({"idle": True} if idle else {})})
    saved = before - after
    text = f"{head} · saved {'about ' if meta.get('estimated') else ''}{k_tokens(saved)} tokens"
    return json.dumps({"text": text, "saved": saved, "before": before, "after": after,
                       "auto": meta.get("trigger") == "auto", "estimated": bool(meta.get("estimated")),
                       **({"idle": True} if idle else {})})


def idle_file() -> Path:
    return Path.home() / ".config" / "claude-agent" / "runs" / "idle-compactions.json"


def mark_idle_compact(sessions: list, start: float, end: float | None = None, path: Path | None = None) -> None:
    """ai compacted these conversations while he was away (ai.compact_idle): the window [start, end] is kept so the
    chat's compaction line can say "Compacted while idle" (Claude Code's boundary record doesn't say who asked). The last
    20 per conversation, a week at most."""
    import safefile
    path = path or idle_file()
    cut = time.time() - 7 * 86400

    def put(d):
        for s in {x for x in sessions if x}:
            spans = [w for w in d.get(s, []) if isinstance(w, list) and len(w) == 2 and (w[1] or w[0]) > cut]
            # the finished job takes the place of the span compact_idle opened a moment before it began (the reviews:
            # an open span labelled any compaction for 12 minutes)
            spans = [w for w in spans if w[0] != start and not (end and w[1] is None and start - 180 <= w[0] <= start + 5)]
            spans.append([start, end])
            d[s] = spans[-20:]
        for s in [k for k, v in d.items() if not v]:
            d.pop(s, None)
    try:
        safefile.update_json(path, put)
    except OSError:
        pass


def idle_spans(session_id: str | None, path: Path | None = None) -> list:
    if not session_id:
        return []
    try:
        d = json.loads((path or idle_file()).read_text())
    except (OSError, ValueError):
        return []
    got = d.get(session_id) if isinstance(d, dict) else None
    return [w for w in got if isinstance(w, list) and len(w) == 2] if isinstance(got, list) else []


def was_idle_compact(session_id: str | None, at: float | None, path: Path | None = None) -> bool:
    """A compaction boundary written at `at` came from ai's idle compaction (within its job's start and end, with a
    little slack either side; a job still running counts until 10 minutes after it began)."""
    if not at:
        return False
    for start, end in idle_spans(session_id, path):
        if start - 5 <= at <= (end or start + 600) + 120:
            return True
    return False


def memory_text(summary: str) -> str:
    """A compaction's summary as the memory card shows it: without Claude Code's preamble and tool list."""
    t = re.sub(r"(?s)^This session is being continued from a previous conversation.*?(?:\n\n|$)", "", summary.strip())
    t = re.sub(r"(?s)<tools-used-before-summary>.*?</tools-used-before-summary>\s*", "", t)
    t = re.sub(r"(?s)\n*If you need specific details from before compaction.*$", "", t)
    return re.sub(r"^\s*Summary:\s*", "", t).strip()[:40_000]


def _text_of(content) -> str:
    if isinstance(content, str):
        return SYSTEM_NOTE.sub("", content)
    if isinstance(content, list):
        return "\n".join(SYSTEM_NOTE.sub("", b.get("text", "")) for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and SYSTEM_NOTE.sub("", b.get("text", "")).strip()
                         and not VIDEO_BLOCK.match(b.get("text", "")))
    return ""


def _videos_of(content) -> list[str]:
    """The files of the videos attached to a message, in order."""
    return [m.group(2) for b in (content if isinstance(content, list) else [])
            if isinstance(b, dict) and b.get("type") == "text" and (m := VIDEO_NOTE.match(b.get("text", "")))]


HEAD_LINES = 3000  # a conversation's first message and app are in its first lines; never read a whole long one for them


def head(f: Path) -> dict:
    """What a saved conversation is: which app wrote it, its folder, first message, title; read once per change."""
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return {}
    _heads_load()
    hit = _HEADS.get(str(f))
    if hit and hit["mtime"] == mtime:
        return hit
    _HEADS_DISK["fresh"] += 1
    info = {"mtime": mtime, "entry": None, "cwd": None, "first": "", "title": "", "started": None}
    try:
        with open(f, errors="replace") as fh:
            for n, line in enumerate(fh):
                if n > 400 and info["first"] and info["entry"] or n > HEAD_LINES:
                    break
                # once its app, folder and start are known, only a summary or his message can add anything: the rest
                # isn't decoded (2026-12-03: the first chat list after a restart decoded ~89,500 lines, Rohit: "this
                # loading chats is too slow")
                if info["entry"] and info["cwd"] and info["started"] and '"summary"' not in line and (
                        info["first"] or '"user"' not in line):
                    if info["first"] and info["title"]:
                        break
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("type") == "summary" and d.get("summary") and not info["title"]:
                    info["title"] = d["summary"]
                info["entry"] = info["entry"] or d.get("entrypoint")
                info["cwd"] = info["cwd"] or d.get("cwd")
                if not info["started"] and d.get("timestamp"):
                    info["started"] = _when(d["timestamp"])
                if d.get("type") == "user" and not info["first"] and not d.get("isMeta") and not d.get("isCompactSummary"):
                    text = _text_of(d.get("message", {}).get("content")).strip()
                    if text and not text.startswith("<"):
                        info["first"] = PHONE_NOTE.sub("", text)
    except OSError:
        pass
    # Claude's own names for the chat and where it lives now: the newest such lines, near the end of the file
    names = {}
    try:
        with open(f, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 400_000))
            for line in fh:
                if b'"custom-title"' in line or b'"ai-title"' in line or b'"relocated"' in line:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    for key in ("customTitle", "aiTitle", "relocatedCwd"):
                        if d.get(key):
                            names[key] = d[key]
    except OSError:
        pass
    info["title"] = names.get("customTitle") or names.get("aiTitle") or info["title"]
    if names.get("relocatedCwd"):
        info["cwd"] = names["relocatedCwd"]  # the Claude app moved this chat to another folder
    _HEADS[str(f)] = info
    return info


def _when(stamp: str) -> float | None:
    try:
        import datetime
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _task_step(tasks: list, name: str, inp: dict, number: int = 0) -> list:
    """Claude's task list after one call of a task list tool: Claude Code's TodoWrite (and TaskCreate), or the Claude
    app's update_plan and wrap_up. Each task is {"text", "status"}: pending, in_progress or completed.
    number: for TaskCreate, the number Claude Code gave the task (its tool result says "Task #3 created").
    Every task a call makes or changes is marked "fresh" (touched this turn) and shown again if it was hidden;
    see _tasks_new_turn."""
    def items(raw):
        out = []
        for t in raw if isinstance(raw, list) else []:
            if isinstance(t, dict) and str(t.get("content") or "").strip():
                st = t.get("status") if t.get("status") in ("pending", "in_progress", "completed") else "pending"
                # what Claude Code shows for the step under way ("Running the tests"), else its name
                text = t.get("activeForm") if st == "in_progress" and t.get("activeForm") else t["content"]
                out.append({"text": " ".join(str(text).split())[:160], "status": st, "name": " ".join(str(t["content"]).split())[:160],
                            "fresh": True})
        return out
    if name == "TodoWrite":
        return items(inp.get("todos"))
    tasks = [dict(t) for t in tasks]
    if name == "TaskCreate":  # Claude Code's tasks: one call per task, numbered 1, 2, 3… across the conversation
        subject = " ".join(str(inp.get("subject") or "").split())[:160]
        if subject:
            # the number Claude Code gave it ("Task #3 created"), or, while that answer hasn't come, the next one
            number = number or max([int(t["id"]) for t in tasks if str(t.get("id", "")).isdigit()] + [0]) + 1
            tasks.append({"id": str(number), "text": subject, "name": subject, "status": "pending",
                          "active": " ".join(str(inp.get("activeForm") or "").split())[:160], "fresh": True})
        return tasks
    if name == "TaskUpdate":
        t = next((t for t in tasks if str(t.get("id")) == str(inp.get("taskId"))), None)
        if t:
            if inp.get("status") == "deleted":
                tasks.remove(t)
                return tasks
            t["fresh"], t["hidden"] = True, False  # worked on again: back on the card
            if inp.get("status") in ("pending", "in_progress", "completed"):
                t["status"] = inp["status"]
            if str(inp.get("subject") or "").strip():
                t["name"] = " ".join(str(inp["subject"]).split())[:160]
            if str(inp.get("activeForm") or "").strip():
                t["active"] = " ".join(str(inp["activeForm"]).split())[:160]
    if name == "update_plan":
        if isinstance(inp.get("items"), list):
            return items(inp["items"])
        for t in tasks:  # one list, stepped through by position: all of it is in play again
            t["fresh"], t["hidden"] = True, False
        if inp.get("advance"):
            for t in tasks:
                if t["status"] == "in_progress":
                    t["status"] = "completed"
            nxt = next((t for t in tasks if t["status"] == "pending"), None)
            if nxt:
                nxt["status"] = "in_progress"
        done = inp.get("done")
        for n in done if isinstance(done, list) else []:
            if isinstance(n, int) and 1 <= n <= len(tasks):
                tasks[n - 1]["status"] = "completed"
        n = inp.get("start")
        if isinstance(n, int) and 1 <= n <= len(tasks):
            tasks[n - 1]["status"] = "in_progress"
    elif name == "wrap_up":  # the Claude app's wrap-up checks off the whole list ("no closing update_plan is needed"):
        for t in tasks:         # a list left at "2 of 5 done" after its work was finished showed in the window (2026-11-01)
            if not t.get("hidden"):  # an old task it set aside isn't finished by this turn's wrap-up
                t["status"], t["fresh"] = "completed", True
    for t in tasks:  # a step's name follows its state: "Running the tests" only while it runs
        if t.get("name"):
            t["text"] = t["active"] if t["status"] == "in_progress" and t.get("active") else t["name"]
    return tasks


def _tasks_new_turn(tasks: list) -> list:
    """The task list when he sends a new message. A task the last turn neither made nor changed is hidden from the
    card: one never ticked off ("Verify the whole keyboard theme") kept a Gboard chat's list on screen for days,
    every later task joined it, and the finished job showed "Left open · 11 of 12 done" (2026-11-03). Hidden tasks
    are kept (Claude Code's numbering counts them) and come back if Claude works on one again. A list whose shown
    tasks are all done is hidden too: the next turn starts with no card."""
    tasks = [dict(t) for t in tasks]
    for t in tasks:
        if not t.get("fresh"):
            t["hidden"] = True
        t["fresh"] = False
    if all(t["status"] == "completed" for t in tasks if not t.get("hidden")):
        for t in tasks:
            t["hidden"] = True
    return tasks


def shown_tasks(tasks: list) -> list:
    """The tasks the card shows, without the bookkeeping marks."""
    return [{k: v for k, v in t.items() if k not in ("fresh", "hidden")} for t in tasks if not t.get("hidden")]


STEP_STATS = Path.home() / ".config" / "claude-agent" / "runs" / "stepstats"


def step_stats(session_id: str | None) -> dict:
    """{tool_use id: {"add", "del", "files"}}: lines each shell step of an ai job added and removed, by git's count
    (written by agent.py around every shell step that may change files). Claude app chats have none."""
    out = {}
    try:
        with open(STEP_STATS / f"{session_id}.jsonl") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                    out[d["id"]] = {"add": int(d.get("add") or 0), "del": int(d.get("del") or 0), "files": d.get("files") or []}
                except (ValueError, KeyError, TypeError):
                    continue
    except (OSError, TypeError):
        pass
    return out


def step_output(session_id: str | None, tool_use_id: str, limit: int = 200_000) -> str | None:
    """Everything one step printed (its tool result), for "Show all" on a work card; None if it isn't in the log."""
    f = session_file(session_id)
    if not f or not tool_use_id:
        return None
    needle = f'"tool_use_id":"{tool_use_id}"'
    try:
        with open(f, errors="replace") as fh:
            for line in fh:
                if needle not in line.replace(" ", ""):
                    continue
                d = json.loads(line)
                for b in d.get("message", {}).get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") == tool_use_id:
                        return _text_of(b.get("content"))[:limit]
    except (OSError, ValueError):
        return None
    return None


def step_details(name: str, inp: dict, line: str) -> dict:
    """One step as the window's work card shows it: its tool, its one line, what it ran or touched, and for a file
    edit the lines it added and removed with the first few of them."""
    import difflib
    info = {"n": name, "line": line, "err": False, "lines": 0, "head": ""}
    if name in ("update_plan", "wrap_up", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskGet", "TaskList"):
        info["quiet"] = True  # bookkeeping: the task card shows these
    if name == "Bash":
        info["cmd"] = str(inp.get("command") or "")[:400]
        if inp.get("description"):
            info["what"] = " ".join(str(inp["description"]).split())[:140]
    path = str(inp.get("file_path") or inp.get("notebook_path") or "")
    if path:
        info["file"] = path.rsplit("/", 1)[-1]
    edits = inp.get("edits") if name == "MultiEdit" and isinstance(inp.get("edits"), list) else (
        [inp] if name == "Edit" else [])
    if edits:
        add = rem = 0
        shown = []
        for e in edits:
            if not isinstance(e, dict):
                continue
            old, new = str(e.get("old_string") or "").splitlines(), str(e.get("new_string") or "").splitlines()
            for d in difflib.ndiff(old, new):
                if d.startswith("+ "):
                    add += 1
                elif d.startswith("- "):
                    rem += 1
                else:
                    continue
                if len(shown) < 16:
                    shown.append(d[:2] + d[2:][:200])
        info.update(add=add, **{"del": rem}, diff="\n".join(shown))
    elif name == "Write":
        body = str(inp.get("content") or "").splitlines()
        info.update(add=len(body), diff="\n".join("+ " + x[:200] for x in body[:14]), new=True)
    return info


# Helper agents (helpers.py, 2026-11-11): the lead hands a piece of the job to a helper (Claude Code's Agent tool), and
# the chat shows each as a card: what it's doing while it works, then its model, steps, time and report.
HELPER_TOOLS = ("Agent", "Task")
HANDBACK_RE = re.compile(r"^\[Subagent hand-back\].*?The report follows:\n", re.S)
HELPER_TOOLS_RE = re.compile(r"^\s*<tools-used-before-summary>.*?</tools-used-before-summary>\s*", re.S)
HELPER_TAIL_RE = re.compile(r"\nagentId: \S+\s*(<usage>.*?</usage>)?\s*$", re.S)


def helper_card(inp: dict, items: list) -> tuple:
    since = max((k for k, (who, _) in enumerate(items) if who == "you"), default=-1)
    n = 1 + sum(1 for who, _ in items[since + 1:] if who == "helper")  # Helper 1, 2, 3 within his message's turn
    # a worker edits, a helper only reads (helpers.plan names the kinds worker… and helper…)
    kind = "worker" if str(inp.get("subagent_type") or "").startswith("worker") else "helper"
    return ("helper", json.dumps({"n": n, "what": str(inp.get("description") or "").strip()[:120],
                                  "task": str(inp.get("prompt") or "").strip()[:4000], "state": "working",
                                  **({"kind": kind} if kind == "worker" else {})}))


def task_card(inp: dict, items: list) -> tuple:
    """A ChatGPT or Gemini worker (workers.py, the lead's give_task): the same card as a Claude worker's, numbered
    with them. "worker": the lead's word for it, until its result says the model."""
    since = max((k for k, (who, _) in enumerate(items) if who == "you"), default=-1)
    n = 1 + sum(1 for who, _ in items[since + 1:] if who == "helper")
    return ("helper", json.dumps({"n": n, "what": str(inp.get("title") or "").strip()[:120],
                                  "task": str(inp.get("task") or "").strip()[:4000], "state": "working",
                                  "kind": "worker", "outside": str(inp.get("worker") or "")[:60]}))


def board_card(posted: dict, said: str = "") -> dict | None:
    """The contract board the lead posted (board.Board.post): each piece's id, title, worker, files and what it
    exposes, and what they share, for his card (web/app.html contractHtml; "board" is the draft board's). said: the
    board's answer, which names each piece's id ("P1 = Receipt"): a board posted again keeps a piece's id and gives a
    new one the next number, so ids by position were wrong (the medium review). An answer without them: P1, P2…"""
    given = {" ".join(t.split()).lower(): pid for pid, t in re.findall(r"\b(P\d+) = ([^;\n]+?)(?=;|\.$|\.\s|$)", str(said or ""))}
    pieces = posted.get("pieces") if isinstance(posted, dict) else None
    if not isinstance(pieces, list) or not pieces:
        return None
    out = []
    for k, x in enumerate(pieces, start=1):
        if not isinstance(x, dict) or not str(x.get("title") or "").strip():
            continue
        owns = x.get("owns")
        owns = [owns] if isinstance(owns, str) else owns if isinstance(owns, list) else []
        title = " ".join(str(x["title"]).split())
        out.append({"id": given.get(title.lower(), f"P{k}"), "title": title[:160],
                    "worker": str(x.get("worker") or "")[:60], "owns": [str(o)[:200] for o in owns[:20]],
                    "exposes": " ".join(str(x.get("exposes") or "").split())[:600]})
    return {"pieces": out, "shared": " ".join(str(posted.get("shared") or "").split())[:1200]} if out else None


TASK_HEAD_RE = re.compile(r"^Task \d+, [^\n]*?'s report:\n\n")
BOARD_CARRY_ON = "(From ai: your workers carry on"  # (board.CARRY_ON) a give_task result that isn't a report
# give_task again: n for a worker still working, or one that had reported: a note (workers.TOLD, TOO_LATE,
# board.LATE_ANSWER), never a card of its own
NOTE_RESULT_RE = re.compile(r"^(Told task \d+ \(|Task \d+ \([^)]*\) had already finished before your note|"
                            r"Task \d+ has already reported, so your answer)")


def task_done(card: tuple, block: dict) -> tuple | None:
    import workers
    c = json.loads(card[1])
    said = _text_of(block.get("content")).strip()
    c.pop("now", None)
    if HELPER_STOPPED_RE.match(said):  # he pressed Stop, or a message stopped the step: not a failure
        c.update(state="stopped", report="")
        return ("helper", json.dumps(c))
    text, meta = workers.meta_of(said.replace(workers.CARRIED, ""))
    if block.get("is_error") and not meta and HELPER_NOT_STARTED_RE.search(said[:600]):
        return None
    at = text.rfind("\n\n" + workers.FACTS)  # ai's own facts for the lead (the files, the steps) aren't its report
    report = TASK_HEAD_RE.sub("", text[:at] if at >= 0 else text).strip()
    if meta.get("edit") is False:  # a helper that only reads
        c.pop("kind", None)
    failed = bool(block.get("is_error")) or meta.get("state") == "failed"
    c.update(state="failed" if failed else "done", report=(report or text)[:20000], ms=meta.get("ms"),
             steps=meta.get("steps"), files=[str(x) for x in (meta.get("files") or [])][:40])
    if meta.get("model"):
        c["model"] = str(meta["model"])
    if meta.get("cost"):
        c["cost"] = meta["cost"]
    for k in ("recent", "paused", "began", "last", "worker", "shared"):  # (live only: its lane while it worked)
        c.pop(k, None)
    for k in ("rohit", "rohit_got", "from"):  # the war room's record of it (workers.result_text)
        if meta.get(k):
            c[k] = meta[k]
    if meta.get("n"):
        c["tn"] = meta["n"]
    if meta.get("paused"):
        c["paused_s"] = meta["paused"]
    return ("helper", json.dumps(c))


def _alive(pid) -> bool:
    """The job that wrote a worker's progress is still running (no pid: an older file, taken as alive)."""
    import os
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


WR_LIVE = ("tn", "paused", "recent", "files", "began", "last", "from", "worker", "shared", "pid")  # ("tn": its task number
# in the job, which the war room's controls name; the card's own "n" is its number in his message's turn)


def task_progress(waiting: dict, items: list, running: bool = True) -> None:
    """Each outside worker still working: its steps so far and the latest (workers.py keeps them in
    runs/workers/<the task's key>.json while it works). running: the chat's job is still going. A card with no
    result in a chat that isn't running was cut off with its job (Stop under a ChatGPT lead writes no result for it:
    a real run, 2026-11-22, left its card "working" for good): it reads stopped."""
    import workers
    runs = Path.home() / ".config" / "claude-agent" / "runs"
    for card in waiting.values():
        c = json.loads(card[1])
        got = workers.progress(runs, c.get("task") or "")
        if not got and not running:
            c.update(state="stopped", report="")
            for at, it in enumerate(items):
                if it is card:
                    items[at] = ("helper", json.dumps(c))
                    break
            continue
        if not got:
            continue
        c.update(steps=got.get("steps"), now=str(got.get("now") or ""))
        for k in WR_LIVE:  # the war room's lane (workers.give): task number, paused, last lines, ticks, files
            if k in got:
                c[k] = got[k]
        if got.get("model"):  # (handed to another model: its new one)
            c["model"] = str(got["model"])
        dead = not _alive(got.get("pid"))  # its job died before saying how its pieces ended (the medium review)
        if got.get("end") or dead:  # its run has ended and the lead hasn't collected the report yet (or never will)
            c["state"] = "reported" if got.get("end") == "reported" and running and not dead else "stopped"
            c.pop("tn", None)  # (no controls: they'd reach the next job's task with that number)
            c.pop("now", None)
            if c["state"] == "stopped":
                c["report"] = ""
        if got.get("edit") is False:
            c.pop("kind", None)
        for at, it in enumerate(items):
            if it is card:
                items[at] = ("helper", json.dumps(c))
                break


# what Claude Code hands back for a helper whose step was stopped: its interrupt words, never a report
HELPER_STOPPED_RE = re.compile(r"\s*(The user doesn't want to proceed with this tool use|\[Request interrupted by user)")


# a call that never started: over the limit (helpers.FULL), or held back for his unanswered message. Not a worker
# that failed: no card (the xhigh review, 2026-11-22: each showed as "didn't finish")
HELPER_NOT_STARTED_RE = re.compile(r"already working, the most \w+ allows at once|^Not run yet: |^No such worker\.|"
                                   r"^Not started yet: another worker is already working, and pieces|"
                                   r"^Not started yet: pieces that work at the same time go to the plan court|"
                                   r"^Write the task: |^Task \d+ (wasn't this worker's|left no conversation)", re.M)


def subagent_cost(f: Path | None, agent_id: str) -> float:
    """About what a Claude helper or worker cost: its own record's token counts at the API's prices (Claude Code's
    result for it carries only its last message's). Each message once: a streamed message repeats on several lines."""
    if not f or not agent_id:
        return 0.0
    seen: dict = {}
    try:
        with open(f.with_suffix("") / "subagents" / f"agent-{agent_id}.jsonl", errors="replace") as fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    msg = json.loads(line).get("message") or {}
                except ValueError:
                    continue
                if isinstance(msg.get("usage"), dict) and msg.get("model") and msg.get("model") != "<synthetic>":
                    seen[msg.get("id") or len(seen)] = _usage_cost(str(msg["model"]), msg["usage"])
    except OSError:
        return 0.0
    return sum(seen.values())


def helper_done(card: tuple, block: dict, meta, f: Path | None = None) -> tuple | None:
    c = json.loads(card[1])
    meta = meta if isinstance(meta, dict) else {}
    said = _text_of(block.get("content")).strip()
    if block.get("is_error") and HELPER_NOT_STARTED_RE.search(said[:600]):
        return None
    kind = str(meta.get("agentType") or "")  # the kind it really ran as (ai may have changed the lead's word for it)
    if kind.startswith("worker"):
        c["kind"] = "worker"
    elif kind.startswith("helper"):
        c.pop("kind", None)
    report = _text_of(meta.get("content")).strip() if meta.get("content") else \
        HELPER_TAIL_RE.sub("", HANDBACK_RE.sub("", said)).strip()
    # Claude Code's own line ahead of a report whose helper used tools (seen 2026-11-22, SDK 0.2.187): not its words
    report = HELPER_TOOLS_RE.sub("", report).strip()
    if said.startswith("Async agent launched"):  # (a chat from the Claude app: a helper left in the background)
        c.update(state="background")
        return ("helper", json.dumps(c))
    if HELPER_STOPPED_RE.match(said):  # he pressed Stop (or a message stopped the step): not a failure (2026-11-11)
        c.update(state="stopped", report="")
        c.pop("now", None)
        return ("helper", json.dumps(c))
    failed = bool(block.get("is_error")) or meta.get("status") not in (None, "completed")
    c.update(state="failed" if failed else "done", report=(report or said)[:20000],
             model=str(meta.get("resolvedModel") or ""), ms=meta.get("totalDurationMs"),
             tokens=meta.get("totalTokens"), steps=meta.get("totalToolUseCount"))
    cost = subagent_cost(f, str(meta.get("agentId") or ""))
    if cost:
        c["cost"] = round(cost, 4)
    c.pop("now", None)
    return ("helper", json.dumps(c))


def helper_progress(f: Path, waiting: dict, items: list) -> None:
    """Each helper still working: its steps so far and the latest, read from Claude Code's file for it
    (<session>/subagents/agent-<id>.jsonl, named by toolUseId in its .meta.json)."""
    folder = f.with_suffix("") / "subagents"
    try:
        metas = list(folder.glob("agent-*.meta.json"))
    except OSError:
        return
    for m in metas:
        try:
            use = json.loads(m.read_text()).get("toolUseId")
        except (OSError, ValueError):
            continue
        card = waiting.get(use)
        if card is None:
            continue
        steps, latest, model = 0, "", ""
        try:
            with open(m.with_name(m.name.replace(".meta.json", ".jsonl")), errors="replace") as fh:
                for line in fh:
                    if '"tool_use"' not in line and '"model"' not in line:
                        continue
                    try:
                        msg = json.loads(line).get("message") or {}
                    except ValueError:
                        continue
                    model = str(msg.get("model") or model) if msg.get("model") != "<synthetic>" else model
                    for b in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
                        if isinstance(b, dict) and b.get("type") == "tool_use":
                            steps += 1
                            inp = b.get("input") or {}
                            latest = str(inp.get("description") or inp.get("command") or inp.get("file_path")
                                         or inp.get("pattern") or b.get("name") or "")
        except OSError:
            continue
        c = json.loads(card[1])
        c.update(steps=steps, now=" ".join(latest.split())[:120], model=model)
        for at, it in enumerate(items):
            if it is card:
                items[at] = ("helper", json.dumps(c))
                break


def transcript(session_id: str | None, turns: int = TRANSCRIPT_TURNS,
               before: float | None = None, live: dict | None = None,
               rich: bool = False, running: bool = True) -> tuple[list[tuple[str, str]], int]:
    """([(who, text)], how many earlier messages were left out). who: "you", "claude", "step" (a tool call) or
    "image" (text is the path of a picture: one you attached, or a screenshot Claude took or looked at).
    before: only what was said before then (the window shows the last job from its own log).
    live: filled with "tasks" (Claude's task list as it stands; one left finished when you send a new message is
    no longer shown) and "now" (its latest step, as the log names it), for the window's card and working line.
    rich: for the window's work cards: every step is its own ("step", JSON) item with its details (what it ran,
    whether it failed, how much it printed, lines added and removed), never merged into "+N more steps", and
    `turns` counts only messages."""
    f = session_file(session_id)
    details: dict = {}  # tool_use id -> its step's details (rich): filled in further when its result comes
    shell_counts = step_stats(session_id) if rich else {}
    tasks: list = []
    # Task list calls count only once they ran: one held back by ai, refused or stopped with Esc never changed the
    # list, and Claude Code numbers only the tasks it really made. Each waits here (by tool_use id) for its result.
    task_calls: dict = {}
    now = ""
    now_at: float | None = None  # when that step was given: a new run never shows the last run's (webapp.now_line)
    if not f:
        return [], 0
    items: list[tuple[str, str]] = []
    pictures: dict = {}  # the latest pictures' data by key; only those still in view are written out
    # A message sent mid-run that Claude took in without writing a word back looked ignored (2026-10-30). Unless
    # Claude writes something before its next step, a receipt under the message says it was read.
    heard = {"waiting": False}
    # A message too big for a full chat: Claude Code writes "Prompt is too long" as if Claude said it, then ai compacts
    # the chat and sends the same message again (agent.py). Once the compaction follows, neither the error nor the
    # message a second time is shown (Rohit saw both, 2026-11-09): "user" his last message as written, "bubble" the
    # error's item, "resend" the message expected again after the summary.
    overflow: dict = {"user": None, "bubble": None, "resend": None}
    shrunk: dict = {}  # "meta": the sizes from the compaction's boundary record, until its summary comes
    steps_at: dict[str, tuple[int, int | None]] = {}  # tool_use id -> (its step's place, the receipt it brought)
    # No question left behind: his numbered mid-run messages (numbers run on across the chat's jobs) and Claude's
    # answer_rohit replies, each counted once the tool took it (one it turned down never answered anything).
    questions: dict[int, dict] = {}
    # A question in the message that started a job, answered early as message 0 (agent.OPENING_RULE): drawn under that
    # message like a numbered one, with a number of its own below zero (unique in the chat, never a real [#n]).
    opening: dict = {"said": None, "n": None, "seq": 0, "of": {}}

    def opening_number() -> int:
        if opening["said"] is None:
            return 0  # no message of his to put it under: dropped, as a wrong number is
        if opening["n"] is None:
            opening["seq"] -= 1
            opening["n"] = opening["seq"]
            opening["of"][opening["n"]] = opening["said"]
        return opening["n"]
    asks_at: dict[str, int] = {}  # a card's tool_use id -> its place, so a card ai held back can be taken out again
    replies: dict[str, tuple] = {}  # tool_use id -> (number, kind, reply), until its result says it was taken
    teamq: dict[str, str] = {}  # an ask_teammate call's id -> its question, until its answer comes (Team mode)
    teamcut: dict[str, tuple] = {}  # one stopped before its answer came -> its card, for the answer that comes later
    # a turn ai started to ask for a card (OFFER_RE): where it starts among the items. A one-line "Understood." there,
    # before any card, is its reply to ai, not to him (2026-11-14, a typed question that wasn't one)
    card_turn = {"at": None}
    helperq: dict[str, tuple] = {}  # a helper's (Agent call's) id -> its card, until its report comes (helpers.py)
    taskq: dict[str, tuple] = {}  # an outside worker's (give_task call's) id -> its card, until its report comes
    # give_task workers whose call was stopped by a message of his: they carry on (workers.Pool), so their cards stay
    # "working" and get their own reports when the lead collects them (a real run, 2026-11-22: both read "stopped"
    # and the reports sat on a third card)
    carried: list = []
    collectq: set = set()  # the lead's collecting calls (give_task waiting): no card of their own
    courtq: set = set()  # the lead's plan court calls (court.py): the card for points in dispute comes with a result
    boardq: dict = {}  # the lead's contract_board calls (board.py) -> what it posted: a card once it's taken
    peerq: dict[str, str] = {}  # a message_other_chat call's id -> its message, until it's known to be sent (peers.py)
    wakeq: dict[str, str] = {}  # a wake_me call's id -> its note, until its result says whether it was set (wakeups.py)
    gdocq: dict[str, str] = {}  # a create_google_doc call's id -> the title it asked for (gdocs.py)
    linkq: dict[str, tuple] = {}  # an ask_earlier_chat or share_with_earlier_chat call's id -> (tool, input) (history.py)

    def asked_mid_run(text: str):
        text = URGENT_TAIL.sub("", text)  # ai's note on an urgent message is not his words either
        found = numbered(text)
        for n, words in found.items():  # (seen again, say re-sent after a compaction: what it got stays)
            questions.setdefault(n, {"n": n, "q": words, "status": "waiting", "reply": "", "promise": "", "at": None})
        said = Said(unnumbered(text).strip())
        said.numbers = tuple(found)
        return said

    def picture(key: str, block: dict) -> None:
        source = block.get("source") or {}
        if source.get("type") == "path" and source.get("path"):  # a ChatGPT job's screenshot, kept by ai (codex_agent.py)
            pictures[key] = ("path", str(source["path"]))
            items.append(("image", key))
            return
        if source.get("type") == "base64" and source.get("data"):
            pictures[key] = (source.get("media_type") or "image/png", source["data"])
            if len(pictures) > 80:
                pictures.pop(next(iter(pictures)))
            items.append(("image", key))

    # when each item was said (Rohit, 2026-11-08: "show time also against messages"): by the item itself, since items
    # are inserted and taken out again further down; "keep" holds every one, so no id is reused for a newer one
    said_at: dict[int, float] = {}
    keep: list = []
    at_ts: float | None = None
    # the "queued_command" records (his message's blocks kept apart, pictures included: queued_pictures), matched to the
    # message by its text: Claude Code writes one before or, mostly since 2.1.32x, just after the message it took in,
    # and several can wait at once (a task notification, then his message)
    queued_recs: dict[str, tuple[int, list]] = {}  # a record whose message hasn't been taken in yet
    queued_wait: dict[str, tuple[tuple, str]] = {}  # a message taken in whose record hasn't come: (its last item, words)

    def add_pictures(at_line: int, blocks, raw: str, words: str, after=None) -> None:
        """His pictures under his message: at the end, or right after `after` (his bubble or its last video)."""
        start = len(items)
        for k, b in queued_pictures(blocks, raw, words):
            picture(f"{at_line}-{k}", b)
        if after is None or len(items) == start:
            return
        new = items[start:]
        del items[start:]
        i = next((j for j in range(len(items) - 1, -1, -1) if items[j] is after), None)
        if i is None:
            items.extend(new)
            return
        items[i + 1:i + 1] = new
        if heard.get("at") is not None and heard["at"] > i:  # the receipt's place moves down with them
            heard["at"] += len(new)
    parts_next: list[dict] = []  # a joined message's parts (split_parts), each read next as if it had come alone
    turned: set = set()  # joined messages whose new turn was taken (the task list carries over once a message)

    def new_turn(d: dict) -> bool:
        """This record starts a new turn for the task list: always, or for a joined message only at the first part
        that is his words or a teammate's item (other chats' notes can come first: the review, 2026-11-29)."""
        rec = d.get("_rec")
        if rec is None:
            return True
        if rec in turned:
            return False
        turned.add(rec)
        return True

    def records(fh):
        for n, line in enumerate(fh):
            yield n, line
            while parts_next:
                yield n, parts_next.pop(0)

    try:
        with open(f, errors="replace") as fh:
            for n, line in records(fh):
                for it in items[-12:]:  # what the record before added (a record adds a few items at most)
                    if id(it) not in said_at and at_ts:
                        said_at[id(it)] = at_ts
                        keep.append(it)
                try:
                    d = line if isinstance(line, dict) else json.loads(line)
                except ValueError:
                    continue
                at_ts = _when(d["timestamp"]) if d.get("timestamp") else at_ts
                kind = d.get("type")
                if before and d.get("timestamp") and (_when(d["timestamp"]) or 0) >= before - 1:
                    break
                content = d.get("message", {}).get("content")
                if kind == "system" and d.get("subtype") == "compact_boundary":
                    meta = d.get("compactMetadata") or {}
                    if meta.get("summary") is False:  # a ChatGPT chat's (codex_agent.Mirror): no summary to show
                        shrunk["codex"] = dict(meta)
                        item = ("compacted", compacted_line(meta)) if rich else (
                            "step", "(the conversation was compacted here to make room)")
                        items.append(item)
                        shrunk["codex_item"] = item  # its size after comes later (compact_after)
                    else:
                        shrunk["meta"] = meta  # its sizes, for the line above the memory card
                        shrunk["at"] = at_ts  # when, to tell ai's idle compaction (was_idle_compact)
                    continue
                if kind == "system" and d.get("subtype") == "compact_after":
                    item, meta = shrunk.pop("codex_item", None), shrunk.pop("codex", None)
                    line = compacted_line({**(meta or {}), "postTokens": d.get("postTokens")}) if meta else None
                    for i in range(len(items) - 1, -1, -1):
                        if item is not None and line and items[i] is item:
                            saved = json.loads(line).get("saved")
                            items[i] = ("compacted", line) if rich else (
                                "step", "(the conversation was compacted here to make room"
                                        + (f", about {k_tokens(saved)} tokens saved)" if saved else ")"))
                            break
                    continue
                if kind in ("user", "assistant") and not d.get("isCompactSummary"):
                    shrunk.pop("meta", None)  # (its summary comes next, maybe after attachments: never on a later one)
                if kind == "attachment" and (d.get("attachment") or {}).get("type") == "queued_command":
                    blocks = (d.get("attachment") or {}).get("prompt")
                    if isinstance(blocks, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in blocks):
                        key = "\n".join(b.get("text", "") for b in blocks
                                        if isinstance(b, dict) and b.get("type") == "text").strip()
                        if key in queued_wait:
                            after, words = queued_wait.pop(key)
                            add_pictures(n, blocks, key, words, after)
                        else:
                            queued_recs[key] = (n, blocks)
                    continue
                if kind == "queue-operation" and d.get("reason") == "absorbed_mid_turn" and d.get("content"):
                    raw = str(d["content"])
                    peer_said = _peer_items(raw)  # the other chat in this project, or its arrival: not his words
                    if peer_said:
                        items += [it for it in peer_said if it[0] != "peer" or it not in items]  # sent again as urgent
                        continue
                    team_said = _team_items(raw, f)  # a teammate's review taken in at a step: its card, then his words
                    if team_said:  # (2026-11-09: a review re-sent after a compaction showed as one bubble of his)
                        items += team_said
                        if any(w == "you" for w, _t in team_said):
                            heard["waiting"], heard["at"] = True, len(items)
                        continue
                    if raw.lstrip().startswith(SENT_BACK):  # agent.interim_note / the no-answer ask: ai's, not his
                        items.append(("note", sent_back_line(raw)))
                        continue
                    if raw.lstrip().startswith(("(From ai: you changed the project, but",
                                                     "(From ai: you haven't written the joint answer block")):
                        items.append(("note", "📋 ai asked it for the case table" if "changed the project" in raw[:60]
                                      else "📋 ai asked it for the joint answer block"))  # agent.gap_note: not his words
                        continue
                    if raw.lstrip().startswith(("(From ai, report check:", "(From ai, project checks:")):
                        import reportgate
                        items.append(("note", reportgate.shown(raw)))
                        continue
                    if raw.lstrip().startswith("(From ai, your finish bar:"):  # finishbar.py's send-back, at a step
                        import finishbar
                        items.append(("note", finishbar.shown(raw)))
                        continue
                    if phone_note(raw):  # ai's "your Pixel is free now", taken in at a step: a note, not his words
                        items.append(("note", phone_note(raw)))
                        continue
                    if REMIND_RE.match(raw):  # ai's reminder, taken in at a step: not his words, and no new message
                        items.append(("note", "ai reminded it to answer the other chat" if "from other chats" in raw[:120]
                                      else "ai reminded Claude to answer you"))
                        continue
                    if BUMP_RE.match(raw):  # his "Make urgent": the message again, not a new one of his
                        items.append(("note", f"⚡ You marked {BUMP_RE.match(raw).group(1)} urgent: its step was stopped"))
                        continue
                    if OVERLOAD_RE.match(raw):  # ai's note after an overload: not his words
                        items.append(("note", overload_said(raw)))
                        continue
                    if LIMIT_RE.match(raw):  # ai's note after a plan limit reset (limitwait.py): not his words
                        items.append(("note", limit_said(raw)))
                        continue
                    body, notes = split_videos(MAIL_NOTE_RE.sub("", WORKERS_NOTE.sub("", raw)))  # without ai's notes: only his words
                    text, bumped = split_bump(body.strip())
                    text, videos = take_videos(text, notes)
                    if text and not text.startswith("<"):  # a message sent while Claude was working (not a task note)
                        if MAIL_NOTE_RE.match(raw):
                            text = asked_mid_run(text)
                        items.append(("you", text))
                        items += [("video", v) for v in videos]  # (the page draws them inside his bubble's box)
                        if "[picture " in text or not MAIL_NOTE_RE.match(raw):  # (the Claude app's own: no marks)
                            rec = queued_recs.pop(raw.strip(), None)
                            if rec:
                                add_pictures(rec[0], rec[1], raw, text)
                            else:
                                queued_wait[raw.strip()] = (items[-1], str(text))
                        if bumped:
                            items.append(("note", f"⚡ You marked {bumped} urgent: its step was stopped"))
                        heard["waiting"], heard["at"] = True, len(items)  # where the receipt goes: right under it
                elif kind == "attachment" and (d.get("attachment") or {}).get("type") == "hook_additional_context":
                    # the loop breaker's note after a step (loops.py, agent.py's loop_after): ai's, shown as a note
                    for said in (d["attachment"].get("content") or []):
                        line = loops.note_item(str(said))
                        if line:
                            items.append(("note", line))
                        for chunk in re.split(r"\n\n(?=\(From ai, chat history: )", str(said)):
                            heads = history.note_item(chunk)  # which chat changed the file it opened (history.py)
                            if heads:
                                items.append(("link", json.dumps(heads)))
                elif kind == "user" and d.get("isCompactSummary"):
                    if overflow["bubble"] is not None:  # compacted because the last message didn't fit
                        for i in range(len(items) - 1, -1, -1):
                            if items[i] is overflow["bubble"]:
                                del items[i]
                                break
                        overflow["bubble"], overflow["resend"] = None, overflow["user"]
                    # "Compacted chat · saved 181.1k tokens" (Rohit, 2026-11-11, liked it in the Claude app), then the memory
                    # card (2026-11-08): what the chat kept when it was compacted, to read and check
                    line = compacted_line(shrunk.pop("meta", None), was_idle_compact(session_id, shrunk.pop("at", None)))
                    if rich and line:
                        items.append(("compacted", line))
                    items.append(("memory", memory_text(_text_of(content))) if rich else
                                 ("step", "(the conversation was summarised here to make room"
                                          + (f", {k_tokens(json.loads(line)['saved'])} tokens saved)"
                                             if line and "saved" in json.loads(line) else ")")))
                    heard["waiting"] = False  # a receipt below the summary line would be under the wrong thing
                elif kind == "user" and not d.get("isMeta") and not d.get("isVisibleInTranscriptOnly"):
                    text = without_turn_notes(_text_of(content).strip())
                    if text and not text.startswith("<") and not d.get("_part"):  # (the /compact command's own lines start with "<")
                        resent, overflow["resend"] = overflow["resend"] is not None and text == overflow["resend"], None
                        if resent:
                            continue  # ai sending the message that didn't fit again: it is shown once, above
                        overflow["user"] = text
                    parts = [] if d.get("_part") or not text or text.startswith("<") else split_parts(text)
                    if len(parts) > 1:  # several waiting things in one message: each read next, as if alone
                        # Each picture or video goes with the part whose words come right after it: Claude Code saves
                        # each queued message as its pictures, then its words (2026-11-22, two messages of his with a
                        # screenshot each: both had gone under the first). Every block keeps its place, so a picture's
                        # key (record-block) and a video's notes and frames are as before; the rest of a part's blocks
                        # are "gone" placeholders, which nothing reads.
                        def his(p):  # his own words: not one of ai's items (his mid-run message and LEAD_MARK's are his)
                            return not p.startswith("(") or bool(MAIL_NOTE_RE.match(p)) or p.startswith(peers.LEAD_MARK)

                        def named(ps):  # the part that names a picture or video, else the first of his
                            return next((i for i, p in enumerate(ps) if "[picture " in p or VIDEO_MARK.search(p)),
                                        next((i for i, p in enumerate(ps) if his(p)), 0))
                        blocks = content if isinstance(content, list) else []
                        owner, first_of, cur, pend, seen = {}, {}, -1, [], False
                        for k, b in enumerate(blocks):
                            if not isinstance(b, dict):
                                continue
                            t = b.get("text", "") if b.get("type") == "text" else None
                            if t is None or VIDEO_BLOCK.match(t) or not SYSTEM_NOTE.sub("", t).strip():
                                if t is None or VIDEO_BLOCK.match(t):
                                    pend.append(k)
                                continue
                            sub = split_parts(t.strip())
                            lo = cur + 1 if (not seen or PART_HEAD.match("\n" + t.strip())) else max(cur, 0)
                            seen = True
                            for j in range(len(sub)):
                                first_of.setdefault(lo + j, k)
                            for x in pend:
                                owner[x] = lo + named(sub)
                            pend, cur = [], lo + len(sub) - 1
                        for x in pend:  # after the last words: with the part naming them
                            owner[x] = named(parts)
                        if cur + 1 != len(parts):  # the blocks don't line up with the parts: all with the part naming them
                            owner = {x: named(parts) for x in owner}
                            first_of = {}

                        def part_content(i, p):
                            out = [b if owner.get(k) == i else {"type": "gone"} for k, b in enumerate(blocks)]
                            if i in first_of:
                                out[first_of[i]] = {"type": "text", "text": p}
                                return out
                            return out + [{"type": "text", "text": p}]
                        parts_next.extend({**d, "message": {**(d.get("message") or {}), "content": part_content(i, p)},
                                           "_part": True, "_rec": n} for i, p in enumerate(parts))
                        continue
                    videos = _videos_of(content)
                    if videos:
                        text = re.sub(r"\s*\[video \d+\]", "", text).strip()
                    attached = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image"
                                                                for b in content)
                    lead, text = peers.split_lead(text)  # messages left for it while it waited, ahead of his words
                    if lead:
                        items += _peer_items(lead)
                    if text.startswith(peers.LEAD_MARK):  # (a part on its own: split_parts) his message follows it
                        text = text[len(peers.LEAD_MARK):].strip()
                    peer_said = _peer_items(text)  # the other chat in this project (peers.py), or its arrival
                    if peer_said:
                        items += [it for it in peer_said if it[0] != "peer" or it not in items]  # sent again as urgent
                        continue
                    team_said = _team_items(text, f)  # Team mode: the teammate's review, or its answer to him
                    if team_said:
                        heard["waiting"] = False
                        tasks = _tasks_new_turn(tasks) if new_turn(d) else tasks  # (once a message, not a part)
                        task_calls.clear()
                        items += team_said
                        continue
                    if text and loops.note_item(text):  # the loop breaker's note, steered into a ChatGPT turn
                        items.append(("note", loops.note_item(text)))
                        continue
                    if text and text.startswith(history.NOTE_HEAD):  # chat-history notes steered into a ChatGPT turn
                        for chunk in re.split(r"\n\n(?=\(From ai, chat history: )", text):
                            heads = history.note_item(chunk)
                            if heads:
                                items.append(("link", json.dumps(heads)))
                        continue
                    if text and text.lstrip().startswith(SENT_BACK):  # agent.interim_note / the no-answer ask
                        items.append(("note", sent_back_line(text)))
                        heard["waiting"] = False
                        continue
                    if text and text.lstrip().startswith(("(From ai: you changed the project, but",
                                                     "(From ai: you haven't written the joint answer block")):
                        items.append(("note", "📋 ai asked it for the case table" if "changed the project" in text[:60]
                                      else "📋 ai asked it for the joint answer block"))  # agent.gap_note: not his words
                        heard["waiting"] = False
                        continue
                    if text and text.lstrip().startswith(("(From ai, report check:", "(From ai, project checks:")):
                        import reportgate  # reportgate.py's send-backs: ai's notes, not his words
                        items.append(("note", reportgate.shown(text)))
                        heard["waiting"] = False
                        continue
                    if text and text.lstrip().startswith("(From ai, your finish bar:"):  # finishbar.py's send-back
                        import finishbar
                        items.append(("note", finishbar.shown(text)))
                        heard["waiting"] = False
                        continue
                    if text and REMIND_RE.match(text):  # ai reminding Claude of a message it hadn't answered
                        items.append(("note", "ai reminded it to answer the other chat" if "from other chats" in text[:120]
                                      else "ai reminded Claude to answer you"))
                        heard["waiting"] = False
                        continue
                    if text and BUMP_RE.match(text):  # his "Make urgent": the message again, not a new one of his
                        items.append(("note", f"⚡ You marked {BUMP_RE.match(text).group(1)} urgent: its step was stopped"))
                        continue
                    if text and OFFER_RE.match(text):  # ai asking Claude to put an offer to him as a card
                        heard["waiting"] = False
                        card_turn["at"] = len(items)
                        continue
                    if text and OVERLOAD_RE.match(text):  # ai starting the turn again after an overload (agent.py)
                        items.append(("note", overload_said(text)))
                        continue
                    if text and LIMIT_RE.match(text):  # ai starting the chat again after a plan limit reset
                        items.append(("note", limit_said(text)))
                        continue
                    if text and LATE_ASK_RE.match(text):  # the teammate's late answer handed to the lead: on its card
                        continue
                    if text and MOVED_RE.match(text):  # Move to ai cloud: ai's note to the lead, not his words
                        items.append(("note", "☁ Moved here from your Mac: it carries on where it was" if "moved this" in text[:60]
                                      else "↩ Back on your Mac from ai cloud: it carries on where it was"))
                        continue
                    if text and ask_start(text):  # Ask both: ai's instructions to the lead, then his words
                        text = ask_start(text, strip=True)
                        if not text:
                            continue
                    if text and ask_missing(text):
                        items.append(("note", "💬 " + ask_missing(text)))
                        heard["waiting"] = False
                        continue
                    if text and both_start(text):  # Both review: ai's instructions, then his words
                        items.append(("note", "🔍 Both review: Claude and ChatGPT review this on their own, at the same "
                                              "time, then check each other's findings"))
                        text = both_start(text, strip=True)
                        if not text:
                            continue
                    if text and together_missing(text):  # Plan together without the teammate's half
                        items.append(("note", "🧭 " + together_missing(text)))
                        heard["waiting"] = False
                        continue
                    if text and both_missing(text):
                        items.append(("note", "🔍 " + both_missing(text)))
                        heard["waiting"] = False
                        continue
                    if text and (team_plan_start(text) or team_plan_more(text)):  # planning: ai's note, then his words
                        if team_plan_start(text) == "together":
                            items.append(("note", "🧭 Plan together: Claude and ChatGPT each plan this on their own, "
                                                  "then you get one joint plan"))
                        elif team_plan_start(text):
                            items.append(("note", "🧭 Plan first: the teammate critiques the plan before any code"))
                        text = PHONE_NOTE.sub("", "\n\n" + team_plan_strip(text)).strip()
                        if not text:
                            continue
                    phone = phone_note(text)
                    if phone:  # ai carried it on: the device it waited for is free, or he's back with it (phonequeue)
                        items.append(("note", phone))
                        continue
                    own = WAKEME_RE.match(text or "")
                    if own:  # its own wake-up (wakeups.WAKE_NOTE): ai's note, not his words
                        items.append(("note", f"⏰ ai woke this chat at the time it asked: {' '.join(own.group(1).split())}"))
                        continue
                    woke = WOKE_RE.match(text or "")
                    if woke:  # ai woke this chat (peers.WAKE_NOTE): its note, not his words (the review, 2026-11-22)
                        items.append(("note", f"🔀 ai carried this chat on by itself: «{woke.group(1)}» replied to the "
                                              f"message it was waiting for"))
                        continue
                    handed = FRESH_RE.search(text or "")
                    if handed:  # the Pricey warning's New chat (webapp.FRESH_NOTE): his words, then ai's handover note
                        items.append(("note", f"🆕 A new chat with a handover from «{handed.group(1)}», instead of "
                                              f"carrying that one on"))
                        text = text[:handed.start()].rstrip()
                        if not text:
                            continue
                    if text and text.lstrip().startswith("(From ai: your last run in this chat stopped unexpectedly"):
                        items.append(("note", "🔁 ai carried this chat on by itself: its last run stopped unexpectedly"))
                        continue  # (revive.py) ai's restart note and the ledger: not his words
                    if text:  # the task ledger handed over after a compaction (ledger.py): ai's note, not his words
                        was_ledger, rest = ledger.split_shown(text)
                        if was_ledger:
                            items.append(("note", ledger.NOTE_SHOWN))
                            text = rest
                            if not text:
                                continue
                    if text and SWITCH_RE.match(text):  # carried on at a new effort; his unread messages follow it
                        items.append(("note", f"Effort changed to {SWITCH_RE.match(text).group(1)}: Claude carried on"))
                        # what follows is his unread messages, then ai's phone note (not his words: shown as his
                        # message once, 2026-11-07, because with the switch note gone it no longer followed anything)
                        text = PHONE_NOTE.sub("", "\n\n" + SWITCH_RE.sub("", text, count=1)).strip()
                        if not text:
                            continue
                    if text and not text.startswith(("<", "[Request interrupted")):
                        mid_run = bool(MAIL_NOTE_RE.match(text))
                        text = MAIL_NOTE_RE.sub("", text)  # ai's note on a message sent mid-run is not his words
                        heard["waiting"] = False  # a new turn of his own: no receipt left over from the last one
                        # The tasks the last turn worked on carry on while any of them is unfinished (Claude often
                        # goes on with the next step after you answer); older ones and a finished list aren't shown
                        # again. A call that never got its result before this message never ran.
                        tasks = _tasks_new_turn(tasks) if new_turn(d) else tasks  # (once a message, not a part)
                        task_calls.clear()
                        now, now_at = "", None
                        words = PHONE_NOTE.sub("", re.sub(r"\[Image: source: [^\]]*\]\s*", "", WORKERS_NOTE.sub("", text))).strip()
                        words, bumped = split_bump(words)
                        said = asked_mid_run(words) if mid_run else Said(words)
                        if not mid_run and words:  # a job's first message: message 0 means this one now
                            opening.update(said=said, n=None)
                        items.append(("you", said or ("(a video)" if videos else "(a picture)")))
                        if bumped:
                            items.append(("note", f"⚡ You marked {bumped} urgent: its step was stopped"))
                    elif (attached or videos) and not text:
                        items.append(("you", "(a video)" if videos else "(a picture)"))
                    items += [("video", v) for v in videos]
                    frame = False  # the next picture is one of a video's frames: the video above stands for it
                    for k, b in enumerate(content if isinstance(content, list) else []):
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "text":
                            frame = bool(VIDEO_FRAME.match(b.get("text", "")))
                            continue
                        if frame and b.get("type") == "image":
                            frame = False
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in asks_at and b.get("is_error"):
                            # a card that wasn't shown: ai held it back (to be explained, or for its descriptions), or
                            # the call failed its check ("Input validation error"); it never reached him
                            at = asks_at.pop(b["tool_use_id"])
                            if at < len(items) and items[at][0] == "ask":
                                del items[at]
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in peerq:
                            said = peerq.pop(b["tool_use_id"])
                            got = re.match(r"Sent to «(.+?)»(?: in (.+?))?\. It reads", _text_of(b.get("content")).strip())
                            if got and not b.get("is_error"):  # turned down (nobody there, the limit): never sent
                                items.append(("peer", json.dumps({"dir": "to", "name": got.group(1), "text": said,
                                                                  **({"project": got.group(2)} if got.group(2) else {})})))
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in gdocq:  # gdocs.py: a 📄 card
                            title = gdocq.pop(b["tool_use_id"])
                            said = _text_of(b.get("content")).strip()
                            if title.startswith("\x00board:"):  # drafts.py
                                import drafts
                                got = drafts.MADE_RE.match(said)
                                items.append(("board", json.dumps({"title": title[7:], "id": got.group(2), "n": int(got.group(3))}
                                                                  if got and not b.get("is_error") else
                                                                  {"title": title[7:], "error": said[:400]})))
                                continue
                            if title.startswith("\x00w:"):  # gwork.py
                                kind = title[3:]
                                done = gwork.DONE_RE.match(said)
                                if done and not b.get("is_error"):
                                    items.append(("gwork", json.dumps({"kind": kind, "title": done.group(2),
                                                                       "label": done.group(3) or "", "url": done.group(4)})))
                                elif said:
                                    items.append(("gwork", json.dumps({"kind": kind, "error": said.split(". Tell Rohit")[0]})))
                                continue
                            asked = gdocs.ASKED_RE.match(said) if title in ("\x00edit", "\x00read") else None
                            if asked:  # his own doc: Allow / Not now (its answer read live from gdocs-asks.json)
                                items.append(("gdoc", json.dumps({"title": asked.group(1), "url": asked.group(2),
                                                                  "ask": asked.group(3),
                                                                  "status": gdocs.ask_status(asked.group(3)) or "asked"})))
                                continue
                            if title == "\x00read":
                                continue
                            if title == "\x00edit":  # edit_google_doc's change
                                up = gdocs.UPDATED_RE.match(said)
                                if up and not b.get("is_error"):
                                    tail = said.split("\nWhat changed:", 1)[1] if "\nWhat changed:" in said else ""
                                    rows = [x for x in tail.split("\n") if x[:2] in ("+ ", "− ")]
                                    items.append(("gdoc", json.dumps({"title": up.group(1), "url": up.group(2),
                                                                      "updated": True,
                                                                      "added": [x[2:] for x in rows if x[0] == "+"],
                                                                      "removed": [x[2:] for x in rows if x[0] == "−"]})))
                                elif said and said.startswith("Not changed"):
                                    items.append(("gdoc", json.dumps({"title": "", "updated": True,
                                                                      "error": said.split(". Tell Rohit")[0]})))
                                continue
                            got = gdocs.MADE_RE.match(said)
                            if got and not b.get("is_error"):
                                items.append(("gdoc", json.dumps({"title": got.group(1), "url": got.group(2)})))
                            elif said:  # not made: the card says why, so it's never silent
                                items.append(("gdoc", json.dumps({"title": title, "error": said.split(". Tell Rohit")[0]})))
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in linkq:
                            tool_name, linp = linkq.pop(b["tool_use_id"])
                            said = _text_of(b.get("content")).strip()
                            if tool_name == "ask_earlier_chat":
                                got = history.ASKED_RE.match(said)
                                items.append(("link", json.dumps({
                                    "kind": "asked", "q": str(linp.get("question") or "").strip(),
                                    "name": got.group(1) if got else str(linp.get("chat") or "").strip("«» "),
                                    "chat": got.group(2) if got else "",
                                    "text": said[got.end():] if got else said, "error": bool(b.get("is_error"))})))
                            else:
                                got = history.SHARE_RE.match(said)
                                sh = history.get_share(got.group(1)) if got and not b.get("is_error") else None
                                if sh:  # turned down (no such chat, too long): never offered
                                    items.append(("link", json.dumps({
                                        "kind": "share", "id": sh["id"], "chat": sh["to"], "name": sh["to_name"],
                                        "text": sh["text"], "status": sh.get("status") or "asked"})))
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in wakeq:  # wakeups.py
                            asked_note = wakeq.pop(b["tool_use_id"])
                            said_wake = _text_of(b.get("content")).strip()
                            # "Set: ai wakes this chat in 30 min" (and "at 14:20 (in 30 min)", said before 2026-11-24's fix)
                            m_at = re.match(r"Set: ai wakes this chat (?:at \d{1,2}:\d\d \()?in (\d+) min", said_wake)
                            m_off = re.match(r"Cancelled: the wake-up «(.+?)» won't come", said_wake)
                            if not b.get("is_error") and m_at:
                                import wakeups
                                items.append(("note", f"⏰ Set its own wake-up in {wakeups.span(int(m_at.group(1)))}: {asked_note}"))
                            elif not b.get("is_error") and m_off:  # wake_me with only cancel: one taken off
                                items.append(("note", f"⏰ Took off its own wake-up: {m_off.group(1)}"))
                            else:
                                items.append(("note", "⏰ Wake-up not set: " + said_wake.removeprefix("Not set: ")[:200]))
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in helperq:
                            card = helperq.pop(b["tool_use_id"])
                            done = helper_done(card, b, d.get("toolUseResult"), f)
                            for at, it in enumerate(items):
                                if it is card:
                                    if done is None:
                                        del items[at]
                                    else:
                                        items[at] = done
                                    break
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in boardq:
                            posted = boardq.pop(b["tool_use_id"])
                            said_board = _text_of(b.get("content"))
                            if not b.get("is_error") and said_board.startswith("Posted the contract board"):
                                card = board_card(posted, said_board)
                                if card:  # who owns which files and what each piece exposes (2026-11-23: it was only
                                    items.append(("contract", json.dumps(card)))  # in the log, never on his screen)
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in courtq:
                            import court
                            courtq.discard(b["tool_use_id"])
                            card = court.card_of(_text_of(b.get("content")))
                            if card:  # every objection and its answer; a button for each side on a point in dispute
                                items.append(("court", json.dumps(card)))
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in collectq:
                            import helpers
                            import workers
                            collectq.discard(b["tool_use_id"])
                            for part in _text_of(b.get("content")).split(workers.SEP):
                                meta = workers.meta_of(part)[1]
                                if not meta or not carried:
                                    continue
                                mine = helpers._short(str(meta.get("model") or ""))
                                first = str(meta.get("worker0") or "")  # (handed on in the war room: its first worker's)
                                card = next((c for c in carried if first and json.loads(c[1]).get("outside") == first), None) \
                                    or next((c for c in carried if json.loads(c[1]).get("outside") == mine), carried[0])
                                carried.remove(card)
                                done = task_done(card, {"content": [{"type": "text", "text": part.strip()}],
                                                        "is_error": meta.get("state") == "failed"})
                                for at, it in enumerate(items):
                                    if it is card:
                                        items[at] = done
                                        break
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in taskq:
                            card = taskq.pop(b["tool_use_id"])
                            said_now = _text_of(b.get("content")).strip()
                            if HELPER_STOPPED_RE.match(said_now) or said_now.startswith(BOARD_CARRY_ON):
                                # the lead's step was stopped, or it came back for a board question: the worker goes
                                # on, and its report comes with a later collection (the xhigh review: the card read
                                # "done" with the question as its report, and the real report was lost)
                                carried.append(card)
                                continue
                            if NOTE_RESULT_RE.match(said_now):  # a note for a worker, not a piece of its own
                                gone = json.loads(card[1]).get("n") or 0
                                at = next((k for k, it in enumerate(items) if it is card), None)
                                if at is not None:
                                    del items[at]
                                    for k in range(at, len(items)):  # the cards numbered after it, one down
                                        who, data = items[k]
                                        if who == "you":
                                            break
                                        if who == "helper":
                                            c2 = json.loads(data)
                                            if (c2.get("n") or 0) > gone:
                                                c2["n"] -= 1
                                                was, items[k] = items[k], ("helper", json.dumps(c2))
                                                for q, held in list(taskq.items()):  # (one still waiting keeps its
                                                    if held is was:  # place, found by the same card)
                                                        taskq[q] = items[k]
                                                for q, held in list(helperq.items()):
                                                    if held is was:
                                                        helperq[q] = items[k]
                                                carried[:] = [items[k] if held is was else held for held in carried]
                                continue
                            done = task_done(card, b)
                            for at, it in enumerate(items):
                                if it is card:
                                    if done is None:
                                        del items[at]
                                    else:
                                        items[at] = done
                                    break
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in teamq:
                            q = teamq.pop(b["tool_use_id"])
                            answer = ASKED_TAIL_RE.sub("", _text_of(b.get("content"))).strip()  # ai's note to the lead isn't his
                            failed = bool(b.get("is_error"))
                            if answer.lower().startswith("prompt is too long"):  # before 2026-11-11: an error passed on as its answer
                                answer, failed = "No answer: its conversation had grown too long for it.", True
                            if failed and answer.startswith("The user doesn't want to proceed with this tool use"):
                                # Claude Code's words when an urgent message or Stop cancels the step: he refused nothing
                                # (2026-11-14); Claude asks again if it still needs the answer
                                answer = ("Stopped before " + _ENGINE_NAMES[engines_of_file(f)[1]]
                                          + " answered: you marked a message urgent or stopped it.")
                            card = ("partner", json.dumps({"engine": engines_of_file(f)[1],
                                                           "kind": "asked", "q": q, "text": answer, "error": failed}))
                            items.append(card)
                            if failed:
                                teamcut[b["tool_use_id"]] = (card, q)
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in teamcut and not b.get("is_error"):
                            # its answer after the step was stopped (codex_agent.late_answer): in the card's place
                            card, q = teamcut.pop(b["tool_use_id"])
                            late = ("partner", json.dumps({"engine": engines_of_file(f)[1],
                                                           "kind": "asked", "q": q, "text": ASKED_TAIL_RE.sub("", _text_of(b.get("content"))).strip(),
                                                           "error": False, "late": True}))
                            for at, it in enumerate(items):
                                if it is card:
                                    items[at] = late
                                    break
                            continue
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in replies:
                            num, rkind, reply = replies.pop(b["tool_use_id"])
                            if num < 0 and num not in questions and not b.get("is_error"):
                                first = opening["of"][num]
                                questions[num] = {"n": num, "q": str(first), "status": "waiting", "reply": "",
                                                  "promise": "", "at": None}
                                first.numbers = first.numbers + (num,)
                            q = questions.get(num)
                            if b.get("is_error") or not q:
                                continue  # turned down (a wrong number, nothing written): it answered nothing
                            if rkind == "answer" and q["status"] == "answered":
                                # a second answer to the same message: the first stays under it, and this one is
                                # shown where it was said (it acknowledged a later message with no number)
                                items.append(("claude", reply))
                                continue
                            if rkind == "answer":
                                q.update(status="answered", reply=reply)
                            elif q["status"] != "answered":  # a later promise never undoes an answer
                                q.update(status="promised", promise=reply)
                            items.append(("answer", json.dumps({"n": num, "q": q["q"], "kind": rkind, "reply": reply})))
                            continue
                        if rich and b.get("type") == "tool_result" and b.get("tool_use_id") in details:
                            info = details[b["tool_use_id"]]
                            out = _text_of(b.get("content")).rstrip()
                            info["err"] = bool(b.get("is_error"))
                            info["lines"] = len(out.splitlines())
                            head = "\n".join(out.splitlines()[:6])
                            info["head"] = head[:500]
                            info["cut"] = len(out) > len(info["head"])  # more to see with "Show all"
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in task_calls:  # a task call ran
                            tname, tinp = task_calls.pop(b["tool_use_id"])
                            if not b.get("is_error"):
                                found = re.search(r"Task #(\d+) created", _text_of(b.get("content")) if isinstance(b.get("content"), list)
                                                  else str(b.get("content") or ""))
                                tasks = _task_step(tasks, tname, tinp, int(found.group(1)) if found else 0)
                        if b.get("type") == "image":  # a picture you attached
                            picture(f"{n}-{k}", b)
                        elif (b.get("type") == "tool_result" and b.get("is_error") and HELD_RESULT.search(str(b.get("content")))
                              and b.get("tool_use_id") in steps_at):
                            at, receipt = steps_at.pop(b["tool_use_id"])
                            if at < len(items) and items[at][0] == "step":
                                del items[at]
                            if receipt is not None and receipt < len(items) and items[receipt][0] == "note":
                                del items[receipt]  # it hadn't gone on without a word after all: it's replying now
                                heard["waiting"], heard["at"] = True, receipt
                        elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                            for j, x in enumerate(b["content"]):  # a screenshot a step brought back
                                if isinstance(x, dict) and x.get("type") == "image":
                                    picture(f"{n}-{k}-{j}", x)
                elif kind == "assistant" and isinstance(content, list):
                    for b in content:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "text" and b.get("text", "").strip():
                            if b["text"].strip().rstrip(".").lower() == "no response requested":
                                continue  # Claude Code's filler for a turn cut short (an effort switch), not an answer
                            if card_turn["at"] is not None:
                                if any(who in ("ask", "you", "step") for who, _ in items[card_turn["at"]:]):
                                    card_turn["at"] = None  # a card, a step or his message since: an ordinary turn again
                                elif len(b["text"].strip()) <= 60 and "\n" not in b["text"].strip():
                                    continue  # its one-line reply to ai's request for a card
                            items.append(("claude", b["text"].strip()))
                            if (str((d.get("message") or {}).get("model") or "") == "<synthetic>"
                                    and b["text"].strip().lower().startswith("prompt is too long")):
                                overflow["bubble"] = items[-1]  # taken out again if a compaction follows
                            heard["waiting"] = False  # it answered in words
                        elif b.get("type") == "tool_use":
                            inp = b.get("input") or {}
                            what = (inp.get("description") or inp.get("command") or inp.get("file_path") or inp.get("pattern")
                                    or inp.get("url") or inp.get("query") or inp.get("project") or "")
                            name = str(b.get("name") or "").split("__")[-1]  # mcp__server__update_plan -> update_plan
                            if name == "wake_me":  # its own wake-up (wakeups.py): a ⏰ note once its result says
                                wakeq[b.get("id") or ""] = " ".join(str((inp if isinstance(inp, dict) else {}).get("note") or "").split())[:200]
                                heard["waiting"] = False
                                continue
                            if name == "message_other_chat":  # to the other chat in this project: shown once delivered
                                peerq[b.get("id") or ""] = str(inp.get("message") or "").strip()
                                continue
                            if name == "show_drafts":  # drafts.py: a 🎨 board card once its result comes back
                                gdocq[b.get("id") or ""] = "\x00board:" + str((inp if isinstance(inp, dict) else {}).get("title") or "").strip()
                                heard["waiting"] = False
                                continue
                            if name == "create_google_doc":  # gdocs.py: a 📄 card once its result comes back
                                gdocq[b.get("id") or ""] = str((inp if isinstance(inp, dict) else {}).get("title") or "").strip()
                                heard["waiting"] = False
                                continue
                            if name in gwork.TOOLS:  # gwork.py: ✉️ draft, 📅 event, 📊 sheet: a card once it comes back
                                gdocq[b.get("id") or ""] = "\x00w:" + name
                                heard["waiting"] = False
                                continue
                            if name == "edit_google_doc":  # gdocs.py: a card for a change, or for an Allow request
                                gdocq[b.get("id") or ""] = "\x00edit" if isinstance(inp, dict) and inp.get("text") is not None \
                                    else "\x00read"
                                heard["waiting"] = False
                                continue
                            if name in ("ask_earlier_chat", "share_with_earlier_chat"):  # history.py: a 🔗 card
                                linkq[b.get("id") or ""] = (name, inp if isinstance(inp, dict) else {})
                                heard["waiting"] = False
                                continue
                            if rich and name in HELPER_TOOLS:  # a helper agent (helpers.py): its own card
                                card = helper_card(inp if isinstance(inp, dict) else {}, items)
                                if b.get("id"):
                                    helperq[b["id"]] = card
                                items.append(card)
                                heard["waiting"] = False
                                continue
                            if rich and name == "contract_board" and b.get("id") and isinstance(inp, dict):
                                boardq[b["id"]] = inp  # its card comes with its result (board.py)
                            if name == "plan_court" and b.get("id"):  # its card comes with its result (court.py)
                                courtq.add(b["id"])
                            if rich and name == "give_task" and isinstance(inp, dict) and inp.get("waiting"):
                                collectq.add(b.get("id") or "")  # collecting the workers that carried on
                                heard["waiting"] = False
                                continue
                            if rich and name == "give_task":  # a ChatGPT or Gemini worker (workers.py): its own card
                                again = next((c for c in carried if isinstance(inp, dict)
                                              and json.loads(c[1]).get("outside") == str(inp.get("worker") or "")
                                              and json.loads(c[1]).get("what") == str(inp.get("title") or "").strip()[:120]), None)
                                if again is not None:  # the same piece asked for again: one card, the run under way
                                    carried.remove(again)
                                    items[:] = [it for it in items if it is not again]
                                card = task_card(inp if isinstance(inp, dict) else {}, items)
                                if b.get("id"):
                                    taskq[b["id"]] = card
                                items.append(card)
                                heard["waiting"] = False
                                continue
                            if name == "ask_teammate":  # Team mode: the lead asking its teammate mid-task
                                teamq[b.get("id") or ""] = str(inp.get("question") or "").strip()
                                heard["waiting"] = False
                                continue
                            if name == "answer_rohit":  # its reply to one of his numbered messages: drawn under it
                                try:            # once the tool's result says it took it
                                    num = int(str(inp.get("message", "")).lstrip("#"))
                                except ValueError:
                                    num = 10 ** 9  # garbled: no such message (0 is the job's first message)
                                kind = "promise" if str(inp.get("kind") or "").lower() == "promise" else "answer"
                                if num == 0:
                                    num = opening_number()
                                replies[b.get("id") or ""] = (num, kind, str(inp.get("reply") or "").strip())
                                heard["waiting"] = False
                                continue
                            if name == "ask_rohit":  # a question for him: drawn as a card with its answers
                                card = ask_card(inp)
                                if card:  # (a call the tool turned down, with under two answers, isn't a card)
                                    heard["waiting"] = False
                                    if b.get("id"):
                                        asks_at[b["id"]] = len(items)
                                    items.append(("ask", json.dumps(card)))
                                    continue
                            if name == "wrap_up":  # the Claude app's next-step box: a card when it asks something
                                card = wrap_card(inp if isinstance(inp, dict) else {})
                                if card:
                                    if b.get("id"):
                                        asks_at[b["id"]] = len(items)
                                    items.append(("ask", json.dumps(card)))
                            if name in ("TodoWrite", "TaskCreate", "TaskUpdate", "update_plan", "wrap_up"):
                                if b.get("id"):
                                    task_calls[b["id"]] = (name, inp if isinstance(inp, dict) else {})
                                else:
                                    tasks = _task_step(tasks, name, inp if isinstance(inp, dict) else {})
                            label = STEP_NAMES.get(name, name.replace("_", " "))
                            receipt = None
                            if heard["waiting"] and not label.startswith(("Task list", "Wrap-up")):
                                items.insert(heard["at"], ("note", f"✓ {_ENGINE_NAMES[engines_of_file(f)[0]]} read this after its current step"))
                                heard["waiting"], receipt = False, heard["at"]
                            if b.get("id"):
                                steps_at[b["id"]] = (len(items), receipt)
                            line = (f"{label}{'' if name == 'move_to_project' else ':'} {' '.join(str(what).split())}"
                                    if what else label)[:140]
                            if rich:
                                info = step_details(name, inp if isinstance(inp, dict) else {}, line)
                                info.update(shell_counts.get(b.get("id"), {}), id=b.get("id") or "")
                                if b.get("id"):
                                    details[b["id"]] = info
                                items.append(("step", info))
                            else:
                                items.append(("step", line))
                            if not label.startswith(("Task list", "Wrap-up")):
                                now, now_at = line, at_ts
    except OSError:
        return [], 0
    if helperq:  # helpers still working: how far each has got, from its own file
        helper_progress(f, helperq, items)
    for k, card in enumerate(carried):  # still working (or, when the job has ended, cut off with it)
        taskq[f"carried-{k}"] = card
    if taskq:
        task_progress(taskq, items, running)  # (running: the chat's job is still going, as its caller knows)
    for it in items[-12:]:  # the last record's
        if id(it) not in said_at and at_ts:
            said_at[id(it)] = at_ts
            keep.append(it)
    if live is not None:
        for tname, tinp in task_calls.values():  # calls still waiting for their result show as if they ran
            tasks = _task_step(tasks, tname, tinp)
        live["tasks"], live["now"] = shown_tasks(tasks), now
        live["now_at"] = now_at
        live["questions"] = list(questions.values())  # each one's "at" (its bubble among those shown) is filled below
    # collapse runs of tool steps so a long job reads as a few lines: the first step, then "+N more steps"
    if rich:  # nothing merged; a step held back (deleted above) leaves no trace; "turns" counts messages only
        talk = [k for k, (who, _) in enumerate(items) if who != "step"]
        cut = talk[-turns] if len(talk) > turns else 0
        dropped = len(talk) - min(turns, len(talk))
        shown, times = [], []
        for it in items[cut:]:
            who, text = it
            if who == "image":
                path = _write_picture(session_id, text, pictures.get(text))
                if not path:
                    continue
                text = path
            elif who == "step" and isinstance(text, dict):
                text = json.dumps(text)
            elif who == "you" and isinstance(text, Said):
                for n in text.numbers:  # where each numbered message's bubble is, among what's sent to the window
                    if n in questions:
                        questions[n]["at"] = len(shown)
            shown.append((who, text))
            times.append(round(said_at[id(it)]) if id(it) in said_at else None)
        if live is not None:
            live["times"] = times  # one per item shown: when it was said
        return shown, dropped
    merged: list[tuple[str, str]] = []
    run_base, run_count = "", 0
    quiet = ("Task list", "Wrap-up")  # bookkeeping steps: a run of steps is named by its first real one
    for who, text in items:
        if who == "step" and merged and merged[-1][0] == "step":
            run_count += 1
            if run_base.startswith(quiet) and not text.startswith(quiet):
                run_base = text
            merged[-1] = ("step", f"{run_base}  +{run_count} more step{'' if run_count == 1 else 's'}")
        else:
            if who == "step":
                run_base, run_count = text, 0
            merged.append((who, text))
    dropped = max(0, len(merged) - turns)
    shown = []
    for who, text in merged[dropped:]:
        if who == "image":
            path = _write_picture(session_id, text, pictures.get(text))
            if not path:
                continue
            text = path
        shown.append((who, text))
    return shown, dropped


PICTURES = Path.home() / ".config" / "claude-agent" / "runs" / "shots" / "chats"
_CLEARED = {"done": False}


def _clear_old_pictures() -> None:
    """Pictures written for the window more than two weeks ago go (they can be written again from the chat)."""
    if _CLEARED["done"]:
        return
    _CLEARED["done"] = True
    cutoff = time.time() - 14 * 86400
    for old in PICTURES.glob("*/*"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass


def _write_picture(session_id: str, key: str, found) -> str | None:
    """A conversation's picture as a file (written once), so the window can draw it like a job's screenshots."""
    if found and found[0] == "path":  # already a file: ai's kept copy of a screenshot a ChatGPT job looked at
        return found[1] if Path(found[1]).is_file() else None
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
    folder = PICTURES / str(session_id)
    for suffix in ext.values():  # already written
        done = folder / f"{key}.{suffix}"
        if done.exists():
            return str(done)
    if not found:
        return None
    media, data = found
    _clear_old_pictures()
    try:
        import base64
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"{key}.{ext.get(media, 'png')}"
        out.write_bytes(base64.b64decode(data))
        return str(out)
    except (OSError, ValueError):
        return None


_APPS = {"at": 0.0, "list": []}


_FACTS: dict = {}
FACTS_TAIL = 600_000  # the first read of a conversation takes its last 600 KB (its latest messages)
CONTEXT_MAX = {"claude-opus-5-5": 1_000_000, "claude-sonnet-5-5": 1_000_000, "claude-haiku-5-5": 1_000_000,
               "claude-fable-5-2": 1_000_000, "claude-fable-5-1": 1_000_000}
MODEL_NAMES = {"claude-opus-5-5": "Opus 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-haiku-5-5": "Haiku 5.5",
               "claude-fable-5-2": "Fable 5.2", "claude-fable-5-1": "Fable 5.1"}
# ChatGPT's models (run by Codex, codex_agent.py), in the order the pickers list them: Codex's own list on 2026-11-06
# Each model's recommended effort, which a chat on "Recommended" gets: ai sends no effort and Claude Code or Codex uses
# the model's own level (Rohit, 2026-11-11: the Claude app marks one "Recommended"). Codex reports it (model/list:
# defaultReasoningEffort, read 2026-11-11). No API says it for Claude: these are Claude Code's own catalog
# (version 2.1.310) and the Claude app (Fable 5.2: Medium; checked, a job sent no effort ran at medium). A model not
# here still gets its own level; only the picker can't name it.
RECOMMENDED_EFFORT = {
    "claude-fable-5-2": "medium", "claude-opus-5-5": "medium", "claude-sonnet-5-5": "medium",
    "claude-haiku-5-5": "medium", "claude-fable-5-1": "high", "claude-fable-5": "high", "claude-opus-5": "high",
    "claude-opus-4-8": "high", "claude-opus-4-7": "xhigh", "claude-opus-4-6": "high", "claude-sonnet-4-6": "high",
    "gpt-6-astra": "medium", "gpt-6.1-sol": "low", "gpt-6.1-terra": "low", "gpt-6-sol": "medium", "gpt-6-luna": "medium",
    "gpt-5.6-sol": "low", "gpt-5.6-terra": "medium", "gpt-5.6-luna": "medium",
}


def recommended_effort(model: str | None) -> str | None:
    """The model's recommended effort ("medium"), or None when ai doesn't know it."""
    return RECOMMENDED_EFFORT.get(str(model or "").strip())


GPT_NAMES = {"gpt-6-astra": "GPT-6 Astra", "gpt-6.1-sol": "GPT-6.1 Sol", "gpt-6.1-terra": "GPT-6.1 Terra",
             "gpt-6-sol": "GPT-6 Sol", "gpt-6-luna": "GPT-6 Luna"}
MODEL_NAMES.update(GPT_NAMES)

# Claude's models from Anthropic's own list (2026-11-10, Rohit: Fable 5.2 "landed yesterday or so and ours doesn't show
# it"): the server asks the Models API at most every few hours (remote.serve) and keeps the answer in
# runs/claude-models.json; the pickers then offer the newest Opus, Sonnet, Haiku and Fable (apply_catalog).
CLAUDE_FAMILIES = ("opus", "sonnet", "haiku", "fable")
CLAUDE_ID = re.compile(r"^claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d{1,2}))?$")  # not dated, -fast or other names
CATALOG_MAX_AGE = 6 * 3600


def catalog_file() -> Path:
    return Path.home() / ".config" / "claude-agent" / "runs" / "claude-models.json"


def claude_catalog() -> list[dict]:
    """[{"id", "name", "context"}] as last fetched, or []."""
    try:
        data = json.loads(catalog_file().read_text())
        return [m for m in data.get("models") or [] if isinstance(m, dict) and m.get("id")]
    except (OSError, ValueError, AttributeError):
        return []


def refresh_claude_catalog(key_file: Path, max_age: float = CATALOG_MAX_AGE) -> list[dict] | None:
    """Ask Anthropic's Models API which Claude models exist, once the saved list is older than max_age. The list,
    or None when it was fresh, there's no API key, or the call failed (the old list stays)."""
    try:
        if time.time() - json.loads(catalog_file().read_text()).get("at", 0) < max_age:
            return None
    except (OSError, ValueError, AttributeError):
        pass
    try:
        key = Path(key_file).read_text().strip()
    except OSError:
        return None
    if not key:
        return None
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=key, timeout=20.0, max_retries=1)
        found = [{"id": m.id, "name": str(m.display_name or m.id).removeprefix("Claude ").strip(),
                  "context": getattr(m, "max_input_tokens", None)} for m in client.models.list(limit=100)]
    except Exception:  # no network, a bad key, no library: keep what we had
        return None
    if not found:
        return None
    path = catalog_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": time.time(), "models": found}))
    os.replace(tmp, path)
    return found


def _claude_version(model: str) -> tuple | None:
    m = CLAUDE_ID.match(model or "")
    return (m.group(1), int(m.group(2)), int(m.group(3) or 0)) if m else None


def newest_claude(models: list[dict]) -> dict:
    """{family: model} for the newest of each family in the list (claude-fable-5-2 over claude-fable-5-1)."""
    best: dict = {}
    for m in models:
        v = _claude_version(m.get("id", ""))
        if v and (v[0] not in best or v[1:] > _claude_version(best[v[0]]["id"])[1:]):
            best[v[0]] = m
    return best


def apply_catalog(aliases: dict, models: list[dict] | None = None) -> list[str]:
    """Every listed Claude model gets its name and context size; the pickers' aliases (ai.MODEL_ALIASES) move to a
    family's newest model when it is newer than theirs. The ids an alias moved to."""
    models = claude_catalog() if models is None else models
    for m in models:
        if m.get("name"):
            MODEL_NAMES.setdefault(m["id"], m["name"])
        if isinstance(m.get("context"), int) and m["context"] > 0:
            CONTEXT_MAX.setdefault(m["id"], m["context"])
    moved = []
    for family, m in newest_claude(models).items():
        have = _claude_version(aliases.get(family, ""))
        if have is None or _claude_version(m["id"])[1:] > have[1:]:
            aliases[family] = m["id"]
            moved.append(m["id"])
    return moved


apply_catalog({})  # names and context sizes for every process (agent.py's job header too)
# what Codex's Fast (its "priority" tier) gives each model, as it described them on 2026-11-07
GPT_FAST = {"gpt-6-astra": "2x speed", "gpt-6.1-sol": "2x speed", "gpt-6.1-terra": "1.5x speed",
            "gpt-6-sol": "1.5x speed", "gpt-6-luna": "1.5x speed"}
CONTEXT_MAX.update({m: 258_400 for m in GPT_NAMES})  # what Codex reports for them (modelContextWindow)
# Gemini's models (agy_server.py, 2026-11-20): what his Google AI Pro plan offers in agy, a million tokens each
import agy_server as _agy  # noqa: E402
GEMINI_NAMES: dict = {}
GEMINI_EFFORTS: dict = {}


def apply_gemini_catalog() -> list[str]:
    """What his plan offers, from agy's own list as last saved (agy_server.catalog), into the pickers: at every
    process's start, and hourly in the server (agy_server.refresh_catalog, 2026-11-23: Gemini 4 Carbon reached his plan
    and the pickers kept the morning's list). The ids that were new."""
    global GEMINI_NAMES, GEMINI_EFFORTS
    names, efforts = _agy.catalog()
    new = [m for m in names if m not in GEMINI_NAMES]
    MODEL_NAMES.update(names)
    RECOMMENDED_EFFORT.update({m: _agy.RECOMMENDED.get(m) or ("high" if "high" in e else e[-1])
                               for m, e in efforts.items() if e})
    CONTEXT_MAX.update({m: _agy.CONTEXT for m in names})
    if list(names.items()) != list(GEMINI_NAMES.items()) or efforts != GEMINI_EFFORTS:
        # new dicts swapped in (not cleared and refilled): the server's page requests read these on other threads
        GEMINI_EFFORTS, GEMINI_NAMES = efforts, names
    return new


try:
    apply_gemini_catalog()
except Exception:  # never stop an ai process starting over the Gemini list: ai's own four, as before agy was asked
    GEMINI_NAMES, GEMINI_EFFORTS = dict(_agy.MODELS), {k: tuple(v) for k, v in _agy.EFFORTS.items()}
    MODEL_NAMES.update(GEMINI_NAMES)

# ChatGPT's models from Codex's own list (Rohit, 2026-11-18: "why i dont see gpt 6.2 just 6.1 when it already has been
# released... is the list hardcoded?" It was: the five above). The server asks Codex (model/list) every few hours
# (remote.serve, codex_agent.refresh_gpt_catalog) and keeps the answer in runs/gpt-models.json; every GPT-6 model it
# lists goes into the pickers in Codex's order, with its name and recommended effort.


def gpt_catalog_file() -> Path:
    return Path.home() / ".config" / "claude-agent" / "runs" / "gpt-models.json"


def gpt_display(name: str, model: str) -> str:
    """Codex's "GPT-6.2-Sol" as ai writes it: "GPT-6.2 Sol"."""
    n = (name or model).strip()
    return re.sub(r"^(GPT-[\d.]+)[- ](\w)", lambda m: f"{m.group(1)} {m.group(2).upper()}", n) if n.upper().startswith("GPT") else n


def apply_gpt_catalog(models: list[dict] | None = None) -> list[str]:
    """Codex's listed GPT-6 models into GPT_NAMES (its order first, then any ai knew that it no longer lists). The ids
    that were new."""
    if models is None:
        try:
            models = json.loads(gpt_catalog_file().read_text()).get("models") or []
        except (OSError, ValueError, AttributeError):
            models = []
    listed = [m for m in models if isinstance(m, dict) and str(m.get("id") or "").startswith("gpt-6") and not m.get("hidden")]
    if not listed:
        return []
    new = [m["id"] for m in listed if m["id"] not in GPT_NAMES]
    order = {m["id"]: gpt_display(m.get("name") or "", m["id"]) for m in listed}
    for k, v in GPT_NAMES.items():
        order.setdefault(k, v)
    GPT_NAMES.clear()
    GPT_NAMES.update(order)
    for m in listed:
        MODEL_NAMES[m["id"]] = GPT_NAMES[m["id"]]
        if m.get("effort"):
            RECOMMENDED_EFFORT.setdefault(m["id"], m["effort"])
        CONTEXT_MAX.setdefault(m["id"], int(m.get("context") or 258_400))
    return new


apply_gpt_catalog()  # every process: the pickers, the job header, the costs


def _gpt_version(model: str) -> tuple:
    m = re.match(r"^gpt-(\d+)(?:\.(\d+))?-", model or "")
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def gpt_default(kind: str = "astra") -> str:
    """ChatGPT's model when he hasn't picked one: the newest listed model of the tier ai always used (Astra), so it
    moves up when Codex lists a newer one (2026-11-18: the fixed default, GPT-6 Astra, refused a nicotine-salt retailer
    question that GPT-6.2 Sol and Astra both answered)."""
    same = [m for m in GPT_NAMES if m.endswith("-" + kind)]
    return max(same, key=_gpt_version) if same else "gpt-6-astra"


def engine_of(model: str | None) -> str:
    """Which engine runs a model: "chatgpt" for OpenAI's (gpt-…, through Codex), "gemini" for Google's (gemini-…,
    through the Antigravity CLI: agy_server.py), else "claude"."""
    m = str(model or "")
    return "chatgpt" if m.startswith("gpt-") else "gemini" if m.startswith("gemini-") else "claude"


def runs_on_codex_runner(engine: str | None) -> bool:
    """ChatGPT and Gemini chats both run in codex_agent.py (Gemini through agy_server.AgyServer)."""
    return engine in ("chatgpt", "gemini")


def _fact_line(line: bytes, facts: dict) -> None:
    """Update what we know about a conversation from one of its lines."""
    if b'"type":"user"' not in line and b'"assistant"' not in line and b'"cost-state"' not in line \
            and b'"compact_' not in line:
        return
    try:
        d = json.loads(line)
    except ValueError:
        return
    kind = d.get("type")
    when = _when(d.get("timestamp") or "") if d.get("timestamp") else None
    effort = d.get("perTurnEffort") or d.get("effort")  # the Claude app writes the effort its chat runs at
    if isinstance(effort, str) and effort:
        facts["effort"] = effort
    if kind == "system" and d.get("subtype") in ("compact_boundary", "compact_after"):
        # the size right after a compaction (Claude Code's boundary says it; a ChatGPT chat's comes in compact_after):
        # the context figure showed the old size until the next message (2026-11-14)
        after = d.get("postTokens") or (d.get("compactMetadata") or {}).get("postTokens")
        if after:
            facts["tokens"] = int(after)
        return
    if kind == "cost-state":
        try:
            facts["cost"] = float(d.get("totalCostUSD"))
        except (ValueError, TypeError):
            pass
    elif kind == "user" and not d.get("isMeta") and not d.get("isCompactSummary"):
        content = (d.get("message") or {}).get("content")
        text = content if isinstance(content, str) else " ".join(
            b.get("text", "") for b in (content or []) if isinstance(b, dict) and b.get("type") == "text")
        facts["last_message"] = when or facts.get("last_message")
        facts["_input_at"] = when or facts.get("_input_at")  # what the next request to Claude will start from
        if text.lstrip().startswith("[Request interrupted"):
            facts["working"] = False  # you stopped it: the turn is over
        else:
            facts["working"] = True  # a message or a step's result: Claude has something to answer
            if text.strip() and not text.lstrip().startswith("<"):
                facts["turn_started"] = when or facts.get("turn_started")  # your message: this turn began
    elif kind == "assistant":
        m = d.get("message") or {}
        facts["last_message"] = when or facts.get("last_message")
        u = m.get("usage") or {}
        tokens = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + \
            (u.get("cache_creation_input_tokens") or 0)
        if m.get("model") and not str(m["model"]).startswith("<"):
            facts["model"] = m["model"]
            if tokens:
                # the prompt cache's clock (ai.compact_idle): the last real request, timed from the line it answered (its
                # start, so a long reply doesn't push the clock past the cache's end); never an interrupt note, a step's
                # result that was never sent on, or Claude Code's own "<synthetic>" error line (the xhigh review)
                facts["last_request"] = min(x for x in (facts.get("_input_at"), when) if x) if (facts.get("_input_at") or when) \
                    else facts.get("last_request")
        if tokens:
            facts["tokens"] = tokens
        if m.get("context_window"):  # a ChatGPT chat's own window, as Codex reported it (codex_agent.Mirror.end)
            facts["context_max"] = int(m["context_window"])
        if m.get("stop_reason"):
            facts["working"] = m["stop_reason"] != "end_turn"  # a finished turn ends with end_turn


def _last_prompt_before(fh, end: int) -> float | None:
    """Search back from `end` for your last message (long turns push it far back in a big file)."""
    chunk = 4_000_000
    pos = end
    while pos > 0:
        start = max(0, pos - chunk)
        fh.seek(start)
        data = fh.read(pos - start)
        lines = data.split(b"\n")
        if start > 0:
            lines = lines[1:]  # the first piece may be half a line; it is read with the next chunk
        found = None
        for line in lines:
            if b'"type":"user"' in line:
                probe: dict = {}
                _fact_line(line, probe)
                if probe.get("turn_started"):
                    found = probe["turn_started"]
        if found:
            return found
        pos = start + (len(data.split(b"\n", 1)[0]) if start > 0 else 0)
        if start == 0:
            break
    return None


def turn_started(session_id: str | None) -> float | None:
    """When the turn now going began (your last message), searching further back in a big file the first time."""
    facts = session_facts(session_id)
    if facts.get("turn_started"):
        return facts["turn_started"]
    # The window asks for the list from several threads at once: only the one that takes the marker searches
    # (two taking it crashed the chats list right after a restart, 2026-11-09)
    end = facts.pop("search_from", None)
    if not end:
        return facts.get("turn_started")
    f = session_file(session_id)
    try:
        with open(f, "rb") as fh:
            facts["turn_started"] = _last_prompt_before(fh, end)
    except (OSError, TypeError):
        pass
    return facts.get("turn_started")


def session_facts(session_id: str | None) -> dict:
    """What a saved conversation says about itself: the model, how much context the last reply used (and of how
    much), its cost so far (only Claude Code in the terminal and ai record one), whether a turn is still going
    (`working`), when it began (`turn_started`) and when the last message was written (`last_message`). The first
    read takes the end of the file (and searches further back for your last message); after that only what was
    added is read."""
    f = session_file(session_id)
    if not f:
        return {}
    try:
        st = f.stat()
    except OSError:
        return {}
    hit = _FACTS.get(session_id)
    if hit and hit["stamp"] == st.st_mtime:
        return hit["facts"]
    try:
        with open(f, "rb") as fh:
            if hit and st.st_size >= hit["offset"]:  # only what was added since
                facts = dict(hit["facts"])
                fh.seek(hit["offset"])
                data = fh.read()
            else:
                facts = {}
                start = max(0, st.st_size - FACTS_TAIL)
                fh.seek(start)
                data = fh.read()
                if start > 0:
                    data = data.split(b"\n", 1)[-1]
            complete, _, rest = data.rpartition(b"\n")
            for line in complete.split(b"\n"):
                _fact_line(line, facts)
            offset = st.st_size - len(rest)  # a line still being written is read next time
            if "turn_started" not in facts and not hit and st.st_size > FACTS_TAIL:
                facts["search_from"] = st.st_size - FACTS_TAIL  # searched only if asked for (turn_started())
    except OSError:
        return {}
    model = facts.get("model")
    facts["model_name"] = MODEL_NAMES.get(model, model or "")
    facts.pop("context_pct", None)
    if facts.get("tokens") and (facts.get("context_max") or model in CONTEXT_MAX):
        facts["context_pct"] = 100.0 * facts["tokens"] / (facts.get("context_max") or CONTEXT_MAX[model])
    _FACTS[session_id] = {"stamp": st.st_mtime, "offset": offset, "facts": facts}
    return facts


# What a million tokens cost on the Claude API (2026-10, from Anthropic's price list), to estimate what a Claude app
# chat (on a plan, so no cost is recorded) would have cost through the API: input, output, cache writes for 5 minutes
# and 1 hour, cache reads. Haiku 5.5's prices rise above 100K tokens of prompt (HAIKU_LONG).
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 5.0, 8.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 2.50, 4.0, 0.10),  # cache reads $0.10 (Sonnet 5 was $0.20)
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.20, 0.01),
    "claude-fable-5-2": (8.0, 40.0, 10.0, 16.0, 0.20),
    "claude-fable-5-1": (10.0, 50.0, 12.50, 20.0, 0.25),
    "claude-fable-5": (10.0, 50.0, 12.50, 20.0, 1.0),
    "claude-opus-5": (5.0, 25.0, 6.25, 10.0, 0.50),
    "claude-sonnet-5": (2.0, 10.0, 2.50, 4.0, 0.20),
}
HAIKU_LONG = (0.50, 2.50, 0.625, 1.0, 0.05)
_ESTIMATES: dict = {}


COPY_WARN_DOLLARS = 1.0  # carrying on a Claude app chat dearer than this asks first


def copy_cost(session_id: str | None, model: str | None = None) -> tuple[int, float]:
    """(tokens, dollars): roughly what the first message costs when ai carries on a Claude app chat as a copy.
    The copy runs on your API key, which has none of the Claude app's cache, so the whole conversation is written
    to the cache again at the 5-minute write price (a chat past ai's compaction point is summarised first, which
    costs about the same). Measured 2026-10-30: a 928k-token Opus chat cost $5.25; this says $5.20."""
    facts = session_facts(session_id)
    tokens = int(facts.get("tokens") or 0)
    price = PRICES.get(model or facts.get("model") or "") or PRICES["claude-opus-5-5"]
    return tokens, tokens * price[2] / 1_000_000 * 1.12


def _usage_cost(model: str, u: dict) -> float:
    price = PRICES.get(model)
    if not price:
        return 0.0
    cache = u.get("cache_creation") or {}
    five = cache.get("ephemeral_5m_input_tokens")
    hour = cache.get("ephemeral_1h_input_tokens") or 0
    if five is None:  # no breakdown: all writes at the 5-minute rate
        five = (u.get("cache_creation_input_tokens") or 0) - hour
    inp, out, read = u.get("input_tokens") or 0, u.get("output_tokens") or 0, u.get("cache_read_input_tokens") or 0
    if model == "claude-haiku-5-5" and inp + five + hour + read > 100_000:
        price = HAIKU_LONG
    return (inp * price[0] + out * price[1] + five * price[2] + hour * price[3] + read * price[4]) / 1_000_000


# What his next message in a Claude chat will likely cost (Rohit, 2026-11-22: the Pricey warning said "last message cost
# $12.90, and this one will likely cost about the same", and the next two cost $0.40 and $0.25). A message's cost is
# mostly rereading the conversation: cheap from Claude's prompt cache, which lasts CACHE_TTL from its last use, and at
# the full write price once that has passed (the first step after he has been away, and any step after a long build or
# test). So: rereading it now, plus what this chat's recent messages cost beyond their own first reread (the median, so
# one long run of builds doesn't set the figure).
# ai's own notes that start a run, shown as small notes, never as his words (the review, 2026-11-22)
WOKE_RE = re.compile(r"^\s*\(From ai, not from Rohit: «(.+?)» replied to the message you stopped to wait for")
from wakeups import NOTE_RE as WAKEME_RE  # noqa: E402  (a chat's own wake-up: wakeups.WAKE_NOTE)
from phonequeue import FREE_RE as PHONEFREE_RE, BACK_RE as PHONEBACK_RE  # noqa: E402  (phonequeue's notes)


def phone_note(text: str | None) -> str | None:
    """The chat's line for ai's phone-queue note that carried it on (never his words), or None: the device it waited
    for is free (FREE_NOTE, 2026-11-29), or he's back with it after being away (BACK_NOTE: before 2026-11-29 it showed
    as his bubble)."""
    m = PHONEFREE_RE.match(text or "")
    if m:
        return f"📱 ai carried this chat on by itself: your {m.group(1)} is free ({m.group(2)})"
    m = PHONEBACK_RE.match(text or "")
    if m:
        return f"📱 ai carried this chat on by itself: you're back with your {m.group(1)}"
    return None
FRESH_RE = re.compile(r"\n*\(From ai, not from Rohit: you're a fresh chat, started instead of carrying on «(.+?)»")
CACHE_TTL = 300  # s: Claude's 5-minute prompt cache; some conversations write the 1-hour one (HOUR_TTL)
HOUR_TTL = 3600
_TTL: dict = {}  # session -> the cache its latest writes used (turn_costs reads it from the usage lines)
# Tried on 1,474 of his messages (72 h, 2026-11-22): within 2x of what it cost 36% of the time against 30% for "the same
# as the last one"; with a $1 warning, pricey messages missed 155 against 319. 10 recent messages did best of 5/10.
RECENT_TURNS = 10
FRESH_HANDOVER = 2_000  # tokens: ai's handover note to a new chat (its goal, his latest messages, its last answer)
_TURNS: dict = {}


def turn_costs(session_id: str | None) -> list[dict]:
    """Each run his messages started in a Claude conversation: {"cost", "cold"}, cold being its first step's cache
    write (rereading the whole conversation when the cache had expired). Read again only when the file changed."""
    f = session_file(session_id)
    if not f:
        return []
    try:
        st = f.stat()
    except OSError:
        return []
    hit = _TURNS.get(session_id)
    if hit and hit[0] == (st.st_size, st.st_mtime):
        return hit[1]
    turns: list[dict] = []
    cur = None
    seen = set()
    try:
        with open(f, "rb") as fh:
            for line in fh:
                if b'"type":"user"' not in line and b'"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("isSidechain"):
                    continue
                m = d.get("message") or {}
                if d.get("type") == "user" and not d.get("isMeta") and not d.get("isCompactSummary"):
                    c = m.get("content")
                    parts = c if isinstance(c, list) else []
                    text = c if isinstance(c, str) else " ".join(
                        b.get("text", "") for b in parts if isinstance(b, dict) and b.get("type") == "text")
                    # ai's own notes (a review, a report check, "before you finish") belong to the turn they're in
                    if text.strip() and not text.lstrip().startswith(("<", "[Request interrupted", "(From ai", "(ai:")) and \
                            not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in parts):
                        cur = {"cost": 0.0, "cold": None, "read": 0.0, "ctx": 0}
                        turns.append(cur)
                elif d.get("type") == "assistant" and cur is not None and m.get("usage") and m.get("id") not in seen:
                    seen.add(m.get("id"))
                    model = m.get("model") or ""
                    u = m["usage"]
                    price = PRICES.get(model)
                    cur["cost"] += _usage_cost(model, u)
                    cur["read"] += (u.get("cache_read_input_tokens") or 0) * price[4] / 1e6 if price else 0.0
                    cc = u.get("cache_creation") or {}
                    hour_w = cc.get("ephemeral_1h_input_tokens") or 0
                    if hour_w or cc.get("ephemeral_5m_input_tokens"):  # which cache this conversation writes
                        _TTL[session_id] = HOUR_TTL if hour_w else CACHE_TTL
                    if cur["cold"] is None:
                        cur["cold"] = (u.get("cache_creation_input_tokens") or 0) * \
                            (price[3] if hour_w else price[2]) / 1e6 if price else 0.0
                        cur["ctx"] = (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0) + \
                            (u.get("cache_read_input_tokens") or 0)
    except OSError:
        return []
    for t in turns:
        t["cold"] = t["cold"] or 0.0
    turns = [t for t in turns if t["cost"] > 0]
    _TURNS[session_id] = ((st.st_size, st.st_mtime), turns)
    return turns


def next_estimate(session_id: str | None, model: str | None = None, now: float | None = None) -> dict | None:
    """{"dollars", "reread", "typical", "tokens", "cold", "low", "high", "n", "fresh"}: his next message's likely cost in a
    Claude chat, at API prices (on the plan, the plan use it stands for). None when the conversation can't be read or
    priced. "fresh": {"dollars", "tokens"}, the same message in a new chat of the same project (FRESH_HANDOVER)."""
    facts = session_facts(session_id)
    tokens = int(facts.get("tokens") or 0)
    price = PRICES.get(model or "") or PRICES.get(facts.get("model") or "")
    if not tokens or not price:
        return None
    now = now or time.time()
    recent = turn_costs(session_id)[-RECENT_TURNS:]  # (also learns which cache it writes: _TTL; the review, 2026-11-22)
    ttl = _TTL.get(session_id, CACHE_TTL)
    cold = not facts.get("last_message") or now - facts["last_message"] > ttl
    reread = tokens * ((price[3] if ttl == HOUR_TTL else price[2]) if cold else price[4]) / 1e6
    work = sorted(max(t["cost"] - t["cold"], 0.0) for t in recent)
    typical = (work[len(work) // 2] if len(work) % 2 else (work[len(work) // 2 - 1] + work[len(work) // 2]) / 2) if work else 0.0
    every = turn_costs(session_id)
    fresh = None
    start = every[0]["ctx"] if every and every[0].get("ctx") else 0  # what this chat began at: a new one's instructions
    if start and recent:
        f_tokens = start + FRESH_HANDOVER
        # a new chat: its first read is all written; each step's reread scales down to its smaller memory, the rest
        # (Claude's writing, what the steps add) stays as it was
        f_work = sorted(max(t["cost"] - t["cold"], 0.0) - t["read"] + t["read"] * f_tokens / max(t["ctx"] or tokens, 1)
                        for t in recent)
        f_typ = (f_work[len(f_work) // 2] if len(f_work) % 2 else (f_work[len(f_work) // 2 - 1] + f_work[len(f_work) // 2]) / 2)
        fresh = {"dollars": round(f_tokens * (price[3] if ttl == HOUR_TTL else price[2]) / 1e6 + max(f_typ, 0.0), 4),
                 "tokens": f_tokens}
    return {"fresh": fresh, "ttl": ttl, "dollars": round(reread + typical, 4), "reread": round(reread, 4), "typical": round(typical, 4),
            "tokens": tokens, "cold": cold, "high": round(max((t["cost"] for t in recent), default=0.0), 4),
            "low": round(min((t["cost"] for t in recent), default=0.0), 4), "n": len(recent)}


def estimate_cost(session_id: str | None) -> float | None:
    """What a conversation would have cost on the Claude API at list prices: every reply's tokens (each reply counted
    once: Claude Code writes one reply over several lines), its sub-agents' too. None if nothing could be priced.
    The first call reads the whole file; later ones read only what was added."""
    f = session_file(session_id)
    if not f:
        return None
    files = [f] + sorted((f.parent / f.stem / "subagents").glob("*.jsonl"))
    total, priced = 0.0, False
    for path in files:
        try:
            st = path.stat()
        except OSError:
            continue
        hit = _ESTIMATES.get(str(path)) or {"offset": 0, "cost": 0.0, "ids": set(), "priced": False}
        if st.st_size < hit["offset"]:  # rewritten: start again
            hit = {"offset": 0, "cost": 0.0, "ids": set(), "priced": False}
        if st.st_size > hit["offset"]:
            try:
                with open(path, "rb") as fh:
                    fh.seek(hit["offset"])
                    data = fh.read()
            except OSError:
                data = b""
            complete, _, rest = data.rpartition(b"\n")
            for line in complete.split(b"\n"):
                if b'"usage"' not in line or b'"assistant"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                m = d.get("message") or {}
                key = m.get("id") or d.get("uuid")
                if d.get("type") != "assistant" or not m.get("usage") or key in hit["ids"]:
                    continue
                hit["ids"].add(key)
                if m.get("model") in PRICES:
                    hit["cost"] += _usage_cost(m["model"], m["usage"])
                    hit["priced"] = True
            hit["offset"] = st.st_size - len(rest)
            _ESTIMATES[str(path)] = hit
        total += hit["cost"]
        priced = priced or hit["priced"]
    return total if priced else None


def app_chats(days: int = APP_DAYS) -> list[dict]:
    """The Claude app's recent chats (Code tab and terminal), as list entries. Never written to. Kept 10 s
    (the lists redraw twice a second)."""
    if time.time() - _APPS["at"] < 3:
        return _APPS["list"]
    _APPS.update(at=time.time(), list=_app_chats(days))
    return _APPS["list"]


def _app_chats(days: int) -> list[dict]:
    out = []
    if not CLAUDE_PROJECTS.exists():
        return out
    cutoff = time.time() - days * 86400
    for d in CLAUDE_PROJECTS.iterdir():
        if not d.is_dir():
            continue
        for f in d.glob("*.jsonl"):
            try:
                if f.stat().st_mtime < cutoff:
                    continue
            except OSError:
                continue
            h = head(f)
            if h.get("entry") not in ("claude-desktop", "cli") or not h.get("first") or not h.get("cwd"):
                continue
            first = " ".join(h["first"].split())
            out.append({"id": "app-" + f.stem, "session": f.stem, "kind": "app", "folder": h["cwd"],
                        "created": h.get("started") or h["mtime"], "updated": h["mtime"],
                        "task": first, "topic": h.get("title") or (first[:60] + ("…" if len(first) > 60 else "")),
                        "named": bool(h.get("title")),  # Claude already named it: no Haiku call
                        "title": "", "pinned": False, "seen": h["mtime"] + 1, "last": {"status": "done", "ended": h["mtime"]}})
    _heads_save()
    return out


# ---------- names, pins and seen marks for the Claude app's chats (kept by ai, the originals untouched) ----------

def app_meta_file(runs: Path) -> Path:
    return folder_of(runs) / "app-chats.json"


def app_meta(runs: Path) -> dict:
    """{session: {"topic": name made by Haiku, "title": your name, "pinned": bool, "seen": time}}"""
    try:
        data = json.loads(app_meta_file(runs).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def set_app_meta(runs: Path, session: str, **fields) -> None:
    import threading
    with locked(runs):
        data = app_meta(runs)
        data.setdefault(session, {}).update(fields)
        tmp = app_meta_file(runs).with_name(f".app-chats.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(app_meta_file(runs))


def app_names(runs: Path) -> dict:
    return {s: m.get("topic") for s, m in app_meta(runs).items() if m.get("topic")}


def ask_card(inp: dict) -> dict | None:
    """A question card from an ask_rohit call, tidied the way the tool tidies it (agent.py ask_server). An answer is
    a label, or {label, description}: the description, one line under it, says what that choice means (as Claude
    Code's own question tool has; 2026-11-02, "Which direction?" came with three bare names). "details" holds them,
    one per answer ("" for none), only when there is at least one."""
    question = " ".join(str(inp.get("question") or "").split())[:200]
    raw = inp.get("options") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = raw.splitlines()
    def tidy(o, limit):  # a cut-short answer keeps its "…"
        o = " ".join(str(o).split())
        return o if len(o) <= limit else o[:limit - 1].rstrip() + "…"
    options, details = [], []
    for o in raw if isinstance(raw, list) else []:
        label, more = (o.get("label") or o.get("answer") or "", o.get("description") or "") if isinstance(o, dict) else (o, "")
        if str(label).strip():
            options.append(tidy(label, 60))
            details.append(tidy(more, 160) if str(more).strip() else "")
    options, details = options[:3], details[:3]
    if not question or len(options) < 2:
        return None
    card = {"question": question, "options": options}
    why = " ".join(str(inp.get("why") or "").split())
    if why:  # the card's own explanation, shown at its top (agent.py ask_rohit)
        card["why"] = why if len(why) <= 1200 else why[:1199].rstrip() + "…"
    if any(details):
        card["details"] = details
    return card


# The Claude app's own buttons (wrap_up's app actions), by the labels the app gives them
APP_ACTIONS = {"commit": "Commit", "create_pr": "Create PR", "merge": "Merge", "fix_ci": "Fix CI",
               "address_comments": "Address comments", "resolve_conflicts": "Resolve conflicts", "verify": "Verify",
               "archive": "Archive", "new_session": "New session"}


def wrap_card(inp: dict) -> dict | None:
    """A question card from the Claude app's wrap_up, as the app draws its next-step box: the recap, then the one
    question with its buttons, the first the recommended one. A wrap-up with no question draws no box in the app,
    so none here either (2026-11-03: the window showed nothing where the app showed "Yes, fix it" / "Not now")."""
    question = " ".join(str(inp.get("ask") or "").split())[:200]
    raw = inp.get("actions") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = []
    options = []
    for a in raw if isinstance(raw, list) else []:
        if isinstance(a, dict):
            label = APP_ACTIONS.get(str(a.get("action") or "")) or " ".join(str(a.get("label") or "").split())[:60]
            if label and label not in options:
                options.append(label)
    if not question or not options:
        return None
    return {"question": question, "options": options[:2], "recap": " ".join(str(inp.get("recap") or "").split())[:400],
            "wrap": True}


def latest_message(session_id: str | None) -> dict | None:
    """His latest message in a conversation, for Edit (2026-11-02): kind "prompt" (it began a turn: its uuid, and
    "parent", the entry before it, where a rewind keeps the conversation up to) or "mid" (sent while Claude worked,
    taken in at a step). ai's own notes, tool results and task notices are not his messages."""
    f = session_file(session_id)
    if not f:
        return None
    last = None
    try:
        lines = f.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("isSidechain"):
            continue
        kind, content = d.get("type"), (d.get("message") or {}).get("content")
        if kind == "queue-operation" and d.get("reason") == "absorbed_mid_turn" and d.get("content"):
            raw = str(d["content"])
            if MAIL_NOTE_RE.match(raw):  # his words only: without ai's note, its number ([#3]) and urgent note
                body, notes = split_videos(MAIL_NOTE_RE.sub("", WORKERS_NOTE.sub("", raw)))  # (and its videos' notes)
                said = take_videos(URGENT_TAIL.sub("", split_bump(body.strip())[0]).strip(), notes)[0]
                last = {"kind": "mid", "text": unnumbered(said).strip()}
        elif kind == "user" and not d.get("isMeta") and not d.get("isCompactSummary") and not d.get("isVisibleInTranscriptOnly"):
            if isinstance(content, list) and content and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                continue
            text = without_turn_notes(_text_of(content).strip())
            if _videos_of(content):  # his video shows as itself, not as "[video 1]"
                text = VIDEO_MARK.sub("", text).strip() or "(a video)"
            if not text or text.startswith(("<", "[Request interrupted")):
                continue
            parts = split_parts(text)
            for text in parts:  # a joined message (split_parts): only its parts that are his
                if text.startswith(peers.LEAD_MARK):  # the other chats' messages came first; his follows this note
                    text = text[len(peers.LEAD_MARK):].strip()
                if not text or REMIND_RE.match(text) or OFFER_RE.match(text) \
                        or BUMP_RE.match(text) or OVERLOAD_RE.match(text) or LIMIT_RE.match(text) or LATE_ASK_RE.match(text) or MOVED_RE.match(text) or _peer_items(text) \
                        or WOKE_RE.match(text) or WAKEME_RE.match(text) or phone_note(text):  # the other chat's note, ai's wake-ups: not his
                    continue
                # ai's own items, alone or with his words, are not his either: Edit refused his real last message
                # ("isn't your latest") after a teammate's take came in on its own (the review, 2026-11-29)
                if text.startswith(SENT_BACK) or text.startswith(("(From ai, report check:", "(From ai, project checks:",
                                                                  "(From ai, your finish bar:", history.NOTE_HEAD,
                                                                  "(From ai: you changed the project, but",
                                                                  "(From ai: you haven't written the joint answer block")):
                    continue
                team = _team_items(text, Path(""))
                if team and not (TAKEOVER_RE.match(text) or CARRIED_RE.match(text)):  # (a brief starts the chat: his)
                    mine = [str(t) for w, t in team if w == "you"]  # only words of his that came inside it
                    if mine:  # sent after it, never rewound to: that would drop the teammate's item (the xhigh review)
                        last = {"kind": "mid", "text": mine[-1]}
                    continue
                if MAIL_NOTE_RE.match(text):
                    last = {"kind": "mid", "text": split_bump(unnumbered(URGENT_TAIL.sub("", MAIL_NOTE_RE.sub("", text))).strip())[0]}
                    continue
                if SWITCH_RE.match(text):
                    text = PHONE_NOTE.sub("", "\n\n" + SWITCH_RE.sub("", text, count=1)).strip()
                    if not text:
                        continue
                last = {"kind": "prompt", "text": PHONE_NOTE.sub("", team_plan_strip(text)).strip(), "uuid": d.get("uuid"),
                        "parent": d.get("parentUuid")}
            if len(parts) > 1 and last and last["kind"] == "prompt" and last.get("uuid") == d.get("uuid"):
                # it came in one message with ai's own items (another chat's note, a teammate's take): rewinding to it
                # and sending only his corrected words would drop those, so Edit sends the correction after it instead
                last = {"kind": "mid", "text": last["text"]}
    return last


def pending_ask(session_id: str | None) -> list[str]:
    """The answers of a question card Claude asked that nothing has answered yet (else [])."""
    items, _ = transcript(session_id, turns=40)
    for who, text in reversed(items):
        if who == "you":
            return []
        if who == "ask":
            try:
                return [str(o) for o in json.loads(text).get("options") or []]
            except ValueError:
                return []
    return []


def last_reply(session_id: str) -> str:
    """The last thing Claude said in a saved conversation (for naming it)."""
    items, _ = transcript(session_id, turns=6)
    for who, text in reversed(items):
        if who == "claude":
            return text
    return ""


def name_app_chats(runs: Path, apps: list[dict], summarise, key_file: Path) -> None:
    for a in apps:
        _, topic = summarise(a["task"], last_reply(a["session"]), "done", key_file, want_topic=True)
        if topic:
            set_app_meta(runs, a["session"], topic=topic)
        else:  # Haiku didn't answer: its first message stands in, and it's tried again in an hour
            set_app_meta(runs, a["session"], tried=time.time())


# ---------- one-time import of the chats that ran before this existed ----------

def migrate(runs: Path, history: Path, read_job_file, summarise=None, key_file: Path | None = None) -> int:
    """Make chat records for every conversation ai started before chats existed: SDK conversations whose first
    message is the task of a job in ai's history (so tests run straight through agent.py stay out), and link each
    project's current job to its chat. Runs once."""
    marker = folder_of(runs) / ".migrated"
    if marker.exists():
        return 0
    import fcntl
    with _MIGRATING:  # one thread, and one ai process (the window and its list start together), at a time
        with open(folder_of(runs) / ".migrate.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if marker.exists():
                return 0
            return _migrate(runs, history, read_job_file, summarise, key_file, marker)


_MIGRATING = __import__("threading").Lock()


def _migrate(runs: Path, history: Path, read_job_file, summarise, key_file, marker: Path) -> int:
    tasks = {}
    try:
        for line in history.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            key = " ".join((e.get("task") or "").split())[:80]
            if key:
                tasks.setdefault(key, []).append(e)
    except OSError:
        pass
    made = 0
    known = {c.get("session") for c in all_records(runs) if c.get("session")}  # already a chat (made since the update)
    if CLAUDE_PROJECTS.exists():
        for d in CLAUDE_PROJECTS.iterdir():
            for f in d.glob("*.jsonl") if d.is_dir() else []:
                h = head(f)
                if h.get("entry") != "sdk-py" or not h.get("first") or not h.get("cwd"):
                    continue
                key = " ".join(h["first"].split())[:80]
                if key not in tasks or path(runs, f.stem).exists() or f.stem in known:
                    continue
                entries = sorted(tasks[key], key=lambda e: e.get("when") or 0)
                last = entries[-1]
                chat = {"id": f.stem, "folder": h["cwd"], "kind": "ai", "session": f.stem,
                        "created": h.get("started") or h["mtime"], "updated": h["mtime"], "task": h["first"],
                        "topic": "", "title": "", "pinned": False, "seen": h["mtime"] + 1,
                        "last": {"status": last.get("status") or "done", "ended": h["mtime"], "cost": last.get("cost")},
                        "total_cost": sum(e.get("cost") or 0 for e in entries), "origin": None}
                save(runs, chat)
                made += 1
    # each project's current job belongs to the conversation ai last ran there
    sessions_file = runs.parent / "last-sessions.json"
    try:
        sessions = json.loads(sessions_file.read_text())
    except (OSError, ValueError):
        sessions = {}
    for jf in runs.glob("*.json"):
        job = read_job_file(jf)
        if not isinstance(job, dict) or "folder" not in job:
            continue
        if job.get("chat") and load(runs, job["chat"]):
            continue  # started since the update: already in its chat
        sid = sessions.get(job["folder"])
        chat = (load(runs, sid) or next((c for c in all_records(runs) if c.get("session") == sid), None)) if sid else None
        if chat is None and sid:
            chat = {"id": sid, "folder": job["folder"], "kind": "ai", "session": sid, "created": job.get("started"),
                    "updated": job.get("ended") or job.get("started"), "task": job.get("task", ""), "topic": "",
                    "title": "", "pinned": False, "seen": None, "last": {}, "total_cost": 0.0, "origin": None}
        if chat is None:
            continue
        chat.update(topic=job.get("topic") or chat.get("topic") or "", title=job.get("title") or chat.get("title") or "",
                    pinned=bool(job.get("pinned")), seen=job.get("seen") or chat.get("seen"),
                    last={k: job.get(k) for k in ("status", "started", "ended", "cost", "result", "summary", "model",
                                                  "effort", "report", "honesty", "task")})
        save(runs, chat)
        job["chat"] = chat["id"]
        jf.write_text(json.dumps(job, indent=2))
    if summarise and key_file:  # name the imported chats that have no name yet (a few cents)
        for chat in all_records(runs):
            if not chat.get("topic"):
                last = chat.get("last") or {}
                _, topic = summarise(chat.get("task", ""), last.get("result") or "", last.get("status") or "done",
                                     key_file, want_topic=True)
                if topic:
                    update(runs, chat["id"], topic=topic)
    marker.write_text(str(time.time()))
    return made
