"""Hands off: a job leaves a device alone while Rohit is using it (Rohit, 2026-11-18: "dont keep doing it if you find me
doing something"). In the watch-face chat a job pressed Back on the watch he was wearing, opened his app list and
scrolled into his notifications.

Android keeps the time of the last touch (`dumpsys power`: lastUserActivityTime ... (N ms ago)), but a job's own
`input tap` counts as a touch too. So every ai job notes when it used each device (runs/device-steps.jsonl: one line
per device step, start and end); a touch outside all of those is his.

Before a step that drives the screen (input, am start, am broadcast, cmd statusbar) on a real device he touched in the
last RECENT seconds, ai waits up to WAIT_MAX for QUIET seconds without his touches, then lets it run. If he is still at
it, the step isn't run and the job is told he's using it. Screenshots, logs, installs and dumpsys are never held, nor
emulators. A device that doesn't answer the check never holds a step. Setting: hands_off (on).

His own apps' dump hooks (2026-11-25): `dumpsys activity service com.rohitvarma.<app>/<service> <verb>` opens panels
and pages on his screen (Gesture Control's quick-apps, quick-controls, ...), so it drives the screen like a tap, except
a verb that only reads (status, help, get-..., list-...) and ai's own phone-queue hook. In the Quick Controls chat they
went past hands-off as "dumpsys", so the chat wrote its own "is he on Home?" check and ai never queued it: no glow.

Waiting for him (2026-11-25, same chat): told he was on the Oppo, the job wrote its own loop polling the screen's focus
for 20 minutes. Reads are never held, so nothing was in the queue: no red glow, no notification. Now a job waits with
`ai-device-wait` (bin/, on every job's PATH: wait_cli): it is in his phone queue while it waits, so his phone glows and
he gets the notification, and it ends when he's done. A command that polls for him itself while he is on the device
(a loop reading the focus or his last touch, polls_for_him) is given back once, with that note.

The phone queue (phonequeue.py, 2026-11-23): a step waiting here is in the device's queue; after 20 s his phone glows
red and one notification says who waits, with Go ahead and Wait 10 min. A step in the hook's gate that joined the
queue waits up to QUEUE_MAX (10 min) instead of WAIT_MAX when something can call him (a push channel, or a glow known
on that device), then gives up as before; a script's press through the stand-in adb waits WAIT_MAX at most (its
command's own time limit is short). Away (he said he's out with the device): refused at once, with the away note.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RECENT = 30.0  # s: a touch this recent means he's using it
QUIET = 15.0  # s without his touches before the step may go on
WAIT_MAX = 45.0  # s ai waits for him before giving the step back (a script's press; no queue or nothing to call him)
QUEUE_MAX = 10 * 60.0  # s in the hook's gate while the queue can call him (glow, notification): "Wait 10 min" adds
HOLD_MOST = 10 * 60.0  # s at most that his "Wait 10 min" holds a step beyond its wait (phonequeue.HOLD_FOR)
GATE_MOST = QUEUE_MAX + HOLD_MOST + QUIET + 30  # s the gate can take at worst (agent.py's hook time limit counts it)
SLACK = 3.0  # s after a job's step ends that its own touches may still land
KEEP = 1800.0  # s of step history kept

DRIVES = re.compile(r"(?:\b|;|&|\")(input\s+(?:\w+\s+)?(?:tap|swipe|keyevent|keycombination|text|draganddrop|press|roll|"
                    r"motionevent|scroll)"
                    r"|am\s+(?:start|start-activity|broadcast|start-foreground-service|startservice|instrument)"
                    r"|cmd\s+statusbar|cmd\s+activity\s+start|svc\s+power|uiautomator\s+runtest)\b", re.I)
# a device test drives the screen with no adb in its words (2026-11-21 review: connectedAndroidTest ran unchecked)
DEVICE_TEST = re.compile(r"\bconnected\w*(?:AndroidTest|Check)\b", re.I)
# presses the stand-in adb can't see: a script, a device test, adb by its full path, a heredoc into adb shell
UNSEEN = re.compile(r"connected\w*(?:AndroidTest|Check)|\bam\s+instrument|platform-tools/adb|\badb\b[^|;&]*<<|"
                    r"\.(?:sh|py|kts?)\b|\bscripts?/|\buiautomator\b|\bmonkey\b", re.I)


# his own apps' dump hooks: the service, then (when it's in the words) the verb
HOOK = re.compile(r"dumpsys\s+activity\s+service\s+(?:-\w+\s+)*['\"]?com\.rohitvarma\.[\w.]+/[\w.$]+['\"]?(?P<rest>[^|;&\n]*)")
HOOK_READS = re.compile(r"^(?:status|state|info|help|-h|--help|version|ping|(?:get|list|read|is|has|show-state|dump)(?:[-_]\w*)?)$", re.I)
OWN_HOOKS = ("phone-queue",)  # ai's own glow (phonequeue.py): never held, or the queue would wait on itself


def hook_drives(command: str) -> bool:
    """A dump hook of one of his apps that acts on the screen: any verb but a read (HOOK_READS) or ai's own. A hook
    whose verb isn't in the words (S="dumpsys activity service com.rohitvarma..."; adb shell $S quick-apps) counts:
    it may open anything."""
    for m in HOOK.finditer(command or ""):
        words = [w.strip("'\"") for w in m.group("rest").split()]
        if words and all(w.startswith("-") for w in words):
            continue  # only options (-h, --help): a read
        verb = next((w for w in words if not w.startswith("-")), "")
        if verb in OWN_HOOKS:
            continue
        if not verb or verb.startswith("$") or not HOOK_READS.match(verb):
            return True
    return False


def drives_screen(command: str) -> bool:
    """A command that touches what's on the device's screen (not a screenshot, log, install or plain dumpsys; a dump
    hook of his own apps that opens something does: hook_drives)."""
    if not command:
        return False
    return bool(DEVICE_TEST.search(command)) or ("adb" in command and (bool(DRIVES.search(command)) or hook_drives(command)))


# a job waiting for him by itself: a loop that keeps reading what's on top or when he last touched it (2026-11-25)
POLL_LOOP = re.compile(r"\b(?:for|while|until)\b[^#]*?(?:;|\n)\s*do\b", re.I | re.S)  # a shell loop, not a word
POLL_READS = re.compile(r"mCurrentFocus|mFocusedApp|mResumedActivity|topResumedActivity|ResumedActivity|"
                        r"lastUserActivityTime|mWakefulness|mScreenOn|isInteractive|Display Power: state", re.I)
POLL_OK = re.compile(r"#\s*ai:\s*not\s+waiting\s+for", re.I)  # its own words: it waits for the device, not for him


def polls_for_him(command: str) -> bool:
    """A command that waits for him by polling the device in a loop (focus, wakefulness, his last touch) instead of
    ai-device-wait. "# ai: not waiting for Rohit" in it says it waits for the device itself (a boot, an app start)."""
    c = command or ""
    return ("adb" in c and "sleep" in c and bool(POLL_LOOP.search(c)) and bool(POLL_READS.search(c))
            and "ai-device-wait" not in c and not POLL_OK.search(c))


def serials(wants: list[str]) -> list[str]:
    """The real devices a step uses, from peers.needs' "device:<serial>" turns (emulators need none)."""
    return [w.split(":", 1)[1] for w in wants or [] if w.startswith("device:") and not w.startswith("device:emulator-")]


def steps_file(runs: Path) -> Path:
    return runs / "device-steps.jsonl"


def note_step(runs: Path, serial: str, start: float, end: float | None = None) -> None:
    """A job used this device from start to end (end None: still using it; noted again at the end)."""
    import safefile
    try:
        safefile.append_line(steps_file(runs), json.dumps({"serial": serial, "start": start, "end": end or time.time(),
                                                            "pid": os.getpid()}))
    except OSError:
        pass


def windows(runs: Path, serial: str, now: float | None = None) -> list[tuple[float, float]]:
    """When ai jobs were using this device lately (start, end), oldest first."""
    now = now or time.time()
    out = []
    try:
        lines = steps_file(runs).read_text().splitlines()[-2000:]
    except OSError:
        return []
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if d.get("serial") == serial and now - float(d.get("end") or 0) < KEEP:
            out.append((float(d["start"]), float(d["end"])))
    return out


def last_touch(serial: str, timeout: float = 6.0) -> float | None:
    """When the device was last touched (this Mac's clock), or None when it can't say."""
    try:
        p = subprocess.run([os.environ.get("AI_REAL_ADB") or "adb", "-s", serial, "shell",
                            "dumpsys power | grep -E '^ *lastUserActivityTime='"],
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return _touched(p.stdout or "")


def _touched(out: str) -> float | None:
    """The latest "lastUserActivityTime=… (N ms ago)" in dumpsys power's output. A OnePlus prints it indented under
    "Display Group User Activity:" (one per display group on a foldable); the Pixel at the line's start. Before
    2026-11-29 only the Pixel's form was read, so hands-off never held a step on his OnePlus Open."""
    ago = [int(x) for x in re.findall(r"^\s*lastUserActivityTime=\S* \((\d+) ms ago\)", out, re.M)]
    return time.time() - min(ago) / 1000.0 if ago else None


def device_state(serial: str, timeout: float = 6.0) -> dict | None:
    """{"touched": when it was last touched (this Mac's clock) or None, "awake": False when its screen is off, asleep or
    dozing, else True}, from one adb call; None when the device can't say (offline, adb failed)."""
    try:
        p = subprocess.run([os.environ.get("AI_REAL_ADB") or "adb", "-s", serial, "shell",
                            "dumpsys power | grep -E '^ *lastUserActivityTime=|^ *mWakefulness='"],
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    out = p.stdout or ""
    touched = _touched(out)
    # "Awake" (a word on every phone), or 1 in a display group's line (Android 17 prints "mWakefulness=1" too):
    # awake when any screen is (a foldable's cover screen or its inner one)
    w = re.findall(r"^\s*mWakefulness=(\w+)\s*$", out, re.M)
    if touched is None and not w:
        return None
    return {"touched": touched, "awake": (any(v in ("Awake", "1") for v in w)) if w else True}


def in_use(serial: str, runs: Path, state=None) -> bool:
    """He is using the device right now: its screen on and a touch of his (not an ai job's) in the last RECENT s. An
    unreadable device is not (a turn's "later, you're on the phone" is only believed when the device says so)."""
    if os.environ.get("AI_TEST_PHONE_IN_USE") == "1" and os.environ.get("AI_TEST_PHONE_WANTS") == "1":
        return True  # (a real run's quiet test chat only: he isn't on the phone while it runs)
    st = (state or device_state)(serial, timeout=4.0)
    if not st or st.get("awake") is False or st.get("touched") is None:
        return False
    now = time.time()
    return now - st["touched"] < RECENT and his_touch(st["touched"], windows(runs, serial, now))


def free_for_wants(serial: str, runs: Path, state=None) -> str | None:
    """Is the device free for a chat on its wants list (phonequeue.free_pass)? "off" (its screen is off), "quiet" (no
    touch of his for QUIET s: ai's own steps' touches don't count), "unread" (it can't be read: never taken for free),
    or None (he's on it)."""
    st = (state or device_state)(serial, timeout=3.0)  # (the ticker's thread: a hung link mustn't hold it long)
    if not st:
        return "unread"  # (never free: the ticker rests a minute before asking it again, phonequeue.FREE_REST)
    if st.get("awake") is False:
        return "off"
    touched = st.get("touched")
    if touched is None:
        return None
    now = time.time()
    if not his_touch(touched, windows(runs, serial, now)) or now - touched >= QUIET:
        return "quiet"
    return None


def _want(runs: Path, serial: str, what: str, since: float) -> None:
    """While a step waits for him, its chat is on the device's wants list too: if the wait is killed or runs out, the
    chat is still told (or started again) when he's done (phonequeue.free_pass)."""
    pq = _queue()
    if not pq:
        return
    try:
        pq.want_add(runs, pq.me(runs), serial, what, since)
    except Exception:  # noqa: BLE001
        pass


def _unwant(runs: Path, serial: str) -> None:
    """It got the device: off its wants list."""
    pq = _queue()
    if not pq:
        return
    try:
        chat = pq.me(runs).get("chat")
        if chat:
            pq.want_drop(runs, chat, serial)
    except Exception:  # noqa: BLE001
        pass


def his_touch(touched: float | None, steps: list[tuple[float, float]], held: list[float] = ()) -> bool:
    """Whether a touch at `touched` was his: not inside any ai step on the device (nor one running now, started at
    one of `held`)."""
    if touched is None:
        return False
    if any(start - 1.0 <= touched <= end + SLACK for start, end in steps):
        return False
    return not any(touched >= start - 1.0 for start in held)


def on() -> bool:
    try:
        import settings
        return bool(settings.load().get("hands_off", True))
    except Exception:  # noqa: BLE001
        return True


def _queue():
    try:
        import phonequeue
        return phonequeue
    except Exception:  # noqa: BLE001
        return None


def _limit(wait_max: float | None, runs: Path | None = None, serial: str = "", queued: bool = False) -> float:
    """How long a step in the hook's gate waits for him: QUEUE_MAX once its queue entry was added (queued) and
    something can reach him about that device (phonequeue.can_reach: a push channel, or a glow known there), else
    WAIT_MAX. An emulator, a test run or hands_off off never queue."""
    if wait_max is not None:
        return wait_max
    pq = _queue()
    try:
        if queued and pq and pq.queue_on() and pq.can_reach(runs, serial):
            return QUEUE_MAX
    except Exception:  # noqa: BLE001
        pass
    return WAIT_MAX


def _his_call(runs: Path, serial: str) -> dict:
    """His answer from the queue's buttons and away: {"away": dict|None, "go": until, "hold": until}."""
    pq = _queue()
    if not pq:
        return {"away": None, "go": 0.0, "hold": 0.0}
    try:
        d = pq.read(runs)
        return {"away": pq.away_for(runs, serial, d), "go": pq.go_until(runs, serial, d),
                "hold": pq.hold_until(runs, serial, d)}
    except Exception:  # noqa: BLE001
        return {"away": None, "go": 0.0, "hold": 0.0}


async def wait_for_him(serial: str, runs: Path, waiting=None, cancelled=None, touch=last_touch,
                       recent: float = RECENT, quiet: float = QUIET, wait_max: float | None = None, poll: float = 5.0,
                       held: list[float] = (), what: str = "") -> dict:
    """Before a step that drives the screen: {"state": "free"} (not in use), "waited" (he stopped, or tapped Go ahead;
    "waited" seconds), "busy" (still using it; "ago": seconds since his last touch) or "away" (he went out with it:
    "away" is phonequeue's record). While it waits it's in the device's queue (phonequeue.waiting_add). Never
    raises."""
    started = time.time()
    told = False
    limit_s = _limit(wait_max)
    wid = None

    async def going():  # it runs now: out of the queue, and the glow hidden first if it was the last one waiting
        nonlocal wid
        await asyncio.to_thread(_unwant, runs, serial)  # (and off the wants list: it has the device)
        if wid:
            w, wid = wid, None
            await asyncio.to_thread(_queue().leave, runs, w)
    try:
        while True:
            call = await asyncio.to_thread(_his_call, runs, serial)
            if call["away"]:
                return {"state": "away", "away": call["away"], "waited": round(time.time() - started)}
            if call["go"]:  # his Go ahead: his touches hold nothing now
                await going()
                return {"state": "waited" if told else "free", "waited": round(time.time() - started), "go": True}
            touched = await asyncio.to_thread(touch, serial)
            now = time.time()
            mine = his_touch(touched, windows(runs, serial, now), held)
            gap = now - touched if touched is not None else None
            limit = recent if not told else quiet
            if not call["hold"] and (not mine or gap is None or gap >= limit):
                await going()
                return {"state": "waited" if told else "free", "waited": round(now - started)}
            # his Wait 10 min holds it longer, never past HOLD_MOST more (the Claude hook's time limit counts it)
            deadline = min(max(started + limit_s, (call["hold"] + quiet) if call["hold"] else 0),
                           started + limit_s + HOLD_MOST + quiet)
            if now >= deadline or (cancelled and cancelled()):
                if told:  # still on the wants list as it gives the step back (his message meanwhile may have taken it
                    await asyncio.to_thread(_want, runs, serial, what, started)  # off: the busy note says it's listed)
                return {"state": "busy", "ago": round(gap or 0), "waited": round(now - started),
                        **({"held": True} if call["hold"] else {})}
            if not told:
                if waiting:
                    waiting(f"you asked ai to wait on {name_of(serial)}: holding this step" if call["hold"] else
                            f"you touched {name_of(serial)} {round(gap or 0)} s ago: waiting for you to finish before it taps")
                pq = _queue()
                wid = await asyncio.to_thread(pq.waiting_add, runs, serial, what, started) if pq else None
                await asyncio.to_thread(_want, runs, serial, what, started)
                limit_s = await asyncio.to_thread(_limit, wait_max, runs, serial, bool(wid))
            elif wid:
                await asyncio.to_thread(_queue().waiting_touch, runs, wid)
            told = True
            await asyncio.sleep(poll)
    except Exception:  # noqa: BLE001  never hold a step over the check itself
        return {"state": "free", "waited": round(time.time() - started)}
    finally:
        if wid:
            try:
                _queue().waiting_remove(runs, wid)
            except Exception:  # noqa: BLE001
                pass


_NAMES: dict = {}


def name_of(serial: str) -> str:
    """"your phone" for his default phone, else "your <model>" (Pixel Watch 3), else the serial."""
    if serial in _NAMES:
        return _NAMES[serial]
    try:
        import peers
        if serial == peers.default_serial():
            _NAMES[serial] = "your phone"
            return _NAMES[serial]
    except Exception:  # noqa: BLE001
        pass
    try:
        model = subprocess.run(["adb", "-s", serial, "shell", "getprop ro.product.model"], capture_output=True,
                               text=True, timeout=4).stdout.strip().replace("_", " ")
    except (OSError, subprocess.SubprocessError):
        model = ""
    _NAMES[serial] = f"your {model}" if model else f"the device {serial}"
    return _NAMES[serial]


def wait_words(serial: str, name: str = "Rohit") -> str:
    """How a job waits for him (2026-11-25): ai-device-wait, never a loop of its own; and never an ended turn or a
    question card to wait for him (2026-11-29): the wants list tells the chat when he's done."""
    return (f"To wait for him, run `ai-device-wait -s {serial} --max 9` in the background (his Wait 10 min can stretch "
            "it to about 20 minutes, longer than a tool's own time limit): it puts you in his phone queue, so his phone glows red and he gets a "
            "notification with Go ahead, and it ends as soon as he's done (exit 0: carry on). Exit 1 (still busy) "
            "leaves you on that device's wants list: do what doesn't need it, then end your turn saying what's left; "
            f"ai tells you, or starts this chat again, the moment {name} is done. Exit 3: he's away with it. Never ask "
            f"{name} with a question card to leave the device, and never end your turn just to wait for him. Never "
            "write your own loop to wait for him: he isn't told you're waiting.")


def busy_note(serial: str, ago: int, name: str = "Rohit") -> str:
    """What the job is told when he kept using the device."""
    return (f"{name} is using {name_of(serial)} right now (touched {ago} s ago, not by any ai job), so ai didn't run "
            "this step. Don't drive that device while he's on it, and never tap into what he is doing. This chat is on "
            f"its wants list: his phone shows you're waiting. Do other work meanwhile; when only steps on "
            f"{name_of(serial)} are left, end your turn saying what's left (no question card asking him to leave it, no "
            f"loop): the moment he's done, ai tells you here if you're still working, or starts this chat again. "
            f"{wait_words(serial, name)}" + __import__("blocks").correct_note())


def poll_note(serial: str, ago: int, name: str = "Rohit") -> str:
    """A command that waits for him by polling, given back while he's on the device."""
    return (f"Not run: this command waits for {name} by polling {name_of(serial)} in a loop, and he's using it right "
            f"now (touched {ago} s ago). A loop like that never tells him anyone is waiting. {wait_words(serial, name)} "
            "If the loop waits for the device itself (a boot, an app starting), not for him, add the comment "
            f"`# ai: not waiting for {name}` to it and run it again.")


async def gate(command: str, wants: list[str], runs: Path, say=None, cancelled=None, name: str = "Rohit",
               touch=last_touch, **kw) -> str | None:
    """The whole check for one step, after it has its device turn: None to run it, else why it wasn't (for the job).
    say(text) shows a line in the chat's log while it waits and when it gives the step back."""
    if not on():
        return None
    if polls_for_him(command):  # waiting for him with a loop of its own: given back while he's on it (wait_words)
        for serial in serials(wants):
            try:
                touched = await asyncio.to_thread(touch, serial)
            except Exception:  # noqa: BLE001  never hold a step over the check itself
                touched = None
            now = time.time()
            if touched is not None and now - touched < RECENT and his_touch(touched, windows(runs, serial, now)):
                if say:
                    say(f"you're using {name_of(serial)}: told it to wait with ai-device-wait, so your phone shows it's waiting")
                return poll_note(serial, round(now - touched), name)
    if not drives_screen(command):
        return None
    what = ""
    pq = _queue()
    if pq:
        try:
            what = pq.describe(command)
        except Exception:  # noqa: BLE001
            what = ""
    for serial in serials(wants):
        got = await wait_for_him(serial, runs, waiting=say, cancelled=cancelled, touch=touch, what=what, **kw)
        if got["state"] == "waited" and say:
            say(f"you stopped using {name_of(serial)}: carrying on after {got['waited']} s" if not got.get("go") else
                f"you said go ahead on {name_of(serial)}: carrying on")
        if got["state"] == "away":
            if say:
                say(f"you're away with {name_of(serial)}: ai didn't run that step and parked the chat until you're back")
            try:
                pq.park(runs, pq.me(runs), [serial])
                return pq.away_note(runs, got["away"], [serial])
            except Exception:  # noqa: BLE001
                return busy_note(serial, 0, name)
        if got["state"] == "busy":
            if say:
                say(f"you're still using {name_of(serial)}: ai didn't run that step and told it to leave the device "
                    "alone for now")
            return busy_note(serial, got["ago"], name)
    return None


# ---------- the stand-in adb (bin/adb), 2026-11-20 ----------
# The check above runs once, before a command. A script that presses keys later in its run slipped past it: in his
# live Gemini chat a screenshot script's clean-up pressed Back and Home a minute after it started, just as he opened
# Google Photos, and threw him out of it. So every job runs with ai's bin/ first on its PATH: its adb sends each press,
# tap, swipe, key, typed text or app launch on a real device through shim() below, which checks him first, every
# time, whoever called adb (the agent, a Python or shell script, any engine). Each press is noted as the job's own
# (note_step), so the job's touches never count as his; a command that runs a script no longer marks its whole run
# as the job's (script_step), or his touches meanwhile would be read as the job's.

BIN = Path(__file__).resolve().parent / "bin"
FRESH = 2.0  # s: a "he's not on it" answer this recent is used again (a script pressing fast isn't slowed)
SHIM_POLL = 3.0


def arm(runs: Path | None = None) -> bool:
    """At a job's start: its commands' adb is the stand-in. Off with the hands_off setting."""
    if not on() or not (BIN / "adb").is_file():
        return False
    import shutil
    path = os.environ.get("PATH", "")
    parts = [x for x in path.split(":") if x and Path(x).resolve() != BIN]
    real = shutil.which("adb", path=":".join(parts))
    if not real:
        return False
    os.environ["AI_REAL_ADB"] = real
    os.environ["AI_HANDS_PY"] = sys.executable
    if runs:
        os.environ["AI_HANDS_RUNS"] = str(runs)
    os.environ["PATH"] = ":".join([str(BIN), *parts])
    return True


def armed() -> bool:
    return bool(os.environ.get("AI_REAL_ADB")) and os.environ.get("PATH", "").split(":")[0] == str(BIN)


_SCRIPT_STEPS: set = set()


def script_step(step: str, command: str) -> None:
    """A device step that can't press anything the stand-in won't see (an install, a log, a build, a screenshot, a
    plain adb press): its whole time is NOT the job's, so his touches during a long install stay his (2026-11-21
    review). A step that may press unseen (a script, a device test, adb by its full path, a heredoc) keeps its whole
    time as the job's, so the job's own presses there are never taken for his."""
    if armed() and not UNSEEN.search(command or ""):
        _SCRIPT_STEPS.add(step)


def window_wanted(step: str) -> bool:
    if step in _SCRIPT_STEPS:
        _SCRIPT_STEPS.discard(step)
        return False
    return True


def _serial_of(argv: list[str]) -> str:
    i = 0
    while i < len(argv) - 1:  # adb's own options, up to the command word (bin/adb reads them the same way)
        w = argv[i]
        if w == "-s":
            return argv[i + 1]
        if w in ("-e", "-t", "-d") or w.startswith("-t"):  # the emulator, a transport id, USB: not checked against his phone
            return ""
        if w in ("-H", "-P", "-L"):
            i += 2
            continue
        if not w.startswith("-"):
            break
        i += 1
    if os.environ.get("ANDROID_SERIAL"):
        return os.environ["ANDROID_SERIAL"]
    try:
        import peers
        s = peers.default_serial()
        return "" if s == "default" else s
    except Exception:  # noqa: BLE001
        return ""


def _fresh_file(runs: Path) -> Path:
    return runs / "hands-free.json"


def _was_free(runs: Path, serial: str) -> bool:
    try:
        return time.time() - float(json.loads(_fresh_file(runs).read_text()).get(serial, 0)) < FRESH
    except (OSError, ValueError, TypeError):
        return False


def _mark_free(runs: Path, serial: str) -> None:
    try:
        f = _fresh_file(runs)
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            d = {}
        d[serial] = time.time()
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d))
        os.replace(tmp, f)
    except OSError:
        pass


def check_press(serial: str, runs: Path, touch=None, wait_max: float | None = None, poll: float = SHIM_POLL,
                say=None, what: str = "") -> str | None:
    """One press from the stand-in: None to send it, else why not. Waits while he's on the device (in its queue, as
    the gate's steps are), WAIT_MAX at most, his Wait 10 min included: the command running it has a short time limit
    of its own (Claude's Bash tool: 2 min), so a long wait belongs to the hook's gate. Refused at once while he's away
    with it."""
    touch = touch or last_touch
    call = _his_call(runs, serial)
    if call["away"]:
        pq = _queue()
        pq.park(runs, pq.me(runs), [serial])
        return pq.away_note(runs, call["away"], [serial])
    if call["go"] or (_was_free(runs, serial) and not call["hold"]):
        return None
    started = time.time()
    limit_s = WAIT_MAX if wait_max is None else wait_max
    told = False
    wid = None

    def going():  # it's sent now: out of the queue, the glow hidden first if it was the last one waiting
        nonlocal wid
        _unwant(runs, serial)  # (and off the wants list: it has the device)
        if wid:
            w, wid = wid, None
            _queue().leave(runs, w)
    try:
        while True:
            if told:
                call = _his_call(runs, serial)
                if call["away"]:
                    pq = _queue()
                    pq.park(runs, pq.me(runs), [serial])
                    return pq.away_note(runs, call["away"], [serial])
                if call["go"]:
                    going()
                    return None
            touched = touch(serial)
            now = time.time()
            gap = now - touched if touched is not None else None
            his = his_touch(touched, windows(runs, serial, now))
            limit = QUIET if told else RECENT
            if not call["hold"] and (not his or gap is None or gap >= limit):
                _mark_free(runs, serial)
                going()
                return None
            if now - started >= limit_s:
                _want(runs, serial, what, started)  # on the wants list as it gives up, as the busy note says
                return busy_note(serial, round(gap or 0), os.environ.get("AI_OWNER") or "Rohit")
            if not told:
                if say:
                    say(f"ai: you asked ai to wait on {name_of(serial)}: holding this press" if call["hold"] else
                        f"ai: you touched {name_of(serial)} {round(gap or 0)} s ago: waiting for you to finish before this press")
                pq = _queue()
                wid = pq.waiting_add(runs, serial, what, started) if pq else None
                _want(runs, serial, what, started)
            elif wid:
                _queue().waiting_touch(runs, wid)
            told = True
            time.sleep(poll)
    finally:
        if wid:
            try:
                _queue().waiting_remove(runs, wid)
            except Exception:  # noqa: BLE001
                pass


def shim(argv: list[str], runs: Path | None = None, run=None, touch=None, **kw) -> int:
    """bin/adb's checked path: the press waits for him or isn't sent (exit 1, why on stderr); a sent press is noted.
    bin/adb sends here only a press, a command to a device he's away with (runs/away-devices: refused at once, a
    screenshot or a log too), and a screenshot on a device whose glow shows (runs/glow-devices: the glow steps aside
    first). When nothing is to be noted afterwards the real adb replaces this process (os.execv: no child left, so a
    kill or a timeout reaches adb itself and its exit code is its own). run: tests' stand-in for running adb."""
    real = os.environ.get("AI_REAL_ADB") or "adb"
    runs = runs or Path(os.environ.get("AI_HANDS_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")
    serial = _serial_of(argv)
    pq = _queue()

    def hand_over() -> int:
        if run:
            return run([real, *argv])
        sys.stdout.flush()
        sys.stderr.flush()
        if os.sep in real:
            os.execv(real, [real, *argv])
        os.execvp(real, [real, *argv])
        return 127  # (never reached)
    if serial and not serial.startswith("emulator-"):
        try:
            gone = pq.shim_refusal(runs, argv, serial) if pq else None
        except Exception:  # noqa: BLE001  never hold a command over the check itself
            gone = None
        if gone:
            print(f"ai hands-off: not sent. {gone}", file=sys.stderr, flush=True)
            return 1
        try:
            if pq:
                pq.pause_for_capture(runs, serial, argv)
        except Exception:  # noqa: BLE001  never hold a screenshot over the glow
            pass
    if serial and not serial.startswith("emulator-") and on() and drives_screen("adb " + " ".join(argv)):
        try:
            what = pq.describe("adb " + " ".join(argv)) if pq else ""
            why = check_press(serial, runs, touch=touch, say=lambda s: print(s, file=sys.stderr, flush=True),
                              what=what, **kw)
        except Exception:  # noqa: BLE001  never hold a press over the check itself
            why = None
        if why:
            print(f"ai hands-off: not sent. {why}", file=sys.stderr, flush=True)
            return 1
        start = time.time()
        rc = (run or (lambda args: subprocess.call(args)))([real, *argv])
        note_step(runs, serial, start, time.time())
        return rc
    return hand_over()


WAIT_DEFAULT = 20  # minutes ai-device-wait waits for him at most
WAIT_CAP = 60


def wait_cli(argv: list[str], runs: Path | None = None, touch=None, poll: float = 5.0, out=None) -> int:
    """ai-device-wait [-s SERIAL] [--max MINUTES] [what it waits to do]: a job waits for him in his phone queue
    (wait_for_him: the glow and the notification after 20 s) until he's done. 0: go on (he isn't on it, he stopped,
    or tapped Go ahead); 1: still busy at --max (the busy note on stderr); 3: he's away with it (the chat is parked,
    as a step refused there is); 2: wrong arguments."""
    out = out or (lambda s: print(s, file=sys.stderr, flush=True))
    serial, most, words, i = "", float(WAIT_DEFAULT), [], 0
    while i < len(argv):
        a = argv[i]
        if a == "-s" and i + 1 < len(argv):
            serial, i = argv[i + 1], i + 2
            continue
        if a in ("--max", "-m") and i + 1 < len(argv):
            try:
                most = max(0.1, min(float(WAIT_CAP), float(argv[i + 1])))
            except ValueError:
                out("ai-device-wait: --max takes minutes, like --max 10")
                return 2
            i += 2
            continue
        if a in ("-h", "--help"):
            out("usage: ai-device-wait [-s SERIAL] [--max MINUTES] [what you'll do]: waits in Rohit's phone queue "
                "until he's done with the device (0), still busy at --max (1), or away with it (3)")
            return 0
        words.append(a)
        i += 1
    serial = serial or _serial_of([])
    if not serial:
        out("ai-device-wait: which device? Say it with -s SERIAL (adb devices -l lists them)")
        return 2
    if serial.startswith("emulator-") or not on():
        out("ai-device-wait: nothing to wait for (an emulator, no device, or hands-off is off): go ahead")
        return 0
    runs = runs or Path(os.environ.get("AI_HANDS_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")
    what = " ".join(words).strip()[:80] or "use the screen when you're done"
    name = os.environ.get("AI_OWNER") or "Rohit"
    got = asyncio.run(wait_for_him(serial, runs, waiting=lambda s: out(f"ai: {s}"), touch=touch or last_touch,
                                   wait_max=most * 60, poll=poll, what=what))
    if got["state"] == "away":
        pq = _queue()
        try:
            pq.park(runs, pq.me(runs), [serial])
            out(f"ai-device-wait: {pq.away_note(runs, got['away'], [serial])}")
        except Exception:  # noqa: BLE001
            out(f"ai-device-wait: {name} is away with {name_of(serial)}.")
        return 3
    if got["state"] == "busy":  # (the chat stays on the device's wants list: it's told, or started again, when he's done)
        out(f"ai-device-wait: still busy after {round(got['waited'] / 60)} min. {busy_note(serial, got['ago'], name)}")
        return 1
    out(f"ai-device-wait: {name} isn't using {name_of(serial)}" + (" now" if got["state"] == "waited" else "")
        + (" (he said go ahead)" if got.get("go") else "") + ": go ahead")
    return 0


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--wait":
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    _sys.exit(wait_cli(_sys.argv[2:]))

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--shim":
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    _sys.exit(shim(_sys.argv[2:]))
