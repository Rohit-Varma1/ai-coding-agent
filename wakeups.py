"""A chat sets its own wake-up: wake_me (2026-11-24, gap G13 of the harness comparison: "a chat sets its own wake-up").

An agent (Claude, ChatGPT or Gemini: ai's own tool, like ask_rohit and message_other_chat) calls
wake_me(minutes, note) when it needs another look later ("check the watch's battery drain again in 30 min"). At that
time ai's server starts the chat again with the agent's note, as it wakes a chat whose peer replied (remote.wake_waiting,
ai.wake_chat): its own process (ai.py _wakeme), quiet for a test chat.

On the chat's record: "wakeups" [{"id", "at", "note", "set", "firing"?, "tries"?}], at most MAX_PENDING, at most
MAX_MINUTES ahead; "self_wakes", the wake-ups in a row since his last message (his_message sets it back to 0); and
"wake_note" {"at", "text"}, what the chat shows when ai stopped or dropped one (cleared by his next message).

When one is due (tick, from the server about twice a minute):
- the chat runs (its own run, or his): it waits, and comes when that run ends;
- it asks him something with a card still open: it waits (it would bury his question), up to LATE_DROP;
- its run ended under remote.END_GRACE ago, or that run's own process is still alive (run_job deciding on its follow-up:
  a review's points, his leftover messages; an edit of his last message restarting it): it waits, so that start takes
  the lane first (the second review);
- it's parked by away mode (phonequeue: he's away with the phone), or was parked a moment ago (remote.PARK_GRACE: the
  phone queue's own start of it goes first): it waits; the wake-up comes after that run. A woken run's device steps go
  through the phone queue and away mode like any other job's (handsoff.gate, bin/adb): nothing here bypasses them;
- its project already has every lane working: it waits for one to finish (no start tried, no try counted); a lane held
  otherwise (a copy that couldn't merge): its start is refused, no try counted, and tried again after BUSY_RETRY;
- its last run ended badly (hit its cap, failed, crashed, stopped unexpectedly) or was stopped by ai, not by him (a
  signal, an Esc pause): held, so ai doesn't spend more on its own; it waits for him (his message starts a run; once
  that ends well, the wake-up comes), up to LATE_DROP;
- he stopped the chat (any Stop: ai.stop drops them at once and marks the job stopped_by "him"; the tick drops them
  too for such a job), archived it, or it moved to ai cloud: every wake-up is dropped and the chat is never started (a
  note says so when he stopped it);
- MAX_IN_ROW wake-ups already ran with no message from him: it isn't started, the rest are dropped, a note says so;
- otherwise it is marked firing (under chats' lock) and its process (ai.wake_me_start) claims it under the same lock,
  with its pid, before it starts the turn: Cancel before the claim takes it off and the process finds it gone; Cancel
  while the claiming process lives is refused ("It's starting now: stop the chat instead"), however long its start
  takes (the Mac asleep mid-start). Started: off the list, one more in a row. Refused because the chat or its project
  is busy: back to waiting, no try counted (dropped after LATE_DROP). Refused for anything else, or its process
  failed: a try, and after MAX_TRIES it goes with a note. A firing mark its process never claimed (the process didn't
  begin) counts a try when FIRING_HOLD runs out; a claim whose process died (or whose pid now names another process)
  is never fired again: taken as started if the chat runs this wake-up's turn now, else dropped with a note. A
  claiming process still alive after CLAIM_MAX of awake time is stopped and handled the same way. So nothing is
  retried forever and nothing starts twice.
The agent can take one of its wake-ups off, or move it, with wake_me's cancel (its id is in the "Set" reply, the woken
note and the "already has 3" refusal).
Times: the agent is told "in N min", never a clock time (ai cloud runs on UTC); notes keep the moment as an epoch and
the page writes it on his own clock ("{when}" in a note's text, its "times").
State lives on the chat records (chats.update, under chats' lock); everything takes `runs` from its caller.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import time
from pathlib import Path

TOOL = "wake_me"
MAX_PENDING = 3
MIN_MINUTES = 1
MAX_MINUTES = 24 * 60
MAX_IN_ROW = 6  # wake-ups in a row with no message from him; the next is stopped with a note
LATE_DROP = 12 * 3600.0  # s past due (a card waiting, the Mac asleep): dropped with a note instead
FIRING_HOLD = 120.0  # s a firing mark is left alone by later ticks for its process to begin and claim it
CLAIM_MAX = 15 * 60.0  # s of awake time (monotonic: the Mac's sleep doesn't count) a claiming process may take to start
BUSY_RETRY = 300.0  # s before a start refused for a full project is tried again (the review: a lane held by a copy)
MAX_TRIES = 3  # starts refused (or processes that never began) before it's dropped with a note
NOTE_MAX = 300

DESCRIPTION = ("Ask ai to start this chat again by itself later, with your note, when you need another look at "
               "something after some time: \"check the watch's battery drain again\", \"see whether the overnight "
               "build finished\". At that time ai starts a new turn in this chat with your note (even if Rohit isn't "
               "there); if you're still working then, it comes after this run ends. Rohit sees the wake-up in the chat "
               "and can cancel it. At most 3 waiting per chat, at most 24 hours ahead. Not for waiting on another chat "
               "(message_other_chat with wait_for_reply does that), not for a test set or build you started yourself (the long "
               "work rule), and not instead of finishing what you can do now. "
               "Say in your answer that you'll look again and when. A wake-up you no longer need: wake_me with only "
               "cancel (its id, from ai's reply when you set it); to move one, cancel with new minutes and note.")
SCHEMA = {"type": "object", "properties": {
    "minutes": {"type": "number", "description": "How many minutes from now: 1 to 1440 (24 hours)."},
    "note": {"type": "string", "description": "What to do when woken, as a short note to yourself: one line."},
    "cancel": {"type": "string", "description": "Optional: the id of one of this chat's waiting wake-ups to take off. "
               "Alone, it only takes that one off; with minutes and note, the new one replaces it."}},
    "required": []}

# The turn's opening note (ai.wake_chat's note). chats.py shows it as a small ⏰ note, never as his words (NOTE_RE).
WAKE_NOTE = ("(From ai, not from {owner}: you asked ai to wake you now (wake_me, set {ago}): «{note}». Do that now, "
             "then tell {owner} in your answer what you found. Call wake_me again only if you really need another look "
             "later: after {most} wake-ups in a row with no message from him, ai stops waking this chat.{others})")
NOTE_RE = re.compile(r"^\s*\(From ai, not from [^:()]{1,40}: you asked ai to wake you now \(wake_me, set [^)]*\): «(.+?)»\. Do that now",
                     re.S)

# A chat whose last run ended badly isn't woken by ai on its own (it would spend more on its own): held for him
HELD = {"hit cap": "its last run hit its cap", "failed": "its last run failed", "crashed": "its last run crashed",
        "stopped unexpectedly": "its last run stopped unexpectedly",
        # stopped, but not by his Stop (that drops them: ai.stop marks it stopped_by "him"): a signal, an Esc pause
        "stopped": "its last run was stopped or paused"}
WAITS = ("running", "asks", "parked", "lanes")  # tick's look() states that wait (and "held:<ending>")
# his refusals that only mean "not now" (ai.start): the chat is working, or its project's lanes are all busy
BUSY_RE = re.compile(r"still working|chats working", re.I)

STOPPED_ROW = ("Stopped waking itself: {n} wake-ups in a row without a message from you. Reply to carry on.")
STOPPED_TOOL = ("Not set: this chat has already woken itself {n} times in a row without a message from Rohit, so ai "
                "won't wake it again until he writes. Say in your answer where things stand and what you'd check next.")


def _clean(text) -> str:
    return " ".join(str(text or "").split())[:NOTE_MAX]


def _ago(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} min ago" if m < 90 else f"{m / 60:.1f} h ago".replace(".0 h", " h")


def span(minutes: float) -> str:
    """How long from now, as the agent and the chat say it: never a clock time (ai cloud's clock is UTC, his isn't)."""
    m = max(1, round(float(minutes)))
    return f"{m} min" if m < 90 else f"{m / 60:.1f} h".replace(".0 h", " h")


def _list(rec: dict | None) -> list[dict]:
    return [w for w in (rec or {}).get("wakeups") or [] if isinstance(w, dict) and w.get("id")]


def pending(rec: dict | None) -> list[dict]:
    """The chat's wake-ups still to come, soonest first."""
    return sorted(_list(rec), key=lambda w: float(w.get("at") or 0))


def listed(ws: list[dict], now: float) -> str:
    """The waiting ones as the agent is told them: how long from now, the note, the id (to cancel or move it)."""
    return "; ".join(f"in {span(max(0.0, float(w.get('at') or 0) - now) / 60)}: {_clean(w.get('note'))[:120]} "
                     f"(id {w['id']})" for w in sorted(ws, key=lambda x: float(x.get("at") or 0)))


def comes_before(rec: dict | None, t: float) -> bool:
    """A wake-up of the chat that starts by itself before t. Idle compaction (ai.compact_idle) leaves the chat alone when
    one comes before its prompt cache runs out: the woken run reads the warm cache with every detail (the review). One
    known to wait for him (his card open, held after a bad end) doesn't count: his reply starts the next run."""
    return any(float(w.get("at") or 0) < t and w.get("waits") != "asks" and not str(w.get("waits") or "").startswith("held:")
               for w in pending(rec))


def is_wake_task(task: str | None, w: dict) -> bool:
    """A job's task is this wake-up's turn (ai.wake_chat with note_for's note): told from his own run of the chat."""
    t = str(task or "")
    return "you asked ai to wake you now (wake_me, set " in t and f"«{_clean(w.get('note'))}»" in t


def shown(ok: bool, text: str, w: dict | None) -> tuple[str, str]:
    """The runner's console line for a wake_me call: (head, body)."""
    if ok and w:
        return f"  ⏰ wakes in {span((float(w['at']) - float(w['set'])) / 60)}: ", str(w["note"])
    if ok:
        return "  ⏰ wake-up cancelled: ", text.removeprefix("Cancelled: ")
    return "  ⏰ wake-up not set: ", text


def _chats():
    import chats
    return chats


def add(runs: Path, chat: str, minutes, note, now: float | None = None,
        cancel: str | None = None) -> tuple[bool, str, dict | None]:
    """wake_me: (ok, what to tell the agent, the new wake-up). cancel (an id of the chat's waiting ones): alone, that
    one is taken off (ok, None); with minutes and note, the new one replaces it, in one step under chats' lock (the
    review: the agent couldn't take off a wake-up it no longer needed)."""
    chats = _chats()
    now = now or time.time()
    note = _clean(note)
    cancel = _clean(cancel)[:40]
    only_cancel = bool(cancel) and minutes in (None, "") and not note
    no = "Not cancelled" if only_cancel else "Not set"
    try:
        m = float(minutes)
    except (TypeError, ValueError):
        m = float("nan")
    if not chat:
        return False, f"{no}: ai can't tell which chat this is, so it can't wake it.", None
    if not only_cancel:
        if not note:
            return False, "Not set: give the note, one line saying what to do when woken.", None
        if m != m or m < MIN_MINUTES:
            return False, f"Not set: minutes must be a number from {MIN_MINUTES} to {MAX_MINUTES}.", None
        if m > MAX_MINUTES:
            return False, (f"Not set: at most 24 hours ahead ({MAX_MINUTES} minutes). For later than that, say in your "
                           "answer what to check and when, so Rohit can set a reminder."), None
    got: dict = {}
    replaced = ""
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        if rec is None:
            return False, f"{no}: this chat's record isn't there.", None
        have = _list(rec)
        if cancel:
            hit = next((w for w in have if w.get("id") == cancel), None)
            if hit is None:
                return False, (f"{no}: no wake-up with id {cancel} is waiting in this chat"
                               + (f" (waiting: {listed(have, now)})." if have else " (none is waiting).")), None
            if _claimed(hit, now):
                return False, f"{no}: that wake-up is starting this chat now.", None
            have = [w for w in have if w.get("id") != cancel]
            replaced = _clean(hit.get("note"))
            if only_cancel:
                chats.update(runs, chat, wakeups=have)
                return True, (f"Cancelled: the wake-up «{replaced}» won't come"
                              + (f". Still waiting: {listed(have, now)}." if have else "; none is waiting now.")), None
        if rec.get("archived") or rec.get("moved"):
            return False, "Not set: this chat is archived or on ai cloud.", None
        if int(rec.get("self_wakes") or 0) >= MAX_IN_ROW:
            chats.update(runs, chat, wake_note={"at": now, "text": STOPPED_ROW.format(n=MAX_IN_ROW)})
            return False, STOPPED_TOOL.format(n=MAX_IN_ROW), None
        if len(have) >= MAX_PENDING:
            return False, (f"Not set: this chat already has {MAX_PENDING} wake-ups waiting ({listed(have, now)}). Put "
                           "what you need into one of those times, or move one: wake_me with cancel (its id) and your "
                           "new minutes and note."), None
        w = {"id": secrets.token_hex(4), "at": round(now + m * 60, 1), "note": note, "set": now}
        got = w
        chats.update(runs, chat, wakeups=have + [w])
    n = len(have) + 1
    return True, (f"Set: ai wakes this chat in {round(m)} min with your note «{note}»"
                  + (f", in place of «{replaced}»" if replaced else "") + f". Its id is {w['id']} (wake_me with "
                  f"cancel={w['id']} takes it off, or moves it with new minutes and note). Rohit sees it in the chat "
                  f"(on his own clock) and can cancel it ({n} of {MAX_PENDING} waiting). If you're still working then, "
                  "it comes after this run ends. Finish what you can now, end your turn, and say in your answer that "
                  f"you'll look again in about {span(m)} (give no clock time: ai's clock may not be his)."), got


def _mono() -> float:
    return time.monotonic()  # (the Mac's sleep doesn't move it: a start the Mac slept through isn't taken for hung)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:  # it exists (ai.alive: inside ChatGPT's sandbox every process answers so)
        return True
    except OSError:
        return False


def _cmd(pid: int) -> str | None:
    """Process pid's command line ("" when there is no such process, or it has ended and waits to be reaped), None
    when ps can't say."""
    try:
        r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode in (0, 1) else None


def _claim_live(w: dict) -> bool:
    """The process that claimed it is still alive and is still that process: ai.py _wakeme <chat> <its id> (a pid
    reused by another process, or one ended and not yet reaped, isn't)."""
    pid = int(w.get("pid") or 0)
    if pid == os.getpid():
        return True
    if pid <= 0 or not _alive(pid):
        return False
    cmd = _cmd(pid)
    return cmd is None or ("_wakeme" in cmd and str(w.get("id")) in cmd)


def _claimed(w: dict, now: float) -> bool:
    """Its process has it and is starting the turn (claim): too late to cancel it. As long as that process lives (the
    second review: a time limit let Cancel "work" on a slow start, and the tick drop it as dead mid-start); a claim
    written without a pid keeps the old time limit."""
    if not w.get("claimed"):
        return False
    if not w.get("pid"):
        return now - float(w.get("claimed") or 0) < FIRING_HOLD
    return _claim_live(w)


def _hung(w: dict) -> bool:
    """Its claiming process has been starting for over CLAIM_MAX of awake time."""
    at = float(w.get("claimed_mono") or 0)
    return bool(at) and at <= _mono() and _mono() - at > CLAIM_MAX


def _stop_claimant(w: dict) -> None:
    """A claiming process hung past CLAIM_MAX: stopped (SIGKILL after twice that), so it can't start the chat after the
    tick has given its wake-up up. Only ai.py _wakeme for this wake-up (_claim_live checked its command line)."""
    pid = int(w.get("pid") or 0)
    if pid <= 0 or pid == os.getpid():
        return
    sig = signal.SIGKILL if _mono() - float(w.get("claimed_mono") or 0) > 2 * CLAIM_MAX else signal.SIGTERM
    try:
        os.kill(pid, sig)
        print(f"wake-up {w.get('id')}: its start process {pid} hung past {int(CLAIM_MAX // 60)} min, stopped", flush=True)
    except OSError:
        pass


def _starting(w: dict, now: float) -> bool:
    """Marked by the tick (its process on its way) or claimed by that process: later ticks leave it alone."""
    return now - float(w.get("firing") or 0) < FIRING_HOLD or _claimed(w, now)


def cancel(runs: Path, chat: str, wid: str, now: float | None = None) -> str:
    """His Cancel: "cancelled" (off at once; never fires, even if its process is on its way: claim finds it gone),
    "starting" (its process already claimed it and is starting the turn: stop the chat instead), or "gone"."""
    chats = _chats()
    now = now or time.time()
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        have = _list(rec)
        hit = next((w for w in have if w.get("id") == wid), None)
        if hit is None:
            return "gone"
        if _claimed(hit, now):
            return "starting"
        chats.update(runs, chat, wakeups=[w for w in have if w.get("id") != wid])
    return "cancelled"


def claim(runs: Path, chat: str, wid: str, now: float | None = None) -> dict | None:
    """Its process (ai.wake_me_start), before it starts anything: takes the wake-up for good under chats' lock, so a
    Cancel from then on is refused rather than said to work while the chat starts anyway. None: cancelled meanwhile
    (or another process has it)."""
    chats = _chats()
    now = now or time.time()
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        cur = _list(rec)
        hit = next((w for w in cur if w.get("id") == wid), None)
        if hit is None or _claimed(hit, now):
            return None
        hit.pop("firing", None)
        hit.pop("retry_at", None)
        hit.update(claimed=now, pid=os.getpid(), claimed_mono=_mono())  # (live while this process is: _claimed)
        chats.update(runs, chat, wakeups=cur)
        out = dict(hit)
        out["others"] = [dict(x) for x in cur if x.get("id") != wid]  # (the woken note lists them: note_for)
        return out


def his_message(runs: Path, chat: str) -> None:
    """A message from him (new or mid-run, any page): the count in a row starts again and the stop note goes. Only
    for his own words: ai's own starts (a revived run, a wake) never reset it (ai.start checks ledger.his_words)."""
    chats = _chats()
    rec = chats.load(runs, chat) if chat else None
    if rec and (rec.get("self_wakes") or rec.get("wake_note")):
        chats.update(runs, chat, self_wakes=0, wake_note=None)


def drop_all(runs: Path, chat: str, text: str | None = None, now: float | None = None,
             times: list | None = None) -> list[dict]:
    """Every wake-up of the chat off (he stopped it, archived it...), with the chat's note when `text` (its "{when}"
    is written by the page from `times`, on his own clock)."""
    chats = _chats()
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        had = _list(rec)
        if not had and not text:
            return []
        fields: dict = {"wakeups": []}
        if text and had:
            fields["wake_note"] = {"at": now or time.time(), "text": text, **({"times": times} if times else {})}
        if rec is not None:
            chats.update(runs, chat, **fields)
    return had


def stopped(runs: Path, chat: str, now: float | None = None) -> list[dict]:
    """He stopped the chat (any Stop: ai.stop): its wake-ups go, and the chat says so (never started again by ai)."""
    rec = _chats().load(runs, chat)
    p = pending(rec)
    if not p:
        return []
    return drop_all(runs, chat, f"Wake-up{'s' if len(p) > 1 else ''} {{when}} cancelled: you stopped this chat.", now,
                    times=[float(w["at"]) for w in p])


def waiting(runs: Path, chat: str, ids=()) -> bool:
    """One of the wake-ups with these ids (the ones this run set: the runner keeps them) is still to come. Then an
    answer like "I'll look again in about 30 min" is a real end, not a progress note: agent.interim_answer would send it
    back to wait inside the turn with sleep (seen in the fix round's real run, 2026-11-24), which is what wake_me is
    there to avoid. Both runners ask this before sending it back. A wake-up set before this run doesn't count (the
    second review: one 23 h away switched the gate off for every later turn of the chat)."""
    want = {str(i) for i in ids or () if i}
    if not chat or not want:
        return False
    try:
        return any(w.get("id") in want for w in _list(_chats().load(runs, chat)))
    except Exception:  # noqa: BLE001
        return False


def note_for(w: dict, owner: str = "Rohit", now: float | None = None, others: list | None = None) -> str:
    """The woken turn's opening note; the chat's other waiting wake-ups listed with their ids, so the agent can take
    one off it no longer needs (the review)."""
    now = now or time.time()
    rest = [x for x in others or [] if isinstance(x, dict) and x.get("id") and x.get("id") != w.get("id")]
    more = (f" Still waiting in this chat: {listed(rest, now)}; one you no longer need: wake_me with cancel and its id."
            if rest else "")
    return WAKE_NOTE.format(owner=owner, ago=_ago(now - float(w.get("set") or 0)),
                            note=_clean(w.get("note")), most=MAX_IN_ROW, others=more)


_SCAN: dict = {}  # chat file -> ((inode, mtime_ns, size), has wake-ups): due_records parses only files that changed


def due_records(runs: Path) -> list[dict]:
    """The chat records that have wake-ups. Every chat file is looked at (a stat) twice a minute, but only one that
    changed since the last look is read and parsed (the review: reading all ~600 records each tick doubled the work
    fire_reminders already does); ones with wake-ups are read fresh each time (a few)."""
    chats = _chats()
    folder = chats.folder_of(runs)
    out, seen = [], set()
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    for e in entries:
        if not e.name.endswith(".json") or e.name.startswith("."):
            continue
        key = str(Path(e.path))
        seen.add(key)
        try:
            st = e.stat()
        except OSError:
            continue
        sig = (st.st_ino, st.st_mtime_ns, st.st_size)
        old = _SCAN.get(key)
        if old and old[0] == sig and not old[1]:
            continue  # unchanged, and it had none
        try:
            rec = json.loads(Path(e.path).read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or not rec.get("id") or not rec.get("folder"):
            continue
        has = bool(_list(rec))
        _SCAN[key] = (sig, has)
        if has:
            out.append(rec)
    for gone in [k for k in _SCAN if k.startswith(str(folder) + os.sep) and k not in seen]:
        _SCAN.pop(gone, None)
    return out


def _wait(runs: Path, chat: str, wid: str, state: str) -> None:
    """Notes why a due wake-up waits, for the page's row ("Waits for your answer"...); written only when it changes."""
    chats = _chats()
    with chats.locked(runs):
        cur = _list(chats.load(runs, chat))
        hit = next((x for x in cur if x.get("id") == wid), None)
        if hit is None or hit.get("waits") == state:
            return
        hit["waits"] = state
        chats.update(runs, chat, wakeups=cur)


def _late_drop(runs: Path, chat: str, w: dict, now: float) -> None:
    chats = _chats()
    with chats.locked(runs):
        fresh = chats.load(runs, chat)
        chats.update(runs, chat, wakeups=[x for x in _list(fresh) if x.get("id") != w["id"]],
                     wake_note={"at": now, "text": f"Wake-up «{_clean(w.get('note'))[:80]}» dropped: it waited over "
                                                   f"{int(LATE_DROP // 3600)} h to start."})


def _expired(runs: Path, chat: str, w: dict, running_now: bool, now: float, task: str | None = None) -> None:
    """A mark whose FIRING_HOLD ran out, or a claim whose process is gone. Read again under chats' lock first: if it
    changed since the tick read it (its process claimed it at that moment) or its claimant lives, it's left alone (the
    second review). Never claimed: its process didn't begin, a try (dropped after MAX_TRIES). Claimed: its process died
    while starting; never fired again (two runs on one chat): started if the chat runs this wake-up's turn now (task:
    the running job's; None: not known, any run), else dropped with a note."""
    chats = _chats()
    with chats.locked(runs):  # (re-entrant: failed and started_ok take it again in this thread)
        fresh = next((x for x in _list(chats.load(runs, chat)) if x.get("id") == w.get("id")), None)
        if fresh is None or any(fresh.get(k) != w.get(k) for k in ("firing", "claimed", "pid")) or _starting(fresh, now):
            return
        if fresh.get("claimed"):
            if running_now and (task is None or is_wake_task(task, fresh)):
                started_ok(runs, chat, fresh["id"])
            else:
                failed(runs, chat, fresh["id"], "its start ended without a word", final=True)
            return
        failed(runs, chat, fresh["id"], "its start process didn't begin")


def tick(runs: Path, running, look, spawn, now: float | None = None, records: list | None = None) -> list[str]:
    """Each chat with a wake-up due: started, left waiting, or dropped (the module's doc). running: the chats with a
    job running (a dict: chat -> that job's task, so a dead claimant's wake-up is taken as started only when the run is
    its own). look(chat) -> None (go), "running", "asks", "parked", "lanes", "held:<ending>", "stopped", "archived" or
    "gone". spawn(chat, wake_id, test) starts its process. The chats started."""
    chats = _chats()
    now = now or time.time()
    started = []
    for rec in (due_records(runs) if records is None else records):
        chat = rec["id"]
        have = pending(rec)
        if not any(float(w.get("at") or 0) <= now for w in have):
            continue
        for w in have:  # a start process hung past CLAIM_MAX: stopped; the next tick finds its claim dead
            if w.get("claimed") and w.get("pid") and _hung(w) and _claimed(w, now):
                _stop_claimant(w)
        if any(_starting(w, now) for w in have):
            continue  # one is being started now: its process claims it and takes it off
        stale = [w for w in have if w.get("firing") or w.get("claimed")]
        if stale:
            task = running.get(chat) if isinstance(running, dict) else None
            for w in stale:
                _expired(runs, chat, w, chat in running, now, task)
            rec = chats.load(runs, chat) or {}
            have = pending(rec)
            if any(_starting(w, now) for w in have):
                continue  # (claimed at that very moment: _expired left it)
        due = [w for w in have if float(w.get("at") or 0) <= now and float(w.get("retry_at") or 0) <= now]
        if not due:
            continue
        state = "running" if chat in running else look(chat)
        if state in ("gone", "archived"):
            drop_all(runs, chat, now=now)
            print(f"wake-ups of {chat} dropped: the chat is {state}", flush=True)
            continue
        if state == "stopped":
            stopped(runs, chat, now)
            print(f"wake-ups of {chat} dropped: he stopped the chat", flush=True)
            continue
        w = due[0]
        if state in WAITS or str(state or "").startswith("held:"):
            if now - float(w["at"]) > LATE_DROP:
                _late_drop(runs, chat, w, now)
            else:
                _wait(runs, chat, w["id"], state)
            continue
        if int(rec.get("self_wakes") or 0) >= MAX_IN_ROW:
            drop_all(runs, chat, STOPPED_ROW.format(n=MAX_IN_ROW), now)
            print(f"wake-ups of {chat} stopped: {MAX_IN_ROW} in a row without him", flush=True)
            continue
        with chats.locked(runs):  # marked under the lock: a second tick at the same moment sees it
            fresh = chats.load(runs, chat)
            cur = _list(fresh)
            hit = next((x for x in cur if x.get("id") == w["id"]), None)
            if hit is None or _starting(hit, now):
                continue
            hit["firing"] = now
            hit.pop("waits", None)
            hit.pop("retry_at", None)
            chats.update(runs, chat, wakeups=cur)
        try:
            spawn(chat, w["id"], bool(rec.get("test")))
            started.append(chat)
            print(f"woke chat {chat}: its own wake-up «{_clean(w.get('note'))[:80]}»", flush=True)
        except Exception as exc:  # noqa: BLE001
            failed(runs, chat, w["id"], str(exc))
            print(f"waking chat {chat} for its wake-up failed: {exc}", flush=True)
    return started


def started_ok(runs: Path, chat: str, wid: str) -> None:
    """Its turn began: off the list, one more in a row."""
    chats = _chats()
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        if rec is None or not any(w.get("id") == wid for w in _list(rec)):
            return
        chats.update(runs, chat, wakeups=[w for w in _list(rec) if w.get("id") != wid],
                     self_wakes=int(rec.get("self_wakes") or 0) + 1)


def failed(runs: Path, chat: str, wid: str, why: str = "", counted: bool = True, final: bool = False,
           now: float | None = None) -> None:
    """Its start didn't happen. counted (refused for a reason that won't pass by itself, or its process failed): a try,
    and after MAX_TRIES it goes with a note. Not counted (the chat or its project was busy: BUSY_RE): back to waiting,
    dropped only after LATE_DROP. final: goes now, with the note."""
    chats = _chats()
    now = now or time.time()
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        cur = _list(rec)
        hit = next((w for w in cur if w.get("id") == wid), None)
        if hit is None:
            return
        for k in ("firing", "claimed", "pid", "claimed_mono"):
            hit.pop(k, None)
        if counted:
            hit["tries"] = int(hit.get("tries") or 0) + 1
        else:
            hit["waits"] = "lanes" if "chats working" in why else "running"
            if "chats working" in why:  # a lane held by more than running jobs (a copy that couldn't merge, a dead
                hit["retry_at"] = now + BUSY_RETRY  # job): not a start every tick for 12 h (the review)
        fields: dict = {"wakeups": cur}
        if final or (counted and hit["tries"] >= MAX_TRIES):
            fields["wakeups"] = [w for w in cur if w.get("id") != wid]
            fields["wake_note"] = {"at": now, "text": f"Wake-up «{_clean(hit.get('note'))[:80]}» couldn't "
                                                      f"start{': ' + _clean(why)[:160] if why else ''}."}
        elif not counted and now - float(hit.get("at") or now) > LATE_DROP:
            fields["wakeups"] = [w for w in cur if w.get("id") != wid]
            fields["wake_note"] = {"at": now, "text": f"Wake-up «{_clean(hit.get('note'))[:80]}» dropped: it waited "
                                                      f"over {int(LATE_DROP // 3600)} h to start."}
        chats.update(runs, chat, **fields)


def for_page(rec: dict | None, now: float | None = None) -> list[dict]:
    """The chat's wake-ups as the page shows them (it says the time on his own clock), with why a due one waits:
    "starting" (marked or claimed: Cancel is refused once claimed), "asks", "parked", "lanes", "held" (with held_why)
    or "running"."""
    now = now or time.time()
    out = []
    for w in pending(rec):
        row = {"id": w["id"], "at": w.get("at"), "note": w.get("note") or ""}
        waits = str(w.get("waits") or "")
        if _starting(w, now):
            row["state"] = "starting"
        elif waits.startswith("held:"):
            row["state"], row["held_why"] = "held", HELD.get(waits[5:], "its last run didn't end well")
        elif waits:
            row["state"] = waits
        out.append(row)
    return out
