"""Speech to text for the window's mic button: Whisper (mlx-whisper, large-v3-turbo) on this Mac, nothing sent anywhere.

Whisper lives in its own environment (~/.config/claude-agent/voice/venv), apart from ai's. The server keeps one
worker process with the model loaded (up to 3.5 s to load, started when the mic is tapped; then, measured on the
M5 Pro 2026-11-09 with the Mac idle, 0.2 s for 3 s of speech, 0.4 s for 27 s, 1.5 s for 110 s; earlier that day, with
something else loading the Mac, 5 to 7 times that), and lets it go after a quiet quarter of an hour.
While you speak, the page sends the recording about every second and shows the words so far (transcribe_live), so
when you stop only the last few seconds are left to read. Set it up with `ai voice setup`."""

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".config" / "claude-agent" / "voice"
PYTHON = STATE / "venv" / "bin" / "python"
# Two engines for the same Whisper large-v3-turbo: Apple's MLX on a Mac with Apple silicon, faster-whisper (CTranslate2,
# int8 on the CPU) anywhere else, such as the ai cloud box (Linux, 2026-11-13). voice_worker.py speaks both.
import platform as _platform  # noqa: E402
ENGINE = "mlx" if (_platform.system() == "Darwin" and _platform.machine() == "arm64") else "faster"
MODEL = "mlx-community/whisper-large-v3-turbo" if ENGINE == "mlx" else "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
# The words while you speak: on the CPU, large-v3-turbo takes about 4.5 s a pass whatever the length (Whisper always reads
# a 30 s window; measured on the ai cloud box, 8 cores, 2026-11-14: 4.6 s for 3 s of speech, 5.1 s for 22 s), so the
# words came every 5 to 9 s and Send waited behind a pass. There a small model writes the words while you speak (base.en:
# 0.4 s for 3 s, 0.9 s for 22 s; on an Indian-English voice with noise it got one word wrong in 70) and turbo writes what
# you keep: each piece once the small model cuts it at a pause, in the background, then the last piece when you stop.
LIVE_MODEL = "base.en" if ENGINE == "faster" else MODEL
MAX_BYTES = 25 * 1024 * 1024  # about half an hour of phone-quality speech
IDLE_SECONDS = 900
# Words Whisper otherwise spells its own way: names from Rohit's projects and how he talks.
PROMPT = ("Bro, Rohit here. Gesture Control, Quick Controls, Quick Apps, Visual Recents, Alarmy, Oppo, Pixel, Fold, "
          "Tailscale, Ghostty, Claude, ai cloud, cloud box, adb, APK, lobe, handle, swipe.")

# one worker per model: "final" (turbo: whole clips, the words you keep) and, on the CPU, "live" (the words while you speak)
_WORKERS = {role: {"proc": None, "used": 0.0, "lock": threading.Lock()} for role in ("final", "live")}
_LOCK = _WORKERS["final"]["lock"]
_WORKER = _WORKERS["final"]


READY = STATE / "ready"  # written by setup() after a test clip worked
LOG = STATE / "worker.log"


def ready() -> bool:
    return PYTHON.is_file() and (READY.is_file() or _model_on_disk())


def _model_on_disk(model: str = MODEL) -> bool:
    repo = model if "/" in model else "Systran/faster-whisper-" + model  # faster-whisper's short names
    hub = Path.home() / ".cache" / "huggingface" / "hub" / ("models--" + repo.replace("/", "--"))
    return (any(hub.glob("snapshots/*/weights.npz")) or any(hub.glob("snapshots/*/*.safetensors"))
            or any(hub.glob("snapshots/*/model.bin")))


def live_role() -> str:
    """Which worker writes the words while you speak: its own small model on the CPU (once it is on disk), else turbo."""
    return "live" if LIVE_MODEL != MODEL and _model_on_disk(LIVE_MODEL) else "final"


def _worker(role: str = "final") -> subprocess.Popen:
    w = _WORKERS[role]
    proc = w["proc"]
    if proc and proc.poll() is None:
        return proc
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",  # the model is on disk: never ask the hub
           "PATH": "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "/usr/bin:/bin")}  # ffmpeg reads the clip
    log = open(LOG, "a")
    proc = subprocess.Popen([str(PYTHON), "-I", "-u", str(HERE / "voice_worker.py"),
                             LIVE_MODEL if role == "live" else MODEL, ENGINE,
                             # the small model on half the cores (Send on the box: 0.9 s with 4 of 8, 1.2 s with 2)
                             str(max(2, (os.cpu_count() or 4) // 2)) if role == "live" else "0"], env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)
    log.close()
    w["proc"] = proc
    threading.Thread(target=_reap, args=(proc, role), daemon=True).start()
    return proc


def _reap(proc: subprocess.Popen, role: str = "final") -> None:
    """Let the model go after a quiet spell (it holds a couple of GB)."""
    w = _WORKERS[role]
    while proc.poll() is None:
        time.sleep(60)
        with w["lock"]:
            if w["proc"] is proc and time.time() - w["used"] > IDLE_SECONDS:
                proc.terminate()
                w["proc"] = None


def _ask(payload: dict, timeout: float, role: str = "final") -> dict:
    """One request to a worker (see voice_worker.py) and its answer. Raises RuntimeError with a plain reason."""
    if not ready():
        raise RuntimeError("Voice isn't set up on this machine yet (ai voice setup).")
    w = _WORKERS[role]
    with w["lock"]:  # one clip at a time per worker: its model is loaded once
        w["used"] = time.time()
        proc = _worker(role)
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            w["proc"] = None
            raise RuntimeError("The speech worker stopped; try again.")
        done = {}

        def read():
            done["line"] = proc.stdout.readline()
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(timeout)
        if reader.is_alive() or not done.get("line"):
            stopped = proc.poll() is not None
            proc.kill()
            w["proc"] = None
            raise RuntimeError(f"The speech worker stopped (see {LOG})." if stopped
                               else "Turning that into text took too long; try a shorter clip.")
        w["used"] = time.time()
    try:
        answer = json.loads(done["line"])
    except ValueError:
        raise RuntimeError("The speech worker gave an odd answer; try again.")
    if answer.get("error"):
        raise RuntimeError(answer["error"])
    return answer


def transcribe(audio: Path, timeout: float = 120) -> str:
    """The words in an audio file (any format ffmpeg reads). Raises RuntimeError with a plain reason."""
    return (_ask({"file": str(audio), "prompt": PROMPT}, timeout).get("text") or "").strip()


def warm() -> None:
    """Load the model in the background, so it is ready by the time the first words arrive (the mic was just tapped)."""
    if not ready():
        return
    def go(role):
        try:
            _ask({"warm": True}, 120, role)
        except RuntimeError:
            pass
    for role in {"final", live_role()}:
        threading.Thread(target=go, args=(role,), daemon=True).start()


# A live recording: the page sends what it recorded since last time, about every second; it is kept here as one
# growing file, read again from `start` (the last cut) each time, and removed when it ends or is left alone.
LIVE = Path(tempfile.gettempdir()) / "ai-voice-live"
LIVE_IDLE = 600


def live_add(rid: str, at: int, data: bytes, suffix: str) -> Path:
    """Add the next piece to recording `rid`; `at` is how many bytes the page sent before it (so a lost or repeated
    piece is noticed rather than garbling the audio). Raises ValueError when it doesn't fit."""
    if not re.fullmatch(r"[a-z0-9]{8,40}", rid) or suffix not in (".webm", ".m4a", ".ogg", ".wav", ".mp3", ".audio"):
        raise ValueError("bad recording")
    LIVE.mkdir(mode=0o700, exist_ok=True)
    now = time.time()
    for old in LIVE.glob("*"):
        try:
            if now - old.stat().st_mtime > LIVE_IDLE:
                old.unlink()
        except OSError:
            pass
    path = LIVE / (rid + suffix)
    have = path.stat().st_size if path.exists() else 0
    if have != at or have + len(data) > MAX_BYTES:
        raise ValueError("out of step")
    with open(path, "ab") as f:
        f.write(data)
    return path


_PIECES: dict = {}  # recording id -> {"pieces": [...], "busy": bool, "at": time}: turbo's pieces (live_role "live")
_PIECES_LOCK = threading.Lock()


def _turbo_pieces(rid: str, path: Path) -> None:
    """Turbo writes each piece the small model cut, in order, in the background; one recording, one thread."""
    while True:
        with _PIECES_LOCK:
            rec = _PIECES.get(rid)
            nxt = next((p for p in (rec or {}).get("pieces", []) if p["state"] == "queued"), None)
            if not nxt:
                if rec:
                    rec["busy"] = False
                return
            nxt["state"] = "running"
        try:
            got = _ask({"file": str(path), "prompt": PROMPT, "from": nxt["start"], "to": nxt["cut"], "final": True},
                       120, "final")
            nxt["text"], nxt["state"] = (got.get("text") or "").strip(), "done"
        except RuntimeError:
            nxt["state"] = "failed"
        nxt["ended"].set()


def _queue_piece(rid: str, path: Path, start: float, cut: float) -> None:
    with _PIECES_LOCK:
        now = time.time()
        for old in [k for k, v in _PIECES.items() if now - v["at"] > LIVE_IDLE]:  # a recording left without its end
            del _PIECES[old]
        rec = _PIECES.setdefault(rid, {"pieces": [], "busy": False, "at": now})
        rec["at"] = now
        rec["pieces"].append({"start": start, "cut": cut, "state": "queued", "text": "", "ended": threading.Event()})
        if rec["busy"]:
            return
        rec["busy"] = True
    threading.Thread(target=_turbo_pieces, args=(rid, path), daemon=True).start()


def _turbo_end(rid: str, path: Path, timeout: float) -> str | None:
    """When you stop: turbo's words for the pieces it has finished, then the small model's for the rest, read at once
    (Rohit, 2026-11-14, "make it fast": turbo's last read made Send wait about 5 s on the box; the small model takes
    about 0.5 s). A piece turbo is still writing, or hasn't started, goes with the rest."""
    with _PIECES_LOCK:
        rec = _PIECES.pop(rid, None)
        pieces = (rec or {}).get("pieces", [])
        for p in pieces:
            if p["state"] in ("queued", "running"):
                p["state"] = "dropped"  # (one already running finishes in the background, unused)
    said, at = [], 0.0
    for p in pieces:  # in the order they were cut: each must start where the last one ended
        if p["state"] != "done" or abs(p["start"] - at) > 0.01:
            break
        said.append(p["text"])
        at = p["cut"]
    prompt = (PROMPT + " " + " ".join(said)[-160:]).strip()
    rest = (_ask({"file": str(path), "prompt": prompt, "from": at, "final": True}, timeout, live_role()).get("text") or "")
    return " ".join(x for x in said + [rest.strip()] if x).strip()


def transcribe_live(path: Path, start: float, final: bool, before: str = "", timeout: float = 60,
                    full: bool = False) -> dict:
    """Words in a live recording from `start` seconds: {"text", "cut", "tail"} (see voice_worker.py). `before` is the
    end of what it has already written, so the next words carry on from it (capitals, names). A final call removes the
    file. With a small live model (live_role "live"), each cut piece is also written by turbo in the background, and a
    final call asked for `full` adds "full": turbo's words for the whole recording, which replace the live ones."""
    prompt = (PROMPT + " " + before[-160:].strip()).strip()
    rid, role = path.stem, live_role()
    try:
        if final and full and role == "live":
            try:
                whole = _turbo_end(rid, path, timeout)
            except RuntimeError:
                whole = None
            if whole is not None:
                return {"text": "", "cut": None, "tail": "", "full": whole}
        answer = _ask({"file": str(path), "prompt": prompt, "from": max(0.0, start),
                       "live": not final, "final": final}, timeout, "final" if final else role)
    finally:
        if final:
            path.unlink(missing_ok=True)
            with _PIECES_LOCK:
                _PIECES.pop(rid, None)
    if not final and role == "live" and answer.get("cut") is not None:
        _queue_piece(rid, path, max(0.0, start), float(answer["cut"]))
    return {"text": (answer.get("text") or "").strip(), "cut": answer.get("cut"),
            "tail": (answer.get("tail") or "").strip()}


def setup() -> None:
    """Make the environment and fetch the model (about 1.6 GB, once)."""
    STATE.mkdir(parents=True, exist_ok=True)
    if not PYTHON.is_file():
        python = "/opt/homebrew/bin/python3" if ENGINE == "mlx" else "python3"
        subprocess.run([python, "-m", "venv", str(STATE / "venv")], check=True)
    subprocess.run([str(PYTHON), "-m", "pip", "install", "-q", "--upgrade",
                    "mlx-whisper" if ENGINE == "mlx" else "faster-whisper"], check=True)
    for repo in [MODEL] + (["Systran/faster-whisper-" + LIVE_MODEL] if LIVE_MODEL != MODEL else []):
        subprocess.run([str(PYTHON), "-c", f"from huggingface_hub import snapshot_download; snapshot_download({repo!r})"],
                       check=True)
    import shutil
    if not shutil.which("ffmpeg", path="/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")):
        raise SystemExit("Whisper needs ffmpeg to read recordings: " + ("brew install ffmpeg" if ENGINE == "mlx"
                         else "sudo apt-get install -y ffmpeg") + ", then run this again.")
    READY.write_text(time.strftime("%Y-%m-%d %H:%M"))
