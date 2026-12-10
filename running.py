"""What chats left running on the Mac, for the chats list's Running section (Rohit, 2026-12-07, after Claude Code's
sidebar list of running processes: "should we also create something like that in our tool"; he picked "Build it":
previews, recorders, emulators, with the chat, age, when it stops by itself, its link and a Stop).

Only what outlives a chat's turn, which nothing else in ai shows (a chat that is working already shows in the list):
  - preview  a chat's launchd service, com.rohitvarma.ai-preview.<name> (previews.OURS; ai-capture.<name> is a
             recorder). Removed by itself preview_hours (24) after it was set up (previews.sweep). The chat that set
             it up is noted at that job's end (note_services, from ai.py's run end), into runs/services.json.
  - server   a process a job left listening on a port (procs.tidy, runs/servers.json): stopped after server_hours.
  - recorder a process a job started in its own session to outlive the turn (procs.tidy marks it detached), or an
             ai-capture service.
  - emulator an Android emulator adb lists: the watchdog (idlewatch.py) shuts it down after 30 minutes idle.

Stop: a service is booted out and its plist moved to old-previews (never starts again, as the sweep does); a process
gets SIGTERM (its whole group when it was detached); an emulator gets `adb emu kill`. Only these: ai's own server and
his other services never show (previews.OURS), nor any process ai didn't note.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import signal
import subprocess
import time
from pathlib import Path

import previews
import procs

EMULATOR_IDLE_MIN = 30  # idlewatch.py's limit
MAX_ROWS = 30


def services_file(runs: Path) -> Path:
    return runs / "services.json"


def _load(path: Path) -> dict:
    try:
        d = json.loads(path.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note_services(started: float, chat: str, project: str, runs: Path, folder: Path | None = None) -> list[str]:
    """At a job's end: the preview services set up (plist written) while it ran are this chat's. The labels noted."""
    import safefile
    found = []
    dirs = folder or previews.agents_dir()
    for f in _plists(folder):
        try:
            if f.stat().st_mtime >= started - 2:
                found.append(f.stem)
        except OSError:
            continue
    if not found or not chat:
        return []

    def add(d):
        for label in found:
            # another chat's job overlapping this one may have set it up: a preview naming this project's folder is
            # this chat's for sure; any other is claimed only if no chat has it yet (the review 2026-12-07)
            if label in d and not _names_folder(dirs / f"{label}.plist", project):
                continue
            d[label] = {"chat": chat, "project": project, "noted": time.time()}
        for label in [k for k in d if not (folder or previews.agents_dir()).joinpath(k + ".plist").exists()]:
            d.pop(label, None)  # (gone: stopped by the sweep, by the chat, or here)
    safefile.update_json(services_file(runs), add)
    return found


def _names_folder(plist_path: Path, project: str) -> bool:
    """The service runs from or serves this project's folder (its WorkingDirectory or a program argument)."""
    if not project:
        return False
    try:
        with open(plist_path, "rb") as fh:
            d = plistlib.load(fh)
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(d, dict):
        return False
    root = str(Path(project).resolve())
    paths = [str(d.get("WorkingDirectory") or "")] + [str(a) for a in d.get("ProgramArguments") or []]
    for x in paths:
        if x.startswith("/"):
            try:
                x = str(Path(x).resolve())
            except OSError:
                pass
            if x == root or x.startswith(root + "/"):
                return True
    return False


def _plists(folder: Path | None = None) -> list[Path]:
    folder = folder or previews.agents_dir()
    try:
        return [f for f in sorted(folder.glob("*.plist")) if previews.OURS.match(f.stem)]
    except OSError:
        return []


def _launchd_pids(run=subprocess.run) -> dict[str, int | None]:
    """label -> pid (None: loaded, not running) for this user's launchd jobs."""
    try:
        out = run(["launchctl", "list"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    got = {}
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 3:
            got[parts[2]] = int(parts[0]) if parts[0].isdigit() else None
    return got


def _tree(pid: int, table: dict) -> list[int]:
    out, todo = [pid], [pid]
    while todo:
        p = todo.pop()
        kids = [k for k, r in table.items() if r.get("ppid") == p and k not in out]
        out += kids
        todo += kids
    return out


def _short(cmd: str) -> str:
    """"/opt/.../MacOS/Python -m http.server 8765" -> "Python -m http.server 8765"; a script by its own name."""
    parts = cmd.split()
    for a in parts[:4]:
        if re.search(r"\.(sh|py|js|mjs)$", a):
            return a.rsplit("/", 1)[-1]
    if not parts:
        return ""
    return (parts[0].rsplit("/", 1)[-1] + (" " + " ".join(parts[1:]) if len(parts) > 1 else ""))[:70]


def _link(host: str | None, ports: list[int]) -> str:
    return f"http://{host}:{ports[0]}/" if host and ports else ""


def _plist_name(label: str) -> str:
    """com.rohitvarma.ai-preview.study-cloud -> study-cloud; com.rohit.foo-preview -> foo."""
    m = re.match(r"com\.rohitvarma\.ai-(?:preview|capture)\.(.+)$", label)
    if m:
        return m.group(1)
    return re.sub(r"^com\.rohit\.|-preview$", "", label)


def _emulators(run=subprocess.run, table: dict | None = None) -> list[dict]:
    table = table if table is not None else procs._table()
    # no adb server running: no emulator is up, and `adb devices` would start one (a read must change nothing)
    if not any(re.search(r"(^|/)adb\s.*fork-server", r.get("command", "")) for r in table.values()):
        return []
    try:
        out = run(["adb", "devices"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    serials = re.findall(r"^(emulator-\d+)\s+(?:device|offline|unauthorized)", out, re.M)
    if not serials:
        return []
    qemu = {pid: r for pid, r in table.items() if re.search(r"qemu-system|/emulator(\s|$)", r.get("command", ""))}
    rows = []
    for s in serials:
        port = s.split("-")[1]
        name, started = "", None
        for pid, r in qemu.items():  # its emulator process: "-port 5554" on its command line, else the only one
            if f"-port {port}" in r["command"] or (len(qemu) == 1 and len(serials) == 1):
                started = r.get("start")
                m = re.search(r"(?:-avd\s+|@)(\S+)", r["command"])
                name = m.group(1) if m else ""
                break
        rows.append({"kind": "emulator", "key": s, "name": name.replace("_", " ") or s, "detail": s,
                     "started": started, "stops": f"after {EMULATOR_IDLE_MIN} min idle", "chat": "", "project": "",
                     "link": ""})
    return rows


def items(runs: Path, preview_hours: float = previews.HOURS, server_hours: float = procs.KEEP_HOURS,
          host: str | None = None, folder: Path | None = None, run=subprocess.run, table: dict | None = None) -> list[dict]:
    """Everything running now, newest first: [{kind, key, name, detail, started, stops_at|stops, chat, project, link}]."""
    table = table if table is not None else procs._table()
    rows: list[dict] = []
    noted = _load(services_file(runs))
    pids = _launchd_pids(run)
    in_services: set[int] = set()  # a preview's own processes: shown as the preview, not again as a server
    for f in _plists(folder):
        label = f.stem
        try:
            mtime = f.stat().st_mtime
            with open(f, "rb") as fh:
                plist = plistlib.load(fh)
        except Exception:  # noqa: BLE001  (a half-written or broken plist: one row, never the whole section)
            plist = {}
            try:
                mtime = f.stat().st_mtime
            except OSError:
                mtime = time.time()
        if not isinstance(plist, dict):
            plist = {}
        pid = pids.get(label)
        tree = _tree(pid, table) if pid else []
        in_services.update(tree)
        ports = sorted({p for got in procs._ports(tree).values() for p in got}) if pid else []
        n = noted.get(label) or {}
        wd = str(plist.get("WorkingDirectory") or "")
        rows.append({"kind": "recorder" if ".ai-capture." in label else "preview", "key": label,
                     "name": _plist_name(label),
                     "detail": f"localhost:{ports[0]}" if ports else ("running" if pid else "not running"),
                     "started": mtime, "stops_at": mtime + preview_hours * 3600,
                     "chat": n.get("chat", ""), "project": n.get("project") or "", "folder": wd,
                     "link": _link(host, ports), "alive": bool(pid)})
    servers = _load(procs.servers_file(runs)).get("servers") or []
    for s in servers:
        pid = s.get("pid")
        if not isinstance(pid, int) or pid in in_services or pid not in table or not _same(table[pid], s):
            continue
        ports = [p for p in s.get("ports") or [] if isinstance(p, int)]
        kind = "server" if ports else "recorder"
        rows.append({"kind": kind, "key": str(pid), "name": _short(s.get("command") or ""),
                     "detail": f"localhost:{ports[0]}" if ports else f"pid {pid}",
                     "started": s.get("start") or s.get("noted"),
                     "stops_at": (s.get("noted") or time.time()) + server_hours * 3600,
                     "chat": s.get("chat") or "", "project": s.get("project") or "", "link": _link(host, ports),
                     "alive": True})
    rows += _emulators(run, table)
    rows.sort(key=lambda r: -(r.get("started") or 0))
    for r in rows:
        r["project"] = Path(r["project"]).name if r.get("project") else (Path(r["folder"]).name if r.get("folder") else "")
        r.pop("folder", None)
    return rows[:MAX_ROWS]


def _same(row: dict, noted: dict) -> bool:
    return procs.same(row, noted)


def stop(runs: Path, kind: str, key: str, folder: Path | None = None, run=subprocess.run,
         table: dict | None = None, keep: Path | None = None) -> tuple[int, dict]:
    """His ■ Stop on one row. (code, {"ok"| "msg"})"""
    import safefile
    if kind in ("preview", "recorder") and previews.OURS.match(key):
        path = (folder or previews.agents_dir()) / f"{key}.plist"
        if not path.exists():
            return 404, {"msg": "It already stopped."}
        label = key  # launchd knows it by the plist's own Label (as previews.due reads it), not the file's name
        try:
            with open(path, "rb") as fh:
                d = plistlib.load(fh)
            if isinstance(d, dict) and previews.OURS.match(str(d.get("Label") or "")):
                label = str(d["Label"])
        except Exception:  # noqa: BLE001
            pass
        try:
            r = run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as e:
            return 500, {"msg": f"Couldn't stop it: {e}"}
        # 0 stopped; 3 / 113: it wasn't loaded (nothing running). Anything else: still running, its plist stays
        if r.returncode not in (0, 3, 113):
            return 500, {"msg": f"Couldn't stop it: launchctl said {(r.stderr or r.stdout or str(r.returncode)).strip()[:160]}"}
        keep = keep or (Path.home() / ".config" / "claude-agent" / "old-previews")
        try:
            keep.mkdir(parents=True, exist_ok=True)
            target = keep / path.name
            if target.exists():
                target = keep / f"{path.stem}-{int(time.time())}.plist"
            path.rename(target)
        except OSError as e:
            return 500, {"msg": f"Stopped, but its file couldn't be moved: {e}"}
        def drop(d):
            d.pop(key, None)  # (returns nothing: update_json would write a returned value as the file)
        safefile.update_json(services_file(runs), drop)
        return 200, {"ok": True}
    if kind in ("server", "recorder") and key.isdigit():
        pid = int(key)
        table = table if table is not None else procs._table()
        noted = next((s for s in _load(procs.servers_file(runs)).get("servers") or [] if s.get("pid") == pid), None)
        if not noted or pid not in table or not _same(table[pid], noted):
            safefile.update_json(procs.servers_file(runs),
                                 lambda d: d.update(servers=[s for s in d.get("servers") or [] if s.get("pid") != pid]))
            return 404, {"msg": "It already stopped."}
        try:
            if noted.get("detached") and table[pid].get("pgid") == pid:
                os.killpg(pid, signal.SIGTERM)  # the script and what it started (its adb logcat)
            else:
                os.kill(pid, signal.SIGTERM)
        except OSError as e:
            return 500, {"msg": f"Couldn't stop it: {e}"}
        safefile.update_json(procs.servers_file(runs),
                             lambda d: d.update(servers=[s for s in d.get("servers") or [] if s.get("pid") != pid]))
        return 200, {"ok": True}
    if kind == "emulator" and re.fullmatch(r"emulator-\d+", key):
        try:
            r = run(["adb", "-s", key, "emu", "kill"], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as e:
            return 500, {"msg": f"Couldn't stop it: {e}"}
        if r.returncode != 0:
            return 404, {"msg": "It already stopped." if "not found" in (r.stderr or "") else
                         f"adb said: {(r.stderr or r.stdout or '').strip()[:160]}"}
        return 200, {"ok": True}
    return 400, {"msg": "That isn't something ai can stop."}
