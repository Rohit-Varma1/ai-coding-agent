#!/usr/bin/env python3
"""Debug builds left on Rohit's devices (2026-12-03).

Rohit's rule: when an agent finishes its task, on any project, his devices (Pixel, Pixel Watch 3, any tablet) are back
on release builds, compiled. The one exception is an overnight or long test that needs a debug build, and then
something must remind him it is still there. The Alarmy watch app ran a debug build from Nov 2 to Dec 3 because of a
"for now" line in a project's notes; nothing ever said so again.

A "debug build" here is an installed app whose package flags carry both DEBUGGABLE and HAS_CODE. DEBUGGABLE is what
matters: Android keeps a debuggable app's code uncompiled (JIT only, dexopt status "verify" even after a forced
compile, checked on his Pixel 2026-12-03), which is what made those apps slow. HAS_CODE leaves out the Watch Face Format
faces (Snappy's 55 faces are debuggable but carry no code). Several of his projects publish `app-debug.apk` built with
`isDebuggable = false` (Gesture Control, Audio Steps, Effects Wallpaper): those count as release builds, rightly.

One file, plain Python 3.9 (the Mac's /usr/bin/python3 runs it from launchd), used these ways:

  debug_builds.py check [--json] [--package P ...]   list debug builds on every connected device (exit 1 if any is
                                                       not covered by an exception still running)
  debug_builds.py keep DEVICE PACKAGE --until WHEN --why TEXT
                                                       record an exception: a debug build kept on purpose (≤ 7 days)
  debug_builds.py unkeep DEVICE PACKAGE                drop an exception
  debug_builds.py list                                 the recorded exceptions
  debug_builds.py remind                               the daily reminder: a notification on his Pixel listing every
                                                       debug build still on a device, kept on purpose or not, and a
                                                       device it couldn't reach with what that device had last time
  debug_builds.py stop-hook                            Claude Code's Stop hook: an install the chat made is looked up
                                                       once on the device it went to; a debug build (or an uncompiled
                                                       one) there sends the chat back once

An install is "open" until it has been looked up on the device it went to (a device not connected keeps it open, up to
OPEN_DAYS); once looked up it's done, nudged or not, so a chat is never blamed later for a build another chat put on.
ai (agent.py, codex_agent.py) does the Stop hook's work itself before a job ends, for ChatGPT and Gemini leads too: its
Claude runs load only project settings, so the hook in ~/.claude/settings.json never reaches them. A job that ends on a
card or a pause leaves its installs pending for the chat's next clean end (pending_add / pending_take).

State lives in ~/.config/debug-builds/ (DEBUG_BUILDS_HOME moves it, for tests): exceptions.json, last-scan.json (what
each device had at its last check, so an unreachable watch is still named), hook-state/, ai-pending/, remind.log.
Emulators are never checked: the rule is about his own devices. Every adb call has its own time limit (macOS has no
`timeout`; the watch relay can hang) inside one overall deadline, and devices are read side by side.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextvars
import datetime as dt
import fcntl
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

MAX_KEEP_DAYS = 7  # an exception longer than a week is a "for now" by another name
OPEN_DAYS = 7  # an install whose device never came back is let go after this
TAG = "debug-builds"  # the phone notification's tag: a new reminder replaces the last
HOOK_SCAN_CAP = 64 * 1024 * 1024  # bytes of a transcript the Stop hook reads on its first look (then only what's new)
HOOK_DEADLINE = 60.0  # seconds for all of the Stop hook's (and ai's) device lookups together
WAIT_LIMIT = 2 * 3600  # a background install with no word of its end after this (stopped, say) is looked up anyway
BACKGROUND_RE = re.compile(r"\s*Command (?:running in background|was moved to the background|did not complete within "
                           r".*?moved to the background|was manually backgrounded)", re.S)
PHONE = "100.64.0.10:5555"  # his Pixel over Tailscale (AndroidStudioProjects/AGENTS.md)
PHONE_HW = "0000ZPIXEL0001"  # its hardware serial (ro.serialno), whatever address adb uses
PENDING_CAP = 200


# ---------------------------------------------------------------------------------------------------------------------
# where things are, and adb with a time limit

def home() -> Path:
    return Path(os.environ.get("DEBUG_BUILDS_HOME") or Path.home() / ".config" / "debug-builds")


def exceptions_file() -> Path:
    return home() / "exceptions.json"


def ai_runs() -> Path:
    return Path.home() / ".config" / "claude-agent" / "runs"


def adb_path() -> str:
    """adb itself: ai's jobs see a shim first on PATH (AI_REAL_ADB names the real one); launchd has no SDK on PATH."""
    for cand in (os.environ.get("AI_REAL_ADB"), shutil.which("adb"),
                 str(Path.home() / "Library/Android/sdk/platform-tools/adb")):
        if cand and os.path.exists(cand):
            return cand
    return "adb"


_DEADLINE = contextvars.ContextVar("debug_builds_deadline", default=None)  # each caller's own (ai's job process
# can run a step's pinning and a job-end check side by side); copied into the worker threads it starts (_pmap)


def set_deadline(seconds: float | None, token: object = None) -> object:
    """Start (seconds; never later than a deadline already running) or end (None, with the token start gave) this
    caller's deadline."""
    if seconds is None:
        if token is not None:
            try:
                _DEADLINE.reset(token)
            except (ValueError, RuntimeError):
                _DEADLINE.set(None)
        return None
    at = time.time() + seconds
    cur = _DEADLINE.get()
    return _DEADLINE.set(min(at, cur) if cur else at)


def _left(timeout: float) -> float:
    at = _DEADLINE.get()
    return timeout if at is None else min(timeout, at - time.time())


def _pmap(fn, items: list) -> list:
    """fn over items side by side, each in a copy of the caller's context (its deadline goes with it)."""
    if not items:
        return []
    with cf.ThreadPoolExecutor(max_workers=len(items)) as ex:
        futs = [ex.submit(contextvars.copy_context().run, fn, x) for x in items]
        return [f.result() for f in futs]


def run_adb(args: list, timeout: float = 15.0) -> tuple:
    """(ok, stdout). Its own time limit on every call, inside the run's deadline: a hung device never hangs the
    caller."""
    t = _left(timeout)
    if t <= 0.5:
        return False, ""
    try:
        p = subprocess.run([adb_path(), *args], capture_output=True, text=True, timeout=t, stdin=subprocess.DEVNULL)
        return p.returncode == 0, p.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    os.replace(tmp, path)


def _locked(fn):
    home().mkdir(parents=True, exist_ok=True)
    with open(home() / ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        return fn()


# ---------------------------------------------------------------------------------------------------------------------
# devices

def _fake() -> dict | None:
    """DEBUG_BUILDS_FAKE: a JSON file standing in for his devices, for ai's real-run tests (a test job must never
    install on or read his phone): {"devices": [{"id", "hw", "label", "kind"}], "scans": {hw: {"debug": [...],
    "uncompiled": [...], "ok": bool}}}."""
    f = os.environ.get("DEBUG_BUILDS_FAKE")
    if not f:
        return None
    got = _json(Path(f), None)
    return got if isinstance(got, dict) else {"devices": [], "scans": {}}


def known_devices() -> dict:
    """ai's device list: {hw: {"name", "model", "kind", "addrs": [...]}} for every non-emulator it has seen."""
    data = _json(ai_runs() / "device-list.json", {})
    out = {}
    for ident, v in (data.items() if isinstance(data, dict) else []):
        if not isinstance(v, dict) or not v.get("hw") or v.get("kind") == "emulator":
            continue
        e = out.setdefault(v["hw"], {"name": "", "model": v.get("model") or "", "kind": v.get("kind") or "",
                                     "addrs": []})
        e["name"] = e["name"] or v.get("name") or ""
        for a in (v.get("addr"), ident):
            if a and a not in e["addrs"] and a != v["hw"]:
                e["addrs"].append(a)
    return out


def away_ids() -> set:
    """Inside an ai job: the devices he's away with (runs/away-devices, bin/adb refuses them): never read them."""
    if not os.environ.get("AI_REAL_ADB"):
        return set()
    try:
        return {s.strip() for s in (ai_runs() / "away-devices").read_text().splitlines() if s.strip()}
    except OSError:
        return set()


def parse_devices(text: str) -> list:
    """adb ids that are online ("device"), emulators by name left out."""
    out = []
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device" and not parts[0].startswith("emulator-"):
            out.append(parts[0])
    return out


def is_emulator_id(ident: str) -> bool:
    """emulator-NNNN only (and adb -e): a loopback address (127.0.0.1:PORT) is often the watch through `adb forward`,
    so whether one is an emulator is read from the device itself (devices())."""
    return bool(re.match(r"emulator-(\d+|\?)$", ident or ""))


EMULATOR_IDS: set = set()  # loopback or network ids devices() found to be emulators (their installs never count)
PROPS = ("getprop ro.serialno; getprop ro.product.model; getprop ro.kernel.qemu; getprop ro.boot.qemu; "
         "getprop ro.hardware; getprop ro.build.characteristics")


def _kind(model: str, chars: str) -> str:
    if "watch" in chars or "watch" in model.lower():
        return "watch"
    if "tablet" in chars:
        return "tablet"
    return "phone"


def mdns_serial(ident: str) -> str:
    m = re.match(r"adb-([A-Za-z0-9]+)-", ident or "")
    return m.group(1) if m else ""


def devices() -> list:
    """[{"id", "ids", "hw", "label", "model", "kind", "unreachable"?}] for each of his connected devices, once each:
    the watch can be listed up to three times (USB, the phone's relay, mDNS); the steadier id wins and all are kept in
    "ids". A device that adb lists but that doesn't answer is kept, marked unreachable, so it is named "not checked"
    rather than dropped."""
    fake = _fake()
    if fake is not None:
        return [{"ids": [d["id"]], "kind": "phone", "model": d.get("label", ""), **d} for d in fake.get("devices") or []]
    ok, text = run_adb(["devices"], timeout=10)
    away = away_ids()
    idents = [i for i in parse_devices(text) if i not in away]
    known = known_devices()
    by_addr = {a: hw for hw, k in known.items() for a in k["addrs"]}

    def props(ident):
        return ident, run_adb(["-s", ident, "shell", PROPS], timeout=8)
    found = {}
    results = _pmap(props, idents)
    for ident, (ok, out) in results:
        lines = [s.strip() for s in (out.splitlines() + [""] * 6)[:6]]
        hw, model, qemu1, qemu2, hardware, chars = lines
        if ok and (qemu1 == "1" or qemu2 == "1" or hardware in ("ranchu", "goldfish")):
            EMULATOR_IDS.add(ident)
            continue  # an emulator that isn't named emulator-NNNN
        if not ok:
            hw = by_addr.get(ident) or mdns_serial(ident) or ident
            k = known.get(hw) or {}
            dev = {"id": ident, "hw": hw, "label": k.get("model") or ident, "model": k.get("model") or "",
                   "kind": k.get("kind") or "phone", "unreachable": True}
        else:
            hw = hw or by_addr.get(ident) or mdns_serial(ident) or ident  # (an empty ro.serialno is still scanned)
            k = known.get(hw) or {}
            name = k.get("name") or ""
            if "(" in name:  # "Pixel Watch 3 (via the phone's relay)": how ai reaches it, not what it is
                name = ""
            dev = {"id": ident, "hw": hw, "label": name or model or ident, "model": model, "kind": _kind(model, chars)}
        prev = found.get(hw)
        if prev is None:
            dev["ids"] = [ident]
            found[hw] = dev
        else:
            prev["ids"].append(ident)
            better = (prev.get("unreachable") and not dev.get("unreachable")) or \
                     ("._tcp" in prev["id"] and "._tcp" not in ident and not dev.get("unreachable"))
            if better:
                dev["ids"] = prev["ids"]
                found[hw] = dev
    return list(found.values())


def target_hw(target: str, devs: list | None = None) -> str:
    """The hardware serial an install's `-s` target names, whichever of a device's addresses it used: a connected
    device's ids, the mDNS name's serial, ai's device list. "" when it can't tell."""
    if not target:
        return ""
    for d in devs or []:
        if target in (d.get("ids") or [d["id"]]) or target == d["hw"]:
            return d["hw"]
    s = mdns_serial(target)
    if s:
        return s
    for hw, k in known_devices().items():
        if target in k["addrs"] or target == hw:
            return hw
    return ""


def connect_known(hws: set, timeout: float = 8.0) -> list:
    """`adb connect` the Tailscale addresses of these devices (and his Pixel), for the daily reminder: after the Mac
    restarts, adb lists no wireless device until something connects it. Never restarts the adb server."""
    known = known_devices()
    addrs = [PHONE] + [a for hw in sorted(hws) for a in (known.get(hw) or {}).get("addrs", [])
                       if re.fullmatch(r"100\.[\d.]+:\d+", a)]
    ok, text = run_adb(["devices"], timeout=10)
    online = set(parse_devices(text))
    tried = []
    for a in dict.fromkeys(addrs):
        if a not in online:
            run_adb(["connect", a], timeout=timeout)
            tried.append(a)
    return tried


# ---------------------------------------------------------------------------------------------------------------------
# what is installed

PKG_RE = re.compile(r"^\s*Package \[([^\]]+)\]", re.M)


def parse_packages(dump: str) -> dict:
    """`dumpsys package packages` (or `dumpsys package <name>`) → {package: {"version", "debuggable", "code",
    "system"}}."""
    out = {}
    starts = [(m.start(), m.group(1)) for m in PKG_RE.finditer(dump or "")]
    for i, (pos, name) in enumerate(starts):
        block = dump[pos:starts[i + 1][0] if i + 1 < len(starts) else len(dump)]
        flags = re.search(r"pkgFlags=\[([^\]]*)\]", block)
        f = set((flags.group(1) if flags else "").split())
        ver = re.search(r"versionName=(\S+)", block)
        ver = ver if ver and ver.group(1) != "null" else None
        if name not in out:  # a package's first block is the installed one (a hidden system copy can follow)
            out[name] = {"version": ver.group(1) if ver else "-", "debuggable": "DEBUGGABLE" in f,
                         "code": "HAS_CODE" in f, "system": "SYSTEM" in f}
    return out


DEX_RE = re.compile(r"^\s*\[([A-Za-z0-9_.]+)\]\s*$")


def parse_dexopt(dump: str) -> dict:
    """`dumpsys package dexopt` → {package: status of its base.apk, e.g. "speed", "verify", "run-from-apk"}."""
    out, cur = {}, None
    for line in (dump or "").splitlines():
        m = DEX_RE.match(line)
        if m:
            cur = m.group(1)
            continue
        s = re.search(r"\[status=([^\]]+)\]", line)
        if s and cur and cur not in out:
            out[cur] = s.group(1)
    return out


COMPILED = ("speed", "speed-profile", "everything", "everything-profile")
OWN_PREFIXES = ("com.rohitvarma.", "com.rohit.")  # his own apps: an uncompiled one is worth a line
MARK = "@@debug-builds@@"


def scan_device(dev: dict, only: set | None = None) -> dict:
    """{"device", "id", "hw", "debug": [{"package", "version"}], "uncompiled": [...], "looked": set, "ok"}. `only`:
    just these packages (the Stop hook and ai), each looked up by itself, which is quicker than the whole list."""
    res = {"device": dev["label"], "id": dev["id"], "hw": dev["hw"], "debug": [], "uncompiled": [], "ok": True,
           "looked": set(only or ())}
    fake = _fake()
    if fake is not None:
        got = (fake.get("scans") or {}).get(dev["hw"]) or {}
        keep_it = (lambda b: b["package"] in only) if only is not None else (lambda b: True)
        res["debug"] = [b for b in got.get("debug") or [] if keep_it(b)]
        res["uncompiled"] = [u for u in got.get("uncompiled") or [] if keep_it(u)]
        res["ok"] = got.get("ok", True)
        return res
    if dev.get("unreachable"):
        res["ok"] = False
        return res
    if only is not None:
        if not only:
            return res
        # each package by itself, between markers: its own dump carries its dexopt state ("Dexopt state:")
        script = "; ".join(f"echo {MARK}{p}; dumpsys package {shlex.quote(p)}" for p in sorted(only))
        ok, dump = run_adb(["-s", dev["id"], "shell", script], timeout=30)
        pkgs, dex = {}, {}
        for part in dump.split(MARK)[1:]:
            name, _, body = part.partition("\n")
            name = name.strip()
            if name not in only:
                continue
            got = parse_packages(body).get(name)
            if got:
                pkgs[name] = got
                if "Dexopt state:" in body:
                    s = re.search(r"\[status=([^\]]+)\]", body.split("Dexopt state:", 1)[1])
                    if s:
                        dex[name] = s.group(1)
        if not ok or MARK not in dump:
            res["ok"] = False
            return res
    else:
        ok, dump = run_adb(["-s", dev["id"], "shell", "dumpsys package packages"], timeout=45)
        if not ok or not dump.strip():
            res["ok"] = False
            return res  # (not the dexopt dump too: a hung device costs one time limit, not two)
        pkgs = parse_packages(dump)
        ok2, dexdump = run_adb(["-s", dev["id"], "shell", "dumpsys package dexopt"], timeout=45)
        dex = parse_dexopt(dexdump)
    for name, info in sorted(pkgs.items()):
        if info["system"] or not info["code"]:
            continue
        if info["debuggable"]:
            res["debug"].append({"package": name, "version": info["version"]})
        elif (only is not None or name.startswith(OWN_PREFIXES)) and dex.get(name) and dex[name] not in COMPILED:
            res["uncompiled"].append({"package": name, "version": info["version"], "status": dex[name]})
    return res


# ---------------------------------------------------------------------------------------------------------------------
# exceptions: a debug build kept on purpose, until a time

def load_exceptions() -> list:
    data = _json(exceptions_file(), [])
    return [e for e in data if isinstance(e, dict) and e.get("package") and e.get("hw")] if isinstance(data, list) else []


def parse_until(text: str, now: float | None = None) -> float:
    """"+8h", "+2d", "+90m", "2026-12-04 09:00", "2026-12-04T09:00" (local time) → epoch seconds."""
    now = time.time() if now is None else now
    t = (text or "").strip()
    m = re.fullmatch(r"\+(\d+(?:\.\d+)?)\s*([mhd])", t)
    if m:
        return now + float(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(t, fmt).timestamp()
        except ValueError:
            pass
    raise ValueError(f"can't read the time {text!r}: use +8h, +2d or 2026-12-04 09:00")


def when(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M")


def pick_device(word: str, devs: list) -> dict:
    """A device by its adb id, hardware serial, its kind ("phone"/"pixel", "watch", "tablet"), or a word of its model
    or name."""
    w = (word or "").strip().lower()
    exact = [d for d in devs if w in [i.lower() for i in d.get("ids") or [d["id"]]] + [d["hw"].lower()]]
    if exact:
        return exact[0]
    kind = {"phone": "phone", "pixel": "phone", "watch": "watch", "tablet": "tablet"}.get(w)
    cands = [d for d in devs if d.get("kind") == kind] if kind else \
        [d for d in devs if w and (w in (d.get("model") or "").lower() or w in d["label"].lower())]
    if kind == "phone" and len(cands) > 1:
        cands = [d for d in cands if d["hw"] == PHONE_HW] or cands  # "phone" is his Pixel when others are on too
    if len(cands) == 1:
        return cands[0]
    listing = ", ".join(f"{d['label']} ({d['id']})" for d in (cands or devs))
    if not cands:
        raise ValueError(f"no connected device matches {word!r}: {listing or 'none connected'}")
    raise ValueError(f"{word!r} matches more than one device, use its adb id: {listing}")


def keep(word: str, package: str, until: str, why: str, devs: list | None = None, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if not (why or "").strip():
        raise ValueError("say why the debug build stays (--why)")
    end = parse_until(until, now)
    if end <= now:
        raise ValueError("the end time has already passed")
    if end - now > MAX_KEEP_DAYS * 86400:
        raise ValueError(f"an exception lasts {MAX_KEEP_DAYS} days at most: a longer one is a 'for now' nobody revisits")
    dev = pick_device(word, devices() if devs is None else devs)
    item = {"hw": dev["hw"], "device": dev["label"], "package": package, "why": why.strip(), "until": end,
            "added": now, "by": os.environ.get("AI_PROJECT") or os.path.basename(os.getcwd())}

    def put():
        items = [e for e in load_exceptions() if not (e["hw"] == dev["hw"] and e["package"] == package)]
        _write_json(exceptions_file(), items + [item])
    _locked(put)
    return item


def unkeep(word: str, package: str, devs: list | None = None) -> bool:
    devs = devices() if devs is None else devs
    try:
        hw = pick_device(word, devs)["hw"]
    except ValueError:
        hw = word  # a device that is offline: its hardware serial still works
    gone = {"n": 0}

    def drop():
        items = load_exceptions()
        left = [e for e in items if not (e["hw"] == hw and e["package"] == package)]
        gone["n"] = len(items) - len(left)
        _write_json(exceptions_file(), left)
    _locked(drop)
    return gone["n"] > 0


def exception_for(hw: str, package: str, items: list) -> dict | None:
    for e in items:
        if e["hw"] == hw and e["package"] == package:
            return e
    return None


# ---------------------------------------------------------------------------------------------------------------------
# the check

def _remember(scans: list, devs: list, only: set | None, now: float) -> None:
    """last-scan.json: what each device had at its last check. A whole check replaces a device's list; a check of a few
    packages (the Stop hook, ai) adds the debug ones it found and drops the ones now released, so a build left after
    the last whole check is still named when the device is away at reminder time."""
    if os.environ.get("DEBUG_BUILDS_FAKE"):
        return

    def merge():
        last = _json(home() / "last-scan.json", {})
        last = last if isinstance(last, dict) else {}
        for d, res in zip(devs, scans):
            if not res["ok"]:
                continue
            found = [b["package"] for b in res["debug"]]
            if only is None:
                last[d["hw"]] = {"at": now, "label": d["label"], "debug": found}
            else:
                prev = last.get(d["hw"]) or {"debug": []}
                kept = [p for p in prev.get("debug") or [] if p not in res["looked"]]
                prev["debug"] = sorted(set(kept) | set(found))
                prev["at"], prev["label"] = now, d["label"]
                last[d["hw"]] = prev
        _write_json(home() / "last-scan.json", last)
    try:
        _locked(merge)
    except OSError:
        pass


def check(only: set | None = None, devs: list | None = None, now: float | None = None, wanted=None) -> dict:
    """{"devices": [scans], "left": [debug builds not covered], "kept": [covered by a running exception], "expired":
    [its exception ended], "uncompiled": [...], "unchecked": [labels]}. `wanted(dev, package)`: whether that package
    counts on that device (the Stop hook and ai: only the device an install went to)."""
    now = time.time() if now is None else now
    devs = devices() if devs is None else devs
    excs = load_exceptions()
    out = {"devices": [], "left": [], "kept": [], "expired": [], "uncompiled": [], "unchecked": []}
    scan_set = [d for d in devs if only is None or wanted is None or any(wanted(d, p) for p in only)]

    def one(d):
        mine = only if (only is None or wanted is None) else {p for p in only if wanted(d, p)}
        return scan_device(d, mine)
    scans = _pmap(one, scan_set)
    _remember(scans, scan_set, only, now)
    for d, res in zip(scan_set, scans):
        out["devices"].append(res)
        if not res["ok"]:
            out["unchecked"].append(d["label"])
            continue
        for b in res["debug"]:
            item = {"device": d["label"], "id": d["id"], "hw": d["hw"], **b}
            e = exception_for(d["hw"], b["package"], excs)
            if e and e.get("until", 0) > now:
                out["kept"].append({**item, "until": e["until"], "why": e.get("why", "")})
            elif e:
                out["expired"].append({**item, "until": e["until"], "why": e.get("why", "")})
            else:
                out["left"].append(item)
        for u in res["uncompiled"]:
            out["uncompiled"].append({"device": d["label"], "id": d["id"], "hw": d["hw"], **u})
    return out


def report_lines(res: dict) -> list:
    lines = []
    for b in res["left"]:
        lines.append(f"DEBUG  {b['device']} ({b['id']}): {b['package']} {b['version']}")
    for b in res["expired"]:
        lines.append(f"DEBUG  {b['device']} ({b['id']}): {b['package']} {b['version']}: its exception ended "
                     f"{when(b['until'])} ({b['why']})")
    for b in res["kept"]:
        lines.append(f"kept   {b['device']} ({b['id']}): {b['package']} {b['version']}: until {when(b['until'])} "
                     f"({b['why']})")
    for u in res["uncompiled"]:
        lines.append(f"not compiled  {u['device']} ({u['id']}): {u['package']} {u['version']} (status {u['status']}): "
                     f"adb -s {u['id']} shell cmd package compile -m speed -f {u['package']}")
    for label in res["unchecked"]:
        lines.append(f"NOT CHECKED  {label}: it didn't answer in time")
    for a in res.get("away") or []:
        lines.append(f"NOT CHECKED  {a['label']}: {a.get('status') or 'not connected'}; " + away_words(a))
    return lines


def short_name(package: str) -> str:
    return package.replace("com.rohitvarma.", "").replace("com.rohit.", "")


# ---------------------------------------------------------------------------------------------------------------------
# the daily reminder

def away_devices(res: dict, now: float | None = None) -> list:
    """Devices not connected now that had debug builds at their last check, or carry an exception: named with what
    they had, so a watch that's off the network at reminder time isn't forgotten (the Alarmy case). A device that's
    connected but didn't answer is "unchecked", not here."""
    now = time.time() if now is None else now
    listed = {r["hw"] for r in res["devices"] if r["ok"]}
    silent = {r["hw"] for r in res["devices"] if not r["ok"]}
    last = _json(home() / "last-scan.json", {})
    excs = load_exceptions()
    known = known_devices()
    out = []
    hws = {hw for hw, v in last.items() if isinstance(v, dict) and v.get("debug")} | {e["hw"] for e in excs}
    for hw in sorted(hws - listed):
        v = last.get(hw) or {}
        mine = [e for e in excs if e["hw"] == hw]
        label = v.get("label") or (mine[0]["device"] if mine else "") or (known.get(hw) or {}).get("model") or hw
        out.append({"hw": hw, "label": label, "at": v.get("at"), "debug": v.get("debug") or [],
                    "status": "didn't answer" if hw in silent else "not connected",
                    "exceptions": [{**e, "ended": e.get("until", 0) <= now} for e in mine]})
    return out


def away_words(a: dict) -> str:
    bits = []
    if a["debug"]:
        bits.append(f"at its last check ({when(a['at']) if a.get('at') else '?'}) it had "
                    + ", ".join(short_name(p) for p in a["debug"]))
    for e in a["exceptions"]:
        bits.append(f"{short_name(e['package'])} kept {'until (ENDED) ' if e['ended'] else 'until '}{when(e['until'])}")
    return "; ".join(bits) or "nothing known"


def reminder_text(res: dict) -> tuple:
    """(title, lines) for the phone, or ("", []) when nothing is left. Kept-on-purpose builds are listed too: the
    point is that a debug build on a device is never forgotten."""
    by_dev = {}
    for b in res["left"] + res["expired"]:
        by_dev.setdefault(b["device"], []).append(short_name(b["package"]) + (" (exception ended)" if b in res["expired"]
                                                                             else ""))
    lines = [f"{dev}: {', '.join(names)}" for dev, names in by_dev.items()]
    for b in res["kept"]:
        lines.append(f"{b['device']}: {short_name(b['package'])} kept until {when(b['until'])} ({b['why'][:60]})")
    for a in res.get("away") or []:
        lines.append(f"{a['label']} ({a.get('status') or 'not connected'}): {away_words(a)}")
    n = len(res["left"]) + len(res["expired"]) + len(res["kept"])
    if not n and not res.get("away"):
        return "", []
    title = (f"{n} debug build{'s' if n != 1 else ''} still on your devices" if n
             else "Debug builds may still be on a device not connected")
    return title, lines


def post_on_phone(ident: str, title: str, lines: list) -> bool:
    body = "; ".join(lines)
    cmd = ["cmd", "notification", "post", "-S", "bigtext", "-t", title, TAG, body]
    ok, out = run_adb(["-s", ident, "shell", " ".join(shlex.quote(c) for c in cmd)], timeout=15)
    return ok


def post_on_mac(title: str, lines: list) -> bool:
    script = f"display notification {json.dumps('; '.join(lines)[:240])} with title {json.dumps(title)}"
    try:
        return subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def remind(devs: list | None = None, now: float | None = None, connect: bool = True) -> dict:
    if devs is None and connect and _fake() is None:
        last = _json(home() / "last-scan.json", {})
        connect_known({hw for hw, v in last.items() if isinstance(v, dict) and v.get("debug")}
                      | {e["hw"] for e in load_exceptions()})
    devs = devices() if devs is None else devs
    res = check(devs=devs, now=now)
    res["away"] = away_devices(res, now)
    title, lines = reminder_text(res)
    named = {a["hw"] for a in res["away"]}
    silent = [d["device"] for d in res["devices"] if not d["ok"] and d["hw"] not in named]  # (one with builds
    # known is named above, with them)
    if silent:
        lines.append("didn't answer: " + ", ".join(silent))
    if res["unchecked"]:
        title = title or "Debug-build check couldn't reach a device"
    # only his Pixel: the other phones ai has seen (a Samsung, an Oppo) aren't where he reads
    phone = next((d for d in devs if (d["hw"] == PHONE_HW or d["id"] == PHONE) and not d.get("unreachable")), None)
    if phone is None:
        lines.append("your Pixel wasn't reachable, so this came to the Mac")
        title = title or "Couldn't reach your Pixel to check for debug builds"
    sent = ""
    if title:
        if phone is not None and post_on_phone(phone["id"], title, lines):
            sent = "phone"
        elif post_on_mac(title, lines):
            sent = "mac"
    log = home() / "remind.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as fh:
        fh.write(f"{dt.datetime.now().isoformat(timespec='seconds')} sent={sent or 'nothing'} "
                 f"left={len(res['left'])} expired={len(res['expired'])} kept={len(res['kept'])} "
                 f"away={','.join(a['label'] for a in res['away']) or '-'} "
                 f"unchecked={','.join(res['unchecked']) or '-'} devices={','.join(d['label'] for d in devs) or '-'}\n")
    return {"title": title, "lines": lines, "sent": sent, "check": res}


# ---------------------------------------------------------------------------------------------------------------------
# which apps a chat installed, and where (the Stop hook and ai)

SHELL_WRAP_RE = re.compile(r"^\s*(?:\S*/)?(?:ba|z|da)?sh\s+-\w*c\s+(.+)$", re.S)
ASSIGN_RE = re.compile(r"(?:^|[\s;&|(])(?:export\s+|local\s+)?([A-Za-z_]\w*)=(\([^()]*\)|\"[^\"]*\"|'[^']*'|[^\s;&|)]+)")
FUNC_RE = re.compile(r"(?:^|[\s;&|(])(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*\{\s(.*?);?\s*\}(?=\s*(?:;|&&|\|\||\n|$))",
                     re.S)
VAR_RE = re.compile(r"\"?\$\{([A-Za-z_]\w*)\[[@*]\]\}\"?|\$\{=?([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)")
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1([^\n]*)\n(.*?)^\s*\2\s*$", re.S | re.M)
INSTALL_WORD = re.compile(r"(?:^|\s)install(?:-multiple|-multi-package)?(?=\s)")
GRADLE_TASK_RE = re.compile(r"(?:^|\s)((?::?[\w.-]+:)*:?install([A-Z]\w*))(?=\s|$)")
GRADLE_DIR_RE = re.compile(r"(?:^|\s)(?:-p\s+|--project-dir[=\s]+)(\S+)")
SERIAL_RE = re.compile(r"(?:^|\s)-s\s+(\S+)")
WRAPPERS = {"if", "then", "do", "else", "elif", "while", "until", "!", "time", "nice", "env", "command", "exec",
            "timeout", "gtimeout", "caffeinate", "nohup", "{", "xargs", "parallel", "sudo"}
VALUE_FLAGS = {"-s", "-k", "-n", "-I", "-P", "-L", "-u", "--signal", "--kill-after", "--adjustment"}  # flags with a value


def _unwrapped(command: str) -> str:
    """`/bin/zsh -lc 'cd app && adb install …'` (how ChatGPT's and Gemini's steps arrive) → the script inside."""
    m = SHELL_WRAP_RE.match(command or "")
    if not m:
        return command or ""
    try:
        words = shlex.split(m.group(1))
    except ValueError:
        return command
    return words[0] if len(words) == 1 else command  # `bash -c '…' && more`: _expanded opens it in place


def _expanded(command: str, cwd: str = "") -> str:
    """The command with here-document bodies taken out (a script that only mentions an install isn't one; a body fed
    to a shell, or written to a file the command then runs, is kept), backslash line breaks joined, inner `bash -c
    '…'` scripts opened up, and one-line functions filled in (`a(){ adb -s X "$@"; }; a install …` reads as
    `adb -s X install …`). Variables are filled in part by part (_installs_one), each with the value it has there."""
    def doc(m):
        head = (command or "")[:m.start()].rsplit("\n", 1)[-1]
        feeds_shell = re.search(r"(?:^|[\s;&|(])(?:\S*/)?(?:ba|z)?sh(?:\s+-\w+)*\s*$", head)
        written = re.search(r"\bcat\s*>>?\s*(\S+)\s*$", head)  # cat > x.sh <<EOF … EOF; bash x.sh: it runs
        if written:
            path = re.escape(written.group(1))
            runs = (r"(?:^|[;&|\n(]\s*)(?:(?:\S*/)?(?:ba|z)?sh\s+(?:-\w+\s+)*|source\s+|\.\s+)?(?:\./)?" + path
                    + r"(?=\s|;|&|$)")  # the file as the command, or what a shell or source is given
            if re.search(runs, (command or "")[m.end():]):
                feeds_shell = True
        body = m.group(4) if m.group(1) else m.group(4).replace("\\$", "$")  # <<EOF (unquoted): \$P is $P
        return m.group(3) + ("\n" + body if feeds_shell else "\n")
    text = HEREDOC_RE.sub(doc, command or "")
    text = text.replace("\\\n", " ")
    for _ in range(2):  # a wrapper inside: `… && bash -c 'A="adb …"; $A install …'`
        text = re.sub(r"(?:^|(?<=[\s;&|(]))(?:\S*/)?(?:ba|z)?sh\s+-\w*c\s+('[^']*'|\"(?:[^\"\\\\]|\\\\.)*\")",
                      lambda m: m.group(1)[1:-1] if m.group(1)[0] == "'" else re.sub(r'\\\\(["\\\\$`])', r"\1", m.group(1)[1:-1]),
                      text)
    funcs = {}
    for m in FUNC_RE.finditer(text):
        body = re.split(r"\"?\$[@*]\"?", m.group(2))[0].strip().rstrip(";").strip()
        if body:
            funcs[m.group(1)] = body
    for name, body in funcs.items():  # (a body's ${S} is filled in later, with the part it lands in)
        text = re.sub(r"(?:^|(?<=[\s;&|(]))" + re.escape(name) + r"(?=\s+install)", lambda _m, b=body: b, text)
    return text


def _fill(text: str, values: dict) -> str:
    if values.get("PWD"):
        text = text.replace("$(pwd)", values["PWD"]).replace("`pwd`", values["PWD"])
    for _ in range(3):
        text = VAR_RE.sub(lambda m: values.get(m.group(1) or m.group(2) or m.group(3), m.group(0)), text)
    return text


def _assign(part: str, values: dict) -> None:
    """The variables a part sets, filled in with the values so far (one from command output can't be read: dropped;
    $(pwd) is the folder it's in)."""
    if values.get("PWD"):
        part = part.replace("$(pwd)", values["PWD"]).replace("`pwd`", values["PWD"])
    for m in ASSIGN_RE.finditer(part):
        v = m.group(2)
        if v.startswith(("$(", "`", "\"$(")):
            values.pop(m.group(1), None)
            continue
        v = v[1:-1].strip() if v.startswith("(") else v.strip("'\"")  # D=(adb -s X): "${D[@]}"
        values[m.group(1)] = _fill(v, values)
    for m in re.finditer(r"(?:^|[\s;])unset\s+([A-Za-z_]\w*)", part):
        values.pop(m.group(1), None)


def _with_loops(word: str, loops: dict) -> list:
    """`$S/$b.apk` inside `for b in old new; do …`: one path per value (a variable it can't read: none)."""
    names = [m.group(1) or m.group(2) or m.group(3) for m in VAR_RE.finditer(word)]
    if not names:
        return [word]
    if not all(loops.get(n) for n in names) or len(set(names)) > 1:
        return []
    return [VAR_RE.sub(lambda _m, v=v: v, word) for v in loops[names[0]]]


def _apks_in(args: str, here: str, loops: dict | None = None) -> list:
    """The .apk paths in an install's arguments: loop values filled in, globs expanded, relative paths taken from the
    command's folder."""
    try:
        words = shlex.split(args, comments=False)
    except ValueError:
        words = args.split()
    words = [x for w in words for x in _with_loops(w.rstrip(")"), loops or {})]
    out = []
    for w in words:
        if not w.endswith(".apk") or any(ch in w for ch in "$()`"):
            continue
        p = os.path.expanduser(w)
        p = os.path.normpath(p if os.path.isabs(p) else os.path.join(here, p))
        out.extend(sorted(glob.glob(p)) if any(ch in p for ch in "*?[") else [p])
    return out


def _variant_apks(root: str, module: str, variant: str) -> list:
    """Gradle's newest APK per module for a variant (installDebug → apk/debug/, installProdDebug → apk/prod/debug/):
    `:wear:installDebug` looks in wear/ only, a bare installDebug in every module (it installs each)."""
    want = variant.lower()
    if module:
        bases = [os.path.join(root, module.replace(":", os.sep))]
    else:
        bases = [root] + sorted(p for p in glob.glob(os.path.join(root, "*")) if os.path.isdir(p))
    out = []
    for base in bases:
        apks = []
        for a in glob.glob(os.path.join(base, "build", "outputs", "apk", "**", "*.apk"), recursive=True):
            rel = a.split(os.sep + "outputs" + os.sep + "apk" + os.sep, 1)[-1]
            if os.path.dirname(rel).replace(os.sep, "").lower() == want and "androidtest" not in rel.lower():
                apks.append(a)
        if apks:
            out.append(max(apks, key=os.path.getmtime))
    return out


def _parts(command: str) -> list:
    """The command cut at ; && || | and line breaks, but not inside quotes or $( ): `grep -E "a|b"` and
    `perl -e 'alarm 9; exec @ARGV' adb …` stay whole."""
    parts, cur, q, depth, i = [], [], "", 0, 0
    while i < len(command):
        c = command[i]
        if q:
            if c == q:
                q = ""
            elif c == "\\" and q == '"' and i + 1 < len(command):
                cur.append(c)
                i += 1
                c = command[i]
        elif c in "'\"":
            q = c
        elif c == "#" and (not cur or cur[-1] in " \t\n"):  # a comment: to the end of its line
            while i < len(command) and command[i] != "\n":
                i += 1
            continue
        elif c == "\\" and i + 1 < len(command):
            cur.append(c)
            i += 1
            c = command[i]
        elif command.startswith("$(", i):
            depth += 1
        elif c == ")" and depth:
            depth -= 1
        elif depth == 0 and (c in ";|\n" or command.startswith("&&", i) or
                             (c == "&" and command[i - 1:i] not in (">", "<", "&") and command[i + 1:i + 2] not in (">", "&"))):
            parts.append("".join(cur))
            cur = []
            i += 2 if command.startswith(("&&", "||", ";;"), i) else 1
            continue
        cur.append(c)
        i += 1
    parts.append("".join(cur))
    return parts


def _flat(body: str) -> str:
    """Each $( … ) as one word with no spaces (JAVA_HOME=$(/usr/libexec/java_home -v 17) ./gradlew … stays one
    assignment)."""
    out, i = [], 0
    while True:
        j = body.find("$(", i)
        if j < 0:
            out.append(body[i:])
            return "".join(out)
        depth, k = 1, j + 2
        while k < len(body) and depth:
            depth += {"(": 1, ")": -1}.get(body[k], 0)
            k += 1
        out.append(body[i:j] + "$(…)")
        i = k


def _command_word(body: str) -> tuple:
    """(the program a part of a command runs, the rest): env assignments and wrappers (timeout 60, nice -n 5, if, do…)
    skipped, so `echo adb install x.apk` or `grep install` isn't taken for an install."""
    try:
        words = shlex.split(_flat(body), comments=False)
    except ValueError:
        words = _flat(body).split()
    words = [w.lstrip("(") for w in words if w.lstrip("(")]  # time ( adb install … )
    i = 0
    while i < len(words):
        w = words[i]
        if re.match(r"[A-Za-z_]\w*=", w) or (i == 0 and re.fullmatch(r"[^()\s]*\)", w)):
            i += 1  # an assignment, or a case branch's pattern: `*) adb install …`
        elif w == "case" and "in" in words[i:]:
            i = words.index("in", i) + 1  # case "$f" in *launcher*) adb install …
            if i < len(words) and re.fullmatch(r"[^()\s]*\)", words[i]):
                i += 1
        elif w == "perl" and i + 2 < len(words) and words[i + 1] == "-e":
            i += 3  # perl -e 'alarm 200; exec @ARGV' adb …: a time limit in front
        elif w in WRAPPERS:
            i += 1
            while i < len(words) and (words[i].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?", words[i])
                                      or words[i] == "{}"):
                i += 2 if words[i] in VALUE_FLAGS else 1  # its flags (with their values) and numbers: timeout -s KILL 60
        else:
            return os.path.basename(w), words[i + 1:]
    return "", []


def installs_in(commands: list) -> list:
    """[{"apk", "variant", "target"}] for every install in these (command, cwd) pairs: a part of the command that runs
    adb's install / install-multiple (however it reaches adb), `pm install` of an APK it pushed, or a Gradle install
    task (its module's newest APK). "target" is the device (`-s X`, ANDROID_SERIAL), "" for any connected device.
    Installs to emulator-NNNN are left out (test installs belong there, AGENTS.md); loopback ids are judged later."""
    found = []
    for command, cwd in commands:
        try:
            found.extend(_installs_one(command, cwd))
        except Exception:  # one odd command never hides the others
            continue
    return found


def _resolve(inst: dict, apk_cache: dict | None) -> list:
    """The packages of one install: its APK's, or for a Gradle install not built when it was seen, each module's APK
    built by now (a bare installDebug installs every module)."""
    if inst.get("gradle"):
        root, module, variant = inst["gradle"]
        names = [apk_package(a, apk_cache) for a in _variant_apks(root, module, variant)]
    else:
        names = [apk_package(inst["apk"], apk_cache)] if inst.get("apk") else []
    return [n for n in names if n]


def _installs_one(command: str, cwd: str) -> list:
    """One (command, cwd) pair's installs (installs_in)."""
    found = []
    if "install" not in (command or ""):
        return found
    cwd = cwd or os.getcwd()
    command = _expanded(_unwrapped(command), cwd)
    sourced = re.search(r"(?:^|[\s;&|])(?:source|\.)\s", command)
    if "install" not in command or ("adb" not in command.lower() and "gradle" not in command and not sourced):
        return found
    values = {"HOME": str(Path.home()), "PWD": cwd}
    loops = {}
    pushed = {}  # adb push <local.apk> <path on the device>, then pm install <that path>
    serial = ""  # an exported (or standalone) ANDROID_SERIAL, from where it's set on
    here, stack, dirs = cwd, [], []
    for seg in _parts(command):
        raw = seg.strip()
        body = _fill(raw, values)
        _assign(raw, values)
        lm = re.match(r"for\s+([A-Za-z_]\w*)\s+in\s+(.+)$", body)
        if lm:  # for D in A B (then `do …` parts): a list it can read, or unknown
            loops[lm.group(1)] = None if any(x in lm.group(2) for x in ("$(", "`", "\"", "'", "$")) else lm.group(2).split()
        opens = len(body) - len(body.lstrip("("))
        stack.extend([here] * opens)
        body = body.lstrip("(").strip()
        closes = len(body) - len(body.rstrip(")")) if not body.endswith("$()") else 0
        if closes and body.count("(") < body.count(")"):
            body = body[:len(body) - closes].strip()
        else:
            closes = 0
        seg_serial, serial = _part_serial(body, serial)
        if re.match(r"unset\s+(?:\S+\s+)*ANDROID_SERIAL\b", body):
            serial = seg_serial = ""
        cdm = re.match(r"(cd|pushd)\s+(\"[^\"]+\"|'[^']+'|\S+)", body)
        if cdm and cdm.group(2) != "-":
            if cdm.group(1) == "pushd":
                dirs.append(here)
            target = os.path.expanduser(cdm.group(2).strip("'\""))
            here = target if os.path.isabs(target) else os.path.normpath(os.path.join(here, target))
        elif re.match(r"popd\b", body) and dirs:
            here = dirs.pop()
        values["PWD"] = here
        for piece in [body] + _inner(body):  # `r=$(adb -s W install -r x.apk)`: the command inside counts too
            prog, rest = _command_word(piece)
            if prog in ("bash", "sh", "zsh") and rest[:1] and rest[0].endswith(".sh"):
                prog, rest = os.path.basename(rest[0]), rest[1:]  # bash capture.sh install x.apk: the script's own
            helper = (rest[:1] in (["install"], ["install-multiple"])
                      and (re.fullmatch(r"\$?\{?=?[A-Za-z_]\w*\}?", prog) or prog.endswith(".sh"))
                      and ("adb" in command.lower() or sourced))
            if prog == "adb" or (prog.startswith("$") and "adb" in prog.lower()) or helper:
                # (helper: `A install x.apk`, `$E install x.apk`, a function or wrapper from a sourced file)
                found.extend(_adb_installs(piece, rest, here, loops, pushed, seg_serial))
            elif prog in ("gradlew", "gradle"):
                found.extend(_gradle_installs(piece, here, loops, seg_serial))
        for _ in range(closes):
            if stack:
                here = stack.pop()
                values["PWD"] = here
    return found


def _inner(body: str) -> list:
    """The commands inside $( … ) and backticks of a part."""
    out, i = [], 0
    while True:
        i = body.find("$(", i)
        if i < 0:
            break
        depth, j = 1, i + 2
        while j < len(body) and depth:
            depth += {"(": 1, ")": -1}.get(body[j], 0)
            j += 1
        out.extend(p.strip() for p in _parts(body[i + 2:j - 1]))
        i = j
    out.extend(p.strip() for m in re.finditer(r"`([^`]*)`", body) for p in _parts(m.group(1)))
    return [p for p in out if p]


def _target(head: str, loops: dict, seg_serial: str) -> list:
    m = re.search(r"(?:^|[\s/])adb\s", head)
    own = head[m.end():] if m else head  # adb's own flags only (not perl -e or timeout -s in front)
    if re.search(r"(?:^|\s)-e(?:\s|$)", own):
        return ["emulator-?"]  # adb -e: the emulator
    s = SERIAL_RE.search(own)
    t = s.group(1).strip("'\"") if s else seg_serial
    if any(ch in t for ch in "$`(\"'{"):  # (xargs -I{} adb -s {} …: any device)
        v = re.fullmatch(r"\$\{?([A-Za-z_]\w*)\}?", t)
        # `for D in A B; do adb -s $D install …`: each of them; anything it can't read: any device
        return (loops.get(v.group(1)) if v else None) or [""]
    return [t]


def _part_serial(body: str, running: str) -> tuple:
    """(ANDROID_SERIAL for this part, ANDROID_SERIAL from here on): `export A=1 ANDROID_SERIAL=X` or a lone
    `ANDROID_SERIAL=X` sets it from here on; `JAVA_HOME=… ANDROID_SERIAL=X ./gradlew …` or `env ANDROID_SERIAL=X adb …`
    sets it for that command only."""
    try:
        words = shlex.split(_flat(body))
    except ValueError:
        words = _flat(body).split()
    lead = words[1:] if words[:1] in (["export"], ["env"]) else words
    assigns = []
    for w in lead:
        if re.match(r"[A-Za-z_]\w*=", w):
            assigns.append(w)
        else:
            break
    val = next((a.split("=", 1)[1] for a in assigns if a.startswith("ANDROID_SERIAL=")), None)
    if val is None:
        return running, running
    sets_on = words[:1] == ["export"] or len(assigns) == len(lead)
    return val, (val if sets_on else running)


def _adb_installs(body: str, rest: list, here: str, loops: dict, pushed: dict, seg_serial: str) -> list:
    out = []
    p = re.search(r"\bpush\s+(\S+\.apk)\s+(\S+)", body)
    if p:
        for local in _apks_in(p.group(1), here, loops):
            remote = p.group(2).strip("'\"")
            if remote.endswith("/") or not remote.endswith(".apk"):
                remote = remote.rstrip("/") + "/" + os.path.basename(local)
            pushed[remote] = local
    pm = re.search(r"\b(?:pm|cmd\s+package)\s+install\b(.*)", body)
    m = INSTALL_WORD.search(body)
    if pm:
        for w in dict.fromkeys(re.split(r"[;&|]", pm.group(1))[0].split()):
            local = pushed.get(w.strip("'\";"))
            if local:
                out.extend({"apk": local, "variant": "", "target": t} for t in _target(body[:pm.start()], loops, seg_serial)
                           if not is_emulator_id(t))
    elif m:
        apks = _apks_in(body[m.end():], here, loops)
        for t in (_target(body[:m.start()], loops, seg_serial) if apks else []):
            if not is_emulator_id(t):
                out.extend({"apk": a, "variant": "", "target": t} for a in apks)
    return out


def _gradle_installs(body: str, here: str, loops: dict, seg_serial: str) -> list:
    out = []
    seg_serial = _target("", loops, seg_serial)[0] if seg_serial else ""
    if is_emulator_id(seg_serial):
        return out
    pdir = GRADLE_DIR_RE.search(body)
    root = here if not pdir else os.path.normpath(os.path.join(here, os.path.expanduser(pdir.group(1))))
    for g in GRADLE_TASK_RE.finditer(body):
        task, variant = g.group(1), g.group(2)
        if variant.endswith("AndroidTest"):
            continue  # instrumentation test APKs: a test run's own, not his app
        module = ":".join(x for x in task.split(":")[:-1] if x)
        apks = _variant_apks(root, module, variant)
        for apk in apks:
            out.append({"apk": apk, "variant": variant, "target": seg_serial})
        if not apks:  # not built yet (a background build, a clean): its APK is looked for again later
            out.append({"apk": "", "variant": variant, "target": seg_serial, "gradle": [root, module, variant]})
    return out


def _aapt() -> str:
    tools = sorted(glob.glob(str(Path.home() / "Library/Android/sdk/build-tools/*/aapt2")))
    return tools[-1] if tools else ""


def apk_package(path: str, cache: dict | None = None) -> str:
    """The package an APK installs (aapt2's badging), or "" when it can't be read. `cache`: {path: [mtime, package]}."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return cache[path][1] if cache and path in cache else ""  # gone since: what it was when last read
    if cache is not None and path in cache and cache[path][0] == mtime:
        return cache[path][1]
    tool = _aapt()
    if not tool:
        return ""
    try:
        out = subprocess.run([tool, "dump", "badging", path], capture_output=True, text=True,
                             timeout=max(1.0, _left(20))).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"package: name='([^']+)'", out or "")
    name = m.group(1) if m else ""
    if cache is not None and name:
        cache[path] = [mtime, name]
    return name


def records_of(commands: list, now: float | None = None, apk_cache: dict | None = None,
               unread: list | None = None) -> tuple:
    """(the installs as [{"package", "target", "at"}], each APK read now, before a clean or a rebuild takes it away;
    the installs whose APK can't be read yet, [{"apk" or "gradle", "target", "at"}], each tried again later by itself
    so the ones read already are never made again). `unread`: such installs from before, tried again."""
    now = time.time() if now is None else now
    out, still = [], []
    insts = [dict(i, at=now) for i in installs_in(commands)] + [dict(u) for u in unread or []]
    for inst in insts:
        names = _resolve(inst, apk_cache)
        for name in names:
            rec = {"package": name, "target": inst["target"], "at": inst.get("at", now)}
            if "hws" in inst:
                rec["hws"] = inst["hws"]  # pinned when the step ran
            out.append(rec)
        if not names and now - inst.get("at", now) < OPEN_DAYS * 86400:
            still.append({k: inst[k] for k in ("apk", "gradle", "target", "at", "hws") if k in inst})
    uniq = {(r["package"], r["target"]): r for r in out}
    return list(uniq.values()), still


def connected_now(devs: list | None = None) -> dict:
    """{adb id: hardware serial} of the devices connected right now, emulators left out (an emulator seen is listed as
    {id: ""}, so "only an emulator" isn't "nothing"): quick (`adb devices` and one getprop each, side by side), for
    pinning an install to where it went."""
    if devs is not None or _fake() is not None:
        return {i: d["hw"] for d in (devices() if devs is None else devs) for i in (d.get("ids") or [d["id"]])}
    ok, text = run_adb(["devices"], timeout=5)
    listed = [ln.split()[0] for ln in text.splitlines()[1:] if len(ln.split()) >= 2 and ln.split()[1] == "device"]
    away = away_ids()
    ids = [i for i in listed if i not in away]

    def one(i):
        if is_emulator_id(i) or i in EMULATOR_IDS:
            return i, ""
        # the device's own serial (ro.serialno): `adb get-serialno` answers with adb's name for it (its address)
        ok, out = run_adb(["-s", i, "shell", PROPS], timeout=4)
        hw, model, qemu1, qemu2, hardware, chars = [x.strip() for x in (out.splitlines() + [""] * 6)[:6]]
        if ok and (qemu1 == "1" or qemu2 == "1" or hardware in ("ranchu", "goldfish")):
            return i, ""
        if not ok:  # slow to answer (the watch asleep): still a device the install may have gone to
            return i, by_addr.get(i) or mdns_serial(i) or i
        return i, hw or by_addr.get(i) or mdns_serial(i) or i
    by_addr = {a: hw for hw, k in known_devices().items() for a in k["addrs"]}
    return dict(_pmap(one, ids))


def pin(records: list, conn: dict) -> list:
    """Each install aimed at the hardware serials it went to ("hws"), found while it's fresh: `-s X` through any of the
    device's addresses (a loopback forward that's gone later included); no -s: the devices connected now (adb installs
    to the one there is; Gradle to each). An install already pinned is left as it is."""
    devs = [{"id": i, "ids": [i], "hw": hw} for i, hw in conn.items() if hw]
    real = sorted({hw for hw in conn.values() if hw})
    for r in records:
        if r.get("hws") is not None:
            continue
        t = r["target"]
        if t:
            if t in conn and not conn[t]:
                r["drop"] = True  # it went to an emulator
                continue
            hw = conn.get(t) or target_hw(t, devs)
            r["hws"] = [hw] if hw else []  # [] : read again at the lookup
        elif real:
            r["hws"] = real  # adb installs to the one there is; Gradle to each
        elif conn:
            r["drop"] = True  # only an emulator was there: a test install
        else:
            r["hws"] = None  # nothing connected now: any device later
    return [r for r in records if not r.pop("drop", False)]


def pin_unread(unread: list, conn: dict) -> list:
    """The same pinning for installs whose APK isn't readable yet: where they went is known now, the package later
    (one that went to an emulator only is let go here)."""
    out = []
    for u in unread:
        if "hws" in u:
            out.append(u)
            continue
        got = pin([{"package": "", "target": u["target"]}], conn)
        if got:
            out.append(dict(u, hws=got[0]["hws"]))
    return out


def look_up(records: list, devs: list | None = None, now: float | None = None) -> tuple:
    """(check result for these installs, each on the device(s) it went to and not looked at yet; still open: the
    installs with a device not checked yet, kept for later). Each device is looked at once per install, so a later
    look never blames the chat for what another chat put on since. An install to an emulator, or older than OPEN_DAYS,
    is let go."""
    now = time.time() if now is None else now
    if not records:
        return {"left": [], "expired": [], "kept": [], "uncompiled": [], "unchecked": [], "devices": []}, []
    devs = devices() if devs is None else devs

    def aim(r):
        if r.get("hws"):
            # (a device that was slow to answer when pinned is kept by its address: mapped to its serial now)
            hws = [target_hw(h, devs) or h for h in r["hws"]]
            return [h for h in dict.fromkeys(hws) if h not in (r.get("looked") or [])]
        if r["target"]:
            hw = target_hw(r["target"], devs)
            return [hw] if hw and hw not in (r.get("looked") or []) else []
        return None  # any device not looked at yet

    def wanted(dev, package):
        for r in records:
            if r["package"] != package:
                continue
            a = aim(r)
            if (a is None and dev["hw"] not in (r.get("looked") or [])) or (a and dev["hw"] in a):
                return True
        return False
    for r in records:  # a device pinned by its address while slow to answer: its serial from now on
        if r.get("hws"):
            r["hws"] = list(dict.fromkeys(target_hw(h, devs) or h for h in r["hws"]))
    res = check(only={r["package"] for r in records}, devs=devs, now=now, wanted=wanted)
    ok_hws = {x["hw"] for x in res["devices"] if x["ok"]}
    open_ = []
    for r in records:
        if r["target"] in EMULATOR_IDS or now - r.get("at", now) > OPEN_DAYS * 86400:
            continue
        a = aim(r)
        r["looked"] = sorted(set(r.get("looked") or []) | {h for h in ok_hws if a is None or h in a})
        if a is None:
            if not devs or any(d["hw"] not in r["looked"] for d in devs):
                open_.append(r)  # "any device", and one listed now isn't looked at yet
        elif not a or any(h not in r["looked"] for h in a):
            open_.append(r)
    return res, open_


def nudge_text(res: dict) -> str:
    """What an agent is told before it may finish (the Stop hook's reason, ai's note), or "" when nothing is owed."""
    bad = res["left"] + res["expired"]
    if not bad and not res["uncompiled"]:
        return ""
    me = Path(__file__).resolve()
    parts = ["Before you finish (Rohit's rule, 2026-12-03): his devices end every task on release builds, compiled."]
    if bad:
        parts.append("These apps you installed are debug builds still on his devices:")
        for b in bad:
            ended = f" (its exception ended {when(b['until'])})" if b in res["expired"] else ""
            test = " (an instrumentation test APK: uninstall it when the test is done)" \
                if b["package"].endswith(".test") else ""
            parts.append(f"- {b['device']} ({b['id']}): {b['package']} {b['version']}{ended}{test}")
        parts.append("Install the release build (not debuggable) with `adb -s <device> install -r` (data kept), then "
                     "compile it. Only if a long or overnight test truly needs the debug build, record it instead: "
                     f"`python3 {me} keep <adb id> <package> --until '+12h' --why '<reason>'` "
                     "(7 days at most) and tell Rohit in your answer: device, app, why, until when. If the project "
                     "has no build that isn't debuggable (it publishes app-debug.apk with debugging on), say so to "
                     "Rohit plainly instead; don't record an exception to hide it.")
    if res["uncompiled"]:
        parts.append("These release builds you installed are not compiled yet:")
        for u in res["uncompiled"]:
            parts.append(f"- {u['device']}: {u['package']} (status {u['status']}): "
                         f"`adb -s {u['id']} shell cmd package compile -m speed -f {u['package']}`")
    parts.append("Never reinstall an app another chat installed. Then give your answer again, saying what is now on "
                 "his devices.")
    return "\n".join(parts)


def open_words(open_: list, devs: list | None = None) -> str:
    """"Pixel Watch 3" style names for the devices of installs not checked yet."""
    known = known_devices()
    names = []
    for r in open_:
        hws = [h for h in r.get("hws") or [] if h not in (r.get("looked") or [])]
        if not hws and r.get("target"):
            hws = [target_hw(r["target"], devs)]
        for hw in hws or [""]:
            names.append((known.get(hw) or {}).get("model") or (hw if hw else r.get("target") or "device"))
    return ", ".join(dict.fromkeys(names))


# ---------------------------------------------------------------------------------------------------------------------
# ai: a job that ended on a card or a pause leaves its installs for the chat's next clean end

def _pending_file(key: str) -> Path:
    return home() / "ai-pending" / (re.sub(r"[^A-Za-z0-9_.-]", "_", key or "none") + ".json")


def _pending_put(key: str, entries: list) -> None:
    def add():
        f = _pending_file(key)
        items = _json(f, [])
        items = (items if isinstance(items, list) else []) + entries
        _write_json(f, items[-PENDING_CAP:])
    _locked(add)


def pending_add(key: str, command: str, cwd: str) -> None:
    """A finished install step: its APKs read and its devices pinned now (a later `gradlew clean`, or the watch's
    forward closing, can't take them away); a step whose APK isn't there yet (a background build) is kept as the
    command, read again at the check."""
    if not installs_in([(command, cwd)]):
        return
    tok = set_deadline(15)
    try:
        recs, unread = records_of([(command, cwd)])
        conn = connected_now() if (recs or unread) else {}
        entries = pin(recs, conn) if recs else []
        unread = pin_unread(unread, conn)
    finally:
        set_deadline(None, tok)
    if entries or unread:
        _pending_put(key, entries + [{"unread": u} for u in unread])


def pending_keep(key: str, records: list) -> None:
    """Installs looked for but whose device wasn't checked: back in the chat's list for its next clean end."""
    if records:
        _pending_put(key, [dict(r) for r in records])


def has_pending(key: str) -> bool:
    return _pending_file(key).exists()


def pending_take(key: str) -> list:
    """The chat's pending entries ({"cmd", "cwd", "at"} steps, {"package", "target", "at"} installs), and forgets
    them."""
    def take():
        f = _pending_file(key)
        items = _json(f, [])
        try:
            f.unlink()
        except OSError:
            pass
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    return _locked(take)


def check_pending(key: str, now: float | None = None) -> dict:
    """ai's job-end check: the chat's pending installs looked up on the device each went to; those whose device wasn't
    checked go back in the list. {"res", "note", "open"}."""
    now = time.time() if now is None else now
    entries = pending_take(key)
    recs = [e for e in entries if e.get("package")]
    old = [e["unread"] for e in entries if isinstance(e.get("unread"), dict)]
    old += [{"cmd": e["cmd"], "cwd": e.get("cwd") or "", "at": e.get("at", now)} for e in entries if e.get("cmd")]
    late, unread = records_of([(c["cmd"], c["cwd"]) for c in old if c.get("cmd")], now,
                              unread=[c for c in old if not c.get("cmd")])
    devs = devices() if (recs or late) else []
    if any(r.get("hws", "unset") == "unset" for r in late):
        late = pin(late, connected_now())  # (the real list: it marks emulators, which devices() leaves out)
    recs = list({(r["package"], r["target"], tuple(r.get("hws") or ())): r for r in recs + late}.values())
    res, open_ = look_up(recs, devs, now)
    pending_keep(key, open_ + [{"unread": u} for u in unread])
    return {"res": res, "note": nudge_text(res), "open": open_, "devices": devs}


# ---------------------------------------------------------------------------------------------------------------------
# Claude Code's Stop hook

def result_text(content) -> str:
    """A tool result's plain text (a string, or the text of each block): never JSON, whose escaped line breaks would
    hide adb's "Success" on its own line."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(result_text(c.get("text") if isinstance(c, dict) else c) for c in content)
    if isinstance(content, dict):
        return result_text(content.get("text") or content.get("content") or "")
    return "" if content is None else str(content)


def went_through(output: str) -> bool:
    """A failed step's output shows an install that worked anyway: adb's "Success", Gradle's "Installed on N device"."""
    return bool(re.search(r"(?:^|\s)Success\b|Installed on \d+ device", output or ""))


def hook_since() -> float:
    """An optional floor (hook-since): steps from before it are never looked up. Not needed in use: a chat's first
    look only counts its current turn (turn_start)."""
    try:
        return float((home() / "hook-since").read_text().strip())
    except (OSError, ValueError):
        return 0.0


def _stamp(entry: dict) -> float:
    try:
        return dt.datetime.fromisoformat(str(entry.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _human(entry: dict) -> bool:
    """A message from Rohit, not a tool result, a note Claude Code adds (an image's size, a skill's text, a compaction
    summary), a task notification, a slash command's output, or an interruption marker."""
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta") \
            or entry.get("isCompactSummary") or entry.get("isVisibleInTranscriptOnly") or entry.get("sourceToolUseID"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return False
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    text = (content or "").lstrip() if isinstance(content, str) else ""
    return bool(text) and not text.startswith(("<task-notification>", "<local-command", "<command-", "[Request interrupted"))


def turn_start(path: str) -> float:
    """When the chat's current turn began: the first message from Rohit after the last turn that ended before his
    latest message (messages he sends mid-run, and a turn he interrupted, belong to the turn they're in). A chat's
    first look counts only steps from then on, so an old chat resumed after the hook went live isn't blamed for what
    it installed long ago, and a new chat's first turn counts in full."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            fh.seek(max(0, size - HOOK_SCAN_CAP))
            data = fh.read()
    except OSError:
        return 0.0
    humans, ends = [], []  # (position, time)
    for n, raw in enumerate(data.split(b"\n")):
        if b'"user"' not in raw and b"end_turn" not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if _human(entry):
            humans.append((n, _stamp(entry)))
        elif entry.get("type") == "assistant" and (entry.get("message") or {}).get("stop_reason") == "end_turn":
            ends.append(n)
    if not humans:
        return 0.0
    last_h = humans[-1][0]
    prev_end = max([e for e in ends if e < last_h], default=-1)
    return next(t for n, t in humans if n > prev_end) or 0.0


def _read_commands(path: str, start: int, since: float = 0.0, seen: set | None = None, session: str = "",
                   waiting: dict | None = None) -> tuple:
    """([(command, cwd)] of the Bash steps that mention install in a Claude Code transcript from byte `start`, the
    offset read to). Left out: steps from before `since`, steps copied in from another session (a resumed or forked
    chat's file starts with the old chat's steps, their sessionId kept), steps already seen, and failed or refused
    ones. A step still running (run in the background, or no result yet) waits in `waiting` {id: [command, cwd]}
    until its result or its task notification says it ended."""
    cmds = []
    waiting = {} if waiting is None else waiting
    try:
        size = os.path.getsize(path)
        if start > size:
            start = 0  # rewritten (a compaction or a fork): read it again
        if size - start > HOOK_SCAN_CAP:
            start = size - HOOK_SCAN_CAP
        with open(path, "rb") as fh:
            fh.seek(start)
            data = fh.read()
    except OSError:
        return [], start
    end = start + data.rfind(b"\n") + 1 if b"\n" in data else start
    lines = data[:end - start].split(b"\n")
    failed, results, ended = set(), set(), set()
    for raw in lines:
        if b"tool_result" in raw or b"task-notification" in raw:
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            content = (entry.get("message") or {}).get("content")
            # (a notification that came while Claude worked is kept as a queue-operation or a queued_command)
            extra = [entry.get("content"), (entry.get("attachment") or {}).get("prompt")]
            for c in (content if isinstance(content, list) else [content]) + extra:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    text = result_text(c.get("content"))
                    if BACKGROUND_RE.match(text):
                        continue  # started (or moved to the background), not ended: its notification comes later
                    results.add(c.get("tool_use_id"))
                    if c.get("is_error") and not went_through(text):
                        failed.add(c.get("tool_use_id"))
                text = c if isinstance(c, str) else (c.get("text") if isinstance(c, dict) else "") or ""
                for m in re.finditer(r"<tool-use-id>([^<]+)</tool-use-id>.*?<status>([a-z]+)</status>", text, re.S):
                    ended.add(m.group(1).strip())
    for tid in list(waiting):  # earlier background steps that have ended now (or long enough ago: stopped)
        cmd, cwd = waiting[tid][:2]
        since_at = waiting[tid][2] if len(waiting[tid]) > 2 else time.time()
        if tid in ended or tid in results or time.time() - since_at > WAIT_LIMIT:
            waiting.pop(tid)
            if tid not in failed:
                cmds.append((cmd, cwd))
    for raw in lines:
        if b"install" not in raw or b"tool_use" not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if entry.get("type") != "assistant":
            continue  # (an api-request-blob replays old steps when a chat resumes: not new ones)
        if session and entry.get("sessionId") and entry["sessionId"] != session:
            continue  # copied in from the chat this one was resumed or forked from
        if since and _stamp(entry) and _stamp(entry) < since:
            continue
        cwd = entry.get("cwd") or ""
        content = ((entry.get("message") or {}).get("content")) or []
        if not isinstance(content, list):
            continue
        for c in content:
            if not (isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Bash"):
                continue
            tid = c.get("id")
            cmd = (c.get("input") or {}).get("command") or ""
            if "install" not in cmd or tid in failed or (seen is not None and tid in seen) or tid in waiting:
                continue
            if seen is not None and tid:
                seen.add(tid)
            if tid and tid not in results and tid not in ended:
                waiting[tid] = [cmd, cwd, time.time()]  # still running: looked at once it ends
            else:
                cmds.append((cmd, cwd))
    return cmds, end


def session_transcripts(path: str) -> list:
    """The chat's transcript and its subagents' (Claude Code keeps those in <session>/subagents/**.jsonl)."""
    sub = os.path.join(os.path.splitext(path)[0], "subagents")
    return [path] + sorted(glob.glob(os.path.join(sub, "**", "*.jsonl"), recursive=True))


def stop_hook(stdin_text: str, devs: list | None = None, now: float | None = None) -> dict | None:
    """The Stop hook's answer: {"decision": "block", "reason"} when an install this chat made since its last look left
    a debug build (or an uncompiled one) on the device it went to; else None. Each install is looked up once (its
    device not connected: kept for a later stop), so a chat is never blamed for what another chat put on later, and
    a chat that installed nothing new costs no device lookup."""
    try:
        data = json.loads(stdin_text or "{}")
    except ValueError:
        return None
    if data.get("stop_hook_active"):
        return None  # it was already sent back once for this stop: let it finish
    path = data.get("transcript_path") or ""
    if not path:
        return None
    now = time.time() if now is None else now
    sid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(data.get("session_id") or os.path.basename(path)))
    state_file = home() / "hook-state" / f"{sid}.json"
    state = _json(state_file, {})
    offsets = state.get("offsets") or {}
    apk_cache = state.get("apks") or {}
    open_ = [r for r in state.get("open") or [] if isinstance(r, dict) and r.get("package")]
    unread = [u for u in state.get("unread") or [] if isinstance(u, dict)]  # installs whose APK couldn't be read yet
    since = max(hook_since(), float(state.get("since") or 0))
    if not state:  # this chat's first look: its current turn only (kept: a moved or rewritten file stays floored)
        since = max(since, turn_start(path) - 1)
    seen = set(state.get("seen") or [])
    waiting = {k: v for k, v in (state.get("waiting") or {}).items() if isinstance(v, list) and len(v) in (2, 3)}
    new_cmds = []
    session = str(data.get("session_id") or "")
    for f in session_transcripts(path):
        cmds, offsets[f] = _read_commands(f, int(offsets.get(f) or 0), since, seen, session, waiting)
        new_cmds += cmds
    reason = None
    tok = set_deadline(HOOK_DEADLINE)
    try:
        new, unread = records_of(new_cmds, now, apk_cache, unread=unread)
        if new or any("hws" not in u for u in unread):
            conn = connected_now(devs)
            new = pin(new, conn)
            unread = pin_unread(unread, conn)
        open_ = open_ + new
        if open_:
            res, open_ = look_up(open_, devs, now)
            reason = nudge_text(res) or None  # (each device is looked at once per install: nothing to remember)
    finally:
        set_deadline(None, tok)
    _write_json(state_file, {"offsets": offsets, "open": open_, "unread": unread, "seen": sorted(seen)[-2000:],
                             "since": since,
                             "waiting": dict(list(waiting.items())[-100:]),
                             "apks": apk_cache, "at": now})
    return {"decision": "block", "reason": reason} if reason else None


# ---------------------------------------------------------------------------------------------------------------------

def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(prog="debug_builds.py", description="Debug builds left on Rohit's devices.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="list debug builds on every connected device")
    c.add_argument("--json", action="store_true")
    c.add_argument("--package", action="append", default=None, help="just this package (repeatable)")
    k = sub.add_parser("keep", help="record a debug build kept on purpose, until a time")
    k.add_argument("device", help="its adb id (best), hardware serial, or phone / watch / tablet")
    k.add_argument("package")
    k.add_argument("--until", required=True, help="+12h, +2d, or 2026-12-04 09:00 (7 days at most)")
    k.add_argument("--why", required=True)
    u = sub.add_parser("unkeep", help="drop an exception")
    u.add_argument("device")
    u.add_argument("package")
    sub.add_parser("list", help="the recorded exceptions")
    sub.add_parser("remind", help="post the daily reminder on the phone")
    sub.add_parser("stop-hook", help="Claude Code's Stop hook (reads its JSON on stdin)")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        res = check(only=set(a.package) if a.package else None)
        if not a.package:
            res["away"] = away_devices(res)
        if a.json:
            print(json.dumps(res, indent=2, default=sorted))
        else:
            lines = report_lines(res)
            print("\n".join(lines) if lines else "No debug builds on " +
                  (", ".join(d["device"] for d in res["devices"]) or "any connected device (none connected)") + ".")
        return 1 if res["left"] or res["expired"] else 0
    if a.cmd == "keep":
        try:
            item = keep(a.device, a.package, a.until, a.why)
        except ValueError as e:
            print(f"Not recorded: {e}", file=sys.stderr)
            return 2
        print(f"Recorded: {item['package']} stays a debug build on {item['device']} until {when(item['until'])} "
              f"({item['why']}). Tell Rohit in your answer.")
        return 0
    if a.cmd == "unkeep":
        print("Dropped." if unkeep(a.device, a.package) else "No such exception.")
        return 0
    if a.cmd == "list":
        items = load_exceptions()
        for e in items:
            state = "ENDED" if e.get("until", 0) <= time.time() else "until"
            print(f"{e['device']} ({e['hw']}): {e['package']} {state} {when(e['until'])}: {e.get('why', '')}")
        if not items:
            print("No exceptions recorded.")
        return 0
    if a.cmd == "remind":
        r = remind()
        print(f"{r['title'] or 'Nothing to remind.'} (sent: {r['sent'] or 'nothing'})")
        for line in r["lines"]:
            print("  " + line)
        return 0
    if a.cmd == "stop-hook":
        try:
            out = stop_hook(sys.stdin.read())
        except Exception:  # a reminder, never a reason for a chat to break
            return 0
        if out:
            print(json.dumps(out))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
