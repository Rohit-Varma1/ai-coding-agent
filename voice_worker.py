"""Runs in Whisper's own environment (see voice.py). Reads one JSON line per request, answers one:
  {"file", "prompt"}                     the whole clip -> {"text"}
  {"file", "prompt", "from", "live"}     a recording still going, from `from` seconds on -> {"text", "cut", "tail"}: when
                                         there is enough speech, the words up to a pause (cut = where that pause is, final
                                         from then on) and the words after it (tail, still changing); otherwise the words
                                         so far (cut = null, they may still change)
  {"file", "prompt", "from", "final"}    the rest of a finished live recording -> {"text"}
  {"file", "prompt", "from", "to", "final"}  one piece of it, `from` to `to` seconds -> {"text"}
  {"warm": true}                         load the model now (the mic was just tapped) -> {"text": ""}
or {"error"}. The model loads with the first request and stays loaded while the server keeps this process."""

import json
import sys

model = sys.argv[1]
ENGINE = sys.argv[2] if len(sys.argv) > 2 else "mlx"  # "mlx" (Apple silicon) or "faster" (faster-whisper, CPU)
THREADS = int(sys.argv[3]) if len(sys.argv) > 3 else 0  # CPU threads (faster); 0: all
import numpy as np  # noqa: E402

if ENGINE == "mlx":
    import mlx.core as mx  # noqa: E402
    import mlx_whisper  # noqa: E402
    from mlx_whisper.audio import load_audio  # noqa: E402
    from mlx_whisper.transcribe import ModelHolder  # noqa: E402

    def warm():
        ModelHolder.get_model(model, mx.float16)

    def whisper(audio, prompt):
        return mlx_whisper.transcribe(audio, path_or_hf_repo=model, language="en", initial_prompt=prompt or None,
                                      condition_on_previous_text=False).get("text") or ""
else:
    import os  # noqa: E402
    import subprocess  # noqa: E402
    from faster_whisper import WhisperModel  # noqa: E402
    _held = {}

    def load_audio(path):
        # ffmpeg, as Apple's engine does: faster-whisper's own reader broke with PyAV 19 (2026-11-13, a TypeError)
        raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "16000",
                              "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0

    def warm():
        if "m" not in _held:
            _held["m"] = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=THREADS or os.cpu_count() or 4)
        return _held["m"]

    def whisper(audio, prompt):
        segments, _info = warm().transcribe(audio, language="en", initial_prompt=prompt or None,
                                            condition_on_previous_text=False, beam_size=1)
        return "".join(s.text for s in segments)

RATE = 16000
N = 480  # 30 ms frames
# A live recording is read again from its last cut every second or so: the cut keeps that part short, so each pass
# stays about a second or two. Cut at a pause once there are COMMIT seconds; with no pause, at the quietest spot by FORCE.
COMMIT, FORCE, TAIL = 8.0, 15.0, 1.2


def levels(audio):
    frames = audio[: audio.size // N * N].reshape(-1, N)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)


def has_voice(audio, floor=None, loud=False) -> bool:
    """Whisper writes "Thank you." for silence or a quiet room, and its own no-speech score was 0 even for silence
    (measured 2026-10-31). So: is anything at least 15 dB above the room's background, for 0.3 s or more?
    `floor`: the background measured over the whole recording, for a part of it (a part that is all speech has no
    background of its own, and read as silence: 2026-11-09). `loud`: also count 0.3 s louder than -30 dB as voice,
    for the grey words while you speak: the first seconds of a recording have no quiet part yet to compare with (the
    test clips' speech sat around -16 dB on 2026-11-09; a real room's level hasn't been measured)."""
    if audio.size < N * 5:
        return False
    db = levels(audio)
    if loud and (db > -30).sum() >= 10:
        return True
    # 150 ms: a quiet "no" measured 8 frames (2026-10-31); silence 0
    return voiced(db, np.percentile(db, 20) if floor is None else floor) >= 5


def margin(floor) -> float:
    """How far above the background counts as voice: 15 dB in a quiet room (background -45 dB or lower), less as the
    background gets louder, down to 6 dB at -30 dB and above. 2026-11-17: since the phone mic runs without Android's
    noise suppression and auto-gain (Nov 15, to keep Bluetooth out of call mode), his room sat at -24 dB and his speech
    peaked only 9-11 dB above it, so every finished part and every Send read as silence ("didn't catch any words")."""
    return float(min(15.0, max(6.0, 15.0 - (floor + 45.0) * 0.6)))


def voiced(db, floor) -> int:
    return int((db > max(floor + margin(floor), -45)).sum())


FILLERS = {"thank you.", "thank you", "thanks for watching!", "thanks for watching.", "you", "bye.", "."}


def words(audio, prompt, floor=None, loud=False) -> str:
    if not has_voice(audio, floor, loud):
        return ""
    text = whisper(audio, prompt).strip()
    db = levels(audio)
    if voiced(db, np.percentile(db, 20) if floor is None else floor) < 17 and text.lower() in FILLERS:
        text = ""  # half a second of sound turned into one of Whisper's stock lines: not something you said
    return text


def pause(audio, floor):
    """Where to cut a live recording: the middle of its quietest 0.3 s between 4 s in and TAIL s from the end
    (the end may be mid-word). None when it isn't long enough, or has no real pause yet and isn't long enough to force."""
    secs = audio.size / RATE
    if secs < COMMIT:
        return None
    db = levels(audio)
    span = 10  # 0.3 s
    smooth = np.convolve(db, np.ones(span) / span, mode="valid")  # smooth[i]: frames i .. i+span-1
    lo, hi = int(4.0 * RATE / N), int((secs - TAIL) * RATE / N) - span
    if hi <= lo:
        return None
    i = lo + int(np.argmin(smooth[lo:hi]))
    if smooth[i] > floor + 8 and secs < FORCE:
        return None  # still talking with no gap: wait for one
    return (i + span // 2) * N / RATE


for line in sys.stdin:
    try:
        ask = json.loads(line)
        if ask.get("warm"):
            warm()
            answer = {"text": ""}
        else:
            audio = np.array(load_audio(ask["file"]), dtype=np.float32)
            start = max(0.0, float(ask.get("from") or 0))
            end = ask.get("to")  # one piece (voice.py's turbo pieces), else to the end
            part = audio[int(start * RATE):int(float(end) * RATE) if end else None]
            prompt = ask.get("prompt")
            # a live recording is read in parts: the room's background comes from all of it
            floor = np.percentile(levels(audio), 20) if start and audio.size >= N * 5 else None
            if ask.get("live"):
                if floor is None and audio.size >= N * 5:
                    floor = np.percentile(levels(audio), 20)
                cut = pause(part, -90.0 if floor is None else floor)
                if cut is None:
                    answer = {"text": words(part, prompt, floor, loud=True), "cut": None}
                else:
                    # the words after the cut too, so the grey words after the final ones don't blank out for a pass
                    done = words(part[: int(cut * RATE)], prompt, floor)
                    tail = words(part[int(cut * RATE):], ((prompt or "") + " " + done[-120:]).strip(), floor, loud=True)
                    answer = {"text": done, "cut": round(start + cut, 3), "tail": tail}
            else:
                answer = {"text": words(part, prompt, floor)}
    except Exception as exc:  # a bad clip mustn't end the worker
        answer = {"error": f"Couldn't turn that into text ({type(exc).__name__})."}
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.stdout.flush()
