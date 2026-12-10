"""Chat history links: which chat made each change in a project, so a later chat can find it, ask it and tell it.

Rohit, 2026-11-09: one night the Fold chat changed GestureControl's keyboard check (9e3de7a); the next morning a new
chat chased the Pixel's flashing skin, read `git log`, and never knew which chat had made that change or why. He wanted
the new chat to say "this was the chat which did it yesterday: shall I share this with it?"

- The ledger (runs/history/ledger.json): each conversation's `git commit` steps (when each ran, its command, its
  folder) and the files it edited, read from the conversation itself and read again only where the file grew. A commit
  belongs to the chat whose commit step was running when git made it, and whose command holds its subject (chats commit
  with -q, so git's own "[main abc1234]" line is rarely there to read).
- who_changed: a file's (or some lines') recent commits, each with the chat that made it, and uncommitted edits.
- start_note / file_note: what a job is told about other chats' recent changes: at its start, and the first time it
  opens or edits such a file.
- ask (team.consult on a copy of the earlier chat's conversation: its own chat never changes, nothing touches files or
  the phone) and share (a note for it, sent only when Rohit taps Send: shares/<id>.json).
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import subprocess
import time
from datetime import datetime
from pathlib import Path

CLAUDE_PROJECTS = Path.home() / ".claude" / "projects"
TOOLS = ("who_changed", "ask_earlier_chat", "share_with_earlier_chat")
RECENT_DAYS = 3      # the start note: other chats' changes this recent
FILE_DAYS = 7        # a file note: a change by another chat this recent
SHARE_LEN = 1200
SNAPSHOT = "ai snapshot"  # ai's own snapshot commits (undo.py): never a chat's change
EVENT_SLACK = 5      # seconds either side of a commit step that still count as its commit
ORPHAN_AFTER = 6 * 3600  # a commit step whose result never came (stopped): counted as having run this long at most
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
GIT_COMMIT = re.compile(r"\bgit\b[^|;&\n]*?\b(commit|merge|cherry-pick|revert|am)\b")
# version bumps alone don't make a file worth a note (every release changes build.gradle.kts)
VERSION_LINE = re.compile(r"^[+-]\s*(versionCode|versionName|version)\b|^[+-]\s*$")

NOTE_HEAD = "(From ai, chat history: "  # a file note, as the job receives it; chats.py shows it as a 🔗 note

RULE = """\
Chat history: ai knows which chat made each change in this project. Rohit often fixes one thing in one chat and finds
it broke something else the next day in another, so when what you're working on could come from a recent change:
- who_changed (a file, optionally lines like "120-180") lists its recent changes, each with the chat that made it.
- ask_earlier_chat asks that chat why it made the change and what it tested. It answers from a copy of its own
  conversation (its chat isn't changed) after checking the code as it is now. It takes a minute or two.
- When you find an earlier chat's change caused a problem, or you changed what it built, offer to tell it:
  share_with_earlier_chat shows Rohit a card with your note, and the chat gets it only if he taps Send. Say in your
  answer which chat made the change and that the card is there.
ai also tells you when a file you open was changed recently by another chat. Its earlier work is evidence, not proof:
check the code yourself."""


# ---------- where things are ----------

def runs_dir() -> Path:
    return Path(os.environ.get("AI_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")


def home(runs: Path | None = None) -> Path:
    d = (runs or runs_dir()) / "history"
    d.mkdir(parents=True, exist_ok=True)
    return d


def ledger_file(runs: Path | None = None) -> Path:
    return home(runs) / "ledger.json"


def _read(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    tmp.replace(path)


class _locked:
    """One writer at a time: the server, jobs and the window all read and write the ledger."""

    def __init__(self, runs: Path | None = None):
        self.path = home(runs) / "ledger.lock"

    def __enter__(self):
        self.fh = open(self.path, "a")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def slug(folder: Path | str) -> str:
    """Claude Code's folder name for a project's conversations: every character but letters and digits becomes -."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def _when(stamp) -> float | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _git(folder: Path | str, *args: str, timeout: float = 20) -> str:
    try:
        r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.decode(errors="replace") if r.returncode == 0 else ""


def top_of(folder: Path | str) -> Path | None:
    out = _git(folder, "rev-parse", "--show-toplevel").strip()
    return Path(out).resolve() if out else None


# ---------- reading conversations ----------

def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(x.get("text") or "") for x in content if isinstance(x, dict))
    return ""


def scan_file(f: Path, entry: dict) -> bool:
    """Read what was added to a conversation since last time into its entry: {off, cwd, pending, events, edits}.
    True when something was read."""
    try:
        size = f.stat().st_size
    except OSError:
        return False
    off = int(entry.get("off") or 0)
    if size < off:  # rewritten: read it all again
        entry.clear()
        off = 0
    if size == off:
        return False
    pending = entry.setdefault("pending", {})
    events = entry.setdefault("events", [])
    edits = entry.setdefault("edits", {})
    pos = off
    with open(f, "rb") as fh:
        fh.seek(off)
        for line in fh:
            if not line.endswith(b"\n"):
                break  # still being written: read next time
            pos += len(line)
            use = b'"tool_use"' in line and (b"commit" in line or b"merge" in line or b"cherry-pick" in line
                                             or b"revert" in line or b'git am' in line or b'"Edit"' in line
                                             or b'"Write"' in line or b'"MultiEdit"' in line or b'"NotebookEdit"' in line)
            result = bool(pending) and b'"tool_result"' in line and any(k.encode() in line for k in pending)
            if not (use or result):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = _when(d.get("timestamp"))
            # only the conversation's own messages: Claude Code also keeps copies of what it sent ("api-request-blob",
            # no time), which once dated an edit to 1970 and would date a commit step from the beginning of time
            if d.get("type") not in ("assistant", "user") or not ts:
                continue
            if d.get("cwd"):
                entry["cwd"] = d["cwd"]
            content = (d.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and use:
                    name = str(b.get("name") or "").split("__")[-1]
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    if name == "Bash" and GIT_COMMIT.search(str(inp.get("command") or "")):
                        pending[str(b.get("id") or "")] = {"cmd": str(inp["command"])[:6000], "start": ts,
                                                           "cwd": d.get("cwd") or entry.get("cwd") or ""}
                    elif name in EDIT_TOOLS:
                        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
                        if path:
                            edits[path] = ts
                elif b.get("type") == "tool_result" and str(b.get("tool_use_id") or "") in pending:
                    ev = pending.pop(str(b["tool_use_id"]))
                    ev["end"] = ts
                    events.append(ev)
    for k, ev in list(pending.items()):  # a step stopped mid-way never gets its result
        if time.time() - (ev.get("start") or 0) > ORPHAN_AFTER:
            events.append({**pending.pop(k), "end": ev.get("start", 0) + ORPHAN_AFTER})
    if len(edits) > 400:  # the newest are the ones that matter
        entry["edits"] = dict(sorted(edits.items(), key=lambda kv: kv[1])[-400:])
    entry["off"] = pos
    return pos != off


def records(runs: Path | None = None) -> list[dict]:
    """ai's chat records (runs/chats/*.json)."""
    out = []
    for f in (runs or runs_dir()).joinpath("chats").glob("*.json"):
        rec = _read(f)
        if isinstance(rec, dict) and rec.get("id") and rec.get("folder"):
            out.append(rec)
    return out


def _testing() -> bool:
    return bool(os.environ.get("AI_QUIET"))


def forks_file(runs: Path | None = None) -> Path:
    return home(runs) / "forks.json"


def note_fork(session: str | None, runs: Path | None = None) -> None:
    """A copy of a conversation made to ask it something (ask_earlier_chat): it repeats the original's steps, commits
    included, so the ledger never reads it."""
    if not session:
        return
    with _locked(runs):
        have = _read(forks_file(runs))
        have = have if isinstance(have, list) else []
        if session not in have:
            _write(forks_file(runs), (have + [session])[-2000:])


def session_paths(folder: Path, runs: Path | None = None) -> list[Path]:
    """Every conversation that may have worked in this project: Claude Code's folder for it (ai's chats, the Claude
    app's, the terminal's) and each ai chat's own file wherever it is (ChatGPT's mirrors, a moved chat's)."""
    import chats
    paths = set()
    d = CLAUDE_PROJECTS / slug(folder)
    if d.is_dir():
        paths.update(d.glob("*.jsonl"))
    for rec in records(runs):
        if rec.get("folder") == str(folder) and rec.get("session"):
            f = chats.session_file(rec["session"])
            if f:
                paths.add(f)
    forks = set(_read(forks_file(runs)) or [])
    return sorted((p for p in paths if p.stem not in forks), key=lambda p: -p.stat().st_mtime if p.exists() else 0)


def refresh(folder: Path | str, runs: Path | None = None, budget: float = 3.0) -> bool:
    """Bring the ledger up to date for one project, newest conversations first, for at most `budget` seconds (the
    server's background pass reads the rest). True when every file was read. The reading happens outside the lock (a
    first pass over a big project takes seconds, and a job starting meanwhile mustn't wait for it); each file's entry
    is then kept from whichever reader got further."""
    folder = Path(folder)
    start = time.time()
    done = True
    have = ledger(runs).get("files", {})
    read: dict = {}
    for f in session_paths(folder, runs):
        if time.time() - start > budget:
            done = False
            break
        entry = json.loads(json.dumps(have.get(str(f)) or {}))
        if scan_file(f, entry):
            read[str(f)] = entry
    if read:
        with _locked(runs):
            led = json.loads(json.dumps(ledger(runs)))  # a copy: the cached ledger is shared and never changed
            for k, entry in read.items():
                if int(entry.get("off") or 0) >= int((led["files"].get(k) or {}).get("off") or 0):
                    led["files"][k] = entry
            _write(ledger_file(runs), led)
    return done


def refresh_all(runs: Path | None = None, budget: float = 60.0) -> None:
    """The server's pass over every project with ai chats (and the Claude app's projects under it)."""
    start = time.time()
    folders = {rec["folder"] for rec in records(runs) if not rec.get("test") and Path(rec["folder"]).is_dir()}
    for folder in sorted(folders):
        left = budget - (time.time() - start)
        if left <= 0:
            return
        refresh(folder, runs, budget=left)


_LEDGER: dict = {}  # path -> (mtime, size, data): read again only when the file changed (a job asks per file it opens)


def ledger(runs: Path | None = None) -> dict:
    f = ledger_file(runs)
    try:
        st = f.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {"v": 1, "files": {}}
    got = _LEDGER.get(str(f))
    if got and got[0] == stamp:
        return got[1]
    led = _read(f)
    led = led if isinstance(led, dict) and led.get("v") == 1 else {"v": 1, "files": {}}
    _LEDGER[str(f)] = (stamp, led)
    return led


# ---------- whose commit is it ----------

def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", s.casefold()).split())


def _chats_by_session(runs: Path | None = None) -> dict:
    out = {}
    for rec in records(runs):
        if rec.get("session"):
            out[rec["session"]] = rec
    return out


def attribute(folder: Path | str, runs: Path | None = None, since_days: float = 60) -> dict:
    """{full sha: {"chat": id or "", "session", "at", "subject", "how": "subject" | "time"}} for the commits of the
    project's repository that a conversation made."""
    top = top_of(folder)
    if not top:
        return {}
    since = time.time() - since_days * 86400
    # branches, remotes and tags: not ai's own snapshots (refs/ai/*, "ai snapshot: step 4: …"), which are no one's change
    log = _git(top, "log", "--branches", "--remotes", "--tags", f"--since={int(since)}", "--format=%H%x1f%ct%x1f%s")
    commits = []
    for line in log.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 3 and parts[1].isdigit() and not parts[2].startswith(SNAPSHOT):
            commits.append((parts[0], int(parts[1]), parts[2]))
    if not commits:
        return {}
    by_session = _chats_by_session(runs)
    events = []
    where: dict = {}  # cwd -> inside this repository (resolved once)

    def inside(cwd: str) -> bool:
        if cwd not in where:
            try:
                p = Path(cwd).resolve()
                where[cwd] = bool(cwd) and (p == top or top in p.parents)
            except OSError:
                where[cwd] = False
        return where[cwd]
    for path, entry in ledger(runs).get("files", {}).items():
        session = Path(path).stem
        for ev in entry.get("events") or []:
            if (ev.get("end") or 0) < since - 3600:
                continue
            # run in the project, or naming it (a GestureControl chat publishing: cd …/RohitDownloads && git commit)
            if inside(ev.get("cwd") or entry.get("cwd") or "") or str(top) in (ev.get("cmd") or ""):
                events.append({**ev, "session": session})
    out = {}
    for sha, ct, subject in commits:
        cands = [e for e in events if (e.get("start") or 0) - EVENT_SLACK <= ct <= (e.get("end") or 0) + EVENT_SLACK]
        if not cands:
            continue
        want = _norm(subject)[:70]
        named = [e for e in cands if want and want in _norm(e.get("cmd") or "")]
        pick = named or cands
        # the same step in two conversations: a chat's copy (an edited message, a fork) repeats the original's
        # steps. The one ai's chats know is the chat's; two different chats' commit steps at once with no subject to
        # tell them apart are nobody's.
        mapped = [e for e in pick if e["session"] in by_session]
        same_step = len({(e.get("cmd"), e.get("start")) for e in pick}) == 1
        if not same_step and not named and len({e["session"] for e in pick}) > 1:
            continue
        # a chat copied from another (ai's copy of a Claude app chat) holds the same steps: the first chat made it
        e = min(mapped, key=lambda x: by_session[x["session"]].get("created") or 0) if mapped else pick[-1]
        rec = by_session.get(e["session"]) or {}
        out[sha] = {"chat": rec.get("id") or "", "session": e["session"], "at": ct, "subject": subject,
                    "how": "subject" if named else "time"}
    return out


def edits_by_chat(folder: Path | str, runs: Path | None = None) -> dict:
    """{absolute file path: [(time, chat id or "", session)]}: the files conversations edited in this project."""
    top = top_of(folder)
    if not top:
        return {}
    by_session = _chats_by_session(runs)
    out: dict = {}
    for path, entry in ledger(runs).get("files", {}).items():
        session = Path(path).stem
        rec = by_session.get(session) or {}
        for f, ts in (entry.get("edits") or {}).items():
            try:
                p = Path(f).resolve()
            except OSError:
                continue
            if top in p.parents:
                out.setdefault(str(p), []).append((ts, rec.get("id") or "", session))
    for v in out.values():
        v.sort()
    return out


# ---------- describing a chat ----------

def chat_record(chat_id: str, runs: Path | None = None) -> dict | None:
    rec = _read((runs or runs_dir()) / "chats" / f"{chat_id}.json") if chat_id else None
    return rec if isinstance(rec, dict) else None


def chat_name(rec: dict | None) -> str:
    if not rec:
        return ""
    name = rec.get("title") or rec.get("topic") or ""
    if not name:
        words = " ".join(str(rec.get("task") or "a chat").split())
        name = words if len(words) <= 40 else words[:40].rsplit(" ", 1)[0] + "…"
    return " ".join(str(name).split())[:80]


def working_now(chat_id: str, runs: Path | None = None) -> dict | None:
    """The job record of a chat that is working right now, if it is."""
    import peers
    runs = runs or runs_dir()
    for f in runs.glob("*.json"):
        if "." in f.stem:
            continue
        j = _read(f)
        if isinstance(j, dict) and j.get("chat") == chat_id and j.get("status") == "running" and peers.alive(j.get("pid")):
            return {**j, "key": f.stem}
    return None


def ago(ts: float, now: float | None = None) -> str:
    """"today 07:28 (2h ago)", "yesterday 22:53 (9h ago)", "Nov 6 14:02 (3 days ago)"."""
    now = now or time.time()
    d, n = datetime.fromtimestamp(ts), datetime.fromtimestamp(now)
    clock = d.strftime("%H:%M")
    days = (n.date() - d.date()).days
    day = "today" if days == 0 else "yesterday" if days == 1 else f"{d.strftime('%b')} {d.day}"
    return f"{day} {clock} ({since(ts, now)})"


def since(ts: float, now: float | None = None) -> str:
    secs = max(0, (now or time.time()) - ts)
    return (f"{int(secs // 60)} min ago" if secs < 3600 else f"{int(secs // 3600)}h ago" if secs < 2 * 86400
            else f"{int(secs // 86400)} days ago")


def describe_chat(chat_id: str, session: str, me: str = "", runs: Path | None = None) -> str:
    """«name» (Claude chat, waiting since …): how a chat is named in what a job is told."""
    if not chat_id:
        return f"a conversation outside ai (session {session[:8]}, the Claude app or the terminal)"
    rec = chat_record(chat_id, runs) or {}
    name = chat_name(rec) or chat_id
    if chat_id == me:
        return f"«{name}» (this chat, earlier)"
    engine = {"chatgpt": "ChatGPT", "gemini": "Gemini"}.get(rec.get("engine") or "", "Claude")
    state = ("working right now" if working_now(chat_id, runs)
             else "archived" if rec.get("archived") else f"waiting, last active {since(rec.get('updated') or 0)}")
    return f"«{name}» ({engine} chat {chat_id}, {state})"


# ---------- what a job is told ----------

def _rel(path: Path, top: Path) -> str:
    try:
        return str(path.resolve().relative_to(top))
    except ValueError:
        return str(path)


def _files_of(top: Path, sha: str) -> list[str]:
    return [x for x in _git(top, "show", "--name-only", "--format=", sha).splitlines() if x.strip()]


def _version_only(top: Path, sha: str, rel: str) -> bool:
    if not re.search(r"(^|/)build\.gradle(\.kts)?$", rel):
        return False
    diff = _git(top, "show", "--format=", "-U0", sha, "--", rel)
    lines = [ln for ln in diff.splitlines() if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
    return bool(lines) and all(VERSION_LINE.match(ln) for ln in lines)


def _skip_note(rel: str) -> bool:
    """Notes, plans and logs change in every job: never worth a note of their own."""
    return rel.lower().endswith((".md", ".txt", ".log")) or "/build/" in f"/{rel}"


def recent(folder: Path | str, me: str = "", days: float = RECENT_DAYS, runs: Path | None = None) -> list[dict]:
    """Other chats' changes in this project in the last `days`: [{chat, session, commits: [...], uncommitted: [...]}],
    newest chat first."""
    top = top_of(folder)
    if not top:
        return []
    since = time.time() - days * 86400
    groups: dict = {}
    for sha, a in sorted(attribute(top, runs, since_days=days).items(), key=lambda kv: kv[1]["at"]):
        if a["at"] < since or (me and a["chat"] == me):
            continue
        g = groups.setdefault(a["chat"] or "s:" + a["session"], {"chat": a["chat"], "session": a["session"],
                                                                  "commits": [], "uncommitted": [], "at": 0})
        g["commits"].append({"sha": sha, "at": a["at"], "subject": a["subject"], "files": _files_of(top, sha)})
        g["at"] = max(g["at"], a["at"])
    dirty = {str((top / ln[3:].split(" -> ")[-1].strip('"')).resolve())
             for ln in _git(top, "status", "--porcelain").splitlines() if len(ln) > 3}
    for path, hits in edits_by_chat(top, runs).items():
        if path not in dirty:
            continue
        for ts, chat, session in hits:
            if ts < since or (me and chat == me) or not chat:
                continue
            g = groups.setdefault(chat, {"chat": chat, "session": session, "commits": [], "uncommitted": [], "at": 0})
            rel = _rel(Path(path), top)
            if rel not in g["uncommitted"]:
                g["uncommitted"].append(rel)
            g["at"] = max(g["at"], ts)
    return sorted(groups.values(), key=lambda g: -g["at"])


def start_note(folder: Path | str, me: str = "", runs: Path | None = None, limit: int = 4) -> str:
    """At a job's start: the other chats' recent changes here, a line each (empty when there are none)."""
    try:
        groups = recent(folder, me, runs=runs)
    except Exception:
        return ""
    if not groups:
        return ""
    lines = []
    for g in groups[:limit]:
        who = describe_chat(g["chat"], g["session"], me, runs)
        bits = []
        for c in g["commits"][-2:]:
            files = [Path(f).name for f in c["files"] if not _skip_note(f)] or [Path(f).name for f in c["files"]]
            names = ", ".join(files[:3]) + (" …" if len(files) > 3 else "")
            bits.append(f"{c['sha'][:7]} {ago(c['at'])} \"{c['subject'][:80]}\" ({names})")
        if len(g["commits"]) > 2:
            bits.insert(0, f"{len(g['commits']) - 2} earlier commit(s)")
        if g["uncommitted"]:
            bits.append("uncommitted edits to " + ", ".join(Path(f).name for f in g["uncommitted"][:5]))
        lines.append(f"- {who}: " + "; ".join(bits))
    more = f"\n(and {len(groups) - limit} more chat(s): who_changed finds them by file)" if len(groups) > limit else ""
    return ("Other chats' recent changes in this project (last %d days; ai links each commit to the chat that made "
            "it):\n" % RECENT_DAYS) + "\n".join(lines) + more


def file_note(folder: Path | str, path: str, me: str = "", runs: Path | None = None, told: set | None = None) -> str:
    """The first time a job opens or edits a file another chat changed in the last FILE_DAYS: a short note (once per
    file per job: `told`). Empty for anything else."""
    told = told if told is not None else set()
    top = top_of(folder)
    if not top or not path:
        return ""
    p = Path(path) if Path(path).is_absolute() else Path(folder) / path
    try:
        p = p.resolve()
    except OSError:
        return ""
    if top not in p.parents or str(p) in told:
        return ""
    rel = _rel(p, top)
    if _skip_note(rel):
        return ""
    told.add(str(p))
    since = time.time() - FILE_DAYS * 86400
    log = _git(top, "log", f"--since={int(since)}", "-n", "8", "--format=%H", "--", rel).split()
    if not log:
        changes = []
    else:
        att = attribute(top, runs, since_days=FILE_DAYS)
        changes = [(sha, att[sha]) for sha in log if sha in att and not (me and att[sha]["chat"] == me)
                   and not _version_only(top, sha, rel)]
    unc = []
    if _git(top, "status", "--porcelain", "--", rel).strip():
        for ts, chat, session in edits_by_chat(top, runs).get(str(p), []):
            if ts >= since and chat and chat != me and chat not in [u[1] for u in unc]:
                unc.append((ts, chat, session))
    if not changes and not unc:
        return ""
    parts = []
    for sha, a in changes[:2]:
        parts.append(f"{describe_chat(a['chat'], a['session'], me, runs)} changed it {ago(a['at'])} in {sha[:7]} "
                     f"\"{a['subject'][:90]}\"")
    if len(changes) > 2:
        parts.append(f"{len(changes) - 2} more change(s) by chats in the last {FILE_DAYS} days")
    for ts, chat, session in unc[:2]:
        parts.append(f"{describe_chat(chat, session, me, runs)} edited it {ago(ts)}, not committed yet")
    return (NOTE_HEAD + f"{rel}: " + "; ".join(parts) + ". If what you're chasing could come from that, who_changed "
            "shows which lines, and ask_earlier_chat asks the chat why and what it tested.)")


NOTE_RE = re.compile(r"^\(From ai, chat history: (.+?): (.+)\)\s*$", re.S)
NAME_RE = re.compile(r"«(.+?)» \((?:Claude|ChatGPT|Gemini) chat ([0-9a-f]{6,})")


def note_item(text: str) -> dict | None:
    """A file note as the window shows it: {"kind": "heads", "file", "text", "chats": [{id, name}]}."""
    m = NOTE_RE.match((text or "").strip())
    if not m:
        return None
    body = m.group(2).split(". If what you're chasing")[0]
    chats = [{"id": cid, "name": name} for name, cid in NAME_RE.findall(body)]
    plain = re.sub(r" \((?:Claude|ChatGPT|Gemini) chat [0-9a-f]+, [^)]*\)", "", body)
    plain = re.sub(r" \(this chat, earlier\)", " (this chat)", plain)
    return {"kind": "heads", "file": m.group(1), "text": plain, "chats": chats}


def paths_in(command: str, folder: Path | str) -> list[str]:
    """Files of the project a shell command names (cat, sed -n, rg … file): for a ChatGPT job's file notes."""
    out = []
    for word in re.findall(r"[\w./@+*-]+\.[A-Za-z0-9*]{1,6}\b", command or ""):
        base = Path(word) if Path(word).is_absolute() else Path(folder) / word
        try:
            found = sorted(Path(base.anchor).glob(str(base.relative_to(base.anchor))))[:8] if "*" in word else [base]
        except (OSError, ValueError):
            continue
        for p in found:
            try:
                if p.is_file() and str(p.resolve()) not in out:
                    out.append(str(p.resolve()))
            except OSError:
                continue
    return out[:6]


# ---------- who changed this ----------

def who_changed(folder: Path | str, path: str, lines: str = "", me: str = "", runs: Path | None = None) -> str:
    """The who_changed tool: a file's recent commits (or the commits behind some of its lines), each with the chat
    that made it, and edits not committed yet."""
    refresh(folder, runs, budget=4.0)
    top = top_of(folder)
    if not top:
        return "This project isn't a git repository, so ai can't tell who changed what."
    path = str(path or "").strip()
    if not path:
        return "Name a file (its path in the project)."
    p = Path(path) if Path(path).is_absolute() else Path(folder) / path
    try:
        p = p.resolve()
    except OSError:
        return f"Can't read {path}."
    if top not in p.parents:
        return f"{path} isn't in this project."
    rel = _rel(p, top)
    att = attribute(top, runs, since_days=120)
    found: list[tuple[str, int]] = []  # (sha, lines it holds)
    m = re.fullmatch(r"\s*(\d+)\s*(?:[-–,:]\s*(\d+))?\s*", str(lines or ""))
    if lines and not m:
        return 'Give lines as "120-180" or "120".'
    if m:
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        blame = _git(top, "blame", "--porcelain", "-L", f"{min(a, b)},{max(a, b)}", "--", rel)
        if not blame:
            return f"git blame found nothing for lines {a}-{b} of {rel} (is it committed, and that long?)."
        count: dict = {}
        for ln in blame.splitlines():
            mm = re.match(r"^([0-9a-f]{40}) \d+ \d+", ln)
            if mm:
                count[mm.group(1)] = count.get(mm.group(1), 0) + 1
        found = sorted(count.items(), key=lambda kv: -kv[1])
        head = f"Lines {min(a, b)}-{max(a, b)} of {rel} come from:"
    else:
        found = [(sha, 0) for sha in _git(top, "log", "-n", "10", "--follow", "--format=%H", "--", rel).split()]
        head = f"The last {len(found)} commits to {rel}, newest first:" if found else f"{rel} has no commits yet."
    out = [head]
    for sha, n in found[:12]:
        if set(sha) == {"0"}:
            out.append(f"- {n} line(s) not committed yet")
            continue
        info = _git(top, "show", "-s", "--format=%ct%x1f%s", sha).strip().split("\x1f")
        when = ago(int(info[0])) if info and info[0].isdigit() else "?"
        subject = info[1] if len(info) > 1 else ""
        a = att.get(sha)
        who = describe_chat(a["chat"], a["session"], me, runs) if a else "not made by a chat ai knows of"
        out.append(f"- {sha[:7]} {when}{f' ({n} line(s))' if n else ''}: \"{subject[:100]}\", by {who}")
    if _git(top, "status", "--porcelain", "--", rel).strip():
        hits = [h for h in edits_by_chat(top, runs).get(str(p), [])]
        names = []
        for ts, chat, session in reversed(hits):
            d = describe_chat(chat, session, me, runs)
            if d not in [x[1] for x in names]:
                names.append((ts, d))
        out.append("- Uncommitted changes now" + (": edited by " + "; ".join(f"{d} {ago(ts)}" for ts, d in names[:3])
                                                  if names else " (by hand or a shell command: no chat's edit step)"))
    asks = {a["chat"] for sha, _ in found if (a := att.get(sha)) and a["chat"] and a["chat"] != me}
    if asks:
        out.append("ask_earlier_chat can ask any of these chats why it made the change and what it tested "
                   "(name it by its id or name).")
    return "\n".join(out)


# ---------- asking an earlier chat ----------

def find_chat(folder: Path | str, want: str, me: str = "", runs: Path | None = None) -> tuple[dict | None, str]:
    """(record, "") for the chat in this project that `want` names (its id, its name, part of its name), or (None,
    why not)."""
    want = " ".join(str(want or "").split()).strip("«»\"' ")
    if not want:
        return None, "Name the chat: its id (like ffab6c12620b) or its name."
    mine = [r for r in records(runs) if r.get("folder") == str(folder) and r.get("kind") in (None, "ai")
            and bool(r.get("test")) == _testing()]
    low = want.casefold()
    for test in (lambda r: r["id"] == want, lambda r: chat_name(r).casefold() == low,
                 lambda r: low in chat_name(r).casefold()):
        hits = [r for r in mine if test(r)]
        if len(hits) == 1:
            rec = hits[0]
            if rec["id"] == me:
                return None, "That's this chat. Name another one."
            if not rec.get("session"):
                return None, f"«{chat_name(rec)}» has no saved conversation to ask."
            return rec, ""
        if len(hits) > 1:
            return None, "More than one chat matches; give its id: " + ", ".join(
                f"«{chat_name(r)}» ({r['id']})" for r in sorted(hits, key=lambda r: -(r.get("updated") or 0))[:8])
    # another project's chat, named by its exact id (seenbefore.py points jobs to earlier chats anywhere, 2026-11-20)
    other = [r for r in records(runs) if r["id"] == want and r.get("kind") in (None, "ai")
             and bool(r.get("test")) == _testing()]
    if len(other) == 1 and other[0]["id"] != me:
        if not other[0].get("session"):
            return None, f"«{chat_name(other[0])}» has no saved conversation to ask."
        return other[0], ""
    return None, f"No ai chat in this project is called «{want}». who_changed names the chats behind a file's changes."


ASK = """\
(From ai: this is a copy of your conversation, made so another chat can ask you about your work here. Nothing you do or
say in it reaches {owner} or changes your chat. «{asker}», a later chat in this project, is working on something that
may involve what you did, and asks you:

{question}

Answer from what you did and why, then check it against the code as it is now: it may have changed since (git log and
git show help). Say plainly what you tested, on which device, and what you didn't. If your change could have caused
their problem, say so and how. Read only: don't change any file, commit, or touch the phone. Under 250 words.)"""

ASK_RULES = ("You are answering another chat's question about your own earlier work in this project, in a copy of "
             "your conversation. Read only: no edits, no commits, no phone. Plain words, short.")


def ask_prompt(rec: dict, asker: str, question: str, owner: str = "Rohit") -> str:
    return ASK.format(owner=owner, asker=asker, question=" ".join(str(question).split())[:1500])


def ask_model(rec: dict) -> tuple[str, str, str]:
    """(engine, model, effort) to wake an earlier chat with: its own engine and model."""
    import chats
    import settings
    engine = rec.get("engine") if rec.get("engine") in ("chatgpt", "gemini") else "claude"
    conf = settings.load()
    if engine == "chatgpt":
        return engine, rec.get("model") or conf.get("chatgpt_model") or "gpt-6-astra", "high"
    if engine == "gemini":
        return engine, (rec.get("last") or {}).get("model") or rec.get("model") or "gemini-4-neon", "high"
    facts = chats.session_facts(rec.get("session")) if rec.get("session") else {}
    model = facts.get("model") or rec.get("model") or conf.get("model") or "claude-opus-5-5"
    return engine, model, "high"


ASKED_HEAD = "From «"  # the tool's answer: From «name» (chat id), answering from a copy of its conversation:
ASKED_RE = re.compile(r"^From «(.+?)» \(chat ([0-9a-f]+)\), answering from a copy of its conversation:\n\n", re.S)


def asked_reply(rec: dict, text: str) -> str:
    return f"From «{chat_name(rec)}» (chat {rec['id']}), answering from a copy of its conversation:\n\n{text.strip()}"


def ask_refusal(rec: dict, runs: Path | None = None) -> str:
    """Why an earlier chat can't be woken now, or ""."""
    job = working_now(rec["id"], runs)
    if job:
        return (f"«{chat_name(rec)}» is working right now: message it with message_other_chat (to: its name) "
                f"instead; it reads it after its current step.")
    return ""


ASK_TIMEOUT = 15 * 60


async def ask_tool(folder: Path | str, me: str, me_name: str, owner: str, want: str, question: str, say,
                   runs: Path | None = None) -> tuple[str, bool, dict | None]:
    """ask_earlier_chat for both engines: (what the asking job is told, ok, the chat asked). say(name, line) is told
    each step the earlier chat takes."""
    import asyncio
    import team
    question = " ".join(str(question or "").split())
    if not question:
        return "Ask one specific question.", False, None
    rec, why = await asyncio.to_thread(find_chat, folder, want, me, runs)
    if not rec:
        return why, False, None
    why = await asyncio.to_thread(ask_refusal, rec, runs)
    if why:
        return why, False, rec
    engine, model, effort = await asyncio.to_thread(ask_model, rec)
    name = chat_name(rec)
    try:
        found = await asyncio.wait_for(team.consult(
            engine, Path(rec.get("folder") or folder), ask_prompt(rec, me_name, question, owner), model, effort, rec["session"],
            lambda line: say(name, line), owner, engine, fork=True, rules=ASK_RULES, read_only=True), ASK_TIMEOUT)
    except asyncio.TimeoutError:
        found = {"text": "", "error": f"no answer within {ASK_TIMEOUT // 60} minutes", "session": None}
    except Exception as exc:  # a missing codex, a sign-in: the asking job carries on
        found = {"text": "", "error": f"{type(exc).__name__}: {str(exc)[:200]}", "session": None}
    if found.get("session") and found["session"] != rec["session"]:
        await asyncio.to_thread(note_fork, found["session"], runs)
    if found.get("error") and not found.get("text"):
        return f"«{name}» couldn't answer: {found['error']}. Carry on without it.", False, rec
    return asked_reply(rec, found["text"]), True, rec


def share_tool(folder: Path | str, me: str, me_name: str, want: str, text: str,
               runs: Path | None = None) -> tuple[str, bool, dict | None]:
    """share_with_earlier_chat for both engines: (what the job is told, ok, the share)."""
    rec, why = find_chat(folder, want, me, runs)
    if not rec:
        return why, False, None
    data, why = share(rec, text, me, me_name, folder, runs)
    if not data:
        return why, False, None
    return share_reply(data), True, data


def tool_specs() -> list[dict]:
    """The three tools' descriptions and inputs, for both engines."""
    return [
        {"name": "who_changed",
         "description": "Which chat made each recent change to a file in this project (or to some of its lines), with "
                        "when and the commit, plus edits not committed yet. Use it when what you're chasing could "
                        "come from a recent change.",
         "schema": {"type": "object", "properties": {
             "file": {"type": "string", "description": "The file's path in the project."},
             "lines": {"type": "string", "description": "Optional: lines like \"120-180\" or \"120\", for the commits behind them."}},
             "required": ["file"]}},
        {"name": "ask_earlier_chat",
         "description": "Ask an earlier chat in this project about its work: why it made a change, what it tested and "
                        "on which device, what it didn't. It answers from a copy of its own conversation (its chat isn't "
                        "changed), read only, after checking the code as it is now. Takes a minute or two.",
         "schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "The chat's id (like ffab6c12620b) or its name, as who_changed or ai's note names it."},
             "question": {"type": "string", "description": "One specific question."}},
             "required": ["chat", "question"]}},
        {"name": "share_with_earlier_chat",
         "description": "Offer to tell an earlier chat something it should know: that its change caused a problem, what "
                        "you found and what you changed. Rohit sees a card with your note and the chat gets it only if he "
                        "taps Send; it reads it when he next messages it. Don't wait for it.",
         "schema": {"type": "object", "properties": {
             "chat": {"type": "string", "description": "The chat's id or name."},
             "message": {"type": "string", "description": "The note, written to that chat: what broke, why, what you changed (with the commit). A few plain sentences."}},
             "required": ["chat", "message"]}},
    ]


RULE_NO_TOOL = ("Chat history: ai knows which chat made each change in this project and tells you when a file you open "
                "was changed recently by another chat. This conversation began before chats could ask each other, so "
                "when an earlier chat's change looks like the cause of a problem, tell Rohit which chat it was (by its "
                "name) in your answer. Its earlier work is evidence, not proof: check the code yourself.")


def start(folder: Path | str, me: str, runs: Path | None = None, tools: bool = True) -> str:
    """What a job is told at its start: the rule, and the other chats' recent changes if there are any."""
    rule = RULE if tools else RULE_NO_TOOL
    try:
        import settings
        if not settings.load().get("chat_links", True):
            return rule
        refresh(folder, runs, budget=2.0)
        note = start_note(folder, me, runs)
    except Exception:
        note = ""
    return rule + ("\n\n" + note if note else "")


# ---------- sharing a note with an earlier chat (only when Rohit taps Send) ----------

def shares_dir(runs: Path | None = None) -> Path:
    d = home(runs) / "shares"
    d.mkdir(parents=True, exist_ok=True)
    return d


def share_file(share_id: str, runs: Path | None = None) -> Path:
    return shares_dir(runs) / f"{re.sub(r'[^0-9a-f]', '', share_id)}.json"


def share(rec: dict, text: str, from_chat: str, from_name: str, folder: Path | str,
          runs: Path | None = None) -> tuple[dict | None, str]:
    """share_with_earlier_chat: a note waiting for Rohit's Send. (share, "") or (None, why not)."""
    text = str(text or "").strip()
    if not text:
        return None, "Write the note."
    if len(text) > SHARE_LEN:
        return None, f"Keep it under {SHARE_LEN} characters: what broke, what you found, what you changed."
    if rec["id"] == from_chat:
        return None, "That's this chat."
    sid = secrets.token_hex(5)
    data = {"id": sid, "to": rec["id"], "to_name": chat_name(rec), "from": from_chat, "from_name": from_name,
            "folder": str(folder), "text": text, "at": time.time(), "status": "asked",
            **({"test": True} if _testing() else {})}
    _write(share_file(sid, runs), data)
    return data, ""


SHARE_SAID = "Shown to Rohit as a card (share {id})"
SHARE_RE = re.compile(r"^Shown to Rohit as a card \(share ([0-9a-f]{10})\)")


def share_reply(data: dict) -> str:
    return (SHARE_SAID.format(id=data["id"]) + f": «{data['to_name']}» gets your note only if he taps Send, and "
            "reads it when he next messages it. Don't wait for it: carry on, and say in your answer which chat made "
            "the change and that the card is there.")


def get_share(share_id: str, runs: Path | None = None) -> dict | None:
    d = _read(share_file(share_id, runs)) if share_id else None
    return d if isinstance(d, dict) else None


def decide(share_id: str, action: str, runs: Path | None = None) -> dict:
    """Rohit's tap on a share card: "send" delivers the note to the earlier chat, "decline" puts it away."""
    import peers
    runs = runs or runs_dir()
    data = get_share(share_id, runs)
    if not data:
        return {"ok": False, "msg": "That note is gone."}
    if data.get("status") != "asked":
        return {"ok": True, "share": data, "msg": "Already " + ("sent." if data["status"] == "sent" else "put away.")}
    if action == "decline":
        data.update(status="declined", decided=time.time())
        _write(share_file(share_id, runs), data)
        return {"ok": True, "share": data, "msg": "Not sent."}
    if action != "send":
        return {"ok": False, "msg": "Send or decline."}
    # its name now: a chat is named a few seconds in, and the note may have been offered before that
    name = chat_name(chat_record(data.get("from") or "", runs)) or data.get("from_name") or "a later chat"
    msg = {"from": name, "from_key": None, "text": data["text"], "at": time.time(), "shared": True}
    job = working_now(data["to"], runs)
    how = "saved"
    if job and peers.agent_working(job["key"], runs):  # working now: it reads it after its current step
        try:
            import safefile
            safefile.append_line(runs / f"{job['key']}.inbox", peers.LINE + json.dumps(msg))
            how = "inbox"
        except OSError:
            job = None
    if how == "saved":
        peers.save_for(data["to"], [msg], runs)
    data.update(status="sent", decided=time.time(), how=how)
    _write(share_file(share_id, runs), data)
    return {"ok": True, "share": data, "msg": (f"Sent to «{data['to_name']}»: it reads it after its current step."
                                               if how == "inbox" else
                                               f"Sent to «{data['to_name']}»: it reads it when you next message it.")}


def open_shares(chat_id: str, runs: Path | None = None) -> list[dict]:
    """The notes a chat offered that wait for his tap (the push and the chats list mention them)."""
    out = []
    for f in shares_dir(runs).glob("*.json"):
        d = _read(f)
        if isinstance(d, dict) and d.get("from") == chat_id and d.get("status") == "asked":
            out.append(d)
    return sorted(out, key=lambda d: d.get("at") or 0)


# ---------- ai history (the terminal) ----------

def main(argv: list[str]) -> int:
    """ai history FILE [LINES]: who changed it, from the folder you're in."""
    if not argv or argv[0] in ("-h", "--help"):
        print("ai history FILE [LINES]   which chat made each recent change to a file (or to lines like 120-180)")
        return 0
    print(who_changed(Path.cwd(), argv[0], argv[1] if len(argv) > 1 else ""))
    return 0
