"""Leftover processes after a job (Rohit, 2026-11-18, robustness item 10: "kill a job's leftover servers when it ends").

When a job ends, ai looks for processes it left behind: started during the job, working inside its project folder, and
either orphaned (parent 1: a `&` or nohup from a shell step) or still under the job. Your own terminals, editors and
anything started outside the job are never touched, nor adb, Gradle, emulators or Xcode (a build's daemons are meant
to stay).
  - one that listens on a port (a dev server, a preview link) is kept: the "something that must outlive the turn"
    rule (agent.VERIFY_RULE). It's noted in runs/servers.json, the project's next job is told it's there ("reuse it,
    don't start another"), and the server's sweep stops it after 12 hours (settings: server_hours);
  - one started in its own session and orphaned (Popen with start_new_session: the rule's way to leave a recorder or
    log capture running for his test) is kept and noted the same way, even a shell script (2026-12-07, the chats
    list's Running section: it shows these with a Stop; before, a Python recorder was stopped at the job's end and a
    shell one was left unnoted);
  - anything else (a test runner, a watcher, a stray worker, a `nohup … &`) is stopped (SIGTERM).
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

NEVER = re.compile(r"(^|/)(adb|emulator|qemu-system\S*|java|gradle\S*|kotlin\S*|Xcode|xcodebuild|simctl|Simulator|"
                   r"caffeinate|ssh|tailscale\S*|codex\S*|claude|node .*claude|zsh|bash|sh|fish|login|tmux|screen|"
                   r"Code Helper|Electron|Cursor)(\s|$)")
# never kept as a detached recorder either: build daemons, adb's server, the engines (shells may be: a recorder script)
HEAVY = re.compile(r"(^|/)(adb|emulator|qemu-system\S*|java|gradle\S*|kotlin\S*|Xcode|xcodebuild|simctl|Simulator|"
                   r"caffeinate|ssh|tailscale\S*|codex\S*|claude|node .*claude|login|tmux|screen|"
                   r"Code Helper|Electron|Cursor)(\s|$)")
# a shell kept as a recorder only when it runs a script file: never a bare or `-c` shell (an engine's own tool shell
# left behind, the review 2026-12-07)
BARE_SHELL = re.compile(r"^(?:\S*/)?-?(?:ba|z|fi|da)?sh(?:\s+-[A-Za-z]*\b)*?(?:\s*$|\s+-[A-Za-z]*c[A-Za-z]*(?:\s|$))")
# ai's own programs (its jobs, wake-ups, Explain, sign-in: several run in their own session) are never a job's
# leftover: not stopped, not kept as a recorder with a Stop in the chats list
AI_CODE = str(Path(__file__).resolve().parent) + "/"
# one of ai's own programs run as a script: "<python> [-I] [-u] <ai's folder>/<x>.py …" (a server serving a folder in
# ai's repo, a tail of one of its files, are a job's like any other)
AI_PROG = re.compile(r"^\S*[Pp]ython[\d.]*(?:\s+-\S+)*\s+" + re.escape(AI_CODE) + r"[\w-]+\.py(?:\s|$)")
KEEP_HOURS = 12


def _table() -> dict[int, dict]:
    """pid -> {ppid, start, command} for this user's processes."""
    out = subprocess.run(["ps", "-U", str(os.getuid()), "-o", "pid=,ppid=,pgid=,tty=,lstart=,command="],
                         capture_output=True, text=True).stdout
    rows = {}
    for line in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\w{3}\s+\w{3}\s+\d+\s+[\d:]+\s+\d{4})\s+(.*)", line)
        if not m:
            continue
        try:
            start = time.mktime(time.strptime(m.group(5), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            continue
        rows[int(m.group(1))] = {"ppid": int(m.group(2)), "pgid": int(m.group(3)), "tty": m.group(4), "start": start,
                                 "command": m.group(6)}
    return rows


def _cwds(pids: list[int]) -> dict[int, str]:
    if not pids:
        return {}
    out = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(map(str, pids))],
                         capture_output=True, text=True).stdout
    cwd, pid = {}, None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid:
            cwd[pid] = line[1:]
    return cwd


def _ports(pids: list[int]) -> dict[int, list[int]]:
    if not pids:
        return {}
    out = subprocess.run(["lsof", "-a", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn", "-p", ",".join(map(str, pids))],
                         capture_output=True, text=True).stdout
    ports, pid = {}, None
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid:
            m = re.search(r":(\d+)$", line)
            if m:
                ports.setdefault(pid, []).append(int(m.group(1)))
    return ports


def leftovers(job_pid: int, started: float, folders: list[Path], table: dict | None = None) -> list[dict]:
    """The processes this job left behind (see the module's note)."""
    table = table or _table()
    mine = {job_pid}
    changed = True
    while changed:  # the job's own tree
        changed = False
        for pid, row in table.items():
            if row["ppid"] in mine and pid not in mine:
                mine.add(pid)
                changed = True
    # ai's own programs outside this job (another job, a wake-up, the server) and everything under them; and a preview
    # service's processes (launchd started them: previews.sweep owns them, after preview_hours)
    theirs = {pid for pid, row in table.items() if pid not in mine and AI_PROG.search(row["command"])}
    theirs |= set(_service_pids(table))
    changed = True
    while changed:
        changed = False
        for pid, row in table.items():
            if row["ppid"] in theirs and pid not in theirs and pid not in mine:
                theirs.add(pid)
                changed = True
    roots = {pid for pid, row in table.items()
             if pid != job_pid and pid != os.getpid() and pid not in theirs and row["start"] >= started - 2
             and (row["ppid"] == 1 or pid in mine)}
    changed = True
    while changed:  # and what those started (a `sh -c` wrapper's server)
        changed = False
        for pid, row in table.items():
            if row["ppid"] in roots and pid not in roots and pid not in theirs:
                roots.add(pid)
                changed = True
    cand = [pid for pid in roots if not NEVER.search(table[pid]["command"])]
    # started on purpose in its own session to outlive the turn (agent.VERIFY_RULE's recorder: Popen with
    # start_new_session, so it leads its own process group) and orphaned: kept and noted, even a shell script
    # (a session leader with no terminal: ChatGPT's Codex puts each command in its own process group, not its own
    # session, and its terminal sessions have a tty; the review 2026-12-07)
    detached = {pid for pid in roots if table[pid]["ppid"] == 1 and table[pid].get("pgid") == pid
                and not HEAVY.search(table[pid]["command"]) and not BARE_SHELL.search(table[pid]["command"])
                and _session_leader(pid, table[pid])}
    cand = sorted(set(cand) | detached)
    cwd = _cwds(cand)
    dirs = [str(Path(f).resolve()) for f in folders if f]
    found = [pid for pid in cand if any(cwd.get(pid, "").startswith(d) for d in dirs)]
    # a detached script's own children (its adb logcat, its sleep) go with it: only the leader is listed
    found = [pid for pid in found if not _under(pid, detached, table)]
    ports = _ports(found)
    return [{"pid": p, "command": table[p]["command"][:200], "start": table[p]["start"], "ports": ports.get(p, []),
             "cwd": cwd.get(p, ""), **({"detached": True} if p in detached else {})} for p in found]


def _session_leader(pid: int, row: dict) -> bool:
    """Started in a session of its own (setsid / start_new_session), with no terminal."""
    if row.get("tty", "??") not in ("??", "-"):
        return False
    try:
        return os.getsid(pid) == pid
    except OSError:
        return False


def _service_pids(table: dict, run=subprocess.run) -> list[int]:
    """The running processes of ai's preview and capture services (previews.OURS), by launchd's own list."""
    import previews
    try:
        out = run(["launchctl", "list"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pids = []
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and previews.OURS.match(parts[2]):
            pids.append(int(parts[0]))
    return pids


def _under(pid: int, leaders: set[int], table: dict) -> bool:
    """Whether pid descends from one of `leaders` (not counting itself)."""
    seen, p = set(), table.get(pid, {}).get("ppid")
    while p and p not in seen and p != 1:
        if p in leaders:
            return True
        seen.add(p)
        p = table.get(p, {}).get("ppid")
    return False


def servers_file(runs: Path) -> Path:
    return runs / "servers.json"


def tidy(job_pid: int, started: float, folders: list[Path], project: str, chat: str, runs: Path) -> dict:
    """At a job's end: stop leftovers that don't listen, note the servers that do. {"stopped": [...], "kept": [...]}"""
    import safefile
    found = leftovers(job_pid, started, folders)
    stopped, kept = [], []
    for p in found:
        if p["ports"] or p.get("detached"):
            kept.append({**p, "project": project, "chat": chat, "noted": time.time()})
            continue
        try:
            os.kill(p["pid"], signal.SIGTERM)
            stopped.append(p)
        except OSError:
            pass
    if kept:
        def add(d):
            servers = [s for s in d.get("servers") or [] if _alive(s.get("pid"))]
            servers += [s for s in kept if s["pid"] not in {x.get("pid") for x in servers}]
            d["servers"] = servers
        safefile.update_json(servers_file(runs), add)
    return {"stopped": stopped, "kept": kept}


def same(row: dict | None, noted: dict) -> bool:
    """The live process is still the one noted: same program, started at the same time (a pid macOS reused for
    another program is never stopped)."""
    cmd = noted.get("command") or ""
    return bool(row) and bool(cmd) and row.get("command", "")[:200].startswith(cmd[:60]) and \
        abs((row.get("start") or 0) - (noted.get("start") or row.get("start") or 0)) < 3


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def running_servers(project: str, runs: Path) -> list[dict]:
    """Servers earlier jobs of this project left running (still alive)."""
    try:
        d = json.loads(servers_file(runs).read_text())
    except (OSError, ValueError):
        return []
    return [s for s in d.get("servers") or [] if s.get("project") == project and _alive(s.get("pid"))]


def note_for(project: str, runs: Path) -> str:
    """A line for the project's next job: what's already running, so it reuses it instead of starting another."""
    got = running_servers(project, runs)
    if not got:
        return ""
    def short_cmd(c: str) -> str:  # "/opt/.../MacOS/Python -m http.server 8765" -> "Python -m http.server 8765"
        first, _, rest = c.partition(" ")
        return (first.rsplit("/", 1)[-1] + (" " + rest if rest else ""))[:90]
    each = "; ".join(f"{('port ' + ', '.join(map(str, s['ports']))) if s.get('ports') else 'detached'}: "
                     f"{short_cmd(s['command'])} (pid {s['pid']})" for s in got[:6])
    return (f"(From ai: still running in this project from an earlier job: {each}. Reuse it rather than starting "
            "another on a new port; stop it (kill <pid>) if it's stale or you need a fresh one.)")


def expire(runs: Path, hours: float = KEEP_HOURS) -> list[int]:
    """Stop noted servers older than `hours` (the server's sweep). The pids stopped."""
    import safefile
    gone: list[int] = []
    table: dict = {}

    def drop(d):
        keep = []
        for s in d.get("servers") or []:
            if not _alive(s.get("pid")):
                continue
            if time.time() - (s.get("noted") or 0) > hours * 3600:
                if not table:
                    table.update(_table())
                row = table.get(s.get("pid"))
                if not same(row, s):  # its pid now another program's: forget it, never kill that
                    continue
                try:
                    if s.get("detached") and row.get("pgid") == s["pid"]:  # a recorder script: it and what it started
                        os.killpg(int(s["pid"]), signal.SIGTERM)
                    else:
                        os.kill(int(s["pid"]), signal.SIGTERM)
                    gone.append(int(s["pid"]))
                    continue
                except OSError:
                    pass
            keep.append(s)
        d["servers"] = keep
    if servers_file(runs).exists():
        safefile.update_json(servers_file(runs), drop)
    return gone
