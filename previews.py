"""Preview links and recorders a chat leaves behind as launchd services go by themselves (Rohit, 2026-12-01, after a
restart: 31 draft previews from Nov 8 to 20 were still set to start at every login, "why these servers are not stopped
once work is done ? they are not needed... can we make sure somehow that they dont linger").

agent.VERIFY_RULE has a chat host a preview it hands him as its own launchd service, com.rohitvarma.ai-preview.<name>,
so it outlives the chat's run. Nothing took them down after his review. Now the server's minute sweep (remote.serve,
revive_jobs) does: a service of ai's (the names in OURS) is stopped (launchctl bootout) and its plist moved to
~/.config/claude-agent/old-previews once it is older than `preview_hours` (24 by default; its plist's own time, when
the chat set it up), or at once when the program it runs is gone (a script in /tmp after a restart). Only those
names: his own services (ai's server, WhatsMirror, the digest...) never match. Its files stay where they are.
"""

from __future__ import annotations

import os
import plistlib
import re
import shlex
import subprocess
import time
from pathlib import Path

HOURS = 24
# ai's preview and recorder services, and the older names chats used before the rule named one (com.rohit.<x>-preview)
OURS = re.compile(r"^(?:com\.rohitvarma\.ai-(?:preview|capture)\.[\w.-]+|com\.rohit\.[\w.-]+-preview)$")


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _program_gone(plist: dict) -> bool:
    """Its program, or the script it runs, no longer exists (only paths that look like files are judged)."""
    args = plist.get("ProgramArguments") or ([plist["Program"]] if plist.get("Program") else [])
    for a in [str(x) for x in args][:3]:
        if a.startswith("/") and re.search(r"\.(?:sh|py|js|mjs)$", a):
            return not Path(a).exists()
    return False


def due(folder: Path | None = None, hours: float = HOURS, now: float | None = None) -> list[dict]:
    """ai's services in LaunchAgents that should go: [{"label", "path", "why"}]."""
    folder = folder or agents_dir()
    now = now or time.time()
    out = []
    try:
        files = sorted(folder.glob("*.plist"))
    except OSError:
        return []
    for f in files:
        label = f.stem
        if not OURS.match(label):
            continue
        try:
            with open(f, "rb") as fh:
                plist = plistlib.load(fh)
        except (OSError, plistlib.InvalidFileException, ValueError):
            plist = {}
        label = str(plist.get("Label") or label)
        if not OURS.match(label):
            continue
        age = now - f.stat().st_mtime
        if _program_gone(plist):
            out.append({"label": label, "path": f, "why": "its program is gone"})
        elif age > hours * 3600:
            out.append({"label": label, "path": f, "why": f"set up {int(age // 3600)} h ago"})
    return out


def sweep(folder: Path | None = None, keep: Path | None = None, hours: float = HOURS, run=subprocess.run) -> list[dict]:
    """Stop each service that's due and move its plist into `keep` (so it never starts again). The ones done."""
    keep = keep or (Path.home() / ".config" / "claude-agent" / "old-previews")
    done = []
    for d in due(folder, hours):
        try:
            run(["launchctl", "bootout", f"gui/{os.getuid()}/{d['label']}"], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            keep.mkdir(parents=True, exist_ok=True)
            target = keep / d["path"].name
            if target.exists():
                target = keep / f"{d['path'].stem}-{int(time.time())}.plist"
            d["path"].rename(target)
            done.append(d)
        except OSError:
            pass
    return done


def describe(done: list[dict]) -> str:
    return "; ".join(f"{d['label']} ({d['why']})" for d in done)


if __name__ == "__main__":  # what would go now, without changing anything
    for d in due():
        print(d["label"], "-", d["why"], "-", shlex.quote(str(d["path"])))
