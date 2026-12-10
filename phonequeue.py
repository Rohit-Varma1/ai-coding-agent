"""The phone queue and away mode (Rohit, 2026-11-23): one feature, two halves.

The queue: signal on the phone when a chat is waiting for him. A screen step that waits for him in hands-off's gate (handsoff.gate,
handsoff.check_press) is in the queue for that device, and so are the chats waiting their turn for it behind that step
(peers' "_waiters"). After GLOW_AFTER the server shows Gesture Control's red glow on the device (a flash, then a line
along the screen's edge: the "Flash, then line" draft he picked) and sends ONE notification listing who waits and what
for, with "Go ahead" and "Wait 10 min". Go ahead: his touches hold nothing on that device for GO_FOR. Wait 10 min:
everything there stays held for HOLD_FOR, glow off. A queued step waits up to QUEUE_MAX (it was 45 s) and then gives
up as before. When the queue empties (he stopped, Go ahead, the steps gave up) the glow and the notification go.

Away. "lets say 4 chats are working.. and i need to go for a quick run... i just wanna type at 1 place whatever place...
hey be right back in 10 min as example going with pixel...so wait for when i come back". While he's away with a
device every adb step on it, from any chat and any engine, is refused at once with AWAY_NOTE and the chat is parked;
ai's pushes are held (not the reminders he set, nor his own receipts). He's back when he says so (the page, typed
"back", the push's button), when the Mac is used again after it sat idle MAC_LEFT (input on two looks MAC_TWICE apart),
or when the time is up and each device whose Wi-Fi was read as he left is back on it (none read: the time alone; not
home: EXTEND more, after AWAY_MOST one "Still away?" and then a look every LOOK_LATE; AWAY_END ends it). Then the
parked chats start again (one at a time on the phone: peers' turns), except one that asks him something, failed or
was stopped, and one push sums up what happened while he was out.

State: runs/phonequeue.json (safefile, under its lock): "waiting" {id: step waiting in the gate}, "go" and "hold"
{serial: until}, "glow" and "pushed" {serial: what was last shown}, "away", "held" [pushes], "parked" {chat: ...}.
runs/away-devices lists the away serials one per line, so bin/adb can tell from the shell alone that a plain
`adb logcat` must go through the check too. Everything takes `runs` from its caller: tests use a temp folder.

The glow is Gesture Control's dump hook, run from the Mac (dumpsys needs adb's shell), always in the server's own
ticker thread with a time limit, never on a request:
    adb -s S shell dumpsys activity service com.rohitvarma.gesturecontrol/.GestureOverlayService phone-queue show N ...
Its reply has one "Phone queue: " line; an older build (or none, or its service off) doesn't, and then the
notification is all he gets.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

GLOW_AFTER = 20.0  # s a step waits for him before the glow and the notification
ALERT_GAP = 60.0  # s: a flash this soon after the notification alerted for the same chats doesn't alert again
GLOW_EVERY = 30.0  # s between the glow's refreshes (its TTL is GLOW_TTL: a sleeping Mac can't leave it on)
GLOW_TTL = 90
GLOW_STRENGTH = 60  # % ("strength 60%, breath 3.2 s by default", his pick in the draft)
GLOW_BREATH = 3200  # ms
GLOW_COLOUR = (255, 74, 92)  # the glow's red (drawn by Gesture Control; here for the page and the docs)
NO_GLOW_AGAIN = 600.0  # s before asking a phone with no glow again
FAIL_REST = 60.0  # s a device's glow calls rest after two adb failures in a row
FAIL_MARGIN = 15.0  # s: that rest ends so the next call comes at the latest this long before the last good show's TTL
TICK_EVERY = 5.0  # s between the ticker's looks
QUEUE_MAX = 10 * 60.0  # s a queued step waits for him before it gives up as before
GO_FOR = 120.0  # s "Go ahead" lets steps run though he touches the device
HOLD_FOR = 600.0  # s "Wait 10 min" holds every step on the device
STALE = 20.0  # s a waiting step's entry lives without being seen again (its process died)
MAC_LEFT = 120.0  # s the Mac must sit idle at some look while he's away before its input can mean he's back
MAC_ACTIVE = 30.0  # s: idle less than this at a look is input at the Mac
MAC_TWICE = 20.0  # s at least between the two looks that both see input (one stray event isn't him)
MAC_SLACK = 2.0  # s: the later look's input event must be this much newer than the remembered one (clock and HID jitter)
EXTEND = 300.0  # s more when the time is up but the device isn't home yet (one Wi-Fi look per EXTEND at most)
AWAY_MOST = 3 * 3600.0  # s: then "Still away?" once, and a look every LOOK_LATE
LOOK_LATE = 30 * 60.0
AWAY_END = 6 * 3600.0  # s: away ends by itself ("Away ended after 6 hours")
DONE_CLOSE = 4  # s the queue's "free" notification stays before sw.js closes it
CAPTURE_PAUSE = 3  # s the glow steps aside for a screenshot (phone-queue pause)
RECORD_PAUSE = 180  # s for a screen recording without its own --time-limit (adb's own default limit)
RECORD_FIRST = 60  # s a recording with no --time-limit pauses the glow at first; the ticker pauses it again every
RECORD_AGAIN = 50  # s while that adb screenrecord still runs on the Mac (C6: one stopped early frees the glow soon)
RECORD_MOST = 15 * 60.0  # s at most of pausing again for one recording (a process look that never says it ended)
PAUSE_KEEP = 30  # s Gesture Control keeps the glow past a pause's end (G5: its TTL at least the pause + 30 s)
PARK_KEEP = 6 * 3600.0  # s a parked chat waits to be started again after he's back
DEFAULT_MINUTES = 15
GC = "com.rohitvarma.gesturecontrol/.GestureOverlayService"
GLOW_LINE = "Phone queue: "
EMULATOR = re.compile(r"^(emulator-\d+|localhost:\d+|127\.0\.0\.1:\d+)$")
NOT_DEVICE = {"devices", "connect", "disconnect", "mdns", "version", "start-server", "kill-server", "pair", "help",
              "reconnect", "keygen", "forward", "reverse", "wait-for-device"}

AWAY_NOTE = ("{owner} is away with {his} {names} until about {until}{said}. Don't use it. Do everything that doesn't "
             "need it. When only {names} steps are left, end your turn and say what's left: ai starts this chat again "
             "by itself when he's back.")
BACK_NOTE = "{owner} is back with {his} {names}: carry on with the steps that needed it."
BACK_RE = re.compile(r"^\s*\(From ai, not from [^:()]{1,40}: [^:()]{1,40} is back with (?:his|her|their) ([^:()]{1,80}): carry on")

# A chat that wants a device he is using (Rohit, 2026-11-29: "our harness automatically sends message as well to agent
# that it's ready"). It stays on the device's "wants" list, in the queue (glow, Go ahead / Wait 10 min) even after its
# turn ended, and the ticker steers it (running) or starts it again (ended) as soon as the device is free: untouched
# for handsoff.QUIET, its screen off, or his Go ahead. Never while Wait 10 min holds, never a device he's away with.
FREE_NOTE = ("(From ai, not from {owner}: {his} {names} is free now ({how}). Carry on with the steps that needed it; "
             "if {owner} picked it up again meanwhile, ai's checks hold your steps for him as usual.)")
FREE_RE = re.compile(r"^\s*\(From ai, not from [^:()]{1,40}: (?:his|her|their) ([^:()]{1,80}) is free now \(([^()]{1,60})\)")
FREE_HOW = {"go": "he tapped Go ahead", "off": "its screen went off", "quiet": "he left it untouched",
            "handsoff": "hands-off is off"}
FREE_REST = 60.0  # s a device that couldn't be read isn't looked at again (a hung link mustn't slow the ticker)
WANT_KEEP = PARK_KEEP  # s a chat stays on a device's wants list (then it's dropped: a need that old is stale)
FREE_EVERY = 10.0  # s between looks at one device for the wants list (one adb call each)


def state_file(runs: Path) -> Path:
    return Path(runs) / "phonequeue.json"


def flag_file(runs: Path) -> Path:
    return Path(runs) / "away-devices"


def read(runs: Path) -> dict:
    import safefile
    d = safefile.read_json(state_file(runs), {})
    return d if isinstance(d, dict) else {}


def _update(runs: Path, fn):
    import safefile
    return safefile.update_json(state_file(runs), fn)


def _alive(pid) -> bool:
    try:
        import peers
        return peers.alive(pid)
    except Exception:  # noqa: BLE001
        return True


def quiet() -> bool:
    """A test run (AI_QUIET): no queue, no glow, no notification."""
    return bool(os.environ.get("AI_QUIET") or os.environ.get("AI_QUIET_PHONE"))


def queue_on() -> bool:
    """Whether a step waiting for him here joins the queue: hands_off on and not a test run."""
    try:
        import handsoff
        return handsoff.on() and not quiet()
    except Exception:  # noqa: BLE001
        return False


def real(serial: str) -> bool:
    return bool(serial) and serial != "default" and not EMULATOR.match(serial)


def hm(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def default_phone() -> str:
    try:
        import settings
        return str(settings.load().get("phone") or "")
    except Exception:  # noqa: BLE001
        return ""


def owner() -> str:
    try:
        import settings
        return str(settings.load().get("name") or "Rohit")
    except Exception:  # noqa: BLE001
        return "Rohit"


def device_name(runs: Path, serial: str) -> str:
    """What he calls the device, short: "Pixel" for his Pixel phone, else its name in the Devices list, else "phone"
    for his default phone, else the serial."""
    try:
        import devices
        rec = devices.known(runs).get(serial) or {}
    except Exception:  # noqa: BLE001
        rec = {}
    name = re.sub(r"\s*\(.*?\)", "", str(rec.get("name") or rec.get("model") or "")).strip()
    phone = rec.get("kind", "phone") == "phone" and not re.search(r"watch|tablet", name, re.I)
    if name.lower().startswith("pixel") and phone:
        return "Pixel"
    if name:
        return name
    return "phone" if serial == default_phone() else serial


def names_of(runs: Path, serials: list[str]) -> str:
    got = [device_name(runs, s) for s in serials]
    return got[0] if len(got) == 1 else ", ".join(got[:-1]) + " and " + got[-1] if got else "phone"


# ---------- what a step wants, in his words ----------

def describe(command: str) -> str:
    """A short plain description of a device step, for the notification: "install GestureControl-0.37.44",
    "tap the screen", "open gesturecontrol"."""
    c = " ".join(str(command or "").split())
    m = re.search(r"\binstall(?:-multiple)?\b[^|;&]*?([\w.@+-]+)\.apk\b", c)
    if m:
        return f"install {m.group(1)}"
    if re.search(r"\bgradlew?\b[^|;&]*\b(?::?[\w-]+:)*install\w*", c, re.I):
        return "install a build"
    if re.search(r"\bconnected\w*(?:AndroidTest|Check)\b|\bam\s+instrument\b", c, re.I):
        return "run its device tests"
    if re.search(r"\binput\s+(?:\w+\s+)?text\b", c):
        return "type on the screen"
    if re.search(r"\binput\s+(?:\w+\s+)?(?:keyevent|keycombination|press)\b", c):
        return "press keys"
    if re.search(r"\binput\s+(?:\w+\s+)?(?:swipe|draganddrop|scroll|roll)\b", c):
        return "swipe on the screen"
    if re.search(r"\binput\s+(?:\w+\s+)?(?:tap|motionevent)\b", c):
        return "tap the screen"
    m = re.search(r"\bam\s+start(?:-activity)?\b[^|;&]*?-n\s+['\"]?([\w.]+)/", c)
    if m:
        return f"open {m.group(1).rsplit('.', 1)[-1]}"
    if re.search(r"\bam\s+start\b|\bcmd\s+activity\s+start\b", c):
        return "open an app"
    if re.search(r"\bam\s+(?:broadcast|startservice|start-foreground-service)\b", c):
        return "send an app a command"
    if re.search(r"\bcmd\s+statusbar\b", c):
        return "open the notification shade"
    if re.search(r"\bsvc\s+power\b", c):
        return "wake the screen"
    if re.search(r"\buiautomator\b", c):
        return "drive the screen"
    m = re.search(r"dumpsys\s+activity\s+service\s+['\"]?com\.rohitvarma\.(\w+)[\w.]*/[\w.$]+['\"]?[ \t]+([a-z][\w-]*)", c)
    if m:  # his own app's dump hook (handsoff.hook_drives): "open gesturecontrol's quick-apps"
        return f"open {m.group(1)}'s {m.group(2)}"
    if re.search(r"dumpsys\s+activity\s+service\s+['\"]?com\.rohitvarma\.", c):
        return "open something in your app"
    m = re.search(r"([\w.-]+\.(?:sh|py|kts?))\b", c)
    if m:
        return f"run {m.group(1)}"
    return "use the screen"


# ---------- who is asking (the job this process works for) ----------

def me(runs: Path) -> dict:
    """This job: {key, chat, name, project, test}, from AI_JOB_KEY (agent.py and codex_agent.py set it; a script's
    adb inherits it)."""
    key = os.environ.get("AI_JOB_KEY") or ""
    job = {}
    if key:
        try:
            job = json.loads((Path(runs) / f"{key}.json").read_text())
        except (OSError, ValueError):
            job = {}
    job = job if isinstance(job, dict) else {}
    return _who(runs, key, job)


def _who(runs: Path, key: str, job: dict) -> dict:
    name, test = "", False
    try:
        import peers
        name = peers.chat_name(job, Path(runs)) if job else ""
        test = peers._is_test(job, Path(runs)) if job else False
    except Exception:  # noqa: BLE001
        pass
    project = Path(str(job.get("project") or job.get("folder") or "")).name if job else ""
    return {"key": key, "chat": str(job.get("chat") or ""), "name": name or project or "a chat",
            "project": project or "a chat", "test": bool(test)}


# ---------- the queue: a step waiting for him ----------

_N = [0]


def waiting_add(runs: Path, serial: str, what: str, since: float | None = None, who: dict | None = None) -> str | None:
    """A step starts waiting for him on this device: its entry id (None when there's no queue: a test run,
    hands_off off, an emulator, a test chat)."""
    if not real(serial) or not queue_on():
        return None
    who = who or me(runs)
    if who.get("test"):
        return None
    _N[0] += 1
    wid = f"{os.getpid()}-{_N[0]}-{int(time.time() * 1000) % 100000}"
    now = time.time()
    entry = {"serial": serial, "what": what or "use the screen", "since": since or now, "seen": now,
             "pid": os.getpid(), **{k: who.get(k) or "" for k in ("key", "chat", "name", "project")}}

    def add(d):
        d.setdefault("waiting", {})[wid] = entry
    try:
        _update(runs, add)
    except OSError:
        return None
    return wid


def waiting_touch(runs: Path, wid: str | None) -> None:
    """Still waiting (an entry not seen for STALE is taken for a dead step's)."""
    if not wid:
        return

    def touch(d):
        e = (d.get("waiting") or {}).get(wid)
        if e:
            e["seen"] = time.time()
    try:
        _update(runs, touch)
    except OSError:
        pass


def waiting_remove(runs: Path, wid: str | None) -> None:
    if not wid:
        return

    def drop(d):
        (d.get("waiting") or {}).pop(wid, None)
    try:
        _update(runs, drop)
    except OSError:
        pass


def go_until(runs: Path, serial: str, d: dict | None = None) -> float:
    """Until when his "Go ahead" lets steps on this device run though he touches it (0: not now)."""
    t = float(((d if d is not None else read(runs)).get("go") or {}).get(serial) or 0)
    return t if t > time.time() else 0.0


def hold_until(runs: Path, serial: str, d: dict | None = None) -> float:
    """Until when his "Wait 10 min" holds every step on this device (0: not now)."""
    t = float(((d if d is not None else read(runs)).get("hold") or {}).get(serial) or 0)
    return t if t > time.time() else 0.0


def go(runs: Path, serial: str, tapped: bool = False) -> dict:
    """His "Go ahead": GO_FOR of steps running on this device though he touches it; a "Wait 10 min" ends."""
    now = time.time()

    def set_go(d):
        d.setdefault("go", {})[serial] = now + GO_FOR
        (d.get("hold") or {}).pop(serial, None)
        if tapped and serial in (d.get("pushed") or {}):
            d["pushed"][serial]["tapped"] = True  # the tap closed it: no clear push needed
    return _update(runs, set_go)


def hold(runs: Path, serial: str, tapped: bool = False) -> dict:
    """His "Wait 10 min": every step on this device stays held for HOLD_FOR, even while he's quiet."""
    now = time.time()

    def set_hold(d):
        d.setdefault("hold", {})[serial] = now + HOLD_FOR
        (d.get("go") or {}).pop(serial, None)
        if tapped and serial in (d.get("pushed") or {}):
            d["pushed"][serial]["tapped"] = True
    return _update(runs, set_hold)


def _turn_waiters(runs: Path, serial: str, now: float) -> list[dict]:
    """Chats waiting in peers.take_turn for this device (runs/turns.json "_waiters", seen in the last 10 s)."""
    try:
        table = json.loads((Path(runs) / "turns.json").read_text())
    except (OSError, ValueError):
        return []
    out = []
    for key, w in (((table.get("_waiters") or {}) if isinstance(table, dict) else {}).get(f"device:{serial}") or {}).items():
        if not isinstance(w, dict) or now - float(w.get("seen") or 0) >= 10:
            continue
        try:
            job = json.loads((Path(runs) / f"{key}.json").read_text())
        except (OSError, ValueError):
            job = {}
        who = _who(runs, key, job if isinstance(job, dict) else {})
        if who["test"]:
            continue
        out.append({**who, "serial": serial, "what": "use it next", "since": float(w.get("since") or now),
                    "how": "turn"})
    return out


def queues(runs: Path, now: float | None = None, d: dict | None = None) -> dict:
    """The queue on each device now: {serial: {"chats": [...], "since": when the first step began waiting}}: devices
    with a step waiting for him in the gate, or a chat on its wants list (how "wake"). A chat counts once."""
    now = now or time.time()
    d = d if d is not None else read(runs)
    out: dict = {}
    for e in (d.get("waiting") or {}).values():
        if not isinstance(e, dict) or now - float(e.get("seen") or 0) >= STALE or not _alive(e.get("pid")):
            continue
        q = out.setdefault(e["serial"], {"chats": [], "since": float(e.get("since") or now)})
        q["since"] = min(q["since"], float(e.get("since") or now))
        if not any((c.get("chat") or c.get("key")) == (e.get("chat") or e.get("key")) and (e.get("chat") or e.get("key"))
                   for c in q["chats"]):
            q["chats"].append({**{k: e.get(k) for k in ("chat", "key", "name", "project", "what", "since")}, "how": "gate"})
    a = away(runs, d)
    for chat, e in wants(runs, d, now).items():
        serial = e["serial"]
        if a and serial in a["devices"]:
            continue
        q = out.setdefault(serial, {"chats": [], "since": float(e.get("since") or now)})
        q["since"] = min(q["since"], float(e.get("since") or now))
        if not any((c.get("chat") or c.get("key")) == chat for c in q["chats"]):
            q["chats"].append({"chat": chat, **{k: e.get(k) for k in ("key", "name", "project", "what", "since")},
                               "how": "wake"})
    for serial, q in out.items():
        for t in _turn_waiters(runs, serial, now):
            if not any((c.get("chat") or c.get("key")) == (t.get("chat") or t.get("key")) for c in q["chats"]):
                q["chats"].append({k: t.get(k) for k in ("chat", "key", "name", "project", "what", "since", "how")})
        q["chats"].sort(key=lambda c: c.get("since") or 0)
    return out


def _lines(chats: list[dict]) -> list[str]:
    projects = [c.get("project") for c in chats]
    out = []
    for c in chats:
        who = c.get("project") or c.get("name") or "a chat"
        if projects.count(c.get("project")) > 1 and c.get("name") and c.get("name") != who:
            who = f"{who} («{c['name']}»)"
        out.append(f"{who} wants to {c.get('what') or 'use it'}")
    return out


def queue_message(runs: Path, serial: str, chats: list[dict], held_until: float = 0.0, buttons=None,
                  click: str | None = None) -> dict:
    """The one notification for a device's queue (updated in place under the tag "phone-<serial>", no second buzz).
    buttons(act) -> url of the one-time button that does it (remote.answer_code on /phone)."""
    name = device_name(runs, serial)
    n = len(chats)
    lines = _lines(chats)
    if held_until:
        title = f"Waiting until {hm(held_until)} for your {name}"
        acts = [("go", "Go ahead")]
    else:
        title = f"{n} chat{'s are' if n != 1 else ' is'} waiting for your {name}"
        acts = [("go", "Go ahead"), ("wait", "Wait 10 min")]
    msg = {"title": title, "message": "\n".join(lines), "priority": 4, "tags": ["hourglass"],
           "_meta": {"tag": f"phone-{serial}", "renotify": False, "away_ok": True, "kind": "phone-queue"}}
    actions = []
    for act, label in acts:
        url = buttons(act) if buttons else None
        if url:
            actions.append({"action": "http", "label": label, "url": url, "method": "POST", "clear": True})
    if actions:
        msg["actions"] = actions
    if click:
        msg["click"] = click
    return msg


# ---------- away ----------

def away(runs: Path, d: dict | None = None) -> dict | None:
    a = (d if d is not None else read(runs)).get("away")
    return a if isinstance(a, dict) and a.get("devices") else None


def away_for(runs: Path, serial: str, d: dict | None = None) -> dict | None:
    """The away he's on with this device, or None."""
    a = away(runs, d)
    return a if a and serial in a["devices"] else None


def _write_flag(runs: Path, serials: list[str]) -> None:
    import safefile
    try:
        if serials:
            safefile.write_atomic(flag_file(runs), "".join(s + "\n" for s in serials))
        else:
            flag_file(runs).unlink(missing_ok=True)
    except OSError:
        pass


def away_start(runs: Path, devices: list[str] | None = None, minutes: float | None = None, source: str = "page",
               said: str = "", now: float | None = None) -> dict:
    """He steps away with these devices (default: his phone) for this long. The Wi-Fi each is on is read afterwards
    (record_wifi, off the request thread)."""
    now = now or time.time()
    serials = [s for s in (devices or [default_phone()]) if real(str(s))]
    serials = list(dict.fromkeys(str(s)[:80] for s in serials))
    if not serials:
        raise ValueError("No device to be away with.")
    minutes = max(1.0, min(float(minutes or DEFAULT_MINUTES), 24 * 60.0))
    a = {"since": now, "until": now + minutes * 60, "minutes": minutes, "devices": serials, "source": str(source)[:20],
         "said": " ".join(str(said or "").split())[:200], "wifi": {}, "checks": 0, "asked": False}

    def start(d):
        old = d.get("away") if isinstance(d.get("away"), dict) else None
        if old and old.get("devices"):  # already away: the new one widens it, keeping when he left
            a["since"] = old.get("since", now)
            a["devices"] = list(dict.fromkeys(list(old["devices"]) + serials))
            a["wifi"] = old.get("wifi") or {}
        d["away"] = a
    _update(runs, start)
    _write_flag(runs, a["devices"])
    return a


def record_wifi(runs: Path, wifi=None) -> dict:
    """The Wi-Fi each away device is on as he leaves (read only; unknown is fine), for coming back by itself."""
    wifi = wifi or wifi_ssid
    a = away(runs)
    if not a:
        return {}
    got = {s: wifi(s) for s in a["devices"] if s not in (a.get("wifi") or {})}

    def put(d):
        if isinstance(d.get("away"), dict):
            d["away"].setdefault("wifi", {}).update(got)
    _update(runs, put)
    return got


def away_extend(runs: Path, minutes: float = 10) -> dict | None:
    now = time.time()

    def ext(d):
        a = d.get("away")
        if isinstance(a, dict) and a.get("devices"):
            a["until"] = max(float(a.get("until") or now), now) + max(1.0, min(float(minutes or 10), 240.0)) * 60
            a["asked"] = False
    return away(runs, _update(runs, ext))


def away_back(runs: Path, reason: str = "page", now: float | None = None) -> dict | None:
    """He's back: away ends. {"away", "held", "parked", "reason"}, or None if he wasn't away. Parked chats stay
    parked until they're started again (after_back, or the ticker once they stop)."""
    now = now or time.time()
    got = {}

    def end(d):
        a = d.get("away")
        if not isinstance(a, dict) or not a.get("devices"):
            return
        got["away"] = a
        got["held"] = list(d.get("held") or [])
        d["away"] = None
        d["held"] = []
        d.setdefault("last_away", {}).update(**{k: a.get(k) for k in ("since", "devices", "said")}, back=now,
                                             reason=reason)
        for p in (d.get("parked") or {}).values():
            p.setdefault("back", now)
        got["parked"] = dict(d.get("parked") or {})
    _update(runs, end)
    if not got:
        return None
    _write_flag(runs, (away(runs) or {}).get("devices") or [])
    return {**got, "reason": reason}


def park(runs: Path, who: dict, serials: list[str]) -> None:
    """A chat was told to leave an away device alone: started again when he's back."""
    if not who.get("chat"):
        return

    def put(d):
        p = d.setdefault("parked", {}).get(who["chat"]) or {"since": time.time()}
        p.update(name=who.get("name") or "", project=who.get("project") or "", key=who.get("key") or "",
                 devices=sorted(set(p.get("devices") or []) | set(serials)))
        p.pop("back", None)
        d["parked"][who["chat"]] = p
    try:
        _update(runs, put)
    except OSError:
        pass


def unpark(runs: Path, chat: str) -> bool:
    """Off the parked list. True only to the caller that took it off (under the state file's lock), so two at once (the
    page's I'm back and the ticker's look) can't both start it again."""
    if not chat or chat not in (read(runs).get("parked") or {}):
        return False
    got = []

    def drop(d):
        if chat in (d.get("parked") or {}):
            d["parked"].pop(chat, None)
            got.append(chat)
    try:
        _update(runs, drop)
    except OSError:
        return False
    return bool(got)


def want_add(runs: Path, who: dict, serial: str, what: str = "", since: float | None = None) -> bool:
    """This chat wants the device he's using: on its wants list until it's free (or WANT_KEEP). One entry per chat,
    the newest device it wants. Not for a test chat, an emulator, hands_off off or a quiet run (as waiting_add). A
    device he's away with parks the chat instead (it starts again when he's back). True when it's on the list."""
    chat = who.get("chat")
    test = bool(who.get("test"))  # a test chat only with AI_TEST_PHONE_WANTS (a real run's own ticker): never his glow
    if not chat or not real(serial) or (test and os.environ.get("AI_TEST_PHONE_WANTS") != "1") or \
            (not test and not queue_on()):
        return False
    if away_for(runs, serial):
        park(runs, who, [serial])
        return False
    now = time.time()

    def put(d):
        old = (d.get("wants") or {}).get(chat) or {}
        keep = old.get("serial") == serial
        d.setdefault("wants", {})[chat] = {
            "serial": serial, "what": what or old.get("what") or "use the screen",
            "since": float(old.get("since") if keep and old.get("since") else (since or now)),
            "added": float(old.get("added") or now) if keep else now,
            **{k: who.get(k) or old.get(k) or "" for k in ("key", "name", "project")}, **({"test": True} if test else {})}
    try:
        _update(runs, put)
    except OSError:
        return False
    return True


def want_drop(runs: Path, chat: str, serial: str | None = None) -> dict | None:
    """Off the wants list (its entry), or None. Only the caller that took it off gets it (under the state file's lock),
    so a chat is never steered or started twice. serial: only when it waits for that device."""
    if not chat:
        return None
    e = (read(runs).get("wants") or {}).get(chat)
    if not e or (serial and e.get("serial") != serial):
        return None
    got = []

    def drop(d):
        x = (d.get("wants") or {}).get(chat)
        if x and (not serial or x.get("serial") == serial):
            got.append(d["wants"].pop(chat))
    try:
        _update(runs, drop)
    except OSError:
        return None
    return got[0] if got else None


def wants(runs: Path, d: dict | None = None, now: float | None = None, tests: bool = False) -> dict:
    """{chat: entry} still wanted (not older than WANT_KEEP). A test chat's (a real run's) only with tests=True: his
    queue, glow and notification never show one."""
    now = now or time.time()
    return {c: e for c, e in ((d if d is not None else read(runs)).get("wants") or {}).items()
            if isinstance(e, dict) and e.get("serial") and (tests or not e.get("test"))
            and now - float(e.get("added") or e.get("since") or now) < WANT_KEEP}


def free_note(runs: Path, serial: str, how: str) -> str:
    names = names_of(runs, [serial])
    if re.search(r"[:()]", names) or len(names) > 60:  # a raw ip:port serial: the note's pattern must still read it
        names = "phone"
    return FREE_NOTE.format(owner=owner(), his="his", names=names, how=FREE_HOW.get(how, how))


def want_restore(runs: Path, chat: str) -> bool:
    """A chat whose "phone is free" note couldn't go on (its run ended asking him something, or its start was refused):
    back on the wants list as it was when the note went (the steered stash), so a later look carries it on."""
    e = (read(runs).get("steered") or {}).get(chat)
    if not isinstance(e, dict) or not e.get("serial"):
        return False

    def put(d):
        if chat not in (d.get("wants") or {}):
            d.setdefault("wants", {})[chat] = {k: v for k, v in e.items() if k != "at"}
        (d.get("steered") or {}).pop(chat, None)
    try:
        _update(runs, put)
    except OSError:
        return False
    return True


def away_note(runs: Path, a: dict, serials: list[str]) -> str:
    names = names_of(runs, serials)
    said = f" (he said: «{a['said']}»)" if a.get("said") else ""
    return AWAY_NOTE.format(owner=owner(), his="his", names=names, until=hm(float(a.get("until") or time.time())),
                            said=said)


def away_refusal(runs: Path, want: list[str], who: dict | None = None) -> str | None:
    """Before any device step (peers.needs' turns): the away note when it uses a device he's away with (the chat is
    parked), else None. A parked chat doing a device step after he's back carries on by itself: unparked."""
    serials = [w.split(":", 1)[1] for w in want or [] if w.startswith("device:")]
    serials = [s for s in serials if real(s)]
    if not serials:
        return None
    d = read(runs)
    a = away(runs, d)
    hit = [s for s in serials if a and s in a["devices"]]
    who = who or me(runs)
    if not hit:
        if who.get("chat") and who["chat"] in (d.get("parked") or {}) and not a:
            unpark(runs, who["chat"])
        return None
    park(runs, who, hit)
    return away_note(runs, a, hit)


def adb_command(argv: list[str]) -> str:
    """The adb command word in an argv ("shell", "install", "devices"), past its options."""
    i = 0
    while i < len(argv):
        w = argv[i]
        if w in ("-s", "-t", "-H", "-P", "-L"):
            i += 2
            continue
        if w.startswith("-"):
            i += 1
            continue
        return w
    return ""


def shim_refusal(runs: Path, argv: list[str], serial: str) -> str | None:
    """bin/adb, while he's away (runs/away-devices is there): any command to an away device is refused."""
    if not serial or adb_command(argv) in NOT_DEVICE or adb_command(argv) == "":
        return None
    a = away_for(runs, serial)
    if not a:
        return None
    park(runs, me(runs), [serial])
    return away_note(runs, a, [serial])


HELD_KIND = {"finished": "finished", "asks you": "asks", "may be stuck": "stuck", "failed": "failed",
             "crashed": "failed", "stopped unexpectedly": "failed", "hit its cap": "look", "stopped": "stopped"}


def held_kind(why: str) -> str | None:
    """What a held push says about its chat, for the summary: finished, asks, stuck, failed, look (a ⚠ or its cap) or
    stopped; None for one that says nothing final ("still running")."""
    why = str(why or "")
    if why in HELD_KIND:
        return HELD_KIND[why]
    return "look" if why.startswith("⚠") else None


def summary(held: list[dict], parked: dict | None = None, skipped: dict | None = None) -> str | None:
    """The one push when he's back: "While you were out: 2 chats finished · 1 asks you something · 1 may be stuck",
    only the parts that apply. Only pushes about a chat count (a digest isn't a chat), each chat once, by its last
    held push; a parked chat counts by what its held push said, or by why it wasn't started again (skipped: asks,
    failed, stopped)."""
    kinds: dict = {}
    for h in held:
        chat = h.get("chat")
        k = held_kind(h.get("why"))
        if chat and k:
            kinds[chat] = k
    for chat, k in (skipped or {}).items():
        kinds[chat] = k
    n = {k: list(kinds.values()).count(k) for k in ("finished", "asks", "stuck", "failed", "look", "stopped")}
    parts = []
    if n["finished"]:
        parts.append(f"{n['finished']} chat{'s' if n['finished'] != 1 else ''} finished")
    if n["asks"]:
        parts.append(f"{n['asks']} ask{'s' if n['asks'] == 1 else ''} you something")
    if n["stuck"]:
        parts.append(f"{n['stuck']} may be stuck")
    if n["failed"]:
        parts.append(f"{n['failed']} failed")
    if n["look"]:
        parts.append(f"{n['look']} need{'s' if n['look'] == 1 else ''} a look")
    if n["stopped"]:
        parts.append(f"{n['stopped']} stopped")
    return "While you were out: " + " · ".join(parts) if parts else None


def hold_push(runs: Path, message: dict) -> bool:
    """remote.send_out while he's away: the push is kept for the summary instead (True). Sent (False): the queue's and
    away's own, his own receipts (away_ok), and the reminders he set (why "reminder": a chat's Remind me and a line's;
    he took the phone and they're for a time he picked). Held: finished, asks you, may be stuck, still running, the
    digest."""
    meta = message.get("_meta") or {}
    if meta.get("away_ok") or meta.get("why") == "reminder":
        return False
    try:
        if not away(runs):
            return False
        item = {"title": str(message.get("title") or "")[:200], "why": str(meta.get("why") or ""),
                "chat": str(meta.get("chat_id") or ""), "name": str(meta.get("chat") or "")[:120], "at": time.time()}

        def put(d):
            d.setdefault("held", []).append(item)
            d["held"] = d["held"][-200:]
        _update(runs, put)
        return True
    except Exception:  # noqa: BLE001  a push is never lost over this
        return False


# ---------- the device side: Gesture Control's glow and the Wi-Fi ----------

def _adb() -> str:
    return os.environ.get("AI_REAL_ADB") or "adb"


def glow_cmd(serial: str, op: str, count: int = 0, ttl: int = GLOW_TTL, strength: int = GLOW_STRENGTH,
             breath: int = GLOW_BREATH, timeout: float = 8.0, seconds: int = 0) -> str | None:
    """Run Gesture Control's phone-queue hook (show, hide, status, pause <seconds>). Its reply, or None when adb itself
    failed (timed out, couldn't start, or said the device is offline, not found or unauthorized): then nothing is
    known about the glow, which is not the same as a reply without a "Phone queue: " line (an older build)."""
    args = [op] + ([str(count), str(ttl), str(strength), str(breath)] if op == "show" else
                   [str(max(1, min(300, int(seconds or 1))))] if op == "pause" else [])
    try:
        p = subprocess.run([_adb(), "-s", serial, "shell", "dumpsys", "activity", "service", GC, "phone-queue", *args],
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    out = (p.stdout or "") + (p.stderr or "")
    if not out.strip() or (p.returncode != 0 and ADB_FAILED.search(out)):
        return None
    return out


ADB_FAILED = re.compile(r"^(adb: |error: )|device (offline|unauthorized|not found|still authorizing)|no devices|"
                        r"closed$|protocol fault", re.M | re.I)


def flashed(reply: str | None) -> bool:
    """Gesture Control's reply says this show flashed ("Phone queue: showing n=2 ttl=90 flash=yes"): the first show,
    the glow back after it was off, or more chats waiting than it showed."""
    return bool(reply) and any(ln.startswith(GLOW_LINE) and "flash=yes" in ln for ln in reply.splitlines())


def has_glow(reply: str | None) -> bool:
    """A reply from a build with the glow: one line starting "Phone queue: " (an older build prints its general dump
    without one; a phone without the service says "No services match")."""
    return bool(reply) and any(ln.startswith(GLOW_LINE) for ln in reply.splitlines())


def wifi_ssid(serial: str, timeout: float = 6.0) -> str | None:
    """The Wi-Fi network the device is on (read only), or None when it isn't on one or can't say."""
    try:
        out = subprocess.run([_adb(), "-s", serial, "shell", "cmd", "wifi", "status"], capture_output=True, text=True,
                             timeout=timeout).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'connected to "([^"]*)"', out) or re.search(r'\bSSID: "([^"]*)"', out)
    ssid = m.group(1).strip() if m else ""
    return ssid if ssid and ssid != "<unknown ssid>" else None


def _settings() -> dict:
    try:
        import settings
        return settings.load()
    except Exception:  # noqa: BLE001
        return {}


# ---------- the server's ticker ----------

def tick(runs: Path, now: float | None = None, send=None, clear=None, glow=None, wifi=None, idle=None, running=None,
         wake=None, buttons=None, click=None, ended=None, on: bool | None = None, quiet_: bool | None = None,
         clock=None, recording=None, free=None, steer=None, wants_ended=None) -> dict:
    """One look, in the server's ticker thread (never a request): glows shown, refreshed and hidden, the queue's
    notification sent, updated and closed, Go ahead and Wait 10 min ended, away's return conditions checked and the
    parked chats started again. Every outside call is a hook (tests fake them):
      send(message), glow(serial, op, count) -> reply (None: adb failed), wifi(serial) -> ssid, idle() -> s since Mac
      input, running() -> set of running chats, wake(chat, note), ended(chat) -> "asks" | "failed" | "stopped" | None,
      buttons(serial, act) -> url, click(path) -> url. (clear is no longer used: the queue's notification is closed
      by a silent "free" one under its tag, which sw.js closes after DONE_CLOSE s.)
      clock() -> the time now (when idle() was read; a tick given its `now` and no clock reads it as `now`),
      recording(serial) -> True while an adb screenrecord for that device runs on the Mac.
      free(serial) -> "go" | "off" | "quiet" | None: the device is free for the wants list (free_pass); steer(chat,
      key, note) -> True when the note went to its running job.
    A quiet (test) server does nothing here at all. What it did, for the log and tests."""
    if clock is None:
        clock = (lambda: now) if now else time.time
    now = now or time.time()
    did: dict = {"glow": [], "push": [], "done": [], "back": None, "woke": [], "extended": False, "asked": False,
                 "failed": []}
    quiet_ = quiet() if quiet_ is None else quiet_
    if quiet_:  # a test server (AI_QUIET) never hides his glow, closes his notification or wakes his chats
        return did
    if on is None:
        try:
            import handsoff
            on = handsoff.on()
        except Exception:  # noqa: BLE001
            on = True
    send = send or (lambda m: None)
    glow = glow or (lambda serial, op, count=0, **kw: None)
    if free:  # hands-off switched off: ai doesn't wait for him any more, so a listed chat carries on now
        did["freed"] = free_pass(runs, now, free if on else (lambda s: "handsoff"), running=running, wake=wake,
                                 steer=steer, ended=wants_ended or ended)
    d = read(runs)
    qs = queues(runs, now, d) if on else {}
    s = _settings()
    strength = int(s.get("phone_queue_strength") or GLOW_STRENGTH)
    breath = int(s.get("phone_queue_breath") or GLOW_BREATH)

    glows = dict(d.get("glow") or {})
    pushed = dict(d.get("pushed") or {})
    known = dict(d.get("gc") or {})  # {serial: {"has", "at"}}: what the last clear reply said about the glow
    seqs = dict(d.get("seq") or {})  # {serial: n}: the last queue notification's number for that device
    # a recording with no --time-limit (pause_for_capture paused the glow RECORD_FIRST s): paused again every
    # RECORD_AGAIN s while its adb screenrecord still runs on the Mac; once it ended, the pause runs out by itself (C6)
    recs = dict(d.get("recording") or {})
    repaused: dict = {}
    did["repaused"] = []
    for serial, r in list(recs.items()):
        g = glows.get(serial)
        if not isinstance(r, dict) or not g or g.get("has") is False or now - float(r.get("since") or 0) >= RECORD_MOST:
            recs.pop(serial)
            continue
        if now - float(r.get("at") or 0) < RECORD_AGAIN:
            continue
        if not (recording(serial) if recording else False):
            recs.pop(serial)  # it ended (or was stopped early): the glow comes back when the pause runs out
            continue
        reply = glow(serial, "pause", seconds=RECORD_FIRST)
        if reply and "paused" in reply:
            repaused[serial] = now + RECORD_FIRST
            recs[serial] = {**r, "at": now}
            glows[serial] = {**g, "until": max(float(g.get("until") or 0), now + RECORD_FIRST + PAUSE_KEEP)}
            did["repaused"].append(serial)
        # else (adb failed): asked again at the next look, with the pause's last 10 s still to go

    def numbered(serial, msg):  # every queue push carries the device's next number: sw.js never lets an older one
        # (arriving late) replace or close a newer one. Counted from the clock in ms, so it keeps rising even if the
        # state file is lost (a phone's notification or worker still holding a high number would hide every new one)
        seqs[serial] = max(int(seqs.get(serial) or 0) + 1, int(now * 1000))
        msg["_meta"]["seq"] = seqs[serial]
        return msg
    flashes: set = set()  # devices whose glow flashed in this look: their notification alerts again (the watch too)
    for serial in sorted(set(qs) | set(glows) | set(pushed)):
        q = qs.get(serial)
        held = float((d.get("hold") or {}).get(serial) or 0)
        held = held if held > now else 0.0
        going = float((d.get("go") or {}).get(serial) or 0) > now
        due = bool(q) and now - q["since"] >= GLOW_AFTER and not going
        count = len(q["chats"]) if q else 0
        # the glow: on while the queue shows (not during Wait 10 min)
        g = glows.get(serial)
        paused = max(float((d.get("paused") or {}).get(serial) or 0), repaused.get(serial, 0.0)) > now
        if due and not held:
            at = float((g or {}).get("at") or 0)
            fresh = g and g.get("count") == count and now - at < GLOW_EVERY
            no_glow = g and g.get("has") is False and g.get("count") == count and now - at < NO_GLOW_AGAIN
            # two adb failures in a row on this device: its next glow call waits a minute (a flaky link isn't hammered),
            # but it ends so that the next call comes at the latest FAIL_MARGIN s before the last good show's TTL runs
            # out (looks every TICK_EVERY s): a glow Gesture Control let expire would come back with a flash at the
            # same count (C5). Once that TTL is over anyway, the rest is a minute again.
            good = float((g or {}).get("good") or 0)
            # its life on the phone: the TTL from the last good show, or longer after a capture pause (C2's "until")
            life = max(good + GLOW_TTL, float((g or {}).get("until") or 0)) if good else 0.0
            saving = bool(good) and life - FAIL_MARGIN - TICK_EVERY < now < life
            resting = (g and int(g.get("fails") or 0) >= 2 and now - float(g.get("failed") or 0) < FAIL_REST
                       and not saving)
            # a screenshot or recording asked the glow to step aside (pause_for_capture): no show at all until that
            # ends, not even a refresh (Gesture Control would end the pause and put the glow in the picture); a count
            # that rose meanwhile is shown, with its flash, at the first look after
            # still waiting this moment: a step that just got its go hid the glow itself (leave) and must not see it
            # come back over its screenshot
            if paused:
                pass
            elif not fresh and not no_glow and not resting and _still_wanted(runs, serial, now):
                reply = glow(serial, "show", count, strength=strength, breath=breath)
                if reply is None:  # adb failed: nothing learnt; asked again at the next look, and hidden when it empties
                    fails = int((g or {}).get("fails") or 0) + 1
                    was = (g or {}).get("has") if g else (known.get(serial) or {}).get("has")
                    if was is False:  # known to have no glow (an older build): its back-off goes on as if it said so
                        glows[serial] = {**(g or {}), "count": count, "at": now, "has": False, "failed": now,
                                         "fails": fails}
                    else:  # (the last good show's time kept: the rest must end before its TTL does)
                        last_good = (g or {}).get("good") or ((g or {}).get("at") if (g or {}).get("has") else 0)
                        glows[serial] = {"count": None, "at": 0, "has": (g or {}).get("has"), "failed": now,
                                         "fails": fails, **({"good": last_good} if last_good else {}),
                                         **({"until": g["until"]} if (g or {}).get("until") else {})}
                    did["failed"].append(serial)
                else:
                    has = has_glow(reply)
                    glows[serial] = {"count": count, "at": now, "has": has}
                    known[serial] = {"has": has, "at": now}
                    if flashed(reply):
                        flashes.add(serial)
                did["glow"].append((serial, "show", count))
        elif g:
            if g.get("has") is not False:  # shown, or unknown after a failed show: hidden all the same
                glow(serial, "hide", 0)
                did["glow"].append((serial, "hide", 0))
            glows.pop(serial, None)
            recs.pop(serial, None)  # no glow to keep out of a recording
        # the notification: one per device, updated in place. It alerts (sound, buzz, and on his watch: Rohit,
        # 2026-11-25, "whenever the flashes and the edge light comes, the notification is also sent... I wear my watch")
        # whenever the glow flashes (Gesture Control's reply says flash=yes), the first time, and when more chats wait
        # or it comes back after Wait 10 min (a phone with no glow too); any other change is a silent update
        p = pushed.get(serial)
        want = "wait" if (q and held) else "queue" if due else None
        if want:
            lines = _lines(q["chats"])
            sig = [want, count, lines, round(held)]
            alerted = int((p or {}).get("alerted", (p or {}).get("count") or 0))
            alert = want == "queue" and (not p or p.get("state") != "queue" or count > alerted
                                         or (serial in flashes and now - float((p or {}).get("alert_at") or 0) > ALERT_GAP))
            if not p or p.get("sig") != sig or alert:
                if p and p.get("tapped") and want == "wait":  # his Wait 10 min tap closed it: the page strip says until
                    pushed[serial] = {**p, "sig": sig, "state": want}
                else:
                    msg = queue_message(runs, serial, q["chats"], held,
                                        buttons=(lambda act, s_=serial: buttons(s_, act)) if buttons else None,
                                        click=(click("/") or None) if click else None)
                    if alert:  # shown again with its sound and buzz, under the same tag (still one notification)
                        msg["_meta"]["renotify"] = True
                    elif p:  # an update: silent (it may be a new one if he swiped the last away), and not through ntfy
                        msg["_meta"].update(update=True, silent=True)
                    send(numbered(serial, msg))
                    pushed[serial] = {"sig": sig, "at": now, "count": count, "state": want, "seq": seqs[serial],
                                      **({"alerted": count, "alert_at": now} if alert else
                                         {k: p[k] for k in ("alerted", "alert_at") if p and k in p})}
                    did["push"].append((serial, want, count))
                    if alert:
                        did.setdefault("alerts", []).append((serial, count))
        elif p:
            if not p.get("tapped"):  # a silent "free" one replaces it and closes itself (no blank clear push)
                send(numbered(serial, done_message(runs, serial)))
                did["done"].append(serial)
            pushed.pop(serial, None)

    a = away(runs, d)
    back_reason = None
    mac: dict = {}
    extend_to = None
    if a:
        since = float(a.get("since") or now)
        quiet_for = idle() if idle else None
        # the moment the idle was READ, not the tick's start: adb calls earlier in this tick (a slow show, a Wi-Fi look)
        # can take seconds, and an event's time worked out from the tick's start would drift by them (C1)
        t_read = clock()
        if quiet_for is not None:  # the Mac: idle a while first (he left), then input at two different moments
            left = bool(a.get("left"))
            seen, event = a.get("input_at"), a.get("input_event")
            if seen is not None and event is None:  # (a look noted before C1: its event time is unknown, start over)
                seen = None
            if quiet_for >= MAC_LEFT:  # he left (again): what was seen before doesn't count
                left, seen, event = True, None, None
            elif quiet_for < MAC_ACTIVE and left:
                e = t_read - quiet_for  # when that input happened, on the Mac's own clock
                if seen is None:
                    seen, event = t_read, e  # input before this look (one HID event, maybe a stray one)
                elif e > float(event) + MAC_SLACK and t_read - float(seen) >= MAC_TWICE:
                    # back only when this look's input is a DIFFERENT, later event than the one remembered: a single
                    # event gives the same event time at every look (read time minus idle), however long a tick takes
                    back_reason = "mac"
            mac = {"left": left, "input_at": seen, "input_event": event}
        if back_reason:
            pass
        elif now - since >= AWAY_END:
            back_reason = "hours"
        elif now >= float(a.get("until") or now):
            start = a.get("wifi") or {}
            looked = [x for x in a["devices"] if start.get(x)]  # devices whose Wi-Fi was read as he left
            if not looked:  # none read: the time alone ends it
                back_reason = "time"
            elif wifi and all(wifi(x) == start[x] for x in looked):
                back_reason = "wifi"
            elif now - since < AWAY_MOST:
                extend_to = now + EXTEND  # not home yet, or can't tell: one look per EXTEND
            else:
                if not a.get("asked"):
                    back_url = buttons("", "back") if buttons else None
                    send({"title": "Still away? ai is holding phone steps",
                          "message": f"Since {hm(since)}: steps on your {names_of(runs, a['devices'])} wait for you.",
                          "priority": 4, "tags": ["runner"], "_meta": {"tag": "away", "away_ok": True, "kind": "away"},
                          **({"actions": [{"action": "http", "label": "I'm back", "url": back_url, "method": "POST",
                                           "clear": True}]} if back_url else {}),
                          **({"click": click("/")} if click and click("/") else {})})
                    did["asked"] = True
                extend_to = now + LOOK_LATE  # then a look every half hour, never every tick
            did["extended"] = bool(extend_to)

    def save(x):
        # a capture pause noted meanwhile (pause_for_capture) lengthened the glow's life on the record this tick read
        # before it: kept on the same show
        for k, v in list(glows.items()):
            o = (x.get("glow") or {}).get(k)
            if (isinstance(o, dict) and o.get("at") == v.get("at")
                    and float(o.get("until") or 0) > float(v.get("until") or 0)):
                glows[k] = {**v, "until": o["until"]}
        x["glow"] = glows
        x["gc"] = known
        old_seq = x.get("seq") or {}
        x["seq"] = {k: max(int(v or 0), int(old_seq.get(k) or 0)) for k, v in {**old_seq, **seqs}.items()}
        # the tap flag may have been set by a button meanwhile, on the notification still showing: kept
        for k, v in pushed.items():
            old = (x.get("pushed") or {}).get(k) or {}
            if old.get("tapped") and old.get("at") == v.get("at"):
                v["tapped"] = True
        x["pushed"] = pushed
        x["go"] = {k: v for k, v in (x.get("go") or {}).items() if float(v or 0) > now}
        x["hold"] = {k: v for k, v in (x.get("hold") or {}).items() if float(v or 0) > now}
        x["paused"] = {k: v for k, v in (x.get("paused") or {}).items() if float(v or 0) > now}
        for k, v in repaused.items():
            x["paused"][k] = max(float(x["paused"].get(k) or 0), v)
        # recordings: what this tick dropped or paused again, on the same recording (one noted meanwhile is kept)
        xr = {k: v for k, v in (x.get("recording") or {}).items() if isinstance(v, dict)}
        for k, was in (d.get("recording") or {}).items():
            if not isinstance(was, dict) or (xr.get(k) or {}).get("since") != was.get("since"):
                continue
            if k in recs:
                xr[k] = {**xr[k], "at": max(float(xr[k].get("at") or 0), float(recs[k].get("at") or 0))}
            else:
                xr.pop(k, None)
        x["recording"] = xr
        x["waiting"] = {k: v for k, v in (x.get("waiting") or {}).items()
                        if isinstance(v, dict) and now - float(v.get("seen") or 0) < STALE * 3}
        ax = x.get("away")
        if isinstance(ax, dict) and ax.get("devices"):
            if did["asked"]:
                ax["asked"] = True
            if extend_to:
                ax["until"] = extend_to
                ax["checks"] = int(ax.get("checks") or 0) + 1
            ax.update(mac)
        x["parked"] = {k: v for k, v in (x.get("parked") or {}).items()  # (kept however long he's away)
                       if not v.get("back") or now - float(v["back"]) < PARK_KEEP}
        x["wants"] = wants(runs, x, now, tests=True)  # (a need older than WANT_KEEP is stale: dropped)
        x["steered"] = {k: v for k, v in (x.get("steered") or {}).items()  # (kept 10 min for want_restore)
                        if isinstance(v, dict) and now - float(v.get("at") or 0) < 600}
    _update(runs, save)
    _write_glow_flag(runs, [k for k, v in glows.items() if v.get("has") is not False])

    if back_reason:
        got = away_back(runs, back_reason, now)
        if got:
            did["back"] = back_reason
            did["woke"] = after_back(runs, got, send=send, wake=wake, running=running, click=click, ended=ended)
    elif not a and wake and running:  # parked chats still running when he came back: started once they stop
        did["woke"] = wake_parked(runs, wake, running, ended=ended)
    return did


_LOOKED: dict = {}  # {serial: (when, answer)}: the free look's last answer, so a device is asked once per FREE_EVERY


def free_pass(runs: Path, now: float, free, running=None, wake=None, steer=None, ended=None,
              tests: bool = False) -> list[tuple]:
    """The wants list, in the ticker: for each device a chat wants (not one he's away with, not under his Wait 10 min,
    listed at least handsoff.QUIET), when it's free the oldest chat waiting for it, one per device per look, is taken
    off the list and told: its running job gets FREE_NOTE (steer, read after its current step); a chat whose turn ended
    starts again with it (wake), unless it asks him something, failed or he stopped it. A chat whose own step waits in
    the gate for that device is left alone: that step goes on by itself. [(chat, serial, "steered"|"woke"|why)]."""
    from handsoff import QUIET
    d = read(runs)
    listed = wants(runs, d, now, tests=tests)
    if not listed:
        return []
    a = away(runs, d)
    gate = {(e.get("chat") or e.get("key")) for e in (d.get("waiting") or {}).values()
            if isinstance(e, dict) and now - float(e.get("seen") or 0) < STALE and _alive(e.get("pid"))}
    by: dict = {}
    for chat, e in sorted(listed.items(), key=lambda x: float(x[1].get("since") or 0)):
        if chat in gate or (e.get("key") and e["key"] in gate):
            continue
        by.setdefault(e["serial"], []).append((chat, e))
    did = []
    busy = None
    for serial, chats in by.items():
        if a and serial in a["devices"]:
            continue
        if hold_until(runs, serial, d):
            continue
        if now - min(float(e.get("added") or e.get("since") or now) for _, e in chats) < QUIET:
            continue  # (just listed: he was on it a moment ago)
        how = "go" if go_until(runs, serial, d) else None
        if not how:
            online = _ONLINE.get("serials")
            if online is not None and serial not in online and now - float(_ONLINE.get("at") or 0) < 120:
                continue  # (not on adb this minute: nothing to read)
            at, ans = _LOOKED.get(serial, (0.0, None))
            if now - at >= (FREE_REST if ans == "unread" else FREE_EVERY):
                try:
                    ans = free(serial)
                except Exception:  # noqa: BLE001  (an adb hiccup: not free this time)
                    ans = "unread"
                _LOOKED[serial] = (now, ans if ans is not None else "busy")
            how = ans if ans in FREE_HOW else None
        if not how:
            continue
        if busy is None:
            busy = running() if running else set()
        for chat, e in chats:
            if not want_drop(runs, chat, serial):  # another caller took it
                continue
            _LOOKED.pop(serial, None)  # the next chat for it is looked at afresh
            note = free_note(runs, serial, how)
            _stash(runs, chat, e, now)  # (put back by want_restore if its note can't go on)
            if chat in busy:
                try:
                    ok = steer(chat, e.get("key") or "", note) if steer else False
                except Exception:  # noqa: BLE001
                    ok = False
                did.append((chat, serial, "steered" if ok else "not steered"))
                if not ok:  # its run was ending: started again once it has ended (back on the list, as it was)
                    want_add(runs, {"chat": chat, **{k: e.get(k) for k in ("key", "name", "project")}}, serial,
                             e.get("what") or "", e.get("since"))
                break
            try:
                why = ended(chat) if ended else None
            except Exception:  # noqa: BLE001
                why = None
            if why:
                did.append((chat, serial, why))
                continue  # (it asks him, failed or he stopped it: not started; the next chat for this device may go)
            try:
                if wake:
                    wake(chat, note)
                did.append((chat, serial, "woke"))
            except Exception as exc:  # noqa: BLE001
                print(f"starting chat {chat} for its free {serial} failed: {exc}", flush=True)
                did.append((chat, serial, "failed"))
            break
    return did


def _stash(runs: Path, chat: str, e: dict, now: float) -> None:
    def put(d):
        d.setdefault("steered", {})[chat] = {**e, "at": now}
    try:
        _update(runs, put)
    except OSError:
        pass


def _still_wanted(runs: Path, serial: str, now: float) -> bool:
    """Right before a show, from the file as it is now: a step still waits there (one that just got its go hid the
    glow itself, leave), and no screenshot has just asked the glow to step aside (pause_for_capture)."""
    d = read(runs)
    return bool(queues(runs, d=d).get(serial)) and float((d.get("paused") or {}).get(serial) or 0) <= now


def done_message(runs: Path, serial: str) -> dict:
    """When a device's queue resolves: a silent notification under the queue's tag replaces the one showing, and sw.js
    closes it after DONE_CLOSE s (a shown one never counts against Chrome's silent pushes; a blank clear did)."""
    # priority 3: sent as an urgent push (still silent). At 2 ("normal") a phone with the ai app frozen in the background
    # held it back, so the "waiting" notification stayed on his phone and watch (seen on his Pixel, 2026-11-25)
    return {"title": f"✓ Your {device_name(runs, serial)} is free for the chats", "message": "", "priority": 3,
            "tags": ["white_check_mark"],
            "_meta": {"tag": f"phone-{serial}", "renotify": False, "silent": True, "update": True, "away_ok": True,
                      "kind": "phone-queue", "close_after": DONE_CLOSE}}


def glow_flag_file(runs: Path) -> Path:
    return Path(runs) / "glow-devices"


def _write_glow_flag(runs: Path, serials: list[str]) -> None:
    """runs/glow-devices: the devices whose glow may be showing, one per line, so bin/adb can tell from the shell alone
    that a screenshot there must ask the glow to step aside first."""
    f = glow_flag_file(runs)
    want = "".join(s + "\n" for s in sorted(serials))
    try:
        have = f.read_text() if f.exists() else ""
        if have == want:
            return
        if want:
            import safefile
            safefile.write_atomic(f, want)
        else:
            f.unlink(missing_ok=True)
    except OSError:
        pass


def leave(runs: Path, wid: str | None, glow=None) -> bool:
    """A waiting step got its go (he stopped, or Go ahead) and is about to run: it leaves the queue, and when it was
    the last one waiting on that device and a glow was shown there, the glow is hidden now, from the job that holds the
    device's turn, so the step and its screenshot never see it (the ticker would take up to a tick and an adb call).
    True when it hid one."""
    if not wid:
        return False
    got: dict = {}

    def drop(d):
        e = (d.get("waiting") or {}).pop(wid, None)
        if not isinstance(e, dict):
            return
        serial = e.get("serial")
        now = time.time()
        others = [o for o in (d.get("waiting") or {}).values() if isinstance(o, dict) and o.get("serial") == serial
                  and now - float(o.get("seen") or 0) < STALE and _alive(o.get("pid"))]
        others += [w for c, w in wants(runs, d, now).items() if w.get("serial") == serial and c != e.get("chat")]
        g = (d.get("glow") or {}).get(serial)
        if not others and g and g.get("has") is not False:
            got["serial"], got["glow"] = serial, d["glow"].pop(serial)
    try:
        _update(runs, drop)
    except OSError:
        return False
    if not got:
        return False
    reply = (glow or glow_cmd)(got["serial"], "hide")
    if reply is None:  # adb failed: put it back, so the ticker hides it at its next look
        def back(d):
            d.setdefault("glow", {}).setdefault(got["serial"], got["glow"])
        try:
            _update(runs, back)
        except OSError:
            pass
        return False
    try:
        _write_glow_flag(runs, [k for k, v in (read(runs).get("glow") or {}).items() if v.get("has") is not False])
    except Exception:  # noqa: BLE001
        pass
    return True


def capture_seconds(argv: list[str]) -> int | None:
    """An adb screenshot or screen recording: how long the glow should step aside (CAPTURE_PAUSE for a screencap, a
    recording's --time-limit or RECORD_PAUSE); None for anything else."""
    words = [w for a in argv for w in str(a).split()]
    if "screenrecord" in words:
        i = words.index("screenrecord")
        for k, w in enumerate(words[i:], i):
            m = re.fullmatch(r"--time-limit(?:=(\d+))?", w)
            if m:
                v = m.group(1) or (words[k + 1] if k + 1 < len(words) else "")
                if str(v).isdigit():
                    return max(1, min(300, int(v) + 2))
        return RECORD_PAUSE
    if "screencap" in words:
        return CAPTURE_PAUSE
    return None


def record_open(argv: list[str]) -> bool:
    """A screen recording with no --time-limit of its own (adb's default runs up to 3 minutes, or until it's
    stopped): paused RECORD_FIRST s at a time while it runs, not RECORD_PAUSE in one go."""
    words = [w for a in argv for w in str(a).split()]
    if "screenrecord" not in words:
        return False
    return not any(re.fullmatch(r"--time-limit(?:=\d+)?", w) for w in words[words.index("screenrecord"):])


def screenrecord_for(serial: str, lines: list[str]) -> bool:
    """From the Mac's process list: an adb screenrecord for this device still runs (`adb ... -s <serial> ...
    screenrecord`, or one naming no device, which can't be told apart: kept paused)."""
    for ln in lines:
        if not re.search(r"(^|[/\s])adb(\s|$)", ln) or not re.search(r"\bscreenrecord\b", ln):
            continue
        m = re.search(r"\s-s\s+(\S+)", ln)
        if not m or m.group(1) == serial:
            return True
    return False


def screenrecord_running(serial: str) -> bool:
    """The ticker's look (pgrep's job, done with ps so it can be read in one place): False when it can't look."""
    try:
        out = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, timeout=5).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return False
    return screenrecord_for(serial, out.splitlines())


def glow_life(g: dict) -> float:
    """When a glow shown here would run out on the phone: its TTL from the last show, or longer when a capture pause
    made Gesture Control keep it (at least the pause + PAUSE_KEEP s, noted as "until" by pause_for_capture, C2)."""
    return max(float(g.get("at") or 0) + GLOW_TTL, float(g.get("until") or 0))


def glow_showing(runs: Path, serial: str, now: float | None = None) -> bool:
    g = (read(runs).get("glow") or {}).get(serial)
    return bool(g) and g.get("has") is not False and (not g.get("at") or (now or time.time()) < glow_life(g))


def pause_for_capture(runs: Path, serial: str, argv: list[str], glow=None, settle: float = 0.25) -> bool:
    """Before a screenshot or recording on a device whose glow is showing: `phone-queue pause <s>`, so the picture is
    clean; the glow comes back by itself, without a flash (Gesture Control). True when it was asked."""
    sec = capture_seconds(argv)
    if not sec or not real(serial) or not glow_showing(runs, serial):
        return False
    open_ended = record_open(argv)
    if open_ended:  # paused a minute at a time while the recording runs (the ticker asks again), never 3 min blind
        sec = RECORD_FIRST
    # noted for the ticker BEFORE Gesture Control is asked (so no look between the two can send a show, which would end
    # the pause and put the glow in the picture): no show for this device until the pause is over. Gesture Control
    # keeps the glow's TTL at least the pause + 30 s, so it can't lapse meanwhile. Taken back if it didn't pause.
    until = time.time() + sec
    was: dict = {}

    def note(d):
        p = d.setdefault("paused", {})
        p[serial] = max(float(p.get(serial) or 0), until)
        if open_ended:
            d.setdefault("recording", {})[serial] = {"since": until - sec, "at": until - sec}
        g = (d.get("glow") or {}).get(serial)
        if isinstance(g, dict):  # the glow lives at least until the pause ends + PAUSE_KEEP s (G5): a screenshot right
            was["until"] = g.get("until")  # after a long recording is still paused
            g["until"] = max(float(g.get("until") or 0), until + PAUSE_KEEP)

    def undo(d):
        p = d.get("paused") or {}
        if float(p.get(serial) or 0) == until:
            p.pop(serial, None)
        r = (d.get("recording") or {}).get(serial)
        if open_ended and isinstance(r, dict) and r.get("since") == until - sec:
            d["recording"].pop(serial, None)
        g = (d.get("glow") or {}).get(serial)
        if "until" in was and isinstance(g, dict) and g.get("until") == max(float(was["until"] or 0), until + PAUSE_KEEP):
            if was["until"] is None:
                g.pop("until", None)
            else:
                g["until"] = was["until"]
    try:
        _update(runs, note)
    except OSError:
        pass
    reply = (glow or glow_cmd)(serial, "pause", seconds=sec)
    if reply and "paused" in reply:
        if settle:
            time.sleep(settle)  # the window goes at the next frame
    else:
        try:
            _update(runs, undo)
        except OSError:
            pass
    return reply is not None


def can_reach(runs: Path, serial: str) -> bool:
    """Something can call him about this device while a step waits: a push channel (the phone remote on with an ntfy
    topic) or a glow known on it."""
    try:
        if ((read(runs).get("gc") or {}).get(serial) or {}).get("has") is True:
            return True
    except Exception:  # noqa: BLE001
        pass
    s = _settings()
    if not s.get("phone_remote"):
        return False
    try:
        import remote
        return bool(remote.ntfy_topic(s))
    except Exception:  # noqa: BLE001
        return bool(s.get("ntfy_topic"))


def wake_parked(runs: Path, wake, running, ended=None, skipped: dict | None = None) -> list[str]:
    """Each parked chat that isn't running starts again (he's back), quiet when it's a test chat (wake's own care).
    One whose last run ended asking him something, failed or was stopped by him isn't: it's unparked and put in
    skipped ({chat: "asks" | "failed" | "stopped"}) for the summary. Each is started by the one caller that unparked
    it, so never twice."""
    if away(runs):
        return []
    parked = read(runs).get("parked") or {}
    if not parked:
        return []
    busy = running() if running else set()
    woke = []
    for chat, p in parked.items():
        if chat in busy:
            continue
        try:
            why = ended(chat) if ended else None
        except Exception:  # noqa: BLE001
            why = None
        if not unpark(runs, chat):  # another caller took it
            continue
        if why:
            if skipped is not None:
                skipped[chat] = why
            continue
        try:
            wake(chat, BACK_NOTE.format(owner=owner(), his="his", names=names_of(runs, p.get("devices") or [])))
            woke.append(chat)
        except Exception as exc:  # noqa: BLE001
            print(f"starting parked chat {chat} again failed: {exc}", flush=True)
    return woke


BACK_WORDS = {"mac": "Away ended: you used the Mac", "time": "Away ended: your time was up",
              "wifi": "Away ended: your {names} is back on its Wi-Fi", "hours": "Away ended after 6 hours"}


def after_back(runs: Path, got: dict, send=None, wake=None, running=None, click=None, ended=None) -> list[str]:
    """He's back (away_back's result): the parked chats start again and one push sums up what was held (after 6 hours
    that push says away ended)."""
    skipped: dict = {}
    woke = wake_parked(runs, wake, running, ended=ended, skipped=skipped) if wake else []
    text = summary(got.get("held") or [], got.get("parked") or {}, skipped)
    hours = got.get("reason") == "hours"
    if (text or hours) and send:
        names = []
        for h in got.get("held") or []:
            if not h.get("chat") or not held_kind(h.get("why")):
                continue
            line = f"«{h.get('name') or 'a chat'}» {h.get('why')}"
            if line not in names:
                names.append(line)
        body = "\n".join(names[-6:])
        if hours:
            body = ((text or "") + ("\n" + body if body else "")).strip() or "Phone steps run again."
        msg = {"title": BACK_WORDS["hours"] if hours else text, "message": body, "priority": 3, "tags": ["wave"],
               "_meta": {"tag": "away", "away_ok": True, "kind": "away"}}
        page = click("/") if click else None
        if page:
            msg["click"] = page
        send(msg)
    return woke


def payload(runs: Path, now: float | None = None) -> dict:
    """GET /api/phonequeue: what the page's strips, the Away pop and a parked chat's row show. Reads files only."""
    now = now or time.time()
    d = read(runs)
    on = queue_on()
    a = away(runs, d)
    out_away = None
    if a:
        out_away = {"since": a.get("since"), "until": a.get("until"), "until_hm": hm(float(a.get("until") or now)),
                    "devices": [{"serial": s, "name": device_name(runs, s)} for s in a["devices"]],
                    "names": names_of(runs, a["devices"]), "said": a.get("said") or "", "source": a.get("source") or "",
                    "asked": bool(a.get("asked"))}
    qlist = []
    for serial, q in (queues(runs, now, d) if on else {}).items():
        held = hold_until(runs, serial, d)
        goes = go_until(runs, serial, d)
        qlist.append({"serial": serial, "name": device_name(runs, serial), "count": len(q["chats"]),
                      "since": q["since"], "showing": now - q["since"] >= GLOW_AFTER and not goes,
                      "hold_until": held or None, "hold_hm": hm(held) if held else None, "go_until": goes or None,
                      "chats": [{k: c.get(k) for k in ("chat", "name", "project", "what", "since", "how")}
                                for c in q["chats"]]})
    parked = [{"chat": c, "name": p.get("name") or "", "project": p.get("project") or "", "since": p.get("since"),
               "devices": p.get("devices") or []} for c, p in (d.get("parked") or {}).items()]
    # how the last away ended, for a quarter of an hour: the page says it when it ended by itself ("you used the Mac")
    last = d.get("last_away") if isinstance(d.get("last_away"), dict) else {}
    ended = None
    if not a and last.get("back") and now - float(last["back"]) < 900:
        words = BACK_WORDS.get(str(last.get("reason") or ""), "")
        ended = {"reason": last.get("reason"), "back": last.get("back"),
                 "words": words.format(names=names_of(runs, list(last.get("devices") or []))) if words else ""}
    wanting = [{"chat": c, "serial": e["serial"], "device": device_name(runs, e["serial"])}  # (the wants list's rows)
               for c, e in wants(runs, d, now).items()] if on else []
    return {"on": on, "away": out_away, "queues": qlist, "parked": parked, "wants": wanting, "devices": device_list(runs, now),
            "minutes": [10, 20, 30, 60], "ended": ended, "at": now}


_ONLINE: dict = {"at": 0.0, "serials": None}


def device_list(runs: Path, now: float | None = None) -> list[dict]:
    """The real devices for the Away pop's ticks (online first, his phone ticked), from the Devices list and the
    ticker's last `adb devices` (no adb here: this answers a request)."""
    now = now or time.time()
    phone = default_phone()
    try:
        import devices
        known = devices.known(runs)
    except Exception:  # noqa: BLE001
        known = {}
    online = _ONLINE["serials"] if now - _ONLINE["at"] < 180 else None
    out = []
    for serial, e in known.items():
        if not isinstance(e, dict) or not real(serial) or e.get("kind") == "emulator":
            continue
        on = serial in online if online is not None else now - float(e.get("seen") or 0) < 300
        out.append({"serial": serial, "name": device_name(runs, serial), "kind": e.get("kind") or "phone",
                    "online": bool(on), "default": serial == phone})
    if phone and real(phone) and not any(x["serial"] == phone for x in out):
        out.append({"serial": phone, "name": device_name(runs, phone), "kind": "phone",
                    "online": phone in (online or ()), "default": True})
    out.sort(key=lambda x: (not x["online"], not x["default"], x["name"].lower()))
    return out


def hooks(ai) -> dict:
    """The real outside calls for tick / after_back, in the server (remote.serve) or a page request (webapp)."""
    import remote
    code_dir = Path(__file__).resolve().parent

    def send(message):  # as every push: none from a test server (AI_QUIET), none with the phone remote off
        remote.push(ai, message)

    def clear(tag):
        remote.clear_tag(ai, tag)

    def glow(serial, op, count=0, **kw):
        return glow_cmd(serial, op, count, **kw)

    def running():
        got = set()
        for f in ai.RUNS.glob("*.json"):
            if "." in f.stem:
                continue
            j = ai.read_job_file(f)
            if isinstance(j, dict) and j.get("folder") and ai.running(j):
                got.add(j.get("chat"))
        return got

    def wake(chat, note):
        rec = ai.chats.load(ai.RUNS, chat) or {}
        env = {**os.environ, **({"AI_QUIET": "1"} if rec.get("test") else {})}
        freed = bool(FREE_RE.match(note))  # the wants list's start: its note is whole already (ai.py _phonefree)
        with open(ai.RUNS / "wake.log", "a") as log:  # (a start that fails says why here)
            subprocess.Popen([sys.executable, "-I", str(code_dir / "ai.py"), "_phonefree" if freed else "_back", chat,
                              note], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        print(f"started chat {chat} again: {'its phone is free' if freed else 'he is back'}", flush=True)

    def ended(chat):  # why a parked chat isn't started again: it asks him something, failed, or he stopped it
        view = ai.find_view(chat)
        if not view or view.get("archived"):
            return "stopped"
        st = ai.state_of(view)
        if st in ("failed", "crashed", "stopped unexpectedly"):
            return "failed"
        if st == "stopped":
            return "stopped"
        if st != "running" and ai.sessions.asks_something(view):
            return "asks"
        return None

    def free(serial):
        import handsoff
        return handsoff.free_for_wants(serial, ai.RUNS)

    def steer(chat, key, note):  # its running job reads it after its current step, as ai's own note (never his words)
        view = ai.find_view(chat)
        if view and (view.get("asked") or {}).get("question") and not ai.question_answered(view):
            return False  # its card is open: a note would carry it on past his question (it's put back on the list)
        job = ai.read_job_file(ai.RUNS / f"{key}.json") if key else None
        if not (isinstance(job, dict) and job.get("chat") == chat and ai.running(job)):
            lane = ai.running_lane_of_chat(ai.job_folder(view), chat) if view else None
            if not lane:
                return False
            key = ai.run_key(lane)
        import safefile
        safefile.append_line(ai.RUNS / f"{key}.inbox", note.replace("\n", " "))
        print(f"told chat {chat} its phone is free", flush=True)
        return True

    def wants_ended(chat):  # as ended, but "asks" only for a real open card (a "?" in its last line isn't one)
        view = ai.find_view(chat)
        if not view or view.get("archived"):
            return "stopped"
        st = ai.state_of(view)
        if st in ("failed", "crashed", "stopped unexpectedly"):
            return "failed"
        if st == "stopped":
            return "stopped"
        if st != "running" and (view.get("asked") or {}).get("question") and not ai.question_answered(view):
            return "asks"
        return None

    def buttons(serial, act):
        code = remote.answer_code("", "", "", phone_act=act, serial=serial)
        return remote.answer_url(ai.CONFIG, code, "/phone") if code else None

    def click(path):
        return remote.phone_link(ai.CONFIG, path)

    return {"send": send, "clear": clear, "glow": glow, "wifi": wifi_ssid, "idle": remote.idle_seconds,
            "recording": screenrecord_running, "running": running, "wake": wake, "ended": ended, "buttons": buttons,
            "click": click, "free": free, "steer": steer, "wants_ended": wants_ended}


def run_ticker(ai, every: float = TICK_EVERY) -> None:
    """The server's thread: tick() every few seconds (the 20 s glow can't wait for the request loop's 30 s look), and
    `adb devices` once a minute for the Away pop. Never raises."""
    h = hooks(ai)
    listed = 0.0
    failed = ""
    while True:
        try:
            if time.time() - listed > 60:
                listed = time.time()
                try:
                    import devices
                    _ONLINE.update(at=time.time(), serials={s for s, v in devices.connected().items()
                                                            if v.get("state") == "device"})
                except Exception:  # noqa: BLE001
                    pass
            did = tick(ai.RUNS, **h)
            if did["back"] or did["woke"] or did["asked"]:
                print(f"phone queue: back={did['back']} woke={did['woke']} asked={did['asked']}", flush=True)
        except Exception as exc:  # noqa: BLE001  never take the server down over the queue
            if str(exc) != failed:  # said once, not every 5 s
                print(f"phone queue tick failed, carrying on: {exc}", flush=True)
            failed = str(exc)
        else:
            failed = ""
        time.sleep(every)


def should_tick(port: int, real_port: int) -> bool:
    """The ticker runs only in his real server: not in a quiet test server (AI_QUIET), nor one on another port (a
    loopback test copy), which would hide his glow, close his notifications and wake his chats."""
    return not quiet() and port == real_port


def start_ticker(ai) -> threading.Thread:
    t = threading.Thread(target=run_ticker, args=(ai,), daemon=True, name="phone-queue")
    t.start()
    return t


# ---------- the page (webapp.py) ----------

def page_post_away(ai, body: dict) -> tuple[int, dict]:
    """POST /api/away: {devices, minutes, said} starts it; {action: "back"} ends it; {action: "extend", minutes}."""
    runs = ai.RUNS
    action = str(body.get("action") or "start")
    if action == "back":
        got = away_back(runs, "page")
        if not got:
            return 200, {"ok": True, "away": None, "carry_on": 0, "msg": "You weren't away."}
        threading.Thread(target=after_back, args=(runs, got), kwargs=_back_hooks(ai), daemon=True).start()
        return 200, {"ok": True, "away": None, "carry_on": len(got.get("parked") or {})}
    if action == "extend":
        a = away_extend(runs, float(body.get("minutes") or 10))
        if not a:
            return 409, {"ok": False, "msg": "You aren't away."}
        return 200, {"ok": True, "away": payload(runs)["away"]}
    devs = body.get("devices")
    devs = [str(x) for x in devs] if isinstance(devs, list) else None
    try:
        away_start(runs, devs or None, body.get("minutes"), "typed" if body.get("said") else "page",
                   str(body.get("said") or ""))
    except (ValueError, TypeError) as exc:
        return 400, {"ok": False, "msg": str(exc) or "That isn't a time."}
    threading.Thread(target=record_wifi, args=(runs,), daemon=True).start()
    return 200, {"ok": True, "away": payload(runs)["away"]}


def _back_hooks(ai) -> dict:
    try:
        h = hooks(ai)
        return {k: h[k] for k in ("send", "wake", "running", "click", "ended")}
    except Exception:  # noqa: BLE001
        return {}


def page_post_queue(ai, body: dict) -> tuple[int, dict]:
    """POST /api/phonequeue: {serial, action: "go" | "wait"} (the strip's buttons)."""
    serial = str(body.get("serial") or "")[:80]
    action = str(body.get("action") or "")
    if not real(serial) or action not in ("go", "wait"):
        return 400, {"ok": False, "msg": "Which device, and go or wait?"}
    (go if action == "go" else hold)(ai.RUNS, serial)
    return 200, {"ok": True, **payload(ai.RUNS)}


def push_button(ai, rec: dict) -> tuple[int, str]:
    """A tap on the queue's or away's notification button (remote's /phone, its one-time key already used up)."""
    act = rec.get("phone_act")
    serial = str(rec.get("serial") or "")
    if act == "go" and real(serial):
        go(ai.RUNS, serial, tapped=True)
        return 200, f"Going ahead on your {device_name(ai.RUNS, serial)} for {int(GO_FOR // 60)} min."
    if act == "wait" and real(serial):
        hold(ai.RUNS, serial, tapped=True)
        return 200, f"Holding steps on your {device_name(ai.RUNS, serial)} until {hm(time.time() + HOLD_FOR)}."
    if act == "back":
        got = away_back(ai.RUNS, "push")
        if got:
            threading.Thread(target=after_back, args=(ai.RUNS, got), kwargs=_back_hooks(ai), daemon=True).start()
        return 200, "Welcome back."
    return 403, "That button has been used already, or is too old."
