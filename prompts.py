"""Saved prompts: his own prompts in the box's / menu (2026-11-24, gap G12 of the harness comparison).

Kept by the server in ~/.config/claude-agent/prompts.json (through safefile), so the Mac and the Pixel share one list.
Each prompt: a short name (letters, digits, dashes) and its text. The page lists them in the / menu by name with their
first words; picking one puts its text in the box for him to edit and send (never sent by itself), and "/name" typed
in full with Enter does the same. Saving is a row in that menu ("Save what's in the box as a prompt"); Settings has a
"Saved prompts" section to rename, edit and delete.

Suggestions ("You often type"): from his own messages across his chats (the task ledgers' his words: each chat's goal
and latest messages), the few he typed again and again (the same or nearly the same text, at least SUGGEST_MIN times),
offered with Save. Never saved without his tap.
"""

from __future__ import annotations

import difflib
import json
import re
import time
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MAX_TEXT = 8000
MAX_PROMPTS = 100
# the box's own commands (web/app.html SLASH): a prompt can't take their names
COMMANDS = {"btw", "compact", "effort", "model", "quick", "plan", "credits", "stop", "new"}
SUGGEST_MIN = 3          # typed at least this many times
SUGGEST_SHOWN = 5
SUGGEST_MAX_CHARS = 400  # longer messages are one-off asks, not prompts
SUGGEST_MIN_CHARS = 8
NEAR = 0.88              # how alike two messages must be to count as the same one


def path() -> Path:
    import settings
    return settings.STATE / "prompts.json"


def _read(file: Path | None = None) -> dict:
    import safefile
    d = safefile.read_json(file or path(), {})
    return d if isinstance(d, dict) else {}


def listed(file: Path | None = None) -> list[dict]:
    """His saved prompts, by name: [{"name", "text", "at"}]."""
    got = [p for p in _read(file).get("prompts") or [] if isinstance(p, dict) and p.get("name") and p.get("text")]
    return sorted(got, key=lambda p: p["name"])


def get(name: str, file: Path | None = None) -> dict | None:
    name = (name or "").strip().lstrip("/").lower()
    return next((p for p in listed(file) if p["name"] == name), None)


def clean_name(name: str) -> str:
    return (name or "").strip().lstrip("/").lower()


def name_problem(name: str, taken: list[str], was: str = "") -> str:
    """Why this name can't be used ("" when it can)."""
    if not name:
        return "Give it a name."
    if len(name) > 32:
        return "Keep the name to 32 letters at most."
    if not NAME_RE.match(name):
        return "Use only letters, digits and dashes in the name (like install-check)."
    if name in COMMANDS:
        return f"/{name} is one of the box's own commands: pick another name."
    if name != was and name in taken:
        return f"You already have /{name}."
    return ""


def act(body: dict, file: Path | None = None) -> tuple[int, dict]:
    """The page's save, edit, rename and delete (POST /api/prompts). {"msg", "prompts"} or an error's {"msg"}."""
    import safefile
    action = str(body.get("action") or "")
    name = clean_name(str(body.get("name") or ""))
    text = str(body.get("text") or "").strip()
    new = clean_name(str(body.get("new") or "")) if body.get("new") is not None else name
    f = file or path()
    out: dict = {}

    def change(d):
        prompts = [p for p in d.get("prompts") or [] if isinstance(p, dict) and p.get("name")]
        names = [p["name"] for p in prompts]
        mine = next((p for p in prompts if p["name"] == name), None)
        if action == "save":
            why = name_problem(name, names)
            if not why and not text:
                why = "There's nothing in the box to save."
            if not why and len(text) > MAX_TEXT:
                why = f"That's over {MAX_TEXT:,} characters: too long for a prompt."
            if not why and len(prompts) >= MAX_PROMPTS:
                why = f"You have {MAX_PROMPTS} saved prompts already: delete one first."
            if why:
                out.update(code=400, msg=why)
                return d
            prompts.append({"name": name, "text": text, "at": time.time()})
            out.update(code=200, msg=f"Saved as /{name}. Type /{name} to use it.")
        elif action == "edit":  # its text and, with "new", its name
            if not mine:
                out.update(code=404, msg=f"/{name} isn't saved any more.")
                return d
            why = name_problem(new, names, was=name) or ("" if text else "Its text can't be empty: delete it instead.")
            if not why and len(text) > MAX_TEXT:
                why = f"That's over {MAX_TEXT:,} characters: too long for a prompt."
            if why:
                out.update(code=400, msg=why)
                return d
            mine.update(name=new, text=text, edited=time.time())
            out.update(code=200, msg=f"Saved /{new}." if new == name else f"Renamed to /{new} and saved.")
        elif action == "delete":
            if not mine:
                out.update(code=404, msg=f"/{name} isn't saved any more.")
                return d
            prompts.remove(mine)
            out.update(code=200, msg=f"Deleted /{name}.", undo={"name": mine["name"], "text": mine["text"]})
        else:
            out.update(code=400, msg="That isn't something saved prompts can do.")
            return d
        d["prompts"] = prompts
        return d
    safefile.update_json(f, change)
    code = out.pop("code", 400)
    return code, {**out, "prompts": listed(f)} if code == 200 else out


# ---------- "You often type" ----------

def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def _ai_turn(text: str) -> bool:
    """ai's own openings (a takeover's brief, a fresh chat's summary, a carried-over note) and /commands aren't his."""
    t = (text or "").lstrip()
    return (t.startswith(("/", "Take over this work.", "Carried over from «", "Build this plan.", "(From ai", "ai:", "[ai]"))
            or "(From ai, not from" in t)


def _test_chat(runs: Path, chat: str) -> bool:
    """A quiet test run's chat (AI_QUIET): its messages are a builder's, not his. A ledger whose chat is gone counts
    too (deleted test chats left 39 of them by 2026-11-24): only chats he still has are read."""
    try:
        return bool(json.loads((runs / "chats" / f"{chat}.json").read_text()).get("test"))
    except (OSError, ValueError, AttributeError):
        return True


def his_messages(runs: Path) -> list[str]:
    """His own words across his chats, from the task ledgers (ledger.py): each chat's goal and latest messages, each
    text once per chat."""
    import ledger
    out = []
    for f in sorted((runs / "ledgers").glob("*.json")):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or _test_chat(runs, f.stem):
            continue
        seen = set()
        for t in [d.get("goal") or ""] + [x.get("text") or "" for x in d.get("said") or [] if isinstance(x, dict)]:
            t = ledger.AI_NOTES.sub("", t or "").strip()  # ai's notes after his words (the phone note) aren't his
            n = _norm(t)
            if n and n not in seen and not _ai_turn(t):
                seen.add(n)
                out.append(t)
    return out


NEAR_MIN = 24  # shorter messages count as the same only word for word ("fix build 474" isn't "fix build 475")


def _near(a: str, b: str) -> bool:
    """Nearly the same message: both long enough, about as long, and alike (case, signs and spacing already gone)."""
    if min(len(a), len(b)) < NEAR_MIN or abs(len(a) - len(b)) > 0.2 * max(len(a), len(b)):
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= NEAR


def suggestions(runs: Path, saved: list[dict] | None = None, file: Path | None = None) -> list[dict]:
    """The few messages he types again and again, not saved yet: [{"text", "times", "name"}], most typed first."""
    saved = listed(file) if saved is None else saved
    groups: list[dict] = []  # {"norm", "text", "times"}
    for text in his_messages(runs):
        if not SUGGEST_MIN_CHARS <= len(text) <= SUGGEST_MAX_CHARS:
            continue
        n = _norm(text)
        if len(n) < SUGGEST_MIN_CHARS:
            continue
        g = next((g for g in groups if g["norm"] == n or _near(g["norm"], n)), None)
        if g:
            g["times"] += 1
        else:
            groups.append({"norm": n, "text": text, "times": 1})
    have = [_norm(p.get("text") or "") for p in saved]
    out = []
    for g in sorted(groups, key=lambda g: -g["times"]):
        if g["times"] < SUGGEST_MIN:
            break
        if any(h == g["norm"] or _near(h, g["norm"]) for h in have):
            continue
        out.append({"text": g["text"], "times": g["times"], "name": name_for(g["text"], [p["name"] for p in saved])})
        if len(out) >= SUGGEST_SHOWN:
            break
    return out


def name_for(text: str, taken: list[str]) -> str:
    """A name to start from: its first words, dashed ("install it on my phone" -> install-it-on)."""
    words = [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())][:3] or ["prompt"]
    base = "-".join(words)[:28].strip("-") or "prompt"
    if base in COMMANDS:
        base += "-1"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name


def payload(runs: Path, file: Path | None = None) -> dict:
    saved = listed(file)
    try:
        sugg = suggestions(runs, saved, file)
    except Exception:  # noqa: BLE001  (suggestions are a nicety: the list still comes)
        sugg = []
    return {"prompts": saved, "suggestions": sugg}
