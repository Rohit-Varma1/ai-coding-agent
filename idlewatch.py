"""Shuts down Android emulators and iPhone simulators nobody has used for a while (Rohit, 2026-12-02: one chat left an
emulator idle for 50 minutes beside its simulator tests, and the Mac's load reached 355 on 18 cores).

launchd runs it every 5 minutes (~/Library/LaunchAgents/com.rohitvarma.emulator-watchdog.plist, through the small
~/.local/bin/emulator-watchdog script that install.sh writes). Mac only. The log is
~/Library/Logs/emulator-watchdog.log.

An emulator is idle at a check when no adb command names it (only adb's own process counts: an ai job carries Rohit's
devices list, "adb -s emulator-5600" included, in its own command line, and the old watchdog's `pgrep -f` took every
running chat for a user of every emulator, so it shut none down after 2026-11-29) and its own 5- and 15-minute load are
below LOAD_LIMIT. A simulator is idle when no xcodebuild, xctest or simctl runs, Simulator.app is closed and its own
processes use less than SIM_CPU % of a core. Idle at every check for IDLE_MINUTES: shut down (`adb emu kill`,
`simctl shutdown`: a clean shutdown, its data stays).

  To keep them running for a while:  touch ~/.emulator-watchdog-pause   (rm it to resume)
  To try it without shutting anything down:  DRY_RUN=1 IDLE_MINUTES=0 emulator-watchdog
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

IDLE_MINUTES = float(os.environ.get("IDLE_MINUTES") or 30)
LOAD_LIMIT = float(os.environ.get("LOAD_LIMIT") or 0.5)  # an idle emulator's own load: 0.01-0.23 in the old log
SIM_CPU = float(os.environ.get("SIM_CPU") or 20)  # % of one core, a booted simulator's processes together
DRY_RUN = os.environ.get("DRY_RUN") == "1"
HOME = Path.home()
ADB = HOME / "Library" / "Android" / "sdk" / "platform-tools" / "adb"
SIMCTL = Path("/Applications/Xcode.app/Contents/Developer/usr/bin/simctl")  # xcrun points at the Command Line Tools here
STATE = HOME / "Library" / "Application Support" / "emulator-watchdog" / "idle.json"
LOG = HOME / "Library" / "Logs" / "emulator-watchdog.log"
PAUSE = HOME / ".emulator-watchdog-pause"
SIM_TOOLS = {"xcodebuild", "xctest", "simctl"}  # one running: a simulator may be in use, none is shut down
GAP = 12 * 60  # launchd checks every 5 min: a longer gap since the last check means the Mac slept


def run(argv: list[str], timeout: float = 20) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def processes() -> list[dict]:
    """Every process: pid, ppid, cpu (% of a core), name (the program's own file name) and args."""
    out = []
    for line in run(["ps", "-Axo", "pid=,ppid=,pcpu=,comm="]).splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            try:
                out.append({"pid": int(parts[0]), "ppid": int(parts[1]), "cpu": float(parts[2]),
                            "name": Path(parts[3].strip()).name})
            except ValueError:
                continue
    args = {}
    for line in run(["ps", "-Axo", "pid=,args="]).splitlines():
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit():
            args[int(parts[0])] = parts[1] if len(parts) > 1 else ""
    for p in out:
        p["args"] = args.get(p["pid"], "")
    return out


def emulators() -> list[str]:
    return [line.split()[0] for line in run([str(ADB), "devices"]).splitlines()
            if re.match(r"^emulator-\d+\s+device\b", line)]


def emulator_load(serial: str) -> float | None:
    """The higher of the emulator's own 5- and 15-minute load (the 15-minute one is still low just after a boot)."""
    parts = run([str(ADB), "-s", serial, "shell", "cat", "/proc/loadavg"]).split()
    try:
        return max(float(parts[1]), float(parts[2]))
    except (IndexError, ValueError):
        return None  # no answer (booting or stuck): decided at the next check


def adb_names(procs: list[dict], serial: str) -> bool:
    """An adb command (adb's own process, not a chat whose prompt mentions the serial) names this emulator. A logcat
    left streaming isn't use: one left behind by an ended chat would keep the emulator up for ever (the review)."""
    pat = re.compile(rf"(^|\s){re.escape(serial)}(\s|$)")
    return any(p["name"] == "adb" and pat.search(p["args"]) and not re.search(r"\slogcat(\s|$)", p["args"])
               for p in procs)


def sim_tool_running(procs: list[dict]) -> bool:
    """An xcodebuild, xctest or simctl runs (a simulator may be in use): not a simctl log stream left behind."""
    return any(p["name"] in SIM_TOOLS and not re.search(r"\slog\s+stream(\s|$)", p["args"]) for p in procs)


def simulators() -> list[str]:
    """The UDIDs of the booted iPhone simulators."""
    try:
        data = json.loads(run([str(SIMCTL), "list", "devices", "booted", "-j"]) or "{}")
    except ValueError:
        return []
    return [d["udid"] for devs in (data.get("devices") or {}).values() for d in devs
            if d.get("state") == "Booted" and d.get("udid")]


def sim_cpu(procs: list[dict], udid: str) -> float:
    """The CPU a simulator's own processes use: its launchd_sim and everything under it."""
    roots = {p["pid"] for p in procs if p["name"] == "launchd_sim" and f"/Devices/{udid}/" in p["args"]}
    if not roots:
        return 0.0
    kids: dict[int, list[dict]] = {}
    for p in procs:
        kids.setdefault(p["ppid"], []).append(p)
    total, todo = 0.0, list(roots)
    seen = set()
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        for p in kids.get(pid, []):
            total += p["cpu"]
            todo.append(p["pid"])
    return total + sum(p["cpu"] for p in procs if p["pid"] in roots)


def log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def check(now: float | None = None, procs: list[dict] | None = None, emus: list[str] | None = None,
          sims: list[str] | None = None, load=emulator_load, state_file: Path = STATE, stop=None,
          say=log) -> list[str]:
    """One check: notes what is idle and shuts down what has been idle for IDLE_MINUTES. Returns what it shut down
    (the arguments are for tests)."""
    now = time.time() if now is None else now
    procs = processes() if procs is None else procs
    emus = emulators() if emus is None else emus
    sims = simulators() if sims is None else sims
    try:
        state = json.loads(state_file.read_text())
        state = state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        state = {}
    running = set(emus) | {f"sim:{u}" for u in sims}
    last = state.get("_checked")
    state = {k: v for k, v in state.items() if k in running}  # gone: forgotten
    if isinstance(last, (int, float)) and now - last > GAP:  # the Mac slept (launchd runs no check then): its idle
        state = {k: now for k in state}  # clocks start again, or a device seen idle once before the lid closed went
        # at the first check after it opened (the medium review 2026-12-02)
    stopped = []
    sim_tool = sim_tool_running(procs)
    sim_app = any(p["name"] == "Simulator" for p in procs)
    for key in sorted(running):
        if key.startswith("sim:"):
            udid = key[4:]
            if sim_tool or sim_app:
                state.pop(key, None)
                continue
            cpu = sim_cpu(procs, udid)
            if cpu >= SIM_CPU:
                state.pop(key, None)
                continue
            why = f"cpu {cpu:.0f}%"
        else:
            if adb_names(procs, key):
                state.pop(key, None)
                continue
            got = load(key)
            if got is None:
                continue
            if got >= LOAD_LIMIT:
                state.pop(key, None)
                continue
            why = f"load {got}"
        if key not in state:
            state[key] = now
            say(f"{key} idle ({why})")
        idle = (now - float(state[key])) / 60
        if idle >= IDLE_MINUTES:
            if DRY_RUN:
                say(f"{key} would be shut down (idle {int(idle)} min, {why}) [dry run]")
                continue
            say(f"{key} shut down (idle {int(idle)} min, {why})")
            (stop or shut_down)(key)
            state.pop(key, None)
            stopped.append(key)
    state["_checked"] = now
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_file.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(state))
        tmp.replace(state_file)
    except OSError:
        pass
    return stopped


def shut_down(key: str) -> None:
    if key.startswith("sim:"):
        run([str(SIMCTL), "shutdown", key[4:]], timeout=60)
    else:
        run([str(ADB), "-s", key, "emu", "kill"], timeout=30)


def main() -> int:
    if sys.platform != "darwin" or PAUSE.exists():
        return 0
    check(emus=emulators() if ADB.exists() else [], sims=simulators() if SIMCTL.exists() else [])
    return 0


if __name__ == "__main__":
    sys.exit(main())
