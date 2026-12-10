"""Screenshots shown inside the terminal. When the agent looks at an image, it leaves an invisible
marker in the job's log; `ai log` and the one window turn markers into thumbnails with the kitty
graphics protocol, which Ghostty (and kitty) draw inline. Other terminals just skip the marker."""

import base64
import os
import re
import subprocess
import tempfile
from pathlib import Path

MARKER = "\x1b]7799;ai-image;{path}\x07"  # an OSC code terminals ignore; only our viewer reads it
MARKER_RE = re.compile(r"\x1b\]7799;ai-image;([^\x07]*)\x07\n?")
COLUMNS = 46  # thumbnail width in terminal cells


def supported() -> bool:
    try:
        import settings
        if settings.load().get("inline_images") is False:
            return False
    except Exception:
        pass
    term, program = os.environ.get("TERM", ""), os.environ.get("TERM_PROGRAM", "").lower()
    return program in ("ghostty", "kitty") or term in ("xterm-ghostty", "xterm-kitty")


def marker(path: str) -> str:
    return MARKER.format(path=path.replace("\x07", ""))


SHOTS = Path.home() / ".config" / "claude-agent" / "runs" / "shots"
KEEP_DAYS = 14


def keep(path: str, project: str) -> str:
    """Copy an image the agent looked at, so the log and report show exactly what it saw even after the
    agent overwrites or deletes the file. Copies older than two weeks are cleared out."""
    import shutil
    import time
    source = Path(path)
    if not source.is_file():
        return path
    folder = SHOTS / project
    folder.mkdir(parents=True, exist_ok=True)
    copy = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}-{source.name}"
    try:
        shutil.copy2(source, copy)
    except OSError:
        return path
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in folder.iterdir():
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    return str(copy)


LINKED = SHOTS / "linked"  # pictures an answer links to from outside ai's folders, kept (keep_linked)
LINKED_MAP = SHOTS / "linked.json"  # {the path the answer wrote: the kept copy}
LINK_RE = re.compile(r"\[[^\]]*\]\(<?(?:file://)?((?:/|~/)[^)<>\n]*?\.(?:png|jpe?g|webp|gif))>?\)", re.I)


def keep_linked(text: str, allowed: list[Path] | None = None) -> int:
    """Pictures an answer links to ([label](/tmp/x.png)) that /shot can't serve (outside ai's picture folder and the
    projects, 2026-11-18: ChatGPT's /tmp/callreview-panel-sm.png showed broken on the phone) are copied here once, so
    the picture opens now and after the temp file is gone. Returns how many were newly kept."""
    import hashlib
    import json
    import shutil
    found = {m.group(1).strip() for m in LINK_RE.finditer(text or "")}
    if not found:
        return 0
    try:
        known = json.loads(LINKED_MAP.read_text())
    except (OSError, ValueError):
        known = {}
    roots = [r.resolve() for r in (allowed or [])] + [SHOTS.resolve()]
    added = 0
    for raw in found:
        src = Path(raw).expanduser()
        try:
            real = src.resolve()
        except OSError:
            continue
        if any(r in real.parents for r in roots) or not real.is_file():
            continue
        st = real.stat()
        old = known.get(raw)
        if old and Path(old).is_file() and Path(old).stat().st_size == st.st_size:
            continue
        if st.st_size > 30_000_000:
            continue
        LINKED.mkdir(parents=True, exist_ok=True)
        copy = LINKED / f"{hashlib.sha1(f'{raw}|{st.st_mtime}'.encode()).hexdigest()[:12]}-{real.name}"
        try:
            shutil.copy2(real, copy)
        except OSError:
            continue
        known[raw] = str(copy)
        added += 1
    if added:
        import safefile
        safefile.update_json(LINKED_MAP, lambda d: d.update(known))
    return added


def linked_copy(path: str) -> Path | None:
    """The kept copy of a picture an answer linked to (keep_linked), or None."""
    import json
    try:
        got = json.loads(LINKED_MAP.read_text()).get(path)
    except (OSError, ValueError):
        return None
    p = Path(got) if got else None
    return p if p and p.is_file() and LINKED.resolve() in p.resolve().parents else None


def size_of(path: Path) -> tuple[int, int] | None:
    try:
        out = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)],
                             capture_output=True, text=True, timeout=10).stdout
        w = int(re.search(r"pixelWidth: (\d+)", out).group(1))
        h = int(re.search(r"pixelHeight: (\d+)", out).group(1))
        return w, h
    except Exception:
        return None


def thumbnail(path: Path, longest: int) -> bytes | None:
    """A PNG no bigger than needed for the cells it fills on a Retina screen (macOS sips)."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            small = Path(tmp) / "thumb.png"
            subprocess.run(["sips", "-s", "format", "png", "-Z", str(longest), str(path), "--out", str(small)],
                           capture_output=True, timeout=15, check=True)
            return small.read_bytes()
    except Exception:
        try:
            return path.read_bytes() if path.suffix.lower() == ".png" else None
        except OSError:
            return None


ROWS = 22  # a tall (phone) screenshot is fitted to this many lines; a wide one to COLUMNS


def kitty(path: str, columns: int = COLUMNS, rows: int = ROWS) -> str:
    """The escape codes that draw the image inline, sized to fit, then a new line."""
    p = Path(path)
    if not p.is_file():
        return f"      [screenshot no longer on disk: {p.name}]\n"
    dims = size_of(p) or (1, 2)
    tall = dims[1] >= dims[0]
    # a terminal cell is roughly 18 x 36 device pixels on a Retina Mac: enough pixels for the area, no more
    data = thumbnail(p, rows * 40 if tall else columns * 22)
    if not data:
        return ""
    fit = f"r={rows}" if tall else f"c={columns}"
    encoded = base64.standard_b64encode(data).decode("ascii")
    chunks = [encoded[i:i + 4096] for i in range(0, len(encoded), 4096)]
    out = []
    for n, chunk in enumerate(chunks):
        more = 1 if n < len(chunks) - 1 else 0
        if n == 0:  # a=T: send and show; f=100: PNG; r/c: size in cells; q=2: no replies from the terminal
            out.append(f"\x1b_Ga=T,f=100,{fit},q=2,m={more};{chunk}\x1b\\")
        else:
            out.append(f"\x1b_Gm={more};{chunk}\x1b\\")
    # a link under it: ⌘-click in Ghostty opens the full-size image (Preview zooms and pans)
    from urllib.parse import quote
    link = f"\x1b]8;;file://{quote(str(p))}\x1b\\⤢ open full size\x1b]8;;\x1b\\"
    return "      " + "".join(out) + "\n      " + link + "\n"


def render(text: str, draw: bool) -> str:
    """Replace markers in log text with thumbnails (or nothing, when the terminal can't draw them)."""
    if "\x1b]7799;" not in text:
        return text
    return MARKER_RE.sub(lambda m: kitty(m.group(1)) if draw else "", text)


# ---------- pictures you paste into a message ----------

PASTED = SHOTS / "pasted"
PICTURE_RE = re.compile(r"\[picture: ([^\]\s]+)\]")  # how a pasted picture travels inside a message
MAX_BYTES = 3_700_000  # under the API's 5 MB per picture once base64-encoded


def paste_from_clipboard() -> Path | None:
    """The picture on the clipboard (a screenshot you copied) saved as a file, made small enough to send. None when
    the clipboard holds no picture."""
    import subprocess
    import time
    PASTED.mkdir(parents=True, exist_ok=True)
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"
    for kind, ext in (("«class PNGf»", "png"), ("«class TIFF»", "tiff"), ("«class JPEG»", "jpg")):
        out = PASTED / f"{stamp}.{ext}"
        script = (f'set f to open for access POSIX file "{out}" with write permission\n'
                  f"try\nwrite (the clipboard as {kind}) to f\nclose access f\non error\nclose access f\nerror number -1\nend try")
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and out.exists() and out.stat().st_size > 0:
            return shrink(out)
        out.unlink(missing_ok=True)
    return None


def shrink(path: Path) -> Path:
    """At most 2000 px on its longest side (Claude scales bigger ones down anyway), PNG or JPEG, under MAX_BYTES."""
    import subprocess
    if path.suffix not in (".png", ".jpg"):
        png = path.with_suffix(".png")
        subprocess.run(["sips", "-s", "format", "png", str(path), "--out", str(png)], capture_output=True)
        path.unlink(missing_ok=True)
        path = png
    size = size_of(path)
    if size and max(size) > 2000:
        subprocess.run(["sips", "-Z", "2000", str(path)], capture_output=True)
    if path.stat().st_size > MAX_BYTES:
        jpg = path.with_suffix(".jpg")
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "82", str(path), "--out", str(jpg)],
                       capture_output=True)
        if jpg.exists():
            path.unlink(missing_ok=True)
            path = jpg
    return path


def travel_marker(path: Path) -> str:
    """How a pasted picture is written into the message: its place under the pasted folder."""
    try:
        return f"[picture: {path.relative_to(PASTED)}]"
    except ValueError:
        return f"[picture: {path}]"


def pictures_in(text: str) -> tuple[str, list[Path]]:
    """(the text with each picture as [picture N], the pictures' files, missing ones left out)."""
    found: list[Path] = []

    def swap(m):
        p = Path(m.group(1))
        p = p if p.is_absolute() else PASTED / p
        if not p.is_file():
            return "[a picture that is no longer there]"
        found.append(p)
        return f"[picture {len(found)}]"
    return VIDEO_RE.sub(lambda m: "[video]", PICTURE_RE.sub(swap, text)), found


# ---------- videos you attach to a message ----------
# Claude can't watch a video, so ai sends it as frames spread over the clip (with their times), what is said in it
# (Whisper on this Mac, when the clip has sound) and the file's path, so Claude can pull more frames where it needs to.

VIDEOS = PASTED / "videos"
VIDEO_RE = re.compile(r"\[video: ([^\]\s]+)\]")  # how an attached video travels inside a message
VIDEO_NOTE_RE = re.compile(r"^\[video (\d+): (\S+) · ")  # the note ai puts before a video's frames (path in group 2)
VIDEO_BLOCK_RE = re.compile(r"^\[video \d+(: | at |, what is said)")  # any text block of a video's (not his words)
VIDEO_KINDS = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm", "video/x-matroska": ".mkv",
               "video/3gpp": ".3gp", "video/x-m4v": ".m4v"}
VIDEO_BYTES = 1_000_000_000  # a bigger upload is refused
MOST_FRAMES = 16
FRAME_SIDE = 1024  # each frame's longest side: plenty to read a phone screen, about 600 tokens a frame


def _tool(name: str) -> str | None:
    import shutil
    return shutil.which(name) or next((p for p in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}")
                                       if Path(p).is_file()), None)


def video_marker(path: Path) -> str:
    try:
        return f"[video: {path.relative_to(PASTED)}]"
    except ValueError:
        return f"[video: {path}]"


VIDEO_KEEP_DAYS = 30


def clear_old_videos() -> None:
    """ai's copies of videos sent more than 30 days ago go, with their frames and words (they can be large)."""
    import shutil
    import time
    cutoff = time.time() - VIDEO_KEEP_DAYS * 86400
    for old in VIDEOS.glob("*"):
        try:
            if old.stat().st_mtime < cutoff:
                shutil.rmtree(old) if old.is_dir() else old.unlink()
        except OSError:
            pass


def video_path(name: str) -> Path | None:
    """The file a marker names, only inside ai's videos folder."""
    p = Path(name)
    p = (p if p.is_absolute() else PASTED / p).resolve()
    return p if VIDEOS.resolve() in p.parents and p.is_file() else None


def video_info(path: Path) -> dict:
    """{seconds, width, height, sound} from ffprobe; {} when it can't be read."""
    import json
    probe = _tool("ffprobe")
    if not probe:
        return {}
    try:
        out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height:"
                              "stream_side_data=rotation:stream_tags=rotate", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=30).stdout
        d = json.loads(out)
    except Exception:
        return {}
    streams = d.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        return {}
    w, h = video.get("width") or 0, video.get("height") or 0
    turn = str((video.get("tags") or {}).get("rotate") or "")
    turn = turn or str(next((x.get("rotation") for x in video.get("side_data_list") or [] if "rotation" in x), ""))
    if turn.lstrip("-") in ("90", "270"):  # a phone video filmed upright is stored on its side
        w, h = h, w
    try:
        seconds = float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        seconds = 0.0
    return {"seconds": seconds, "width": w, "height": h, "sound": any(s.get("codec_type") == "audio" for s in streams)}


def frame_times(seconds: float, most: int = MOST_FRAMES) -> list[float]:
    """Two a second for a short clip, `most` spread evenly over a longer one; each in the middle of its stretch."""
    if seconds <= 0:
        return [0.0]
    n = max(1, min(most, round(seconds * 2)))
    return [round((i + 0.5) * seconds / n, 2) for i in range(n)]


def video_frames(path: Path, most: int = MOST_FRAMES) -> tuple[dict, list[tuple[float, Path]]]:
    """(the video's info, its frames as (seconds, JPEG file)); made once and kept beside the video."""
    info = video_info(path)
    ffmpeg = _tool("ffmpeg")
    if not info or not ffmpeg:
        return info, []
    folder = path.with_name(path.name + ".frames")
    folder.mkdir(exist_ok=True)
    frames = []
    for t in frame_times(info["seconds"], most):
        out = folder / f"{t:08.2f}.jpg"
        if not out.is_file():
            scale = f"scale='if(gt(iw,ih),min({FRAME_SIDE},iw),-2)':'if(gt(iw,ih),-2,min({FRAME_SIDE},ih))'"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                            "-vf", scale, "-q:v", "4", str(out)], capture_output=True, timeout=60)
        if out.is_file() and out.stat().st_size:
            frames.append((t, out))
    return info, frames


def video_words(path: Path) -> str | None:
    """What is said in the video (Whisper on this Mac), "" when nothing is, None when it couldn't be heard."""
    done = path.with_name(path.name + ".words.txt")
    if done.is_file():
        return done.read_text()
    ffmpeg = _tool("ffmpeg")
    if not ffmpeg:
        return None
    try:
        import voice
        if not voice.ready():
            return None
        wav = path.with_name(path.name + ".wav")
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)],
                       capture_output=True, timeout=300)
        if not wav.is_file():
            return None
        try:
            words = voice.transcribe(wav, timeout=600)
        finally:
            wav.unlink(missing_ok=True)
        done.write_text(words)
        return words
    except Exception:
        return None


def clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}" if t >= 60 else f"{t:.1f} s"


def video_blocks(path: Path, n: int) -> list[dict]:
    """The message blocks for video n: a note on it, then each frame with its time, then what is said in it."""
    import base64
    info, frames = video_frames(path)
    if not info:
        return [{"type": "text", "text": f"[video {n}: {path} · ai couldn't read this video (no ffmpeg, or not a video)."
                 f" Look at the file yourself if you can.]"}]
    size = f"{info['width']}×{info['height']}" if info.get("width") else "size unknown"
    words = video_words(path) if info.get("sound") else None
    sound = ("no sound track" if not info.get("sound") else "its words are below" if words
             else "has sound, no words heard" if words == "" else "has sound, not transcribed")
    head = (f"[video {n}: {path} · {clock(info['seconds'])} · {size} · {len(frames)} frames below, spread over the "
            f"clip, each with its time · {sound}. Rohit attached this video; you see it only as these frames. To look "
            f"closer at a moment, pull more frames yourself (ffmpeg -ss <seconds> -i <the path> -frames:v 1 out.png) "
            f"and Read them.]")
    blocks = [{"type": "text", "text": head}]
    for t, f in frames:
        blocks.append({"type": "text", "text": f"[video {n} at {clock(t)}]"})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                   "data": base64.b64encode(f.read_bytes()).decode()}})
    if words:
        blocks.append({"type": "text", "text": f"[video {n}, what is said in it (Whisper transcript): {words}]"})
    return blocks


def videos_in(text: str) -> tuple[str, list[Path]]:
    """(the text with each video as [video N], the videos' files, missing ones left out)."""
    found: list[Path] = []

    def swap(m):
        p = video_path(m.group(1))
        if not p:
            return "[a video that is no longer there]"
        found.append(p)
        return f"[video {len(found)}]"
    return VIDEO_RE.sub(swap, text), found


PICTURE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def broken(path: str | Path) -> str:
    """Why a picture can't be shown to an engine ("" when it's fine, or isn't a picture). A cut-off PNG pulled from the
    phone while it was still being written went to Gemini, whose servers refused it, and the picture stayed in the
    conversation, so every later turn failed the same way (2026-11-21, «Screenshot animations review»)."""
    p = Path(str(path or ""))
    if p.suffix.lower() not in PICTURE_EXT:
        return ""
    try:
        b = p.read_bytes()
    except OSError:
        return ""  # missing or unreadable: the tool says so itself
    if not b:
        return "the file is empty"
    ext = p.suffix.lower()
    if ext == ".png":
        import struct
        import zlib
        if b[:8] != b"\x89PNG\r\n\x1a\n":
            return "it isn't a PNG inside"
        i, dec, end, w, h = 8, zlib.decompressobj(), False, 0, 0
        got = 0
        while i + 8 <= len(b):
            n = struct.unpack(">I", b[i:i + 4])[0]
            kind, data = b[i + 4:i + 8], b[i + 8:i + 8 + n]
            if len(data) < n:
                return "it's cut off (the file ends part way through)"
            if kind == b"IHDR":
                w, h = struct.unpack(">II", data[:8])
            elif kind == b"IDAT":
                try:
                    got += len(dec.decompress(data))
                except zlib.error:
                    return "its picture data is damaged"
            elif kind == b"IEND":
                end = True
                break
            i += 12 + n
        if not end or not dec.eof:
            return "it's cut off (the file ends part way through)"
        return ""
    if ext in (".jpg", ".jpeg"):
        if b[:2] != b"\xff\xd8":
            return "it isn't a JPEG inside"
        if b.rstrip(b"\x00")[-2:] == b"\xff\xd9":
            return ""
        # a Pixel Motion Photo keeps an MP4 after the picture's end marker (2026-11-21 review); a thumbnail's own end
        # marker inside a cut-off photo has no video after it
        end = b.find(b"\xff\xd9", 2)
        while end != -1:
            if b.find(b"ftyp", end, end + 64) != -1:
                return ""
            end = b.find(b"\xff\xd9", end + 2)
        return "it's cut off (the file ends part way through)"
    if ext == ".webp":
        if b[:4] != b"RIFF" or b[8:12] != b"WEBP":
            return "it isn't a WebP inside"
        import struct
        return "" if struct.unpack("<I", b[4:8])[0] + 8 <= len(b) else "it's cut off (the file ends part way through)"
    if ext == ".gif":
        return "" if b[:3] == b"GIF" and b.rstrip(b"\x00").endswith(b"\x3b") else "it's cut off or isn't a GIF inside"
    return ""


def broken_note(path: str | Path, why: str) -> str:
    return (f"Not shown: {Path(str(path)).name} can't be looked at because {why}. A picture still being written (a "
            "screenshot pulled before the phone finished saving it) looks like this: wait a second, take or pull it "
            "again, check its size is steady, then look. Never send a broken picture: the AI's servers reject it and "
            "every later turn of the conversation fails.")
