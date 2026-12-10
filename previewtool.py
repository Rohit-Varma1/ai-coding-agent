"""start_preview / stop_preview: ai hosts a chat's preview link as its own launchd service, for every engine (2026-12-07).

agent.VERIFY_RULE told chats to write a com.rohitvarma.ai-preview.<name> plist and `launchctl bootstrap` it, so the
link outlives the chat's run. A ChatGPT chat can't: Codex's sandbox refuses launchctl ("Bootstrap failed: 5:
Input/output error", seen in the Left running real run, 2026-12-07), so its preview never started. Now the chat calls
start_preview and ai, outside any sandbox, writes the plist, loads it, waits for the port to answer and hands back the
link on the Mac's Tailscale address. The chat that asked is noted at once (running.services_file), so the chats list's
Left running row names it, and previews.sweep still removes it preview_hours (24) after it was set up.

A static folder is served with Python's http.server. A command of its own (a dev server) passes ai's block check first
(blocks.reason_blocked: what Rohit always allows runs, what ai refuses is refused), since it runs outside the sandbox.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

import previews

START = "start_preview"
STOP = "stop_preview"
PORTS = range(8700, 8900)
WAIT = 25  # seconds for the server to answer on its port

START_DESCRIPTION = (
    "Host a preview link for Rohit that stays up after your run ends (a page, a built site, a dev server), as its own "
    "service on his Mac: ai writes and starts it for you (never set up launchd yourself), waits until it answers, and "
    "returns the link on his Tailscale address, which opens on his phone. Give the folder to serve; for a server of "
    "your own (npm run dev, a Flask app) also give the command and the port it listens on (bind it to 0.0.0.0). It "
    "lasts 24 hours by itself; call stop_preview with its name once he has reviewed it. Calling it again with the same "
    "name replaces that preview. For drafts he picks between, use show_drafts instead.")
START_SCHEMA = {"type": "object", "properties": {
    "name": {"type": "string", "description": "Short name, letters, digits and dashes: \"study-cloud\"."},
    "folder": {"type": "string", "description": "The folder to serve or run in (absolute, or relative to the project)."},
    "command": {"type": "string", "description": "Optional: your own server's command, run in that folder (it must "
                                                 "listen on `port`, on 0.0.0.0). Leave out to serve the folder as files."},
    "port": {"type": "integer", "description": "Optional for files (ai picks a free one); required with a command."}},
    "required": ["name", "folder"]}
STOP_DESCRIPTION = "Stop a preview you started with start_preview, once Rohit has reviewed it (its service and link go)."
STOP_SCHEMA = {"type": "object", "properties": {"name": {"type": "string", "description": "The preview's name."}},
               "required": ["name"]}


def label_of(name: str) -> str:
    return f"com.rohitvarma.ai-preview.{name}"


def _free_port(start: int | None = None) -> int | None:
    for port in ([start] if start else []) + list(PORTS):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    return None


def _answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _python() -> str:
    for p in ("/usr/bin/python3", shutil.which("python3") or ""):
        if p and Path(p).exists():
            return p
    return "python3"


def start(runs: Path, project: Path, chat: str, data: dict, host: str | None, agents: Path | None = None,
          run=subprocess.run, logs: Path | None = None, wait: float = WAIT, check=None) -> tuple[bool, str]:
    """start_preview: (ok, what the job is told)."""
    import safefile
    import running
    data = data if isinstance(data, dict) else {}
    name = str(data.get("name") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
        return False, "Give a short name: letters, digits and dashes, like study-cloud."
    folder = Path(str(data.get("folder") or "")).expanduser()
    folder = (folder if folder.is_absolute() else Path(project) / folder).resolve()
    if not folder.is_dir():
        return False, f"There's no folder at {folder}."
    home = Path.home().resolve()
    if not (folder == home or home in folder.parents or str(folder).startswith(("/tmp/", "/private/tmp/"))):
        return False, f"{folder} is outside the home folder and /tmp: serve something of the project's."
    command = " ".join(str(data.get("command") or "").split())
    try:
        want = int(data["port"]) if data.get("port") not in (None, "") else None
    except (TypeError, ValueError):
        return False, "The port must be a number."
    if command:
        if not want:
            return False, "With a command, give the port your server listens on."
        why = (check or _blocked)(command)
        if why:
            return False, f"ai won't run that command outside your sandbox: {why}"
    label = label_of(name)
    agents = agents or previews.agents_dir()
    path = agents / f"{label}.plist"
    if path.exists():  # the same name again: replace it
        try:
            run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(0.5)
    port = want if command else _free_port(want)
    if not port or not (1024 <= port <= 65535):
        return False, "No free port between 8700 and 8899." if not command else "Use a port between 1024 and 65535."
    if not command and _answers(port):
        return False, f"Port {port} is already in use: leave port out and ai picks a free one."
    logs = logs or (runs / "previews")
    logs.mkdir(parents=True, exist_ok=True)
    args = ["/bin/zsh", "-lc", command] if command else \
        [_python(), "-m", "http.server", str(port), "--bind", "0.0.0.0", "--directory", str(folder)]
    plist = {"Label": label, "ProgramArguments": args, "WorkingDirectory": str(folder), "RunAtLoad": True,
             "KeepAlive": False, "StandardOutPath": str(logs / f"{name}.log"), "StandardErrorPath": str(logs / f"{name}.log"),
             "ProcessType": "Background"}
    try:
        agents.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as fh:
            plistlib.dump(plist, fh)
    except OSError as e:
        return False, f"Couldn't write its service file: {e}"
    try:
        r = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"launchctl couldn't start it: {e}"
    if r.returncode != 0:
        path.unlink(missing_ok=True)
        return False, f"launchctl couldn't start it: {(r.stderr or r.stdout or str(r.returncode)).strip()[:200]}"

    def note(d):
        d[label] = {"chat": chat, "project": str(project), "noted": time.time()}
    try:
        safefile.update_json(running.services_file(runs), note)
    except Exception:  # noqa: BLE001  (the Left running row then names only the project)
        pass
    deadline = time.time() + wait
    while time.time() < deadline and not _answers(port):
        time.sleep(0.5)
    if not _answers(port):
        tail = ""
        try:
            tail = (logs / f"{name}.log").read_text()[-600:].strip()
        except OSError:
            pass
        return False, (f"Its service started but nothing answers on port {port} after {int(wait)} s. "
                       f"Its log ({logs / (name + '.log')}) ends: {tail or '(empty)'}. Fix it and call start_preview "
                       "again with the same name, or stop_preview.")
    link = f"http://{host}:{port}/" if host else f"http://127.0.0.1:{port}/ (no Tailscale address on this Mac: his phone can't open it)"
    hours = previews.HOURS
    return True, (f"Preview up: {link} (service {label}, serving {folder}). It stays up after your run and goes by "
                  f"itself in {hours} hours; it needs the Mac awake and Tailscale connected. Open it once from here "
                  f"(curl) before you give him the link, tell him it lasts a day, and call stop_preview with name "
                  f"\"{name}\" once he has reviewed it.")


def stop(runs: Path, data: dict, agents: Path | None = None, run=subprocess.run, keep: Path | None = None) -> tuple[bool, str]:
    """stop_preview: (ok, what the job is told)."""
    import running
    name = str((data or {}).get("name") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
        return False, "Give the preview's name, as you gave it to start_preview."
    code, reply = running.stop(runs, "preview", label_of(name), folder=agents, run=run, keep=keep)
    if code == 200:
        return True, f"Stopped the preview {name}: its link is gone."
    return False, reply.get("msg") or "Couldn't stop it."


def host() -> str | None:
    """The Mac's Tailscale address, for the link (ai's own config may name it)."""
    try:
        import remote
        import settings
        return remote.tailscale_ip(settings.load())
    except Exception:  # noqa: BLE001
        return None


def _blocked(command: str) -> str | None:
    import blocks
    return blocks.reason_blocked(command)
