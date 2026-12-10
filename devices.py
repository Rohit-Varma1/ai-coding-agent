"""All of Rohit's devices in one list (2026-11-20).

He kept pasting addresses into chats ("oppo is 100.64.0.11:39669", the watch relay on four days in a week), and jobs
were told only about the Pixel. ai now remembers every device it has seen over adb: its name (his, or the model),
what it is (phone, tablet, watch), its last address and when it was last online. A device job is told the whole list;
the page's Devices sheet shows it, renames a device, and connects one that dropped off.

runs/device-list.json: {serial: {"name", "model", "kind", "hw", "addr", "seen", "first"}}. `serial` is what adb calls it
(an ip:port for a wireless device); `hw` is its ro.serialno, the same across addresses, so a device that comes back on
a new port is the same entry (renamed to its new serial).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

CONNECT_EVERY = 600  # s between tries to reconnect a wireless device that dropped off
_LOCK = threading.Lock()
_TRIED: dict = {}


def _adb() -> str:
    return os.environ.get("AI_REAL_ADB") or "adb"


def _run(args: list[str], timeout: float = 6.0) -> str:
    try:
        return subprocess.run([_adb(), *args], capture_output=True, text=True, timeout=timeout).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def store(runs: Path) -> Path:
    return runs / "device-list.json"  # not devices.json: that is the phone ledger (peers.ledger_file)


def known(runs: Path) -> dict:
    try:
        d = json.loads(store(runs).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return seed(runs)


# what his chats told earlier jobs (AGENTS.md's watch notes, "oppo is 100.64.0.11:…"): a first name for these
FIRST_NAMES = {"100.64.0.10:5556": ("Pixel Watch 3 (via the phone's relay)", "watch"),
               "100.64.0.11": ("Oppo", "phone")}


def seed(runs: Path) -> dict:
    """The first time: every real device the phone ledger saw a job install on (peers.ledger_file), so a device that
    is off today is still on the list. Shell variables and test serials in the ledger are left out."""
    try:
        led = json.loads((runs / "devices.json").read_text())
    except (OSError, ValueError):
        return {}
    out = {}
    for serial, e in (led.items() if isinstance(led, dict) else []):
        if not isinstance(e, dict) or not re.match(r"^([\d.]+:\d+|[A-Za-z0-9]{8,})$", serial) or serial == "FAKE":
            continue
        name, kind = FIRST_NAMES.get(serial) or FIRST_NAMES.get(serial.split(":")[0]) or ("", "phone")
        out[serial] = {"name": name, "kind": kind, "model": "", "hw": "", "first": e.get("at"), "seen": e.get("at"),
                       "addr": serial if ":" in serial else ""}
    return out


def _save(runs: Path, data: dict) -> None:
    import safefile
    safefile.write_atomic(store(runs), json.dumps(data, indent=1))


def connected(text: str | None = None) -> dict:
    """adb devices -l: {serial: {"state", "model", "product"}} for what is attached now."""
    text = _run(["devices", "-l"]) if text is None else text
    out = {}
    for line in text.splitlines()[1:]:
        bits = line.split()
        if len(bits) < 2:
            continue
        info = dict(b.split(":", 1) for b in bits[2:] if ":" in b)
        out[bits[0]] = {"state": bits[1], "model": info.get("model", "").replace("_", " "),
                        "product": info.get("product", "")}
    return out


def _kind(serial: str) -> str:
    if serial.startswith("emulator-"):
        return "emulator"
    ch = _run(["-s", serial, "shell", "getprop ro.build.characteristics"], 4).strip()
    return "watch" if "watch" in ch else "tablet" if "tablet" in ch else "phone"


def _hw(serial: str) -> str:
    return _run(["-s", serial, "shell", "getprop ro.serialno"], 4).strip()


def refresh(runs: Path, phone: str = "", now: float | None = None, attached: dict | None = None,
            probe=None) -> list[dict]:
    """The list as it is now: every device ever seen, online ones first. New devices are asked their kind and hardware
    serial once. probe(serial) -> (kind, hw) stands in for adb in tests."""
    now = now or time.time()
    attached = connected() if attached is None else attached
    probe = probe or (lambda s: (_kind(s), _hw(s)))
    with _LOCK:
        data = known(runs)
        changed = False
        for serial, a in attached.items():
            if a["state"] != "device":
                continue
            e = data.get(serial)
            if e is None or not e.get("hw"):  # new, or seeded from the ledger: ask it what it is, once
                kind, hw = probe(serial)
                # the same device under another serial: moved to this one, unless that serial is online too (one
                # device reached two ways, e.g. the watch's relay and its own address): then both are kept, each
                # with its hardware serial, so neither is probed again (they swapped places on every refresh before)
                old = next((k for k, v in data.items() if hw and k != serial and v.get("hw") == hw
                            and (attached.get(k) or {}).get("state") != "device"), None)
                if not old:  # an older entry at the same address with another port (wireless debugging moved), never
                    # probed: its name carries over (the named "Oppo" stayed behind at an old port, 2026-11-21)
                    host = serial.rsplit(":", 1)[0] if re.match(r"^[\d.]+:\d+$", serial) else ""
                    old = next((k for k, v in data.items() if host and k != serial and not v.get("hw")
                                and k.rsplit(":", 1)[0] == host and v.get("kind", kind) == kind  # the watch relay shares the phone's address
                                and (attached.get(k) or {}).get("state") != "device"), None)
                if old:
                    moved = data.pop(old)
                    e = {**(e or {}), **moved, "name": moved.get("name") or (e or {}).get("name", "")}
                e = e or {"first": now, "name": ""}
                e.update(kind=kind, hw=hw)
                changed = True
            e.update(model=a["model"] or e.get("model", ""), seen=now,
                     addr=serial if re.match(r"^[\d.]+:\d+$", serial) else e.get("addr", ""))
            data[serial] = e
        if changed or attached:
            _save(runs, data)
    out = []
    for serial, e in data.items():
        on = (attached.get(serial) or {}).get("state") == "device"
        out.append({"serial": serial, "name": e.get("name") or e.get("model") or serial, "own_name": bool(e.get("name")),
                    "model": e.get("model", ""), "kind": e.get("kind", "phone"), "addr": e.get("addr", ""),
                    "online": on, "seen": e.get("seen"), "default": serial == phone,
                    "state": (attached.get(serial) or {}).get("state", "offline")})
    out.sort(key=lambda d: (not d["online"], not d["default"], d["kind"] != "phone", d["name"].lower()))
    return out


def rename(runs: Path, serial: str, name: str) -> bool:
    name = " ".join(str(name or "").split())[:40]
    with _LOCK:
        data = known(runs)
        if serial not in data:
            return False
        data[serial]["name"] = name
        _save(runs, data)
    return True


def connect(serial: str) -> str:
    """adb connect for a wireless device (its last ip:port); what adb said."""
    if not re.match(r"^[\d.]+:\d+$", serial):
        return "Only a wireless device (an ip:port) can be connected from here."
    out = _run(["connect", serial], 10).strip()
    return out or "adb didn't answer."


def reconnect_dropped(runs: Path, now: float | None = None) -> list[str]:
    """In the background: try once per CONNECT_EVERY to bring back wireless devices seen in the last week that
    dropped off (the watch relay after a Wi-Fi blip). Never more than one try per device per window."""
    now = now or time.time()
    attached = connected()
    tried = []
    for serial, e in known(runs).items():
        if serial in attached or not e.get("addr") or now - float(e.get("seen") or 0) > 7 * 86400:
            continue
        if now - _TRIED.get(serial, 0) < CONNECT_EVERY:
            continue
        _TRIED[serial] = now
        connect(serial)
        tried.append(serial)
    return tried


def _ago(ts: float | None, now: float) -> str:
    if not ts:
        return "never"
    s = now - ts
    return "just now" if s < 120 else f"{int(s // 60)} min ago" if s < 3600 else f"{int(s // 3600)} h ago" \
        if s < 86400 else f"{int(s // 86400)} d ago"


def job_note(runs: Path, phone: str, name: str = "Rohit", now: float | None = None, listed: list[dict] | None = None) -> str:
    """What a device job is told: every device, online or not, with its serial for adb -s."""
    now = now or time.time()
    listed = refresh(runs, phone) if listed is None else listed
    if not listed:
        return ""
    lines = []
    for d in listed:  # an offline device not seen for 3 days is left out of the note (the Devices sheet still lists it)
        if not d["online"] and not d["default"] and now - float(d.get("seen") or 0) > 3 * 86400:
            continue
        what = f"{d['name']}" + (f" ({d['model']})" if d["own_name"] and d["model"] else "")
        tag = f"{d['kind']}" + (", his default" if d["default"] else "")
        state = "online" if d["online"] else f"offline, last seen {_ago(d['seen'], now)}"
        lines.append(f"- {what}: {tag}, adb -s {d['serial']}, {state}")
    on = [d for d in listed if d["online"]]
    tail = ("Name the device in every adb call (adb -s …). Use the default unless the task needs another; any online "
            "device may be used.")
    if not on:
        tail = f"None is online right now: say so if the job needs one, rather than waiting."
    return f"{name}'s devices (ai's devices list):\n" + "\n".join(lines) + "\n" + tail
