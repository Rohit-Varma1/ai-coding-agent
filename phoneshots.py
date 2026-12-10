"""A screenshot or screen recording he just took, offered above the reply box (2026-11-28).

Rohit: in the Claude app the keyboard offers a fresh screenshot to paste; "our tool never does that". A web page can't
have that chip (Chrome 158 keeps the keyboard's picture offer off, CASES.md), and a page can't look into the phone's
pictures. ai on the Mac can: it already reaches his phones over adb. So when he taps the reply box on a phone, the page
asks here; ai finds the phone the request came from (its Tailscale address is its adb address), looks in its
screenshot and screen-recording folders for a file from the last few minutes, and the page shows its own chip. One tap
copies the file to the Mac and attaches it.

Before the tap: names, sizes and times, only in the folders below, and for the newest screenshot the picture itself is
read once to make the chip's small picture; only that small picture is kept on the Mac (the full copy is deleted at
once: the first build kept it, ChatGPT's review 2026-11-28). The full file is kept only after his tap, for an hour.
"""

from __future__ import annotations

import functools
import hashlib
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

FRESH = 180        # s: a file older than this is not offered
TAKE_WITHIN = 900  # s: a chip already on his screen still works this long after the file was made
SETTLED = 3        # s: a recording touched more recently than this may still be recording
PICTURE_BYTES = 40_000_000
VIDEO_BYTES = 600_000_000
KEEP = 3600        # s: ai's copy of a picture he added (the page reads it back at once; the message keeps its own)
THUMB_KEEP = 900   # s: a chip's small picture
PHONES = ("phone", "tablet")  # never a watch: its relay sits at the phone's own address (devices.FIRST_NAMES)
# one lock per file being copied, [lock, how many hold or wait for it]: several chips' small pictures are made side by
# side, each file once. An entry goes when its last user leaves, never while one is in use: the table used to be
# emptied whole past 200 entries, and a second request for a file still being copied then got a new lock and copied
# it again (ChatGPT's review, 2026-11-29)
_COPYING: dict = {}
_COPYING_GUARD = threading.Lock()


class _one_at_a_time:
    """with _one_at_a_time(key): one caller per key at a time; the key's lock lives only while someone uses it."""

    def __init__(self, key: str):
        self.key = key

    def __enter__(self):
        with _COPYING_GUARD:
            entry = _COPYING.setdefault(self.key, [threading.Lock(), 0])
            entry[1] += 1
        self.entry = entry
        try:
            entry[0].acquire()
        except BaseException:
            self._leave()
            raise
        return self

    def _leave(self) -> None:
        with _COPYING_GUARD:
            self.entry[1] -= 1
            if self.entry[1] <= 0 and _COPYING.get(self.key) is self.entry:
                del _COPYING[self.key]

    def __exit__(self, *exc):
        self.entry[0].release()
        self._leave()
        return False

# where Android, Samsung and his own recorder put them (read on his Pixel and Z Fold, 2026-11-28)
PICTURE_DIRS = ["/sdcard/Pictures/Screenshots", "/sdcard/DCIM/Screenshots"]
VIDEO_DIRS = ["/sdcard/DCIM/Screen recordings", "/sdcard/Movies/ScreenRecordings", "/sdcard/Movies/Screen recordings",
              "/sdcard/Pictures/ScreenRecordings"]
MIXED_DIRS = ["/sdcard/Movies"]  # other videos live here too: only names that say screen recording
SCREEN_NAME = re.compile(r"screen[ _-]?record|^screen-\d", re.I)
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
VIDEOS = {".mp4": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska", ".mov": "video/quicktime"}


def _adb() -> str:
    return os.environ.get("AI_REAL_ADB") or "adb"


def caller_ip(peer: str, headers) -> str:
    """The address the request came from: through tailscale serve (from this Mac) the one Tailscale passes on."""
    if peer in ("127.0.0.1", "::1"):
        first = (headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return first if re.fullmatch(r"[\d.]+", first) else ""
    return peer if re.fullmatch(r"[\d.]+", peer or "") else ""


def device_for(ip: str, attached: dict, kinds: dict) -> str | None:
    """The online phone whose adb address is this one (100.64.0.12 -> 100.64.0.12:5555). None: a Mac, a phone ai
    doesn't reach over that address, or one that's offline. Never a guess, and never another device at the same
    address: the watch's relay is the Pixel's address on another port, and with the Pixel itself offline the first
    build would have looked on the watch (ChatGPT's review, 2026-11-28). kinds: {serial: "phone" | "watch" | ...}."""
    if not ip:
        return None
    for serial, a in attached.items():
        if (a.get("state") == "device" and re.fullmatch(re.escape(ip) + r":\d+", serial)
                and kinds.get(serial) in PHONES):
            return serial
    return None


def _q(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


END = "#end"  # the listing's last line: without it the answer was cut short (adb dropped mid-answer)


def list_command() -> str:
    """The phone's clock, then each file as time|time to the nanosecond|size|path, then END. The clock and the second
    time are finer than a second so two screenshots saved in the same second keep the order they were taken in."""
    dirs = " ".join(_q(d) for d in PICTURE_DIRS + VIDEO_DIRS + MIXED_DIRS)
    return (f"date +%s.%N; for d in {dirs}; do [ -d \"$d\" ] && find \"$d\" -maxdepth 1 -type f -mmin -{TAKE_WITHIN // 60 + 2} "
            f"-exec stat -c '%Y|%y|%s|%n' {{}} + ; done 2>/dev/null; echo '{END}'")


CLOCK = re.compile(r"(\d+)(\.\d+)?")


def complete(text: str) -> bool:
    """The whole answer came: the phone's clock first, END last. A listing cut short after the clock used to read as
    "the file is gone", and the chip went for good (ChatGPT's review, 2026-11-29)."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return len(lines) >= 2 and bool(CLOCK.fullmatch(lines[0])) and lines[-1] == END


def _stamp(name: str) -> tuple:
    """The time in a screenshot's own name, as numbers: Screenshot_2026-11-29-10-04-09-14_40deb.jpg (OnePlus, the
    last pair finer than a second) -> (2026, 11, 29, 10, 4, 9, 14). Only the first run of digits and dashes: the
    letters after it are not a time."""
    m = re.search(r"\d[\d-]*\d", name)
    return tuple(int(n) for n in m.group(0).split("-") if n) if m else ()


def _newer(a: dict, b: dict) -> int:
    """Newest first. Within one second: the file time's fraction, then the finer time in the two names when they are
    named the same way, then the name, so the order never depends on which file the phone listed first (ChatGPT's
    review, 2026-11-29: reversing the listing reversed two screenshots saved in the same second)."""
    if a["fine"] != b["fine"]:
        return -1 if a["fine"] > b["fine"] else 1
    sa, sb = _stamp(a["name"]), _stamp(b["name"])
    if len(sa) == len(sb) and sa != sb:
        return -1 if sa > sb else 1
    return (a["name"] < b["name"]) - (a["name"] > b["name"])


def parse(text: str, serial: str, within: float = FRESH) -> list[dict]:
    """The files in a listing that may be offered, newest first. Times are the phone's own clock on both sides."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    clock = CLOCK.fullmatch(lines[0]) if lines else None
    if not clock:
        return []
    now, now_fine = int(clock.group(1)), float(clock.group(0))
    out = []
    for line in lines[1:]:
        m = re.fullmatch(r"(\d+)\|(?:\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d+)?[^|/]*\|)?(\d+)\|(/.+)", line)
        if not m:
            continue
        mtime, size, path = int(m.group(1)), int(m.group(3)), m.group(4)
        fine = mtime + float(m.group(2) or 0)
        folder, name = path.rsplit("/", 1)
        ext = os.path.splitext(name)[1].lower()
        if name.startswith(".") or not size or "\n" in path:
            continue  # ".pending-…": Android's name for a file still being written
        if ext in PICTURES and folder in PICTURE_DIRS:
            kind, most = "picture", PICTURE_BYTES
        elif ext in VIDEOS and (folder in VIDEO_DIRS or (folder in MIXED_DIRS and SCREEN_NAME.search(name))):
            kind, most = "video", VIDEO_BYTES
        else:
            continue
        age = now - mtime  # whole seconds decide what is fresh, as before
        if age > within or age < (SETTLED if kind == "video" else 0) or size > most:
            continue
        key = hashlib.sha256(f"{serial}|{path}|{mtime}|{size}".encode()).hexdigest()[:20]
        out.append({"id": key, "kind": kind, "name": name, "path": path, "size": size,
                    "age": max(0, round(now_fine - fine, 3) if now_fine != now or fine != mtime else age),
                    "mtime": mtime, "fine": fine, "type": (PICTURES if kind == "picture" else VIDEOS)[ext]})
    out.sort(key=functools.cmp_to_key(_newer))
    # the page orders by age alone: no two files ever share one, so its row follows this order whatever the clocks gave
    for before, f in zip(out, out[1:]):
        if f["age"] <= before["age"]:
            f["age"] = round(before["age"] + 0.001, 3)
    return out


def listing(serial: str, run=None) -> str:
    if run:
        return run(serial, list_command())
    try:
        done = subprocess.run([_adb(), "-s", serial, "shell", list_command()], capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.SubprocessError):
        return ""
    return _whole(done.stdout or "", done.returncode)


def _whole(text: str, code: int) -> str:
    """adb's answer as a listing. One adb ended badly on (it dropped mid-answer) loses its END line, so nobody reads
    it as the whole list; what did arrive is still there for a file that is in it."""
    if code == 0:
        return text
    return "\n".join(l for l in text.splitlines() if l.strip() != END)


MOST = 4  # offered at once, newest first


def newest(serial: str, run=None) -> dict | None:
    """The newest fresh screenshot or screen recording on this phone, or None."""
    found = parse(listing(serial, run), serial)
    return found[0] if found else None


def fresh(serial: str, run=None) -> list[dict]:
    """Every fresh screenshot and screen recording on this phone, newest first, at most MOST. Rohit, 2026-11-29: two
    screenshots taken seconds apart on his OnePlus Open, and only the newer one was ever offered."""
    return parse(listing(serial, run), serial)[:MOST]


def cache(pasted: Path) -> Path:
    return pasted / "phone"


def tidy(pasted: Path, now: float | None = None) -> None:
    """ai's own copies go: a small picture after 15 minutes, an added picture after an hour, a half-made file after a
    minute. Run each time a phone asks, so the last one never stays (the first build cleared only on the next copy)."""
    now = now or time.time()
    for old in cache(pasted).glob("*"):
        try:
            keep = 60 if ".part" in old.name else THUMB_KEEP if old.name.endswith(".thumb.png") else KEEP
            if old.is_file() and old.stat().st_mtime < now - keep:
                old.unlink()
        except OSError:
            pass


def keep_tidy(pasted: Path, every: float = 300, sleep=time.sleep, turns: int | None = None) -> None:
    """ai's copies go on time by themselves: now (the server just started) and every five minutes after, whether or
    not a phone ever asks again. Before, only the next ask cleared them, so a screenshot he added and then closed ai
    on could stay past its hour (ChatGPT's review, 2026-11-28). Runs for as long as the server does (its own thread)."""
    n = 0
    while turns is None or n < turns:
        try:
            tidy(pasted)
        except Exception:  # noqa: BLE001  (a cleanup must never take the server down)
            pass
        n += 1
        if turns is None or n < turns:
            sleep(every)


def pull(serial: str, shot: dict, out: Path, fetch=None) -> bool:
    """Copy the file off the phone, whole (its size must match the listing's), to `out`. Each copy has its own
    half-made file: two at once for one screenshot (the chip's small picture and his tap) shared one and one failed."""
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(f"{out.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        if fetch:
            part.write_bytes(fetch(serial, shot["path"]))
        else:
            with open(part, "wb") as f:  # exec-out: the bytes as they are (shell would mangle line ends)
                subprocess.run([_adb(), "-s", serial, "exec-out", "cat " + _q(shot["path"])], stdout=f,
                               stderr=subprocess.DEVNULL, timeout=30 + shot["size"] / 150_000, check=True)
        if part.stat().st_size != shot["size"]:
            part.unlink(missing_ok=True)
            return False
        part.replace(out)
        return True
    except (OSError, subprocess.SubprocessError):
        part.unlink(missing_ok=True)
        return False


def copy_of(pasted: Path, serial: str, shot: dict, fetch=None) -> Path | None:
    """ai's copy of a picture he added (his tap): the whole file, kept an hour."""
    folder = cache(pasted)
    out = folder / (shot["id"] + os.path.splitext(shot["name"])[1].lower())
    if out.is_file() and out.stat().st_size == shot["size"]:
        return out
    return out if pull(serial, shot, out, fetch) else None


def is_picture(path: Path) -> bool:
    """The file starts as a PNG, JPEG or WebP does. A copy that doesn't is not a picture, whatever its name says:
    it was handed to the page as image/png and showed as a broken tile (ChatGPT's review, 2026-11-29). The page
    decodes it too; this only keeps plain rubbish from ever leaving the Mac."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return False
    return (head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"))


def thumb_of(pasted: Path, serial: str, shot: dict, small, fetch=None) -> bytes | None:
    """The chip's small picture. The screenshot is read off the phone once to make it and that copy is deleted at
    once: only the small picture stays on the Mac. small(path) -> PNG bytes (images.thumbnail)."""
    folder = cache(pasted)
    kept = folder / (shot["id"] + ".thumb.png")
    try:
        if kept.is_file():
            return kept.read_bytes()
    except OSError:
        pass
    with _one_at_a_time(shot["id"]):  # each file once (a reload asks again); four chips at once no longer wait for one another
        try:
            if kept.is_file():
                return kept.read_bytes()
        except OSError:
            pass
        whole = folder / f"{shot['id']}.{uuid.uuid4().hex[:8]}.whole{os.path.splitext(shot['name'])[1].lower()}.part"
        try:
            if not pull(serial, shot, whole, fetch):
                return None
            data = small(whole)
            if data:
                kept.write_bytes(data)
            return data or None
        except OSError:
            return None
        finally:
            whole.unlink(missing_ok=True)


def find(serial: str, key: str, run=None) -> dict | None:
    """The file a chip named, looked up again on the phone: the page never names a path."""
    return look(serial, key, run)[1]


def look(serial: str, key: str, run=None) -> tuple[str, dict | None]:
    """("ok", file), ("gone", None): the phone answered in full and the file isn't there (deleted, or too old), or
    ("away", None): the phone didn't answer, or only in part, so the chip may be tried again."""
    if not re.fullmatch(r"[0-9a-f]{20}", key or ""):
        return "gone", None
    text = listing(serial, run)
    shot = next((f for f in parse(text, serial, TAKE_WITHIN) if f["id"] == key), None)
    if shot:
        return "ok", shot
    # "gone" only from a whole answer: one cut short after the clock (adb dropped before the file list) said gone,
    # and the chip went for good (ChatGPT's review, 2026-11-29)
    return ("gone", None) if complete(text) else ("away", None)


def offer(shots) -> dict:
    """What the page is told: never the path. "shots": all of them, newest first; "shot": the newest, for a page
    opened before it knew of several."""
    shots = [shots] if isinstance(shots, dict) else list(shots or [])
    if not shots:
        return {}
    told = [{k: f[k] for k in ("id", "kind", "name", "size", "age")} for f in shots]
    return {"shot": told[0], "shots": told}
