"""ai: hand a project a job with as little typing as possible.

  ai finder "make the lit glass richer"     start a job in the background
  ai finder + "softer glow"                 follow-up: carries on from the last job there
  ai chat finder                            talk back and forth, like a chat (Ctrl+C leaves)
  ai finder say "use teal, not violet"      tell a running job something; it reads it after its step
  ai finder say! "go ahead"                 urgent: stops its current step and reads it now
  ai finder                                 is it running? its last answer
  ai log finder                             watch it live; type to steer it, or to reply when done
  ai stop finder                            stop it
  ai                                        every job and what it cost

Defaults: Opus 5.5, high effort, full device mode (edits, builds, adb on your phone,
risky commands blocked by blocks.py), on your Claude plan ("billing" in config.json; on credits a $25 cap
per run, "budget"), in the background.
Options after the message (or after `ai chat finder`):
  -r    read only (looks, changes nothing, no phone)
  -q    quick: Sonnet, default effort
  -b N  cap in dollars (-b 0 = no cap)
  -f    in the foreground, in this terminal
  -m M  model, -e E  effort (low, medium, high, xhigh, max)
  --credits / --plan   pay with your API credits / your Claude plan (a new chat: the plan unless you say)
  new   (chat only) start fresh instead of carrying on

Project names match loosely: "statusbar" is Status Bar Date, "gc" is GestureControl.
"""

import html
import json
import os
import shutil
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # for settings.py (python -I leaves it out)

import settings  # noqa: E402
import safefile  # noqa: E402
import undo  # noqa: E402
import remote  # noqa: E402
import images  # noqa: E402
import sessions  # noqa: E402
import sidebar  # noqa: E402
import search  # noqa: E402
import loops  # noqa: E402
import chats  # noqa: E402
import helpers  # noqa: E402
import joblogs  # noqa: E402
from rich import box
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

CONFIG = settings.load()
ROOT = CONFIG["projects_path"]
HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".config" / "claude-agent"
RUNS = STATE / "runs"
HISTORY = RUNS / "history.jsonl"
SESSIONS = STATE / "last-sessions.json"
PHONE = CONFIG["phone"]  # your phone's adb serial or address, from config.json
NAME = CONFIG["name"]
MODEL_ALIASES = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5",
                 "fable": "claude-fable-5-2"}  # Fable 5.2 (2026-11): replaces 5.1 in the pickers; 5.1 chats still read
# ChatGPT's models, run by Codex on your ChatGPT plan (codex_agent.py): a model decides the engine (chats.engine_of)
GPT_ALIASES = {"astra": "gpt-6-astra", "gpt": "gpt-6-astra", "chatgpt": "gpt-6-astra", "codex": "gpt-6-astra",
               "sol": "gpt-6.1-sol", "terra": "gpt-6.1-terra", "luna": "gpt-6-luna"}
chats.apply_catalog(MODEL_ALIASES)  # a newer Claude model from Anthropic's list takes its family's place (chats.py)
GPT_DEFAULT = CONFIG.get("chatgpt_model") or chats.gpt_default()  # a new ChatGPT chat's model unless you pick


def gpt_default() -> str:
    """The same, worked out now: a newer Astra Codex lists since ai started is used at once (it waited for a restart,
    2026-11-21 review)."""
    return CONFIG.get("chatgpt_model") or chats.gpt_default()
# Gemini's models, run by the Antigravity CLI (agy) on your Google AI Pro plan (agy_server.py, 2026-11-20)
GEMINI_ALIASES = {"gemini": "gemini-4-neon", "neon": "gemini-4-neon", "hydrogen": "gemini-4-hydrogen",
                  "argon": "gemini-4-argon", "carbon": "gemini-4-carbon", "flash": "gemini-3.8-flash"}
ENGINE_NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}


def team_names() -> dict:
    import team
    return team.NAMES


def mate_of(job: dict, lead: str) -> str:
    """A job's teammate engine: the one its chat picked, else the default for its lead (team.mate_engine)."""
    import team
    return team.mate_engine(RUNS, job.get("chat"), lead)


def model_id(value: str) -> str:
    """A model as typed (opus, astra, sol, or its id) as its id."""
    v = str(value or "").strip()
    return MODEL_ALIASES.get(v.lower()) or GPT_ALIASES.get(v.lower()) or GEMINI_ALIASES.get(v.lower()) or v


DEFAULTS = {"model": MODEL_ALIASES.get(str(CONFIG["model"]).lower(), CONFIG["model"]),
            "effort": (CONFIG.get("effort") or None) if str(CONFIG.get("effort")).lower() not in ("default", "none", "") else None,
            "budget": float(CONFIG["budget"]), "mode": "device"}
def refresh_defaults() -> None:
    """New chats' model and effort from CONFIG again, after the Settings page saved it (the server keeps running)."""
    DEFAULTS.update({"model": MODEL_ALIASES.get(str(CONFIG["model"]).lower(), CONFIG["model"]),
                     "effort": (CONFIG.get("effort") or None) if str(CONFIG.get("effort")).lower() not in ("default", "none", "") else None,
                     "budget": float(CONFIG["budget"])})


SKIP = {"build", "node_modules"}  # (ai itself, claude-agent, was hidden until 2026-11-05: Rohit wants to start chats in it)
WORKTREES = STATE / "worktrees"  # side copies made with -w: <Project>-2, <Project>-3 …

VERSION = "0.3.97-dev"
con = Console(highlight=False)


# ---------- projects ----------

def linked_worktree(folder: Path) -> bool:
    """A second working copy of another project (`git worktree add`: GestureControl-lantern on a branch of
    GestureControl), whose .git is a file pointing into that project's .git/worktrees. Not a project of its own:
    the new-chat list showed three GestureControls (Rohit, 2026-11-11)."""
    try:
        head = (folder / ".git").read_text(errors="replace")[:500] if (folder / ".git").is_file() else ""
    except OSError:
        return False
    return "/.git/worktrees/" in head.replace("\\", "/")


def projects() -> list[Path]:
    if not ROOT.is_dir():  # the projects folder in config.json doesn't exist (yet)
        return sorted(p for p in WORKTREES.iterdir() if p.is_dir()) if WORKTREES.exists() else []
    main = [p for p in ROOT.iterdir()
            if p.is_dir() and not p.name.startswith(".") and p.name not in SKIP and not p.name.endswith("-worktrees")
            and not linked_worktree(p)]
    side = [p for p in WORKTREES.iterdir() if p.is_dir()] if WORKTREES.exists() else []
    return sorted(main + side)


# "Not sure" (2026-11-06): a new chat that starts in the projects folder itself, for a task whose project Rohit
# doesn't know or doesn't want to look up, as Claude Code's "my computer" does. Its rules (AGENTS.md) still apply
# there. Claude works out the project and calls move_to_project (agent.py); when that reply ends, the chat moves
# into the project (move_chat): it is listed under it, and its next message starts in that folder.
NOT_SURE, NOT_SURE_SLUG = "Not sure", "notsure"


def not_sure() -> Path | None:
    return Path(ROOT) if Path(ROOT).is_dir() else None


def is_not_sure(folder) -> bool:
    return bool(folder) and Path(str(folder)) == Path(ROOT)


# "Ask both" (2026-11-16, team.ASK_RULES): chats about a question that isn't code. They have no project: they live in
# a folder of ai's own, outside the projects (so no project's AGENTS.md or coding rules reach them), and every message
# goes to both engines at once (start, run_job).
ASK, ASK_SLUG = "Ask both", "askboth"


def ask_folder() -> Path:
    folder = STATE / "ask"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def is_ask(folder) -> bool:
    return bool(folder) and Path(str(folder)) == STATE / "ask"


def project_label(folder) -> str:
    """A project's name as lists show it: "Not sure" for the projects folder itself, "Ask both" for ai's own."""
    return NOT_SURE if is_not_sure(folder) else ASK if is_ask(folder) else Path(str(folder)).name


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def initials(name: str) -> str:
    words = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", name.replace("-", " ").replace("_", " "))
    return "".join(w[0] for w in words).lower()


def find_project(query: str) -> Path:
    lane = re.fullmatch(r"(.+)~(\d+)", query.strip())
    if lane:  # "gesturecontrol~2": that project's second lane (a second chat working in it), as `ai log` names it
        return in_lane(find_project(lane.group(1)), int(lane.group(2)))
    q = squash(query)
    if q in (NOT_SURE_SLUG, "anywhere", "unsure") and not_sure():  # ai notsure "...": find the project for me
        return not_sure()
    if q in (ASK_SLUG, "ask", "both"):  # ai ask "best X for Y": both engines answer it
        return ask_folder()
    every = projects()
    for test in (
        lambda p: squash(p.name) == q,
        lambda p: initials(p.name) == q,
        lambda p: squash(p.name).startswith(q),
        lambda p: q in squash(p.name),
    ):
        found = [p for p in every if test(p)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            sys.exit(f"'{query}' could be: " + ", ".join(p.name for p in found) + ". Type a bit more.")
    sys.exit(f"No project matches '{query}'. Projects: " + ", ".join(p.name for p in every))


def slug(folder: Path) -> str:
    return NOT_SURE_SLUG if is_not_sure(folder) else ASK_SLUG if is_ask(folder) else squash(folder.name)


# Several chats in one project at once, as Claude Code allows (2026-11-02: "busy with Visual Recents opening
# animations" refused a second chat). Each job runs in a lane: the first in runs/<slug>.json and its .log, .inbox,
# .status, .steps.json, .result, .session; a second running beside it in runs/<slug>~2.json and so on. A lane is
# picked when a job starts (start), and it is kept in the job record ("lane"). The project's name, its reports and
# everything else keep slug(); only those per-job files follow run_key().
MAX_LANES = 6


class LanePath(type(Path())):
    """A project folder as one of its job lanes (2 and up; lane 1 is the plain folder). Paths made from it (its
    parent, folder / "x") are plain paths again."""
    lane = 1

    def with_segments(self, *segments):
        return Path(*segments)


def in_lane(folder, lane: int | None) -> Path:
    if not lane or int(lane) <= 1:
        return Path(folder)
    p = LanePath(folder)
    p.lane = int(lane)
    return p


def lane_of(folder: Path) -> int:
    return int(getattr(folder, "lane", 1) or 1)


def run_key(folder: Path) -> str:
    """The name of this lane's job files: "gesturecontrol" for the first, "gesturecontrol~2" for the second."""
    n = lane_of(folder)
    return slug(folder) if n <= 1 else f"{slug(folder)}~{n}"


def job_folder(record: dict) -> Path:
    """The folder of a job record (or of a chat's view), in the lane its job ran in."""
    return in_lane(record["folder"], record.get("lane"))


def lanes(folder: Path) -> list[Path]:
    """The project's lanes that have a job file, the first always."""
    base = Path(folder)
    found = [base]
    for f in RUNS.glob(f"{slug(base)}~*.json"):
        m = re.fullmatch(re.escape(slug(base)) + r"~(\d+)\.json", f.name)
        if m and 2 <= int(m.group(1)) <= MAX_LANES:
            found.append(in_lane(base, int(m.group(1))))
    return sorted(found, key=lane_of)


def running_lane_of_chat(folder: Path, chat_id: str | None) -> Path | None:
    """The lane where this chat's job is running now, if it is."""
    if not chat_id:
        return None
    for lane in lanes(folder):
        job = read_job(lane)
        if job and job.get("chat") == chat_id and running(job):
            return lane
    return None


EFFORTS = ("low", "medium", "high", "xhigh", "max")
# ChatGPT's models take one more, "ultra" (all but Luna, as Codex listed them on 2026-11-06)
GPT_EFFORTS = EFFORTS + ("ultra",)
SPEEDS = ("normal", "fast")  # a ChatGPT chat's speed: Fast is Codex's priority tier (1.5-2x speed, more of the plan per turn)
NO_ULTRA = ("gpt-6-luna",)
ALL_EFFORTS = GPT_EFFORTS


def efforts_for(model: str) -> tuple:
    if chats.engine_of(model) == "chatgpt":
        return EFFORTS if model in NO_ULTRA else GPT_EFFORTS
    if chats.engine_of(model) == "gemini":
        return chats.GEMINI_EFFORTS.get(model) or ("low", "medium", "high")
    return EFFORTS


def models() -> list[str]:
    """Every model the pickers offer: Claude's, then ChatGPT's, then Gemini's."""
    return list(dict.fromkeys(MODEL_ALIASES.values())) + list(chats.GPT_NAMES) + list(chats.GEMINI_NAMES)


def last_project() -> Path:
    """The project of the most recently started job, for commands typed without one."""
    best, when = None, -1.0
    for f in RUNS.glob("*.json"):
        try:
            job = json.loads(f.read_text())
        except ValueError:
            continue
        if isinstance(job, dict) and "folder" in job and job.get("started", 0) > when:
            best, when = Path(job["folder"]), job.get("started", 0)
    if best is None:
        sys.exit('No jobs yet, so name the project:  ai finder "your message"')
    return best


def has_session(folder: Path) -> bool:
    try:
        return str(folder) in json.loads(SESSIONS.read_text())
    except (OSError, ValueError):
        return False


# ---------- job records ----------

def job_file(folder: Path) -> Path:
    return RUNS / f"{run_key(folder)}.json"


def log_file(folder: Path) -> Path:
    return RUNS / f"{run_key(folder)}.log"


def inbox_file(folder: Path) -> Path:  # read by agent.py after every step (it finds it beside its log file)
    return RUNS / f"{run_key(folder)}.inbox"


def read_job(folder: Path) -> dict | None:
    try:
        return json.loads(job_file(folder).read_text())
    except (OSError, ValueError):
        return None


def read_job_file(path: Path) -> dict | None:
    """A job file, or None for anything else in runs/ (step lists, pairing files, a half-written file)."""
    try:
        job = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return job if isinstance(job, dict) and "folder" in job else None


def write_job(folder: Path, job: dict) -> None:
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = job_file(folder).with_suffix(f".tmp{os.getpid()}")  # written whole, then swapped in: a reader never sees half
    tmp.write_text(json.dumps(job, indent=2))
    tmp.replace(job_file(folder))


def mark_seen(folder: Path) -> None:
    """You looked at the chat this project's window shows: it leaves "Needs you"."""
    job = read_job(folder)
    if job and job.get("ended") and (job.get("seen") or 0) < job["ended"]:
        job["seen"] = time.time()
        write_job(folder, job)
    if job and job.get("chat"):
        mark_chat_seen(job["chat"])


WATCHED: dict = {}  # chat -> when the page last asked for it (webapp.chat_payload), in the server's own memory


def note_watched(chat_id: str | None) -> None:
    if chat_id:
        WATCHED[chat_id] = time.time()


def mark_chat_seen(chat_id: str | None) -> None:
    chat = chats.load(RUNS, chat_id)
    if chat and (chat.get("seen") or 0) < ((chat.get("last") or {}).get("ended") or 0):
        chats.update(RUNS, chat_id, seen=time.time())
        _VIEWS["at"] = 0.0


APP_CHATS_SHOWN = 15  # the Claude app's most recent chats in the lists
_naming = {"busy": False}
_VIEWS = {"at": 0.0, "list": []}
_VIEWS_LOCK = __import__("threading").RLock()


def chat_views(fresh: bool = False, archived: bool = False) -> list[dict]:
    """Every chat as a list entry: ai's chats (with the live state of the job running in it, if any), then the
    Claude app's most recent ones. Each has "chat" (its id), "kind" ("ai" or "app"), "live" (it is the chat its
    project's window and job are on) and the job-like fields. Kept half a second: the lists redraw often."""
    if archived:  # the archived ones only, built fresh each time (rarely asked for)
        # all of the Claude app's chats, not only the newest few: an older archived one must still be found
        return [v for v in _build_views(include_archived=True, all_apps=True) if v.get("archived")]
    with _VIEWS_LOCK:  # the window's threads (its log pump and its bar) both ask
        if not fresh and time.time() - _VIEWS["at"] < 0.5:
            return _VIEWS["list"]
        out = _build_views()
        _VIEWS.update(at=time.time(), list=out)
    _merge_pending()  # copies left by runs that ended without merging them: now, outside the locks (copies.py)
    return out


def _build_views(include_archived: bool = False, all_apps: bool = False) -> list[dict]:
    chats.migrate(RUNS, HISTORY, read_job_file)
    every = all_jobs()  # every lane's job file: running first, then the most recent
    orphans = [j for j in every if not j.get("chat") or not chats.load(RUNS, j["chat"])]
    if orphans:  # a job with no chat record (an older ai started it): give it one, one process at a time
        with chats.locked(RUNS):
            for job in orphans:
                fresh = read_job(job_folder(job)) or job
                if not fresh.get("chat") or not chats.load(RUNS, fresh["chat"]):
                    adopt_job(fresh)
                job.update(fresh)
    dead = [j for j in every if dead_job(j)]
    if dead:
        with chats.locked(RUNS):
            for job in dead:
                job.update(settle_dead_job(job))
    for j in every:  # a run that ended without merging its copy (killed, the Mac restarted): merged once the list is out
        if j.get("workdir") and not running(j) and j.get("status") != "running" and Path(j["workdir"]).is_dir():
            _PENDING[str(j["workdir"])] = job_folder(j)
    jobs = {}  # each chat's own job (its newest, when it ran in more than one lane)
    for j in every:
        if j.get("chat") and j["chat"] not in jobs:
            jobs[j["chat"]] = j
    out = []
    for c in chats.all_records(RUNS):
        job = jobs.get(c["id"])
        if c.get("archived") and not include_archived and not (job and job.get("chat") == c["id"] and running(job)):
            continue
        if c.get("test") and not include_archived:  # a test run's chat (AI_QUIET): never on his lists, running or
            continue                                  # not; it still opens by its link (find_view)
        base = dict(c.get("last") or {})
        # A lane's job file left from an earlier job of this chat, after a later one ran in another lane (whose file
        # another chat has since taken): not its state. Its question card stayed in Needs you for hours after the chat
        # had moved on and ended (2026-11-12, Quick Controls liquid glass: lane 2 kept the 3:28 PM card, the chat's
        # last job ended at 8:55 PM). The chat record's last job says which is newer.
        stale = bool(job and not running(job) and job.get("status") != "running"
                     and (job.get("started") or 0) < ((c.get("last") or {}).get("started") or 0) - 1)
        live = bool(job and job.get("chat") == c["id"] and Path(job["folder"]) == Path(c["folder"]) and not stale)
        compacting = bool(live and job.get("background_compact") and running(job))
        if live and job.get("background_compact"):  # compacted while idle (compact_idle): the chat keeps its last
            live = compacting                        # answer, card and place; only messages go to that run's inbox
        if live and not compacting:  # the chat its project's job belongs to: its live state
            base.update({k: job.get(k) for k in ("status", "pid", "started", "ended", "cost", "result", "summary",
                                                 "model", "effort", "report", "honesty", "task", "asked", "offered", "why", "gave_up", "unanswered",
                                                 "team_check", "reviewing", "looped", "take_missing", "stopped_by")})
            last = c.get("last") or {}
            if not job.get("team_check") and last.get("team_check") and last.get("started") == job.get("started"):
                # a review beside his card (review_beside) is kept on the chat record only (deliver_beside): the
                # job's file never gets it, so its card waiting for his answer was hidden (2026-11-28, «Fold Visual
                # Recents animation»: "don't see chatgpt reviews except 1st one")
                base["team_check"] = last["team_check"]
        if base.get("asked") and c.get("answered_q") and answered_mark(base) == c["answered_q"] and not running(base):
            base["asked"] = None  # answered from the window after it ended (Plan together's card handed to the teammate)
        # its turn ended and the teammate checks it beside (review_beside): not working, no card of its own waiting, and
        # a review's file alive for the chat. Not from a flag on the job: a short follow-up (the teammate's late take)
        # can take the lane and end before the review does, and another chat can take the lane (the real run and the
        # xhigh review, 2026-11-28)
        if not (live and not compacting and running(job)) and not card_holds_points(base):
            base["checking"] = bool(side_review(c["id"]))
        out.append({**base, "folder": c["folder"], "chat": c["id"], "kind": "ai", "live": live, "compacting": compacting,
                    "lane": (job.get("lane") or 1) if live else 1,
                    "title": c.get("title") or "", "topic": c.get("topic") or "", "pinned": bool(c.get("pinned")),
                    "seen": c.get("seen"), "session": c.get("session"), "origin": c.get("origin"),
                    "prior_sessions": c.get("prior_sessions") or [],  # conversations the servers rejected: still shown
                    "archived": bool(c.get("archived")), "total_cost": c.get("total_cost"),
                    "card_hidden": c.get("card_hidden") or "",  # the list's Needs you card he swiped away (its question's key)
                    "moved": bool(c.get("moved")),  # Move to ai cloud: it lives on the box now (cloudmove.py)
                    "decisions": c.get("decisions") or [],  # Ask both: the joint answers he pinned (webapp.pin_decision)
                    "remind_at": c.get("remind_at"), "remind_set": c.get("remind_set"),
                    "line_reminders": c.get("line_reminders") or [],
                    "limit_wait": c.get("limit_wait"),  # carry on after a plan limit resets (limitwait.py)
                    "wakeups": c.get("wakeups") or [], "wake_note": c.get("wake_note"),  # its own wake-ups (wakeups.py)
                    "answered_q": c.get("answered_q") or "",
                    "plan_cost": c.get("plan_cost"), "billing": chat_billing(c),
                    "engine": c.get("engine") or chats.engine_of(base.get("model")),
                    "team": bool(c.get("team")),
                    "speed": c.get("speed") if c.get("speed") in SPEEDS else "normal",
                    "updated": base.get("ended") or c.get("updated"),
                    "started": base.get("started") or c.get("created") or 0,
                    "task": c.get("task") or base.get("task") or "",  # the first message: the name until Haiku's
                    "last_task": base.get("task") or c.get("task") or ""})
    meta = chats.app_meta(RUNS)
    apps = sorted(chats.app_chats(), key=lambda a: -a["updated"])[:None if all_apps else APP_CHATS_SHOWN]
    apps = [a for a in apps if include_archived or not meta.get(a["session"], {}).get("archived")]
    for a in apps:
        m = meta.get(a["session"], {})
        said = chats.session_facts(a["session"]).get("last_message")
        if said:  # the Claude app touches files for other reasons (titles, moves): its last message counts
            a = {**a, "updated": said, "last": {**a["last"], "ended": said}}
        out.append({**a["last"], "folder": a["folder"], "chat": a["id"], "kind": "app", "live": False,
                    "archived": bool(m.get("archived")), "named": a.get("named"),
                    "title": m.get("title") or "", "topic": (a["topic"] if a.get("named") else m.get("topic")) or a["topic"],
                    "pinned": bool(m.get("pinned")), "seen": a["seen"], "session": a["session"],
                    "remind_at": m.get("remind_at"), "remind_set": m.get("remind_set"),
                    "billing": m.get("billing") if m.get("billing") in BILLINGS else "plan",
                    "updated": a["updated"], "started": a["created"], "task": a["task"]})
    unnamed = [a for a in apps if not a.get("named") and not meta.get(a["session"], {}).get("topic")
               and time.time() - (meta.get(a["session"], {}).get("tried") or 0) > 3600]
    week = time.time() - 7 * 86400
    tried = {c["id"]: c.get("tried") or 0 for c in chats.all_records(RUNS)}
    unnamed_ai = sorted((v for v in out if v["kind"] == "ai" and not v["topic"] and not v["archived"]
                         and time.time() - tried.get(v["chat"], 0) > 3600
                         and v.get("session") and (v.get("updated") or 0) > week and state_of(v) != "running"),
                        key=lambda v: -(v.get("updated") or 0))
    if (unnamed or unnamed_ai) and not _naming["busy"] and (STATE / "api-key").exists():
        import threading  # name chats in the background (Haiku, a fraction of a cent each), a few at a time
        _naming["busy"] = True

        def name_them():
            import fcntl
            lock = open(RUNS / "chats" / ".naming.lock", "a")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # another ai process is naming: leave it to that one
            except OSError:
                lock.close()
                _naming["busy"] = False
                return
            try:
                import planauth
                on_plan, _ = planauth.signed_in(max_age=3600)  # Claude app chats: named on the plan when signed in
                chats.name_app_chats(RUNS, unnamed[:5], sessions.summarise, None if on_plan else STATE / "api-key")
                for v in unnamed_ai[:5]:
                    _, topic = sessions.summarise(v.get("task", ""), v.get("result") or chats.last_reply(v["session"]),
                                                  "done", None if v.get("billing") == "plan" else STATE / "api-key",
                                                  want_topic=True)
                    chats.update(RUNS, v["chat"], **({"topic": topic} if topic else {"tried": time.time()}))
            finally:
                lock.close()
                _naming["busy"] = False
                _VIEWS["at"] = 0.0
        threading.Thread(target=name_them, daemon=True).start()
    return out


def adopt_job(job: dict) -> None:
    """Called under chats.locked. A follow-up goes in the chat whose conversation it carried on."""
    folder = job_folder(job)
    if job.get("follow_up"):
        try:
            last_id = json.loads(SESSIONS.read_text()).get(str(folder))
        except (OSError, ValueError):
            last_id = None
        same = next((c for c in chats.all_records(RUNS) if last_id and c.get("session") == last_id), None)
        if same:
            keep = ("status", "started", "ended", "cost", "result", "summary", "model", "effort", "report", "honesty", "task", "asked", "offered")
            same.update(updated=job.get("ended") or job.get("started") or same.get("updated"), archived=False,
                        last={k: job.get(k) for k in keep})
            chats.save(RUNS, same)
            job["chat"] = same["id"]
            write_job(folder, job)
            return
    record = chats.new(RUNS, folder, job.get("task", ""))
    keep = ("status", "started", "ended", "cost", "result", "summary", "model", "effort", "report", "honesty", "task", "asked", "offered")
    if job.get("test"):  # a test run's job whose chat record is gone: rebuilt hidden, as it began (2026-11-20: three
        record["test"] = True  # test chats reappeared on his list after their records were removed)
    record.update(topic=job.get("topic") or "", title=job.get("title") or "",
                  pinned=bool(job.get("pinned")), seen=job.get("seen"), created=job.get("started") or record["created"],
                  updated=job.get("ended") or job.get("started") or record["updated"],
                  last={k: job.get(k) for k in keep}, total_cost=job.get("cost") or 0.0)
    chats.save(RUNS, record)
    job["chat"] = record["id"]
    write_job(folder, job)


_REPLIES: dict = {}


def last_reply_cached(session_id: str) -> str:
    """Claude's last reply in a saved conversation, read again only when the file changes (big chats take 0.1-0.2 s)."""
    f = chats.session_file(session_id)
    stamp = f.stat().st_mtime if f and f.exists() else 0
    hit = _REPLIES.get(session_id)
    if hit and hit[0] == stamp:
        return hit[1]
    text = chats.last_reply(session_id)
    _REPLIES[session_id] = (stamp, text)
    return text


_ARCHIVED = {"at": 0.0, "list": []}


def opening_chat() -> dict | None:
    """The chat plain `ai` opens on: one that needs you, else one running, else your most recent ai chat."""
    views = [v for v in chat_views() if v["kind"] == "ai" and Path(v["folder"]).is_dir()]
    if not views:
        return None
    groups = dict(arranged_chats(views))
    for group in ("Needs you", "Running"):
        if groups.get(group):
            return groups[group][0]
    return max(views, key=sessions.last_used)


def archived_views() -> list[dict]:
    """The archived chats, from the same few-seconds cache find_view keeps (building it takes most of a second)."""
    if time.time() - _ARCHIVED["at"] > 3:
        _ARCHIVED.update(at=time.time(), list=_build_views(include_archived=True, all_apps=True))
    return [v for v in _ARCHIVED["list"] if v.get("archived")]


def find_view(chat_id: str | None) -> dict | None:
    if not chat_id:
        return None
    found = next((v for v in chat_views() if v["chat"] == chat_id), None)
    if found:
        return found
    if time.time() - _ARCHIVED["at"] > 3:  # chats off the lists (archived, older Claude app ones): built now and then
        _ARCHIVED.update(at=time.time(), list=_build_views(include_archived=True, all_apps=True))
    return next((v for v in _ARCHIVED["list"] if v["chat"] == chat_id), None)


def arranged_chats(views: list[dict] | None = None) -> list[tuple[str, list[dict]]]:
    return sessions.arrange(views if views is not None else chat_views(), state_of, RUNS)


def set_chat(view: dict, **fields) -> None:
    """Pin, rename, mark seen: on ai's record, or on ai's notes about a Claude app chat."""
    if view["kind"] == "app":
        chats.set_app_meta(RUNS, view["session"], **fields)
    else:
        chats.update(RUNS, view["chat"], **fields)
        job = read_job(job_folder(view))
        if job and job.get("chat") == view["chat"] and ("title" in fields or "pinned" in fields):
            job.update({k: v for k, v in fields.items() if k in ("title", "pinned")})
            write_job(job_folder(view), job)
    _VIEWS["at"] = 0.0
    _ARCHIVED["at"] = 0.0  # archived or brought back: find_view must see it at once (an Undo comes within seconds)


# A question card answered while its job is still busy (most often its teammate's review): the answer waits in the
# job's inbox, and the question is marked answered at once, so it leaves Needs you and its card stops taking taps
# (2026-11-09, Rohit: it "stays for too long" after he tapped). "<question key>@<job start>" on the chat's record.
def answered_mark(job: dict) -> str:
    import remote
    q = (job.get("asked") or {}).get("question") or ""
    return f"{remote.question_key(q)}@{int(job.get('started') or 0)}" if q else ""


def question_answered(view: dict, job: dict | None = None) -> bool:
    mark = answered_mark(job if job is not None else view)
    return bool(mark) and view.get("answered_q") == mark


def set_reminder(view: dict, at: float | None) -> None:
    """Remind me (2026-11-01, Rohit's ask): the chat leaves Needs you and shows under Later until `at`, when the
    server pushes it again (fire_reminders). None takes the reminder off."""
    set_chat(view, remind_at=float(at) if at else None, remind_set=time.time() if at else None)


def _zone(tz_minutes, zone=None):
    """His phone's or Mac's time zone (minutes east of UTC, from the page), so "tonight" is his evening even on ai cloud,
    which runs on UTC (2026-11-21 review); None: this machine's own. `zone`, its name ("America/New_York", sent with a
    day he picks), wins: it knows his clock changes, which today's offset doesn't (a March 9:00 said 8:00, the xhigh
    review 2026-11-23)."""
    import datetime as dt
    if zone:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(str(zone))
        except Exception:  # (not a zone this machine knows: the offset)
            pass
    try:
        m = int(tz_minutes)
    except (TypeError, ValueError, OverflowError):
        return None
    return dt.timezone(dt.timedelta(minutes=m)) if -14 * 60 <= m <= 14 * 60 else None


def reminder_time(choice: str, now: float | None = None, tz_minutes=None, zone=None) -> float:
    """When a named reminder goes off: "3h", "tonight" (20:00), "tomorrow" (9:00; asked before 5 in the morning,
    that same morning), in his own time zone when the page says it."""
    import datetime as dt
    t = dt.datetime.fromtimestamp(now if now is not None else time.time(), _zone(tz_minutes, zone))
    if choice == "1h":
        return t.timestamp() + 3600
    if choice == "3h":
        return t.timestamp() + 3 * 3600
    if choice == "tonight":
        return t.replace(hour=20, minute=0, second=0, microsecond=0).timestamp()
    day = t.date() if t.hour < 5 else t.date() + dt.timedelta(days=1)
    return dt.datetime.combine(day, dt.time(9, 0), t.tzinfo).timestamp()


def when_words(at: float, now: float | None = None, tz_minutes=None, zone=None) -> str:
    """A reminder's time as the window and pushes say it: "today 20:00", "tomorrow 9:00", "Mon 9:00" within the
    week, and its date from a week on, which a day he picks can be ("Mon 7 Dec 9:00")."""
    import datetime as dt
    z = _zone(tz_minutes, zone)
    t, n = dt.datetime.fromtimestamp(at, z), dt.datetime.fromtimestamp(now if now is not None else time.time(), z)
    clock = f"{t.hour}:{t.minute:02d}"
    days = (t.date() - n.date()).days
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"tomorrow {clock}"
    return f"{t:%a} {clock}" if 1 < days < 7 else f"{t:%a} {t.day} {t:%b} {clock}"


COMPACT_KEEP = ("/compact Keep, in plain words: what Rohit asked for in this chat and every decision or rule he gave; "
                "what's done and verified, what isn't, and what's next; versions, commits and releases; the files "
                "changed and where; what's on his phone (which build, from where); any question he hasn't answered yet "
                "with its options; anything he said not to do.")


IDLE_COMPACT_LEAD = 60.0  # s: an idle compaction starts at the latest this long before the prompt cache runs out


def compact_idle(now: float | None = None) -> str | None:
    """Called by the server every minute: a Claude chat left idle is compacted just before its prompt cache runs out, as
    Claude Code does ("Compacted while idle, before the prompt cache expired"; Rohit, 2026-11-24: "this is a cool
    gesture for our harness as well"). Measured that day: 24 of his 27 recent Claude chats write the 1-hour cache
    (chats.HOUR_TTL); his median chat is 234k tokens. Inside the hour his next message rereads the conversation from the
    warm cache anyway, with every detail; after it, the whole chat is written again at full price ($1.40 for a 234k
    Sonnet chat, several dollars on Opus). So a chat on the 1-hour cache of at least "background_compact_tokens" is
    compacted "background_compact_before_minutes" before that hour ends, and the summary reads the warm cache (two quiet
    177k-token test chats compacted 60 s after their last message cost $0.069 and $0.073, a fresh write about $1.06).
    The old rule (15 minutes idle, 70% of the window, about 700k tokens) never fired for any of them. A chat on the
    5-minute cache isn't compacted while idle: it would fire as he reads the answer. A window that passed (the Mac
    slept) waits for the next one: compacting after the cache ran out pays full price. One at a time; the chat keeps
    its place, last answer and question card (run_job: background_compact), and its line says it was idle."""
    cfg = settings.load()
    if not cfg.get("background_compact", True):
        return None
    want = max(50000.0, float(cfg.get("background_compact_tokens") or 150000))
    before = min(30.0, max(2.0, float(cfg.get("background_compact_before_minutes") or 10))) * 60
    now = time.time() if now is None else now
    if any(running(j) and j.get("background_compact") for j in all_jobs()):
        return None  # one at a time
    ttl = chats.HOUR_TTL
    try:  # chats paused mid-task wait for a wake inside the hour: they keep every detail (the xhigh review)
        import phonequeue, peers, safefile
        pq = phonequeue.read(RUNS)
        paused = set((pq.get("parked") or {}).keys()) | set(phonequeue.wants(RUNS, pq, tests=True)) | \
            set((safefile.read_json(peers.wake_file(RUNS), {}).get("waits") or {}).keys())
    except Exception:  # noqa: BLE001
        paused = set()
    import wakeups
    due = []
    for rec in chats.all_records(RUNS):
        if rec.get("kind") not in (None, "ai") or rec.get("archived") or rec.get("test") or rec.get("engine") in ("chatgpt", "gemini"):
            continue
        lw = rec.get("limit_wait") if isinstance(rec.get("limit_wait"), dict) else {}
        if lw.get("state") in ("waiting", "woke") and (lw.get("engine") or "claude") == "claude":
            continue  # waiting out a Claude plan limit (limitwait.py): a compaction now hits the same limit, fails, and
            # can be running when the reset's wake comes; the wake carries the chat on (the medium review 2026-11-24)
        session = rec.get("session")
        if not session or now - (rec.get("compact_failed_at") or 0) < 86400 or rec.get("id") in paused:
            continue
        facts = chats.session_facts(session)
        last = float(facts.get("last_request") or 0)  # the cache's clock: the last real request to Claude
        # cheap tests first (the server asks every minute): inside the window before an hour's cache ends, big enough
        if not last or (rec.get("compacted_at") or 0) >= last or not (last + ttl - before <= now < last + ttl - IDLE_COMPACT_LEAD):
            continue
        # its own wake-up (wake_me) comes before the cache runs out: the woken run reads the warm cache with every
        # detail its check needs, so a compaction now would cost and lose detail for nothing (the wake-ups review).
        # One due after the cache would have run out doesn't stop it: compacting first is cheaper then.
        if wakeups.comes_before(rec, last + ttl):
            continue
        if int(facts.get("tokens") or 0) < want:
            continue
        # he's in it: the page asked for it, or he opened it after its run, in the last 10 minutes (the reviews)
        if now - WATCHED.get(rec["id"], 0) < 600 or now - float(rec.get("seen") or 0) < 600:
            continue
        due.append((last + ttl, rec, session))
    for _, rec, session in sorted(due, key=lambda x: x[0]):  # the window that ends first goes first
        chats.turn_costs(session)  # (learns which cache this conversation writes: chats._TTL)
        if chats._TTL.get(session) != chats.HOUR_TTL:
            continue  # the 5-minute cache: it would fire as he reads the answer
        folder = Path(rec.get("folder") or "")
        if not folder.is_dir() or running_lane_of_chat(folder, rec["id"]):
            continue
        was = rec.get("compacted_at")
        chats.update(RUNS, rec["id"], compacted_at=now)  # tried now: never again until it works on
        opts = {"model": (rec.get("last") or {}).get("model") or DEFAULTS["model"], "effort": "low", "budget": 2.0,
                "mode": "read only"}
        try:
            start(folder, COMPACT_KEEP, True, opts, foreground=False, chat=rec["id"], internal=True, background=True)
        except SystemExit:  # couldn't start (lanes busy, a sign-in): tried again at the next look, inside the window
            chats.update(RUNS, rec["id"], compacted_at=was or 0)
            continue
        chats.mark_idle_compact([session], now)  # (its end is noted when the job ends: run_job's background_compact)
        return rec["id"]
    return None

# A reminder about a line (2026-11-09, Rohit: select a line in a chat, like "I'll do the Fold this evening", and be
# reminded of exactly that). Several per chat, kept on its record: "line_reminders": [{"id", "text", "at", "set",
# "fired"}]. Unlike the chat's own reminder it goes off even if the chat carried on: the line is what he wants back.
# A fired one stays two days, so the notification's link can still find its line in the chat.
LINE_REMINDER_MAX = 1500


def _views_changed() -> None:  # both caches: an archived chat's view would show the old reminders for 3 s
    _VIEWS["at"] = 0.0
    _ARCHIVED["at"] = 0.0


def add_line_reminder(chat: str, text: str, at: float) -> dict:
    import secrets
    rem = {"id": secrets.token_hex(5), "text": " ".join(str(text).split())[:LINE_REMINDER_MAX], "at": float(at),
           "set": time.time()}
    rec = chats.load(RUNS, chat) or {}
    chats.update(RUNS, chat, line_reminders=[r for r in rec.get("line_reminders") or [] if isinstance(r, dict)] + [rem])
    _views_changed()
    return rem


def drop_line_reminder(chat: str, rid: str) -> bool:
    rec = chats.load(RUNS, chat) or {}
    have = [r for r in rec.get("line_reminders") or [] if isinstance(r, dict)]
    keep = [r for r in have if r.get("id") != rid]
    if len(keep) != len(have):
        chats.update(RUNS, chat, line_reminders=keep)
        _views_changed()
    return len(keep) != len(have)


def pending_line_reminders(view: dict) -> list[dict]:
    now = time.time()
    return sorted((r for r in view.get("line_reminders") or [] if isinstance(r, dict) and not r.get("fired")
                   and (r.get("at") or 0) > now - 300), key=lambda r: r["at"])


def fire_line_reminders() -> list[str]:
    now, fired = time.time(), []
    for rec in chats.all_records(RUNS):
        rems = [r for r in rec.get("line_reminders") or [] if isinstance(r, dict)]
        due = [r for r in rems if not r.get("fired") and (r.get("at") or 0) <= now]
        stale = [r for r in rems if r.get("fired") and now - r["fired"] > 2 * 86400]
        if not due and not stale:
            continue
        for r in due:
            r["fired"] = now
        chats.update(RUNS, rec["id"], line_reminders=[r for r in rems if r not in stale])
        view = find_view(rec["id"]) if due else None
        if not view:
            continue
        name = job_name(view)
        url = remote.base_url(CONFIG)
        for r in due:
            mac_notify(f"⏰ Reminder · {Path(view['folder']).name} · {name}", r["text"][:400],
                       f"{url}/c/{view['chat']}?t={remote.token()}&r={r['id']}" if url else None)
            remote.notify_line_reminder(sys.modules[__name__], Path(view["folder"]), view, r)
            fired.append(name)
            print(f"line reminder fired: {name}", flush=True)
    if fired:
        _views_changed()
    return fired


def fire_reminders() -> list[str]:
    """Called by the server about once a minute: every reminder that is due goes off once (a Mac notification, and
    the phone push with the question's answer buttons when he isn't at the Mac) and is taken off. A chat he carried
    on since setting it, or one running now, is only taken off: it reminded nobody of anything."""
    now = time.time()
    due = [(c["id"], "ai") for c in chats.all_records(RUNS) if c.get("remind_at") and c["remind_at"] <= now]
    due += [(s, "app") for s, m in chats.app_meta(RUNS).items() if m.get("remind_at") and m["remind_at"] <= now]
    fired = []
    for key, kind in due:
        view = find_view(key) if kind == "ai" else next((v for v in chat_views() + archived_views()
                                                         if v.get("session") == key), None)
        if not view:
            if kind == "ai":
                chats.update(RUNS, key, remind_at=None, remind_set=None)
            else:
                chats.set_app_meta(RUNS, key, remind_at=None, remind_set=None)
            continue
        set_reminder(view, None)
        state = state_of(view)
        if state == "running" or (sessions.last_used(view) or 0) > (view.get("remind_set") or 0) + 5:
            print(f"reminder for {job_name(view)} dropped: carried on since", flush=True)
            continue
        if kind == "ai":
            chats.update(RUNS, view["chat"], seen=0)  # back under Needs you
            _VIEWS["at"] = 0.0
        name = job_name(view)
        body = ((view.get("asked") or {}).get("question") if state not in ("running", "?") else "") or \
            sessions.summary_line(view, 180) or "Open the chat."
        url = remote.base_url(CONFIG)
        mac_notify(f"⏰ Reminder · {Path(view['folder']).name} · {name}", body,
                   f"{url}/c/{view['chat']}?t={remote.token()}" if url else None)
        remote.notify_reminder(sys.modules[__name__], Path(view["folder"]), view)
        fired.append(name)
        print(f"reminder fired: {name}", flush=True)
    try:
        fired += fire_line_reminders()
    except Exception as exc:  # never takes the chat reminders (or the page) down with it
        print(f"line reminders failed, carrying on: {exc}", flush=True)
    return fired


def waiting(except_chat: str | None = None) -> int:
    """Chats that finished since you last looked, not counting the one you're in."""
    return sum(1 for v in chat_views() if v["kind"] == "ai" and v["chat"] != except_chat
               and state_of(v) != "running" and sessions.unseen(v, RUNS))


def waiting_badge(except_folder: Path | None = None, except_chat: str | None = None) -> tuple[str, str]:
    """("◂ 2 waiting", html) for a window's bar; ("", "") when nothing waits."""
    job = read_job(except_folder) if except_folder and not except_chat else None
    n = waiting(except_chat or (job or {}).get("chat"))
    if not n:
        return "", ""
    text = f"◂ {n} waiting"
    return text, f"<ansimagenta><b>{text}</b></ansimagenta>"


def set_tab_title(text: str) -> None:
    """Ghostty's tab title (OSC 2), so a waiting job shows even in another tab."""
    if sidebar.FINDING.is_set():  # the list is finding this pane by a title mark: leave the title alone meanwhile
        return
    try:
        sys.stdout.write(f"\x1b]2;{text}\x07")
        sys.stdout.flush()
    except OSError:
        pass


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:  # it exists, ai just may not signal it: inside ChatGPT's sandbox every process answers so,
        return True          # and reading that as gone marked live jobs "stopped unexpectedly" (2026-11-12)
    except OSError:
        return False


_BOOT = {"at": None}


def boot_time() -> float:
    """When this Mac last started (0 if unknown). A job started before it can't still be running, whatever its old
    process number now belongs to."""
    if _BOOT["at"] is None:
        try:
            out = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
            _BOOT["at"] = float(re.search(r"sec = (\d+)", out).group(1))
        except (OSError, subprocess.TimeoutExpired, AttributeError, ValueError):
            _BOOT["at"] = 0.0
    return _BOOT["at"]


def running(job: dict | None) -> bool:
    # a job written a moment ago whose process isn't up yet (pid None) holds its lane too: a second start in that gap
    # took the same lane and one message was lost (2026-11-21 review)
    if not isinstance(job, dict) or job.get("status") != "running":
        return False
    starting = not job.get("pid") and time.time() - float(job.get("started") or 0) < 60
    return (alive(job.get("pid")) or starting) and not (boot_time() and (job.get("started") or 0) < boot_time())


def link_session(folder: Path, job: dict) -> str | None:
    """The conversation a job began (agent.py writes runs/<slug>.session as it starts), into its chat record, as
    run_job does when a job ends. Only a file from this run counts: an older one is another job's conversation."""
    try:
        f = RUNS / f"{run_key(folder)}.session"
        sid = f.read_text().strip() or None if f.stat().st_mtime >= (job.get("started") or 0) - 1 else None
    except OSError:
        sid = None
    record = chats.load(RUNS, job.get("chat"))
    if record and sid and chats.session_file(sid) and record.get("session") != sid:
        record["session"] = sid  # (saved directly: callers hold chats.locked, and chats.update takes it again)
        chats.save(RUNS, record)
    return sid


def dead_job(job: dict | None) -> bool:
    """Says "running" but isn't: its process is gone (or it began before the Mac last started), past a minute's grace
    for a job still starting, and not one ai stop is ending right now."""
    if not isinstance(job, dict) or job.get("status") != "running" or job.get("stopping") or running(job):
        return False
    started = job.get("started") or 0
    if boot_time() and started < boot_time():
        return True
    return bool(job.get("pid")) and time.time() - started > 60


def settle_dead_job(job: dict) -> dict:
    """Called under chats.locked. A job whose process went away without saying how it ended (the Mac shut down or
    restarted, or it was killed): 2026-10-30 a Mac shutdown left a chat showing only its first message, because the
    conversation's id reaches the chat only when a job ends. Link the conversation it had begun, so the chat shows the
    work and a reply carries it on, and say why it stopped."""
    folder = job_folder(job)
    fresh = read_job(folder)
    if not fresh or not dead_job(fresh) or fresh.get("chat") != job.get("chat") or fresh.get("started") != job.get("started"):
        return fresh or job  # unreadable mid-write, ended properly, still going, or a new job took the project
    started = fresh.get("started") or 0
    shut_down = bool(boot_time() and started < boot_time())
    times = []
    for f in (log_file(folder), RUNS / f"{run_key(folder)}.status", RUNS / f"{run_key(folder)}.steps.json"):
        try:
            times.append(f.stat().st_mtime)  # about when it last did anything
        except OSError:
            pass
    ended = max(times) if times else time.time()
    if shut_down:
        ended = min(ended, boot_time())
    sid = link_session(folder, fresh)
    try:
        cost = json.loads((RUNS / f"{run_key(folder)}.status").read_text()).get("total_cost")
    except (OSError, ValueError):
        cost = None
    fresh.update(status="stopped unexpectedly", ended=max(ended, started), session=sid or fresh.get("session"),
                 cost=fresh.get("cost") or cost,
                 why="the Mac shut down or restarted while it worked" if shut_down else "its process ended without a word")
    write_job(folder, fresh)
    if fresh.get("workdir") and Path(fresh["workdir"]).is_dir():  # it worked in a copy: its changes aren't lost
        merge_later(folder, fresh)
    record = chats.load(RUNS, fresh.get("chat"))
    if record:
        keep = ("status", "started", "ended", "cost", "result", "summary", "model", "effort", "report", "task", "billing")
        record.update(updated=fresh["ended"], last={**{k: fresh.get(k) for k in keep}, "why": fresh["why"]})
        chats.save(RUNS, record)
    if fresh.get("billing") == "plan" and sid:
        close_plan_runs(sid)  # it never wrote the end of its plan run
    return fresh  # it ended properly meanwhile, or is still going, or a new job took the project
    try:
        sid = (RUNS / f"{run_key(folder)}.session").read_text().strip() or None  # written by agent.py as it began
    except OSError:
        sid = None
    try:
        ended = log_file(folder).stat().st_mtime  # about when it last did anything
    except OSError:
        ended = time.time()
    started = fresh.get("started") or 0
    shut_down = bool(boot_time() and started < boot_time())
    fresh.update(status="stopped unexpectedly", ended=max(ended, started), session=fresh.get("session") or sid,
                 why="the Mac shut down or restarted while it worked" if shut_down else "its process ended without a word")
    write_job(folder, fresh)
    record = chats.load(RUNS, fresh.get("chat"))
    if record:
        keep = ("status", "started", "ended", "cost", "result", "summary", "model", "effort", "report", "task", "billing")
        record.update(updated=fresh["ended"],  # (saved directly: we hold the lock, and chats.update takes it again)
                      session=record.get("session") or (sid if sid and chats.session_file(sid) else None),
                      last={**{k: fresh.get(k) for k in keep}, "why": fresh["why"]})
        chats.save(RUNS, record)
    if fresh.get("billing") == "plan" and sid:
        close_plan_runs(sid)  # it never wrote the end of its plan run
    return fresh


def ago(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h {s % 3600 // 60}m"
    return f"{s // 86400}d"


def paid(value, billing) -> str:
    """A job's cost as shown: dollars of credits, or for a plan run what it would have cost, marked as plan use."""
    if value is None:
        return ""
    return f"≈ {money(value)} plan" if billing == "plan" else money(value)


def money(value) -> str:
    if value is None:
        return ""
    if not value:
        return "$0"
    return f"${value:.2f}" if value >= 0.1 else f"${value:.4f}"


def label(d: dict) -> str:
    names = {**chats.MODEL_NAMES, "sonnet": "Sonnet", "haiku": "Haiku", "opus": "Opus"}
    return " ".join(x for x in (names.get(d.get("model"), d.get("model")), d.get("effort")) if x)


def one_line(text: str, limit: int = 110) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


STATUS_STYLE = {"running": "bold cyan", "done": "green", "failed": "red", "crashed": "red", "stopped": "yellow",
                "hit cap": "yellow", "stopped unexpectedly": "red"}


APP_STALE_SECONDS = 1800  # a Claude app turn with no writing for this long was left unfinished (app closed)


def state_of(job: dict) -> str:
    if running(job):
        return "running"
    if job.get("kind") == "app":  # working: its last turn hasn't ended (and something was written lately)
        facts = chats.session_facts(job.get("session"))
        fresh = time.time() - (facts.get("last_message") or 0) < APP_STALE_SECONDS  # its last message, not the file
        return "running" if facts.get("working") and fresh else "done"
    if job.get("status") == "running":
        return "stopped unexpectedly"
    return job.get("status", "?")


# ---------- credit meter ----------

def cycle_start() -> float:
    """When the credit month began: the 1st, midnight UTC, when Anthropic's monthly spend limit resets (the Console:
    "resets Dec 1"). 2026-11-21: a reset day of the 24th kept October's $110 in the meter."""
    import apicredits
    return apicredits.month_start().timestamp()


BILLINGS = ("plan", "credits")


def default_billing() -> str:
    """What a new chat runs on unless you pick: config "billing", the plan if it's not set (credits only when chosen)."""
    return CONFIG.get("billing") if CONFIG.get("billing") in BILLINGS else "plan"


def next_billing(folder: Path, opts: dict, carrying: bool) -> str:
    """What the next message will run on, worked out as start() does: typed /plan or /credits, else the chat it
    carries on (the project's current one), else a new chat's default."""
    if opts.get("billing") in BILLINGS:
        return opts["billing"]
    if not carrying:
        return default_billing()
    job = read_job(folder) or {}
    return chat_billing(chats.load(RUNS, job.get("chat")) or chats.latest_for(RUNS, folder))


def chat_billing(record: dict | None) -> str:
    """What a chat runs on: its own choice, else the plan for a copy of a Claude app chat, else credits."""
    record = record or {}
    if record.get("billing") in BILLINGS:
        return record["billing"]
    return "plan" if str(record.get("origin") or "").startswith("copy of Claude app chat") else "credits"


def app_billing(session: str) -> str:
    """A Claude app chat runs on the plan when carried on in ai, unless you switched it to credits."""
    chosen = (chats.app_meta(RUNS).get(session) or {}).get("billing")
    return chosen if chosen in BILLINGS else "plan"


def set_billing(view: dict, billing: str) -> None:
    """Switch a chat (or a Claude app chat, before it's carried on) to the plan or the credits."""
    if billing not in BILLINGS:
        raise ValueError(billing)
    if view.get("kind") == "app":
        chats.set_app_meta(RUNS, view["session"], billing=billing)
    else:
        chats.update(RUNS, view["chat"], billing=billing)
    _VIEWS["at"] = 0.0
    _ARCHIVED["at"] = 0.0


def spent_since(since: float) -> float:
    total = 0.0
    if HISTORY.exists():
        for line in HISTORY.read_text().splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("when", 0) >= since and entry.get("billing") != "plan":  # plan runs cost no credits
                total += entry.get("cost") or 0
    return total


def credit_status() -> dict | None:
    """The Claude API credits for the meters (apicredits.status): this month against the monthly limit."""
    import apicredits
    return apicredits.status(sys.modules[__name__])


def meter_line() -> str | None:
    import apicredits
    return apicredits.meter_text(sys.modules[__name__])


def burn_rate(days: int = 7) -> float | None:
    """Dollars a day over the last week (or since the first job, if that's sooner); None before any spending."""
    if not HISTORY.exists():
        return None
    now = time.time()
    first, total = None, 0.0
    for raw in HISTORY.read_text().splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if entry.get("billing") == "plan":  # plan runs cost no credits
            continue
        when = entry.get("when", 0)
        first = when if first is None else min(first, when)
        if when >= now - days * 86400:
            total += entry.get("cost") or 0
    if not total or first is None:
        return None
    span = max(1.0, min(days, (now - first) / 86400))  # at least a day, so one morning's jobs don't look like a trend
    return total / span


# ---------- queue ----------

def queue_file(folder: Path) -> Path:
    return RUNS / f"{slug(folder)}.queue"


def read_queue(folder: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in queue_file(folder).read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return []


def write_queue(folder: Path, items: list[dict]) -> None:
    with safefile.locked(queue_file(folder)):
        if items:
            safefile.write_atomic(queue_file(folder), "".join(json.dumps(i) + "\n" for i in items))
        else:
            queue_file(folder).unlink(missing_ok=True)


def change_queue(folder: Path, fn) -> list[dict]:
    """Read, change and write the queue under its lock (two pages adding at once lost one: safefile, 2026-11-18)."""
    q = queue_file(folder)
    with safefile.locked(q):
        items = read_queue(folder)
        items = fn(items)
        if items:
            safefile.write_atomic(q, "".join(json.dumps(i) + "\n" for i in items))
        else:
            q.unlink(missing_ok=True)
        return items


def enqueue(folder: Path, task: str, opts: dict) -> None:
    job = read_job(folder)
    if not running(job):
        con.print("[dim](nothing running there, so it starts now)[/]")
        start(folder, task, has_session(folder), opts, foreground=False)
        return
    items = change_queue(folder, lambda q: q + [{"task": task, "opts": opts}])
    con.print(f"[bold]⏭[/]  Queued for {folder.name} (#{len(items)}). It starts by itself when the job before it "
              f"finishes, carrying on with its memory.   [dim]see the queue:[/] [cyan]ai queue {slug(folder)}[/]")


def show_queue(folder: Path | None) -> None:
    if folder:
        folders = [folder]
    else:  # every project with a queue file (its job record knows the folder)
        folders = [Path((read_job_file(q.with_suffix(".json")) or {}).get("folder", "")) for q in RUNS.glob("*.queue")]
        folders = [f for f in folders if str(f)]
    any_items = False
    for fo in folders:
        items = read_queue(fo)
        if not items:
            continue
        any_items = True
        con.print(f"[bold]{fo.name}[/] [dim]({len(items)} waiting)[/]")
        for n, item in enumerate(items, 1):
            con.print(f"  {n}. {one_line(item['task'], 90)}")
    if not any_items:
        con.print("[dim]Nothing queued.[/]  [cyan]ai queue finder \"...\"[/] [dim]adds one.[/]")


def start_next_in_queue(folder: Path) -> None:
    items = read_queue(folder)
    if not items:
        return
    item = items[0]
    # started first, taken off after: a crash in between leaves it queued, never lost (safefile, 2026-11-18)
    try:
        start(folder, item["task"], has_session(folder), item.get("opts") or dict(DEFAULTS), foreground=False)
    except SystemExit as exc:  # refused (a plan chat without a Claude subscription sign-in): keep it queued, say so
        change_queue(folder, lambda q: q if q and q[0] == item else [item] + q)
        notify(folder, {"status": "queue held", "task": item["task"], "result": str(exc), "summary": one_line(str(exc), 170)})
        return
    change_queue(folder, lambda q: q[1:] if q and q[0] == item else [x for x in q if x != item])


# ---------- views ----------

def show_all() -> None:
    RUNS.mkdir(parents=True, exist_ok=True)
    jobs = []
    for f in RUNS.glob("*.json"):
        try:
            job = json.loads(f.read_text())
        except ValueError:
            continue
        if isinstance(job, dict) and "folder" in job:
            jobs.append(job)
    if not jobs:
        con.print('No jobs yet. Try:  [cyan]ai finder "what could make the lit glass better?"[/]')
        return
    table = Table(box=box.SIMPLE_HEAD, header_style="dim", pad_edge=False)
    for col, kw in (("project", {}), ("state", {}), ("when", {"justify": "right"}),
                    ("cost", {"justify": "right"}), ("last job", {"overflow": "ellipsis", "no_wrap": True})):
        table.add_column(col, **kw)
    for job in sorted(jobs, key=lambda j: j.get("started", 0), reverse=True):
        state = state_of(job)
        when = ago(time.time() - job["started"]) if state == "running" else ago(time.time() - job.get("ended", job["started"])) + " ago"
        table.add_row(job_folder(job).name, Text(state, style=STATUS_STYLE.get(state, "")), when,
                      paid(job.get("cost"), job.get("billing")), one_line(job.get("task", ""), 60))
    con.print(table)
    spent = 0.0
    if HISTORY.exists():
        for line in HISTORY.read_text().splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("billing") != "plan":  # plan runs cost no credits
                spent += entry.get("cost") or 0
    meter = meter_line()
    if meter:
        con.print(meter)
    con.print(f"[dim]Spent through ai so far:[/] [bold]{money(spent) or '$0'}[/]   "
              "[dim](everything: platform.claude.com/cost)[/]")
    waiting = sum(len(read_queue(Path(j["folder"]))) for j in jobs)
    if waiting:
        con.print(f"[dim]{waiting} job(s) queued:[/] [cyan]ai queue[/]")


def show_one(folder: Path) -> None:
    job = read_job(folder)
    if not job:
        sys.exit(f"No jobs in {folder.name} yet.")
    mark_seen(folder)
    state = state_of(job)
    head = Text()
    head.append(f" {folder.name} ", style="bold black on cyan")
    head.append(f"  {state}", style=STATUS_STYLE.get(state, ""))
    head.append(f" · {label(job)} · {job.get('mode')}", style="cyan")
    con.print(head)
    con.print(Text("  " + one_line(job["task"], 300), style="italic"))
    if state == "running":
        con.print(f"\n  Working for {ago(time.time() - job['started'])}.  Watch it: [cyan]ai log {slug(folder)}[/]")
        return
    if job.get("result"):
        con.print()
        con.print(Panel(Markdown(job["result"].strip()), border_style="cyan", padding=(1, 2)))
    else:
        con.print(f"\n  No answer saved. The log: [cyan]ai log {slug(folder)}[/]")
    h = job.get("honesty") or {}
    if h.get("flags"):
        con.print(f"  [bold yellow]⚠ honesty check: {len(h['flags'])} claim(s) not backed by what it did[/]")
        for f in h["flags"]:
            con.print(f"    [yellow]• {one_line(f.get('claim', ''), 160)}[/] [dim]— {one_line(f.get('why', ''), 200)}[/]")
    elif h.get("supported"):
        con.print("  [green]✓ honesty check: every claim is backed by what it did[/]")
    if job.get("cost") is not None:
        steps = job.get("steps") if job.get("steps") is not None else job.get("turns", "?")
        whole = job.get("conversation_cost")
        whole = f" [dim]this run · whole conversation {paid(whole, job.get('billing'))}[/]" if whole and whole > (job["cost"] or 0) + 1e-9 else ""
        con.print(f"  [dim]{ago(job.get('seconds', 0))} · {steps} step{'' if steps == 1 else 's'} ·[/] [bold]{paid(job['cost'], job.get('billing'))}[/]{whole}"
                  f"   [dim]reply:[/] [cyan]ai {slug(folder)} + \"...\"[/]  [dim]or[/] [cyan]ai chat {slug(folder)}[/]")
    if job.get("report"):
        con.print(f"  [dim]page:[/] [cyan]ai report {slug(folder)}[/]")


def say(folder: Path, message: str, quiet: bool = False, urgent: bool = False) -> None:
    job = read_job(folder)
    if not running(job):
        sys.exit(f"Nothing is running in {folder.name}, so there's nobody to tell. "
                 f'Send it as a follow-up instead:  ai {slug(folder)} + "{one_line(message, 60)}"')
    RUNS.mkdir(parents=True, exist_ok=True)
    lines = [" ".join(line.split()) for line in message.strip().splitlines()]
    safefile.append_line(inbox_file(folder), ("!urgent " if urgent else "") + "\x1f".join(lines))  # agent.py reads "!urgent "; \x1f: a line break
    ask_mid_start(folder, job, message)
    if quiet:
        return
    if urgent:
        con.print(f"[bold magenta]⚡[/] Sent to {folder.name} as urgent: it stops its current step and reads it now.   "
                  f"[dim]see it land:[/] [cyan]ai log {slug(folder)}[/]")
    else:
        con.print(f"[bold magenta]📨[/] Sent to {folder.name}. It reads it after its current step "
                  f"(a long wait or build delays it; [cyan]say![/] stops the step).   [dim]see it land:[/] [cyan]ai log {slug(folder)}[/]")


def ask_mid_start(folder: Path, job: dict, message: str) -> bool:
    """His "@chatgpt ..." (or "@claude ...") for the other engine, sent while the lead works: the teammate answers it in
    its own process (ask_mid), as it does for one that starts a turn. Before 2026-11-17 only a message that started a
    turn was passed on; mid-run the lead read it and answered itself ("why is @ChatGPT not replying to my message?",
    his unlock animation chat). The lead still gets his message (a hand-over is its hand_over tool)."""
    import team
    if (message or "").lstrip().startswith("(From "):  # ai's own notes
        return False
    who, question = team.mention(message)
    lead = job.get("engine") or chats.engine_of(job.get("model"))
    if not who or who == lead or not question.strip():
        return False
    with open(log_file(folder).with_suffix(".ask.err"), "a") as err:
        subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "_askmid", str(Path(folder)),
                          str(lane_of(folder)), who, str(job.get("started") or ""), question],
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                         env={**os.environ})
    return True


ASK_MID_WAIT = 20 * 60  # how long ask_mid watches for its note to be read before carrying the chat on with it


def ask_mid(folder: Path, who: str, started: str, question: str) -> str:
    """The teammate's answer to his mid-run "@..." message (ask_mid_start), handed to the lead as the teammate's note
    between its steps (agent.TEAM_NOTE), drawn in the chat as the teammate's answer card. If the run ended before the
    lead read it, the chat carries on with it as a new turn. Returns what happened, for tests."""
    import team
    job = read_job(folder) or {}
    if not running(job) or str(job.get("started") or "") != started:
        return "gone"
    lead = job.get("engine") or chats.engine_of(job.get("model"))
    answer = teammate_turn(folder, job, who, lead, "ask", question)
    if answer is None:  # stopped while it answered
        return "stopped"
    text = answer.get("text") or ""
    takeover = bool(team.TAKEOVER_MARK.match(text))
    if takeover:
        text = team.TAKEOVER_MARK.sub("", text, count=1)
    note = team.asked_note(NAME, who, question, text or f"(no answer: {answer.get('error') or 'it gave none'})", mid=True)
    now = read_job(folder) or {}
    same = running(now) and str(now.get("started") or "") == started
    if takeover:  # he asked it to do the work: the lead's hand_over may not have happened; ai makes sure
        note += team.ASKED_MID_TAKEOVER.format(partner=team.NAMES[who], name=NAME)
        if same:
            hand = RUNS / f"{run_key(folder)}.handover"
            if not hand.exists():
                hand.write_text(json.dumps({"note": question.strip()[:2000], "at": time.time()}))
    line = note.strip().replace("\n", "\x1f")
    if same:
        safefile.append_line(inbox_file(folder), ("!urgent " if takeover else "") + line)
        deadline = time.time() + ASK_MID_WAIT
        while time.time() < deadline:  # read by the lead, or taken by run_job's leftover check: done
            time.sleep(3)
            box = inbox_file(folder)
            waiting = any(line in (b.read_text() if b.exists() else "") for b in (box, box.with_suffix(".taking")))
            if not waiting:
                return "sent"
            now = read_job(folder) or {}
            if not (running(now) and str(now.get("started") or "") == started):
                break  # the job ended and left it unread
        else:
            return "sent"  # still waiting after the deadline: the lead or run_job takes it in time
        try:  # take it back off the inbox, then carry the chat on with it
            safefile.rewrite_lines(inbox_file(folder), lambda l: line not in l)
        except OSError:
            pass
    now = read_job(folder) or {}
    if running(now):  # another job started meanwhile: it reads the note between its steps
        safefile.append_line(inbox_file(folder), line)
        return "sent"
    if takeover or not now.get("chat") or (chats.load(RUNS, now["chat"]) or {}).get("handed"):
        return "left"  # a takeover already started, or nothing to carry on: his card shows in the log
    opts = {k: now.get(k) or DEFAULTS[k] for k in ("model", "effort", "budget", "mode")}
    try:
        start(folder, note, True, opts, foreground=False, chat=now.get("chat"), billing=now.get("billing"),
              internal=True, team=bool(now.get("team")))
    except SystemExit:
        return "left"
    return "carried on"


def wake_chat(chat: str, on_name: str, note: str | None = None) -> str:
    """Start a turn in a chat that stopped to wait for another chat's reply, now that it came (peers.due_wakes): its
    saved messages go in ahead of ai's note, as with any run. Run as its own process (ai.py _wake), so a test chat's
    wake is quiet (AI_QUIET from the server's spawn). With note: that note instead (ai.py _back: a chat parked while
    he was away with the phone, phonequeue.wake_parked)."""
    import peers
    view = find_view(chat)
    if not view or view.get("kind") != "ai" or view.get("archived") or view.get("moved"):  # (on ai cloud: not here)
        return "gone"
    folder = job_folder(view)
    if not folder.is_dir():
        WAKE_SKIP["why"] = f"its project folder {folder.name} isn't there any more"  # (wake_me_start's note)
        return "gone"
    opts = {"model": view.get("model") or DEFAULTS["model"],
            "effort": view.get("effort") if view.get("model") else DEFAULTS["effort"],  # its own (Recommended: None)
            "budget": DEFAULTS["budget"], "mode": DEFAULTS["mode"]}
    if opts["model"] not in models():
        opts["model"] = DEFAULTS["model"]
    try:
        start(folder, note or peers.WAKE_NOTE.format(name=" ".join(on_name.split())[:80] or "the other chat"), True,
              opts, foreground=False, chat=chat, internal=True)
    except SystemExit as exc:  # busy (his own message got there first), or refused: nothing to do
        print(f"wake of {chat} skipped: {exc}", flush=True)
        WAKE_SKIP["why"] = str(exc)
        return "skipped"
    return "woken"


def carry_on_after_reset(chat: str, how: str = "reset") -> str:
    """Start a chat that waited for a plan limit to reset (limitwait.py), now that it has (the server's ticker,
    limitwait.wake_due) or because he tapped Carry on now. Never on API credits by itself: a Claude chat switched to
    credits meanwhile is left alone. A start that's refused (every lane busy), that fails on anything else, or finds
    the chat already working, goes back to waiting (limitwait.start_failed: retried at the reset, or the wait for the
    reset kept after his Carry on now), never left "woke" with nothing shown (the reviews 2026-11-24).
    Run as its own process (ai.py _carryon), so a test chat's is quiet."""
    import limitwait
    rec = chats.load(RUNS, chat) or {}
    w = rec.get("limit_wait")
    if not isinstance(w, dict) or w.get("state") != "woke":
        return "gone"  # his message, Don't, a stop or an archive meanwhile
    try:
        if limitwait.handed_on(rec, w):  # a takeover or Plan together's build carries the work in a new chat now
            limitwait.cancel(RUNS, chat)
            return "gone"
        if (w.get("engine") or "claude") == "claude" and chat_billing(rec) != "plan":
            limitwait.cancel(RUNS, chat)
            print(f"carry-on of {chat} dropped: the chat runs on credits now", flush=True)
            return "credits"
        view = find_view(chat)
        if not view or view.get("archived") or view.get("moved") or not job_folder(view).is_dir():
            limitwait.cancel(RUNS, chat)
            return "gone"
        if state_of(view) == "running":  # (a background compaction, say): tried again once it's done
            limitwait.start_failed(RUNS, chat, "it was already working")
            return "running"
        opts = {"model": view.get("model") or DEFAULTS["model"],
                "effort": view.get("effort") if view.get("model") else DEFAULTS["effort"],
                "budget": DEFAULTS["budget"], "mode": DEFAULTS["mode"]}
        if opts["model"] not in models():
            opts["model"] = DEFAULTS["model"]
        start(job_folder(view), limitwait.note(w, how), True, opts, foreground=False, chat=chat, internal=True,
              billing="plan" if (w.get("engine") or "claude") == "claude" else None)
    except SystemExit as exc:  # every lane busy, the sign-in gone...: tried again in two minutes, then said
        limitwait.start_failed(RUNS, chat, str(exc) or "its start was refused")
        print(f"carry-on of {chat} refused: {exc}", flush=True)
        return "refused"
    except Exception as exc:  # noqa: BLE001  anything else: the same, and said (never a silent "woke")
        limitwait.start_failed(RUNS, chat, f"{type(exc).__name__}: {exc}"[:200])
        print(f"carry-on of {chat} failed: {type(exc).__name__}: {exc}", flush=True)
        return "refused"
    return "woken"


WAKE_SKIP = {"why": ""}  # why the last wake_chat was refused (wake_me_start's note after MAX_TRIES)


def wake_me_start(chat: str, wid: str) -> str:
    """A chat's own wake-up is due (wakeups.tick, the agent's wake_me): its turn starts with the agent's note, as any
    wake (wake_chat). Run as its own process (ai.py _wakeme), quiet for a test chat. It claims the wake-up first, under
    chats' lock, so his Cancel from then on says it's starting rather than letting it start after "cancelled"
    (the review). Started: off its list, one more in a row; refused because the chat or its project is busy: it waits
    again, no try counted; refused otherwise, or this process failed: a try (dropped after wakeups.MAX_TRIES); the
    chat gone: all of its wake-ups go."""
    import wakeups
    w = wakeups.claim(RUNS, chat, wid)
    if w is None:
        return "gone"  # cancelled meanwhile (or another process has it)
    WAKE_SKIP["why"] = ""
    try:
        got = wake_chat(chat, "", note=wakeups.note_for(w, NAME, others=w.get("others")))
    except Exception as exc:  # noqa: BLE001  (never left claimed: the tick would take it for a death)
        view = find_view(chat) or {}
        lane = running_lane_of_chat(job_folder(view), chat) if view.get("folder") else None
        if lane is not None and wakeups.is_wake_task((read_job(lane) or {}).get("task"), w):
            wakeups.started_ok(RUNS, chat, wid)  # its run began before the failure: never started twice
        else:  # (a run of his on the chat isn't this wake-up's: the review)
            wakeups.failed(RUNS, chat, wid, f"{type(exc).__name__}: {exc}")
        raise
    if got == "woken":
        wakeups.started_ok(RUNS, chat, wid)
    elif got == "gone":  # the chat gone, archived or moved: they go quietly; its project folder gone: said why
        why = WAKE_SKIP["why"]
        wakeups.drop_all(RUNS, chat, f"Its wake-ups were dropped: {why}." if why else None)
    else:
        why = WAKE_SKIP["why"]
        wakeups.failed(RUNS, chat, wid, why, counted=not wakeups.BUSY_RE.search(why or ""))
    return got


def git(folder: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def make_side_copy(folder: Path) -> Path:
    """A git worktree of the project on its own branch, for a job that runs beside the main one."""
    if not undo.is_repo(folder):
        sys.exit(f"{folder.name} isn't a git project, so it can't have a side copy.")
    n = 2
    while (WORKTREES / f"{folder.name}-{n}").exists():
        n += 1
    side = WORKTREES / f"{folder.name}-{n}"
    branch = f"ai/{slug(folder)}-{n}"
    WORKTREES.mkdir(parents=True, exist_ok=True)
    git(folder, "worktree", "add", "-q", "-b", branch, str(side), "HEAD")
    for name in ("local.properties", ".env", "keystore.properties"):  # untracked files a build needs
        if (folder / name).is_file():
            shutil.copy2(folder / name, side / name)
    side_marker(side).write_text(str(folder))  # which project it came from (in git's own folder, never committed)
    dirty = git(folder, "status", "--porcelain")
    con.print(f"[bold]⑂[/]  Side copy [bold]{side.name}[/] on branch [cyan]{branch}[/], from {folder.name}'s last commit"
              + (" [yellow](your uncommitted changes there are not in it)[/]" if dirty else "") + ".")
    con.print(f"   [dim]then:[/] [cyan]ai merge {side.name.lower()}[/] [dim]brings it into {folder.name} ·[/] "
              f"[cyan]ai drop {side.name.lower()}[/] [dim]removes the copy (its branch stays)[/]")
    return side


def side_marker(side: Path) -> Path:
    gitdir = Path(git(side, "rev-parse", "--absolute-git-dir"))
    return gitdir / "ai-main"


def main_of(side: Path) -> Path:
    marker = side_marker(side) if (side / ".git").exists() else Path("/nonexistent")
    if not marker.is_file():
        sys.exit(f"{side.name} isn't a side copy made with -w.")
    return Path(marker.read_text().strip())


def merge_side(side: Path) -> None:
    main_folder = main_of(side)
    if running(read_job(side)):
        sys.exit(f"{side.name} still has a job running.")
    if git(side, "status", "--porcelain"):  # new files count too
        git(side, "add", "-A")
        git(side, "commit", "-q", "-m", f"ai: work from {side.name}")
    if git(main_folder, "status", "--porcelain", "--untracked-files=no"):
        sys.exit(f"{main_folder.name} has uncommitted changes. Commit or stash them, then merge again.")
    branch = git(side, "rev-parse", "--abbrev-ref", "HEAD")
    if git(main_folder, "rev-list", "--count", f"HEAD..{branch}") == "0":
        return con.print(f"Nothing new on [cyan]{branch}[/] to merge into {main_folder.name}.")
    r = subprocess.run(["git", "-C", str(main_folder), "merge", "--no-ff", "-m", f"Merge {branch}", branch],
                       capture_output=True, text=True)
    if r.returncode != 0:
        subprocess.run(["git", "-C", str(main_folder), "merge", "--abort"], capture_output=True)
        sys.exit(f"The merge had conflicts, so nothing was changed in {main_folder.name}:\n{r.stdout.strip()[-600:]}")
    con.print(f"[bold]⤵[/]  Merged [cyan]{branch}[/] into {main_folder.name}.  [dim]remove the copy:[/] [cyan]ai drop {side.name.lower()}[/]")


def drop_side(side: Path) -> None:
    main_folder = main_of(side)
    if running(read_job(side)):
        sys.exit(f"{side.name} still has a job running.")
    branch = git(side, "rev-parse", "--abbrev-ref", "HEAD")
    if git(side, "status", "--porcelain"):
        git(side, "add", "-A")
        git(side, "commit", "-q", "-m", f"ai: unmerged work from {side.name}")
    git(main_folder, "worktree", "remove", "--force", str(side))
    con.print(f"[bold]✕[/]  Removed the side copy {side.name}. Its work stays on branch [cyan]{branch}[/] in {main_folder.name}.")


def undo_job(folder: Path) -> None:
    job = read_job(folder)
    if running(job):
        sys.exit(f"{folder.name}'s job is still running. Stop it first:  ai stop {slug(folder)}")
    ref = (job or {}).get("snapshot")
    if not ref:
        sys.exit(f"No undo snapshot for {folder.name}'s last job (it isn't a git project, or the job predates undo).")
    result = undo.restore(folder, ref)
    con.print(f"[bold]↩[/]  {folder.name}'s files are back to how they were before: [italic]{one_line(job['task'], 70)}[/]")
    for path in result["restored"]:
        con.print(f"   [green]restored[/] {path}")
    for path in result["removed"]:
        con.print(f"   [yellow]removed[/]  {path} [dim](the job made it)[/]")
    if not result["restored"] and not result["removed"]:
        con.print("   [dim]nothing had changed[/]")
    if result["commits_since"]:
        con.print(f"   [dim]{result['commits_since']} commit(s) since then stay in your history; their changes now show "
                  "as uncommitted edits, to commit or discard.[/]")
    con.print("   [dim]Phone installs, uploads and other things outside the files aren't undone.[/]")
    job["snapshot_redo"] = result["redo"]
    write_job(folder, job)
    con.print(f"   [dim]changed your mind?[/] [cyan]ai redo {slug(folder)}[/]")


def job_steps(folder: Path) -> list[dict]:
    try:
        return json.loads(log_file(folder).with_suffix(".steps.json").read_text())
    except (OSError, ValueError):
        return []


def undo_steps(folder: Path, which: str) -> None:
    """ai undo <project> steps: the snapshots taken before each step that changed files.
    ai undo <project> <n>: the files as they were just before step n."""
    steps = job_steps(folder)
    if not steps:
        sys.exit(f"No step snapshots for {folder.name}'s last job (it changed no files, or it ran before steps were kept). "
                 f"The whole job: ai undo {slug(folder)}")
    if which == "steps":
        con.print(f"[bold]{folder.name}[/] [dim]· the files before each step of the last job[/]")
        for st in steps:
            con.print(f"  [cyan]{st['n']:>3}[/]  [dim]{time.strftime('%H:%M:%S', time.localtime(st['at']))}[/]  {st['what']}")
        con.print(f"  [dim]go back to just before one:[/] [cyan]ai undo {slug(folder)} <number>[/]")
        return
    job = read_job(folder)
    if running(job):
        sys.exit(f"{folder.name}'s job is still running. Stop it first:  ai stop {slug(folder)}")
    try:
        n = int(which)
        step = next(st for st in steps if st["n"] == n)
    except (ValueError, StopIteration):
        sys.exit(f"No step {which}. See them:  ai undo {slug(folder)} steps")
    if job.get("copy_base"):  # its steps were taken in a separate copy (copies.py): restoring one here would undo
        sys.exit(f"That job worked in a separate copy of {folder.name} while another chat worked here, so its steps "
                 f"show the copy, not this folder: going back to one would also undo the other chat's work. "
                 f"Undo its changes by hand, or ask the chat to.")  # (review, 2026-11-08: it removed the other's files)
    result = undo.restore(folder, step["ref"])
    con.print(f"[bold]↩[/]  {folder.name}'s files are back to just before step {n}: [italic]{one_line(step['what'], 70)}[/]")
    for path in result["restored"]:
        con.print(f"   [green]restored[/] {path}")
    for path in result["removed"]:
        con.print(f"   [yellow]removed[/]  {path} [dim](made later)[/]")
    if not result["restored"] and not result["removed"]:
        con.print("   [dim]nothing had changed since then[/]")
    job["snapshot_redo"] = result["redo"]
    write_job(folder, job)
    con.print(f"   [dim]changed your mind?[/] [cyan]ai redo {slug(folder)}[/]")


def redo_job(folder: Path) -> None:
    job = read_job(folder)
    ref = (job or {}).get("snapshot_redo")
    if not ref:
        sys.exit(f"Nothing to redo in {folder.name}.")
    undo.restore(folder, ref)
    job["snapshot_redo"] = None
    write_job(folder, job)
    con.print(f"[bold]↪[/]  {folder.name}'s files are back to how the job left them.")


def search_jobs(query: str) -> None:
    """ai search <words> (or /search in a window): every past job across projects that mentions them."""
    if not query.strip():
        sys.exit('What should it look for?  ai search "glass rim"')
    hits = search.find(RUNS, query)
    if not hits:
        con.print(f"[dim]No job mentions[/] {query}.")
        return
    con.print(f"[bold]{len(hits)} job{'' if len(hits) == 1 else 's'}[/] [dim]mention[/] {query}[dim], best matches first[/]\n")
    for n, (r, snip) in enumerate(hits, start=1):
        when = time.strftime("%b %d %H:%M", time.localtime(r.get("when") or 0))
        name = f"{r.get('project')} · {r['topic']}" if r.get("topic") else r.get("project")
        cost = f" · {paid(r.get('cost'), r.get('billing'))}" if r.get("cost") is not None else ""
        con.print(f"[cyan]{n:>2}[/]  [bold]{name}[/]  [dim]{when} · {r.get('status') or ''}{cost}[/]")
        con.print(f"    [italic]{one_line(r.get('task', ''), 110)}[/]")
        line = r.get("summary") or snip
        if line:
            con.print(f"    [dim]{one_line(line, 150)}[/]")
        page = r.get("report")
        if page and Path(page).exists():
            con.print(f"    [link=file://{page}][cyan]report page[/][/link]  [dim](⌘-click)[/]")


def show_remote() -> None:
    if not CONFIG.get("phone_remote"):
        sys.exit('The phone remote is off. Turn it on with "phone_remote": true in ~/.config/claude-agent/config.json.')
    url = remote.base_url(CONFIG)
    if not url:
        sys.exit("No Tailscale address on this Mac, so your phone can't reach it.")
    remote.ensure_running(CONFIG, Path(__file__).resolve(), sys.executable)
    for _ in range(20):
        if remote.running_server(url):
            break
        time.sleep(0.25)
    https = remote.https_url(CONFIG)
    con.print(f"[bold]📱 Phone remote[/] {'[green]running[/]' if remote.running_server(url) else '[red]not answering[/]'}"
              f" [dim]on Tailscale ({url})[/]")
    if https:  # the address notifications link to; opened once with the key, a browser stays signed in there
        con.print("   Open once in each browser (Tailscale on):")
        con.print(f"   [cyan]{https}/?t={remote.token()}[/]", soft_wrap=True)  # one line, so it copies whole
        con.print(f"   [dim]After that [/][cyan]{https}/[/][dim] opens without the key, and notification links work there."
                  f" Each address signs in on its own: opening the {url} link doesn't sign in the https one.[/]")
        con.print("   [dim]Without https (no sign-in kept):[/]")
        con.print(f"   [dim]{url}/?t={remote.token()}[/]", soft_wrap=True)
    else:
        con.print("   Open on your phone (Tailscale on):")
        con.print(f"   [cyan]{url}/?t={remote.token()}[/]", soft_wrap=True)
    con.print("   [dim]Keep the link private: it carries the key. Job notifications go to your ntfy topic.[/]")


def plan_cmd(args: list[str]) -> None:
    """ai plan: the Claude plan's usage as Claude reports it (the request Claude Code's /usage makes), or an estimate
    from the Claude app's saved chats when Anthropic can't be reached.
    ai plan <5-hour %> <weekly %> [weekly reset, e.g. Thu 09:00]: give the estimate Claude's real numbers."""
    import datetime
    import plan
    if args:
        try:
            five = float(args[0].rstrip("%")) if args[0] not in ("-", "_") else None
            week = float(args[1].rstrip("%")) if len(args) > 1 and args[1] not in ("-", "_") else None
        except ValueError:
            sys.exit("Usage: ai plan <5-hour %> <weekly %> [weekly reset like Thu 09:00]   (- skips one)")
        r = plan.calibrate(five, week, " ".join(args[2:]) or None)
        ours, claude = r["entry"]["ours"], r["entry"]["claude"]
        for k, name in (("five", "5-hour"), ("week", "Week")):
            if claude[k] is not None:
                guess = f"ai guessed {ours[k]:.0f}%, {abs(ours[k] - claude[k]):.0f} points off" if ours[k] is not None else "first time: no guess yet"
                con.print(f"  {name}: Claude says {claude[k]:.0f}%  [dim]({guess})[/]")
        con.print("  [green]Taken[/] for the estimate, used when Claude's own numbers can't be read.")
    u = plan.usage()
    fmt = lambda t: datetime.datetime.fromtimestamp(t).strftime("%a %H:%M") if t else ""
    real = u["source"] == "claude"
    if real:
        con.print("[bold]Claude plan[/] [dim]· Claude's own numbers" +
                  (f", as of {fmt(u['as_of'])}. Can't read new ones: {u['why']}" if u["why"] else "") + "[/]")
    else:
        con.print(f"[bold]Claude plan[/] [yellow]· estimate[/] [dim]because {u['why']}[/]")
    if not u["rows"]:
        con.print("  [dim]No usage limit in force right now.[/]")
    for x in u["rows"]:
        pct = f"[bold]{x['pct']:.0f}%[/]" if x["pct"] is not None else "[dim]–% (not set up)[/]"
        resets = f"  [dim]resets {fmt(x['resets'])}[/]" if x.get("resets") else ""
        con.print(f"  {x['name']}: {pct}{resets}")
        p = x.get("pace")
        if p:
            reset = (datetime.datetime.fromtimestamp(x["resets"]).strftime("%A") + "'s reset" if x["name"].startswith("Week")
                     else f"the {datetime.datetime.fromtimestamp(x['resets']).strftime('%H:%M')} reset")
            line = ("[green]On track.[/] You should reach " + reset + " with room to spare." if p["state"] == "ok" else
                    f"[yellow]Cutting it close:[/] about {p['at_reset']}% by {reset}." if p["state"] == "close" else
                    f"[red]Limit reached.[/] It resets {fmt(x['resets'])}." if x["pct"] >= 100 else
                    (f"[red]At this pace you'll run out {p['when']}[/], before {reset}." if p.get("when") else
                     f"[red]At this pace you'll run out around {fmt(p['runs_out'])}[/], before {reset}."))
            con.print(f"    {line}")
    if not real and not u["calibrated"]:
        con.print("  [dim]Claude doesn't publish what 100% is, so give the estimate its numbers once (the Claude app's"
                  " Settings › Usage):[/] [cyan]ai plan <5-hour %> <weekly %> [Thu 09:00][/]")


APP_AGENT = Path.home() / "Library" / "LaunchAgents" / "com.rohitvarma.ai-server.plist"


def app_window(args: list[str]) -> None:
    """The ai window as an app. Its page is served by the phone remote's server, which normally starts with a job and
    quits after two idle hours; for an app it has to be there whenever you click the icon, so this keeps it running
    as a login item (launchd restarts it if it stops). `ai app off` removes the login item."""
    import plistlib
    uid = os.getuid()
    if args[:1] == ["off"]:
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(APP_AGENT)], capture_output=True)
        APP_AGENT.unlink(missing_ok=True)
        con.print("The ai window's server is no longer kept running (it still starts with jobs, as before).")
        return
    url = remote.base_url(CONFIG)
    if not url:
        sys.exit("No Tailscale address on this Mac, so the window has nowhere to be served from. Is Tailscale on?")
    APP_AGENT.parent.mkdir(parents=True, exist_ok=True)
    plist = {"Label": "com.rohitvarma.ai-server", "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 30,
             "ProgramArguments": [str(HERE / ".venv" / "bin" / "python"), "-I", str(HERE / "ai.py"), "_serve"],
             "EnvironmentVariables": {"AI_SERVE_KEEP": "1", "HOME": str(Path.home()),
                                      "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")},
             "StandardOutPath": str(RUNS / "remote.log"), "StandardErrorPath": str(RUNS / "remote.log"),
             "ProcessType": "Interactive"}
    fresh = not APP_AGENT.exists() or plistlib.loads(APP_AGENT.read_bytes()) != plist
    if fresh:
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(APP_AGENT)], capture_output=True)
        APP_AGENT.write_bytes(plistlib.dumps(plist))
        subprocess.run(["pkill", "-f", f"{HERE / 'ai.py'} _serve"], capture_output=True)  # a server started by a job: hand over
        time.sleep(1)
        subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(APP_AGENT)], capture_output=True)
    for _ in range(40):
        if remote.running_server(url):
            break
        time.sleep(0.25)
    link = f"{url}/?t={remote.token()}"
    if not remote.running_server(url):
        sys.exit(f"The server didn't come up. Its log: {RUNS / 'remote.log'}")
    if args[:1] != ["link"]:
        subprocess.run(["open", "-a", "Safari", link])
    con.print("[bold]The ai window[/] is running and kept running [dim](a login item; `ai app off` removes it)[/].")
    con.print("   Safari has opened it. To make it an app: [bold]File › Add to Dock[/] in Safari, then click the icon."
              if args[:1] != ["link"] else "   To make it an app: open the link below in Safari, then [bold]File › Add to Dock[/].")
    con.print(f"   The same page on your phone (Tailscale on): [cyan]{link}[/]  [dim](private: it carries the key)[/]")


LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"


def menu_icon(icns: Path) -> bool:
    """AiMenu's app icon, from the ai window's icon (web/icon.png, a full square: macOS 26 rounds it to its own shape,
    where a pre-rounded icon came out shrunk inside a grey frame). AiMenu posts the Mac notifications, which showed a
    blank square while it had no icon (2026-10-31). macOS's notification service keeps the icon an app had when it
    first asked to notify, so adding one later changed nothing (cache refreshes, a new version number); only a new
    bundle ID (com.rohitvarma.ai-menu became com.rohitvarma.ai.menu) showed it. True when the icon was made."""
    import tempfile
    png = HERE / "web" / "icon.png"
    if not png.exists() or not shutil.which("iconutil"):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = size * scale
                name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
                subprocess.run(["sips", "-z", str(px), str(px), str(png), "--out", str(iconset / name)], capture_output=True)
        icns.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True)
    return r.returncode == 0 and icns.exists()


def menubar() -> None:
    """Build (when needed) and open AiMenu, the menu-bar companion (menubar/AiMenu.swift)."""
    src = HERE / "menubar" / "AiMenu.swift"
    app = STATE / "AiMenu.app"
    exe = app / "Contents" / "MacOS" / "AiMenu"
    plist = app / "Contents" / "Info.plist"
    icns = app / "Contents" / "Resources" / "AppIcon.icns"
    png = HERE / "web" / "icon.png"
    if not src.exists():
        sys.exit(f"AiMenu's source isn't here ({src}). Reinstall with install.sh.")
    if not shutil.which("swiftc"):
        sys.exit("Building AiMenu needs Apple's Swift compiler: run  xcode-select --install  once, then  ai menubar  again.")

    def write_plist() -> None:
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>AiMenu</string>
<key>CFBundleIdentifier</key><string>com.rohitvarma.ai.menu</string>
<key>CFBundleExecutable</key><string>AiMenu</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>{VERSION}</string>
<key>LSUIElement</key><true/>
<key>NSAppleEventsUsageDescription</key><string>AiMenu opens your ai jobs in Ghostty windows.</string>
</dict></plist>
""")

    changed = False
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        con.print("[dim]Building AiMenu (a few seconds the first time)…[/]")
        exe.parent.mkdir(parents=True, exist_ok=True)
        write_plist()
        r = subprocess.run(["swiftc", "-O", str(src), "-o", str(exe)], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("AiMenu didn't build:\n" + r.stderr[-1500:])
        changed = True
    # the icon is its own step: an install from before it had none, and a new picture is picked up
    if not icns.exists() or (png.exists() and icns.stat().st_mtime < png.stat().st_mtime) \
            or "CFBundleIconFile" not in plist.read_text():
        write_plist()
        if not menu_icon(icns):
            con.print("[yellow]AiMenu's icon couldn't be made, so its notifications show a blank square.[/]")
        changed = True
    if changed:
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], capture_output=True)
        os.utime(app)  # macOS keeps an app's icon cached until the bundle's date changes
        subprocess.run([LSREGISTER, "-f", str(app)], capture_output=True)  # so macOS takes the new icon now
        subprocess.run(["pkill", "-f", str(exe)], capture_output=True)  # replace a running older copy
        time.sleep(0.5)
    subprocess.run(["open", str(app)])
    con.print("[bold]AiMenu[/] is in your menu bar [dim](the terminal icon: how many are running, and a purple dot for chats that need you)[/]. "
              "Click it for your chats (grouped as in ai's list), New chat in…, the credit meter and Start at login.")


def digest_cmd(args: list[str]) -> None:
    """ai digest [--send] [--since HOURS] [--open] · ai digest --schedule 08:00 · ai digest --unschedule"""
    import digest
    if "--schedule" in args:
        at = args[args.index("--schedule") + 1] if len(args) > args.index("--schedule") + 1 else "08:00"
        if not re.fullmatch(r"\d{1,2}:\d{2}", at):
            sys.exit("Give the time like 08:00:  ai digest --schedule 08:00")
        problem = digest.schedule(at)
        con.print(f"[bold]☀ Morning digest[/] every day at {at}" + (f" [yellow]({problem})[/]" if problem else "") +
                  ". It only notifies when jobs ran.  [dim]stop it:[/] [cyan]ai digest --unschedule[/]")
        return
    if "--unschedule" in args:
        digest.unschedule()
        con.print("Morning digest unscheduled.")
        return
    since = None
    if "--since" in args:
        since = time.time() - float(args[args.index("--since") + 1]) * 3600
    jobs, lines, page = digest.build(since)
    total = sum(j.get("cost") or 0 for j in jobs if j.get("billing") != "plan")  # plan runs cost no credits
    if "--send" in args:  # the scheduled run: notify only when there's something to tell
        if jobs:
            title = f"Morning digest: {len(jobs)} job{'' if len(jobs) == 1 else 's'} · {money(total) or '$0'}"
            body = one_line(lines or "; ".join(f"{j.get('project')}: {j.get('status')}" for j in jobs), 220)
            url = remote.base_url(CONFIG)
            mac_notify(title, body, f"{url}/digest?t={remote.token()}" if url else None)
            remote.notify_digest(sys.modules[__name__], title, body)
        return
    if not jobs:
        con.print(f"[dim]No jobs since {time.strftime('%a %H:%M', time.localtime(since or digest.since_default()))}."
                  " (ai digest --since 24 looks further back)[/]")
        return
    con.print(f"[bold]☀ Digest[/]  [dim]{len(jobs)} job(s) · {money(total)}[/]\n")
    if lines:
        con.print(Panel(Markdown(lines), border_style="cyan", padding=(0, 2)))
    by_project = {}
    for j in jobs:
        by_project.setdefault(j.get("project"), []).append(j)
    for name, group in sorted(by_project.items(), key=lambda kv: -sum(j.get("cost") or 0 for j in kv[1])):
        flags = sum(len((j.get("honesty") or {}).get("flags") or []) for j in group)
        failed = sum(1 for j in group if j.get("status") in ("failed", "crashed"))
        con.print(f"  [bold]{name}[/] [dim]{len(group)} job{'' if len(group) == 1 else 's'} · "
                  f"{money(sum(j.get('cost') or 0 for j in group if j.get('billing') != 'plan')) or '$0'}"
                  + (f" + ≈ {money(sum(j.get('cost') or 0 for j in group if j.get('billing') == 'plan'))} plan"
                     if any(j.get('billing') == 'plan' for j in group) else "") + "[/]"
                  + (f"  [red]{failed} failed[/]" if failed else "")
                  + (f"  [yellow]⚠ {flags} unbacked claim(s)[/]" if flags else "")
                  + f"\n    [dim]last: {one_line(str(group[-1].get('task') or ''), 90)}[/]")
    con.print(f"\n  [dim]page:[/] [cyan]{page}[/]")
    if "--open" in args and page:
        subprocess.run(["open", str(page)])
    when = digest.scheduled()
    con.print(f"  [dim]{'scheduled every day at ' + when if when else 'not scheduled:  ai digest --schedule 08:00'}[/]")


def open_report(folder: Path, view: dict | None = None) -> None:
    job = view if view and not view.get("live") else read_job(folder)
    page = (job or {}).get("report")
    if not page or not Path(page).exists():
        sys.exit(f"No report for {folder.name}'s last job yet.")
    mark_seen(folder)
    subprocess.run(["open", page])
    con.print(f"[dim]Opened[/] [cyan]{page}[/]")


RELOAD = "\x00reload"  # ai's code changed: the window reopens itself on the new code
def code_stamp() -> str:
    """Which version of ai's code is on disk: the commit when ai runs from its git checkout (so saving a file
    mid-edit doesn't count, only a commit), else the newest file time (an installed copy)."""
    try:
        head = (HERE / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            loose = HERE / ".git" / ref
            if loose.exists():
                return loose.read_text().strip()
            for line in (HERE / ".git" / "packed-refs").read_text().splitlines():  # after git gc
                if line.endswith(" " + ref):
                    return line.split(" ", 1)[0]
        return head
    except OSError:
        return str(max((f.stat().st_mtime for f in HERE.glob("*.py")), default=0))


_CODE_STAMP = code_stamp()
_CODE_SEEN = {"stamp": _CODE_STAMP, "since": 0.0}


def code_changed() -> bool:
    """Has ai been updated since this process started, and stayed so for 5 s (an update writes several files)?"""
    try:
        now_stamp = code_stamp()
    except OSError:
        return False
    if now_stamp != _CODE_SEEN["stamp"]:
        _CODE_SEEN.update(stamp=now_stamp, since=time.time())
    return now_stamp != _CODE_STAMP and time.time() - _CODE_SEEN["since"] > 5


def reopen(folder: Path, chat: str | None) -> None:
    """Start this window again on the new code, on the same chat (same process id, so the list beside it stays)."""
    clear_window()
    os.execv(sys.executable, [sys.executable, "-I", str(Path(__file__).resolve()), "_open", str(folder), chat or ""])


SCREEN = "\x00screen"  # what a window returns when ← asks for the jobs screen
SWITCH = "\x00switch:"  # ... and when the jobs list beside it picks another job
NEW = "\x00new:"        # ... or asks for a fresh conversation in a project


def toggle_side_list(folder: Path, main_file: Path, side_file: Path) -> str:
    """Ctrl+B in a window: open the jobs list as a Ghostty split on the left, or close it."""
    paired = sidebar.read(main_file)
    if sidebar.list_alive(RUNS, os.getpid()):
        paired.update(close=True)
        sidebar.write(main_file, paired)
        return ""
    command = [sys.executable, "-I", str(Path(__file__).resolve()), "_sidebar", str(os.getpid()), str(RUNS)]
    paired.update(close=False, current=str(folder), side_terminal=None)
    sidebar.write(main_file, paired)
    ok, out = sidebar.open_split(RUNS, command, set_tab_title, known_id=paired.get("window_terminal"))
    if not ok:
        return out
    side, window = out.split("|", 1)
    paired.update(side_terminal=side, window_terminal=window)
    sidebar.write(main_file, paired)
    return ""  # the list appearing says it all


def clear_window() -> None:
    """Switching to another chat: an empty window and scrollback, so only that chat shows (its log comes back
    in full when you switch to it again)."""
    sys.stdout.write("\x1b[H\x1b[2J\x1b[3J")
    sys.stdout.flush()


def job_title(folder: Path, chat: str | None = None) -> str:
    view = find_view(chat) if chat else None
    if view is None:
        job = read_job(folder) or {}
        view = find_view(job.get("chat")) or job
    topic = view.get("title") or view.get("topic")
    tag = " · Claude app" if view.get("kind") == "app" else ""
    return (f"{topic} · {folder.name}" if topic else folder.name) + tag


def show_transcript(view: dict, before: float | None = None) -> int:
    """Print a chat's conversation (you, Claude, its steps) from where the SDK saved it. Returns how many messages
    it has in all (0: nothing to show), so a window can print only what comes after."""
    items, dropped = chats.transcript(view.get("session"), before=before)
    if not items:
        return 0
    if dropped:
        con.print(f"[dim]… {dropped} earlier message{'' if dropped == 1 else 's'} not shown[/]\n")
    print_items(items)
    return dropped + len(items)


def print_items(items: list) -> None:
    from rich.padding import Padding
    from rich.markup import escape
    draw = images.supported()
    kinds = [w for w, _ in items]
    live_ask = max((i for i, w in enumerate(kinds) if w == "ask"), default=-1)  # the latest question card
    if live_ask >= 0 and "you" in kinds[live_ask:]:
        live_ask = -1  # answered already
    for n_item, (who, text) in enumerate(items):
        if who == "image":  # a picture you attached or a screenshot Claude took, drawn as the job log draws them
            if draw:
                sys.stdout.write(images.kitty(text))
                sys.stdout.flush()
            else:
                con.print(f"  [dim]· picture: {escape(text)}[/]")
            continue
        if who == "video":  # a video you attached (Claude saw it as frames)
            con.print(f"  [dim]· video: {escape(text)}[/]")
            continue
        if who == "you":
            con.print()
            con.print(Text.assemble(("you › ", "bold cyan"), (text, "italic")))
            con.print()
        elif who == "claude":
            con.print(Padding(Markdown(text), (0, 0, 1, 2)))
        elif who == "partner":  # Team mode: the teammate's review or answer (team.py)
            try:
                t = json.loads(text)
            except ValueError:
                t = {"text": text}
            name = ENGINE_NAMES.get(t.get("engine") or "", "Claude")
            head = (f"🤝 {name} reviewed it" + (f" (round {t['round']} of {t['rounds']})" if t.get("round") else "")
                    if t.get("kind") == "review" else f"🤝 {name}, asked: {one_line(t.get('q') or '', 80)}"
                    if t.get("kind") == "asked" else f"🤝 {name} answered you")
            con.print(Text("  " + head, style="bold green"))
            con.print(Padding(Markdown(t.get("text") or ""), (0, 0, 1, 4)))
        elif who == "helper":  # a helper agent (helpers.py): what it did, and its report's first line
            try:
                t = json.loads(text)
            except ValueError:
                continue
            state = {"working": "working…", "failed": "didn't finish", "background": "in the background"}.get(t.get("state"), "done")
            con.print(Text(f"  👥 Helper {t.get('n') or ''}: {t.get('what') or ''} · {state}", style="magenta"))
            if t.get("report"):
                con.print(Text("     " + one_line(t["report"], 160), style="dim"))
        elif who == "ask":  # a question card: answer with its number (or type your own)
            try:
                card = json.loads(text)
            except ValueError:
                card = {"question": text, "options": []}
            if n_item != live_ask:  # answered, or an older one: just what was asked
                con.print(Text.assemble(("  ? Claude asked: ", "dim"), (card.get("question") or "", "dim")))
                continue
            con.print(Text.assemble(("  ? Claude is asking you: ", "bold cyan"), (card.get("question") or "", "bold")))
            more = list(card.get("details") or []) + [""] * 3
            for n, o in enumerate(card.get("options") or [], start=1):
                con.print(Text.assemble((f"    {n}  ", "bold cyan"), (o, "")) + (Text("  recommended", style="dim") if n == 1 else Text("")))
                if more[n - 1]:
                    con.print(Text("       " + more[n - 1], style="dim"))
            con.print(Text("    reply with its number, or type your own answer", style="dim"))
            con.print()
        elif who == "answer":  # its reply to one of his messages sent mid-run
            try:
                a = json.loads(text)
            except ValueError:
                a = {"reply": text}
            promise = a.get("kind") == "promise"
            con.print(Text.assemble((f"  ↳ {'promised' if promise else 'answered'} your {('#' + str(a['n'])) if a.get('n') else 'message'}: ",
                                     "bold magenta"), (a.get("reply") or "", "magenta")))
        else:
            con.print(f"  [dim]· {escape(text)}[/]")
    return True


def run_window(folder: Path, full: bool = False, chat: str | None = None, fresh: bool = False) -> tuple[str | None, Path]:
    """A window, following the jobs list beside it when it picks another chat. Returns (how it ended, last job).
    fresh: start on a new conversation in the project."""
    while True:
        result = full_window(folder) if full else follow_log(folder, fresh=fresh, chat=chat)
        fresh, chat = False, None
        if result and result.startswith("reload:"):
            folder_text, _, chat_id = result[len("reload:"):].partition("\t")
            reopen(Path(folder_text), chat_id or None)
        if result and result.startswith("switch:"):
            target = result[len("switch:"):]
            folder_text, _, chat = target.partition("\t")
            folder, chat = Path(folder_text), (chat or None)
            clear_window()
            con.rule(f"[bold cyan]{job_title(folder, chat)}[/]", style="cyan")
            continue
        if result and result.startswith("new:"):
            folder, fresh = Path(result[len("new:"):]), True
            clear_window()
            con.rule(f"[bold green]{folder.name} · new conversation[/]", style="green")
            continue
        return result, folder


def follow_log(folder: Path, fresh: bool = False, chat: str | None = None) -> str | None:
    """Watch a job live, with an input box pinned at the bottom (like Claude Code's): Enter sends
    (while it works: steers it, `!` first for urgent; once done: a follow-up), pasting never sends,
    Esc pauses the agent until you write, an empty Enter or Ctrl+C leaves (the job keeps going)."""
    log = log_file(folder)
    if not sys.stdin.isatty():  # piped: just print the log so far
        if not log.exists():
            sys.exit(f"No log for {folder.name} yet.")
        sys.stdout.write(images.render(log.read_text(errors="replace"), False))
        return
    RUNS.mkdir(parents=True, exist_ok=True)
    chat_views(fresh=True)  # the first time: make the chat records, and link this project's job to its chat
    first = read_job(folder) is None
    if first and not chat:
        con.print(f"[bold black on cyan] {folder.name} [/] [dim]no jobs here yet: type what it should do, then Enter "
                  "(/help for commands)[/]\n")
        log.write_text("")
    last = read_job(folder) or {}
    view = find_view(chat) if chat else None
    # "history": this window shows a chat other than the one its project's job is on (an earlier chat, or a Claude
    # app chat): its conversation is printed from the saved session, and a reply carries that chat on
    history = bool(view) and not fresh and (view["kind"] == "app" or view["chat"] != last.get("chat"))
    if not history:
        mark_seen(folder)
    else:
        mark_chat_seen(view["chat"]) if view["kind"] == "ai" else None
    opts = {k: last.get(k, DEFAULTS[k]) for k in ("model", "effort", "budget", "mode")}
    carry = {"on": (not first or history) and not fresh}  # /new (or "＋ new" in the list) makes the next message start fresh
    import threading
    from prompt_toolkit import PromptSession
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.patch_stdout import patch_stdout

    state = {"pos": 0, "busy": False, "stop": False, "note": "", "held": "", "title": "",
             "badge": ("", ""), "badge_at": 0.0, "history": history, "view": view, "fresh": fresh,
             "chat": (view["chat"] if history else (None if fresh else last.get("chat"))), "pictures": {}}

    def mine(job) -> bool:  # is the project's job on the chat this window shows?
        if not job or state["history"]:
            return False
        if not state["chat"]:  # a new conversation owns no job yet; a window from before chats owns the project's
            return not state.get("fresh")
        return job.get("chat") == state["chat"]
    state["busy"] = running(last) and mine(last)
    sidebar.cleanup(RUNS)
    size_now = log.stat().st_size if log.exists() else 0
    list_coming = (CONFIG.get("side_list", True) and os.environ.get("TERM_PROGRAM", "").lower() == "ghostty"
                   and not sidebar.list_alive(RUNS, os.getpid()))
    if list_coming:  # the list is about to take the left of this pane: write at the width that will be left
        cols = sidebar.cell_width()[0] or con.width
        con.width = max(40, cols - sidebar.WIDTH - 2)
    if fresh:  # a new conversation: don't replay the project's last log
        state["pos"] = size_now
        state["fresh"] = True
        state["note"] = "" if running(last) else f"new conversation in {folder.name}: type what it should do"
    elif history:  # an earlier chat: its whole conversation, from where it was saved
        state["pos"] = size_now
        state["shown"] = show_transcript(view)
        if not state["shown"]:
            con.print("[dim](nothing saved for this chat yet)[/]")
        found = chats.session_file(view.get("session"))
        state["file_stamp"] = found.stat().st_mtime if found else 0
        state["note"] = ""
    elif last.get("chat"):  # the project's chat: what came before its last job, then that job's log in full
        here = find_view(last["chat"])
        if here and here.get("session") and last.get("started"):
            if show_transcript(here, before=last["started"]):
                con.rule("[dim]last job[/]", style="dim")
    if list_coming:
        con.width = None  # back to following the pane's own width
    main_file, side_file = sidebar.files(RUNS, os.getpid())
    paired = sidebar.read(main_file)
    paired.update(current=str(folder), current_chat=state["chat"])
    sidebar.write(main_file, paired)
    state["seq"] = sidebar.read(side_file).get("seq", 0)
    draw = images.supported()

    def badge() -> tuple[str, str]:  # "◂ 2 waiting", read at most once a second
        if time.time() - state["badge_at"] > 1.0:
            state["badge"], state["badge_at"] = waiting_badge(folder, state["chat"]), time.time()
        return state["badge"]

    def pump():  # copy new log text above the input box
        while not state["stop"]:
            try:
                size = log.stat().st_size if log.exists() else 0
                if size < state["pos"]:  # a new job emptied the log
                    state["pos"] = 0
                if state["history"] and state["view"].get("session"):  # still going elsewhere (the Claude app)?
                    found = chats.session_file(state["view"]["session"])
                    stamp = found.stat().st_mtime if found else 0
                    if stamp and stamp != state.get("file_stamp"):
                        state["file_stamp"] = stamp
                        items, dropped = chats.transcript(state["view"]["session"], turns=30)
                        total = dropped + len(items)
                        fresh_items = items[len(items) - (total - state.get("shown", total)):] if total > state.get("shown", total) else []
                        state["shown"] = max(total, state.get("shown", 0))
                        if fresh_items:
                            print_items(fresh_items)
                running_job = read_job(folder)
                if size > state["pos"] and (state["history"] or (running(running_job) and not mine(running_job))):
                    state["pos"] = size  # the project's log belongs to another chat right now: not shown here
                if size > state["pos"]:
                    with open(log, "rb") as f:
                        f.seek(state["pos"])
                        chunk = f.read()
                    state["pos"] += len(chunk)
                    text = state["held"] + chunk.decode("utf-8", "replace")
                    cut = text.rfind("\x1b]7799;")
                    if cut >= 0 and "\x07" not in text[cut:]:  # a marker still being written: wait for the rest
                        text, state["held"] = text[:cut], text[cut:]
                    else:
                        state["held"] = ""
                    sys.stdout.write(images.render(text, draw))  # screenshots drawn inline in Ghostty
                    sys.stdout.flush()
                ask = sidebar.read(side_file)  # the jobs list beside this window asked for another job
                if ask.get("seq", 0) > state["seq"]:
                    state["seq"] = ask["seq"]
                    other = ask.get("open") != str(folder) or (ask.get("chat") or None) != state["chat"]
                    if ask.get("open") and (other or ask.get("new")) and session.app.is_running:
                        target = (NEW + ask["open"]) if ask.get("new") else (SWITCH + ask["open"] + "\t" + (ask.get("chat") or ""))
                        session.app.loop.call_soon_threadsafe(lambda: session.app.exit(result=target))
                if paired.get("current_chat") != state["chat"]:
                    paired.update(sidebar.read(main_file), current=str(folder), current_chat=state["chat"])
                    sidebar.write(main_file, paired)
                if code_changed() and not session.default_buffer.text and session.app.is_running:
                    session.app.loop.call_soon_threadsafe(lambda: session.app.exit(result=RELOAD))
                n = badge()[0]
                shown = find_view(state["chat"]) or {}
                name = shown.get("title") or shown.get("topic") or folder.name
                title = f"ai · {one_line(name, 40)}" + (f" · {n}" if n else "")
                if title != state["title"]:
                    state["title"] = title
                    set_tab_title(title)
                job_now = read_job(folder)
                busy = running(job_now) and mine(job_now)
                if busy != state["busy"]:
                    state["busy"] = busy
                    if session.app.is_running:
                        session.app.invalidate()
            except Exception:
                pass
            time.sleep(0.25)

    def leave_seen():
        if state["history"]:
            if state["view"]["kind"] == "ai":
                mark_chat_seen(state["view"]["chat"])
        else:
            mark_seen(folder)

    keys = KeyBindings()

    from prompt_toolkit.filters import Condition

    @keys.add("left", filter=Condition(lambda: not session.default_buffer.text))
    def _(event):  # ← on an empty line: every job, grouped (and back with ← or Esc)
        event.app.exit(result=SCREEN)

    @keys.add("c-b")
    def _(event):  # the jobs list as a Ghostty split on the left: on/off (in the background: it takes a moment)
        opening = not sidebar.list_alive(RUNS, os.getpid())
        state["note"] = "opening the chats list…" if opening else "closing the chats list…"

        def work():
            state["note"] = toggle_side_list(folder, main_file, side_file)
            if not state["note"]:  # it worked: windows from now on open with the list, or without it
                save_setting("side_list", opening)
            state["title"] = ""  # put the tab title back
            if session.app.is_running:
                session.app.invalidate()
        threading.Thread(target=work, daemon=True).start()

    @keys.add("c-j")
    @keys.add("escape", "enter")
    def _(event):  # a new line in the message: Shift+Enter (Ghostty sends it as Esc+Enter), Alt+Enter or Ctrl+J
        event.current_buffer.insert_text("\n")

    @keys.add("c-v")
    def _(event):  # paste a picture from the clipboard (a screenshot you copied); plain text pastes as text
        buf = event.current_buffer
        picture = images.paste_from_clipboard()
        if picture:
            n = len(state["pictures"]) + 1
            state["pictures"][n] = picture
            before = buf.document.char_before_cursor
            buf.insert_text(("" if not before or before.isspace() else " ") + f"[picture {n}] ")
            state["note"] = f"picture {n} attached: it goes with this message"
            try:
                sys.stdout.write(images.kitty(str(picture)) if images.supported() else "")
                sys.stdout.flush()
            except OSError:
                pass
            return
        text = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
        if text:
            buf.insert_text(text)
        else:
            state["note"] = "nothing on the clipboard to paste"

    @keys.add("escape")
    def _(event):  # Esc: pause the agent where it is
        if state["busy"]:
            say(folder, "!pause", quiet=True)
            state["note"] = "paused: type what it should do, then Enter"
        else:
            state["note"] = "nothing is running to pause"
        event.app.invalidate()

    def prompt():
        if state["busy"]:
            return HTML("<ansicyan><b>steer ›</b></ansicyan> ")
        if state["history"]:
            return HTML("<ansicyan><b>reply ›</b></ansicyan> ")
        if not carry["on"]:
            return HTML("<ansigreen><b>start ›</b></ansigreen> ")
        return HTML("<ansicyan><b>reply ›</b></ansicyan> " if read_job(folder) else "<ansicyan><b>start ›</b></ansicyan> ")

    status_file = log.with_suffix(".status")
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def read_status() -> dict:
        try:
            return json.loads(status_file.read_text())
        except (OSError, ValueError):
            return {}

    def activity() -> str:  # what the job is doing right now, written by agent.py
        st = read_status()
        if st.get("done") or not st.get("what"):
            return ""
        spin = frames[int(time.time() * 4) % len(frames)]
        what = html.escape(one_line(st["what"].rstrip("…"), 50))
        return f"<ansicyan>{spin} {what}… {ago(time.time() - st.get('since', time.time()))}</ansicyan>  "

    def billing_now() -> str:  # what the run shown (or the next message) is paid by
        pj = read_job(folder)
        if not state["history"] and pj and running(pj) and mine(pj):
            return pj.get("billing") or "credits"
        if not carry["on"]:  # the next message starts a new chat
            return opts.get("billing") or default_billing()
        v = state["view"] if state["history"] else None
        if v:
            return app_billing(v["session"]) if v["kind"] == "app" else chat_billing(chats.load(RUNS, v["chat"]))
        if carry["on"] and state["chat"]:
            return chat_billing(chats.load(RUNS, state["chat"]))
        return next_billing(folder, opts, bool(carry["on"]))

    def meters() -> tuple[str, str]:  # (plain, html) for the right of the bar: on plan or credits · model · context · cost
        plain, marked = cost_meters()
        if billing_now() == "plan":
            tag, tag_html = "● plan", '<style fg="#b49cff"><b>● plan</b></style>'
        else:
            tag, tag_html = "● credits", "<ansiyellow>● credits</ansiyellow>"
        return (tag + (" · " + plain if plain else "")), (tag_html + (" · " + marked if marked else ""))

    def cost_meters() -> tuple[str, str]:
        project_job = read_job(folder)
        if state["history"]:  # an earlier chat: its own figures, from its saved conversation
            facts = chats.session_facts(state["view"].get("session"))
            cost = state["view"].get("total_cost") if state["view"]["kind"] == "ai" else facts.get("cost")
            plain, marked = [], []
            if facts.get("model_name"):
                plain.append(facts["model_name"]); marked.append(html.escape(facts["model_name"]))
            if facts.get("context_pct") is not None:
                pct = facts["context_pct"]
                colour = "ansired" if pct >= 85 else ("ansiyellow" if pct >= 70 else "ansigreen")
                plain.append(f"context {pct:.0f}%"); marked.append(f"<{colour}>context {pct:.0f}%</{colour}>")
            elif facts.get("tokens"):
                plain.append(f"{facts['tokens'] // 1000}k context"); marked.append(f"{facts['tokens'] // 1000}k context")
            if cost:
                plain.append(f"{money(cost)} so far"); marked.append(f"<b>{money(cost)} so far</b>")
            elif state["view"]["kind"] == "app":  # on a plan no cost is recorded: what it would cost through the API
                est = chats.estimate_cost(state["view"].get("session"))
                if est:
                    text = f"≈ {money(est)} at API prices"
                    plain.append(text); marked.append(f"<b>{html.escape(text)}</b>")
            return " · ".join(plain), " · ".join(marked)
        if not state["chat"] or (project_job and project_job.get("chat") != state["chat"]) or \
                (project_job and not mine(project_job)):  # a new conversation, or another chat's: just the model
            name = chats.MODEL_NAMES.get(opts.get("model"), opts.get("model") or "")
            label = f"{name} {opts.get('effort') or ''}".strip()
            return label, html.escape(label)
        st = read_status()
        plain, marked = [], []
        if st.get("model"):
            plain.append(st["model"]); marked.append(html.escape(st["model"]))
        pct = st.get("context_pct")
        if pct is not None:
            colour = "ansired" if pct >= 85 else ("ansiyellow" if pct >= 70 else "ansigreen")
            plain.append(f"context {pct:.0f}%"); marked.append(f"<{colour}>context {pct:.0f}%</{colour}>")
        run, whole = st.get("run_cost"), st.get("total_cost")
        if run is not None and (project_job or {}).get("billing") == "plan":  # no credits: what it would have cost
            text = f"≈ {money(run) or '$0'} of plan use"
            plain.append(text); marked.append(f"<b>{html.escape(text)}</b>")
        elif run is not None:
            text = f"{money(run) or '$0'} run" + (f" · {money(whole)} total" if whole and whole > run + 1e-9 else "")
            plain.append(text); marked.append(f"<b>{html.escape(text)}</b>")
        elif whole and billing_now() != "plan":  # before this run's first reply: what the conversation has cost so far
            text = f"{money(whole)} so far"
            plain.append(text); marked.append(f"<b>{html.escape(text)}</b>")
        elif st.get("tokens"):
            text = f"{st['tokens'] / 1000:.1f}k tokens"
            plain.append(text); marked.append(text)
        return " · ".join(plain), " · ".join(marked)

    def right_aligned(left_plain: str, left_html: str) -> HTML:
        from prompt_toolkit.application.current import get_app
        right_plain, right_html = meters()
        width = get_app().output.get_size().columns - (len(badge()[0]) + 1 if badge()[0] else 0)
        gap = width - len(left_plain) - len(right_plain) - 2
        if not right_plain:
            return HTML(left_html)
        if gap < 2:  # too narrow to align: hints, then the meters
            return HTML(left_html + "  " + right_html)
        return HTML(left_html + " " * gap + right_html + " ")

    def toolbar():
        result = toolbar_body()
        plain, marked = badge()
        if not plain:
            return result
        from prompt_toolkit.formatted_text import merge_formatted_text
        return merge_formatted_text([HTML(f" {marked}"), result])()

    def toolbar_body():  # only what matters now; keys are in /help
        if state["note"]:
            return right_aligned(f" {state['note']}", f" <b>{html.escape(state['note'])}</b>")
        project_job = read_job(folder)
        if running(project_job) and (state["history"] or not mine(project_job)):
            other = find_view(project_job.get("chat")) or project_job
            text = f"{folder.name} is busy with {one_line(job_name(other), 40)}"
            return right_aligned(f" {text}", f" <ansiyellow>{html.escape(text)}</ansiyellow>")
        if state["busy"]:  # what it's doing now
            now = activity()
            now_plain = html.unescape(re.sub(r"<[^>]+>", "", now)) if now else "working  "
            return right_aligned(f" {now_plain}Esc pause", f" {now or html.escape(now_plain)}<b>Esc</b> pause")
        if read_job(folder) is None and not state["history"]:
            return right_aligned(f" {folder.name}: type what it should do", f" {html.escape(folder.name)}: type what it should do")
        return right_aligned("", "")

    from prompt_toolkit.history import InMemoryHistory
    sent = InMemoryHistory()  # ↑ brings back what you said in this chat, even after the window reopens
    try:
        said_view = state["view"] or find_view(state["chat"])
        said, _ = chats.transcript((said_view or {}).get("session"), 400) if said_view else ([], 0)
        for who, text in [x for x in said if x[0] == "you"][-50:]:
            sent.append_string(text)
    except Exception:
        pass
    session = PromptSession(key_bindings=keys, bottom_toolbar=toolbar, refresh_interval=0.25,
                            completer=slash_completer(), complete_while_typing=True, reserve_space_for_menu=14,
                            enable_history_search=False, history=sent)
    session.app.ttimeoutlen = 0.05  # Esc alone (pause) acts quickly; Esc+Enter (a new line) arrives as one burst
    session.app.timeoutlen = 0.25
    def open_list_by_default():  # the chats list opens with the window unless it was closed with Ctrl+B
        # A list restarting on new code keeps its heartbeat fresh for 3 s (it is back in about 1 s), so a list that is
        # already there is seen at once and no second one opens: no need to wait before looking.
        if state["stop"] or not CONFIG.get("side_list", True) or sidebar.list_alive(RUNS, os.getpid()):
            return
        if os.environ.get("TERM_PROGRAM", "").lower() != "ghostty":
            return
        note = toggle_side_list(folder, main_file, side_file)
        if note:
            state["note"] = note
        state["title"] = ""
        if session.app.is_running:
            session.app.invalidate()

    with patch_stdout(raw=True):
        threading.Thread(target=pump, daemon=True).start()
        threading.Thread(target=open_list_by_default, daemon=True).start()
        try:
            while True:
                text = session.prompt(prompt, default=state.pop("refill", "")).strip()
                state["note"] = ""
                if state["pictures"]:  # pictures pasted with Ctrl+V travel inside the message as their file
                    text = re.sub(r"\[picture (\d+)\]", lambda m: images.travel_marker(state["pictures"][int(m.group(1))])
                                  if int(m.group(1)) in state["pictures"] else m.group(0), text)
                    state["pictures"] = {}
                if text == SCREEN:
                    state["stop"] = True
                    leave_seen()
                    return "screen"
                if text == RELOAD:  # ai was updated: reopen on the new code
                    state["stop"] = True
                    leave_seen()
                    return "reload:" + str(folder) + "\t" + (state["chat"] or (state["view"] or {}).get("chat") or "")
                if text.startswith(SWITCH):  # chosen in the jobs list beside this window
                    state["stop"] = True
                    leave_seen()
                    return "switch:" + text[len(SWITCH):]
                if text.startswith(NEW):  # "＋ new" in the list: a fresh conversation in that project
                    state["stop"] = True
                    leave_seen()
                    return "new:" + text[len(NEW):]
                if not text:
                    break
                if text.lower() in ("/exit", "/quit"):
                    break
                if text.startswith("/") and not text.startswith("//"):
                    word = text[1:].split(" ", 1)[0].lower()
                    project_job = read_job(folder) or {}
                    other_chat = project_job.get("chat") and state["chat"] and project_job["chat"] != state["chat"]
                    if word in ("plan", "credits"):  # what this chat's next messages run on
                        if not carry["on"]:  # a new conversation (/new): its first message decides, the chat keeps it
                            opts["billing"] = word
                        elif state["history"] and state["view"]:
                            set_billing(state["view"], word)
                        elif state["chat"]:
                            set_billing({"kind": "ai", "chat": state["chat"]}, word)
                        else:
                            opts["billing"] = word
                        pj = read_job(folder)
                        which = "The new chat will run" if not carry["on"] else "This chat now runs"
                        con.print((f"[magenta]{which} on your Claude plan[/] [dim](its usage "
                                   "limits; no API credits)[/]" if word == "plan" else
                                   f"[yellow]{which} on your API credits[/]")
                                  + (" [dim]from the next message; the running job keeps what it started on.[/]"
                                     if running(pj) and mine(pj) else ""))
                        continue
                    if word in ("cap", "budget") and billing_now() == "plan":
                        con.print("[dim]This chat runs on your Claude plan, which has no dollar cap (its own usage "
                                  "limits apply). The cap is used when it runs on credits.[/]")
                    if word in ("stop", "undo", "redo", "report") and (state["history"] or other_chat):
                        con.print(f"[yellow]/{word} acts on {folder.name}'s last job, which belongs to another chat. "
                                  "Open that chat first (← or the list).[/]")
                        continue
                    if word != "compact":  # /compact [what to keep] goes to Claude, like a message
                        window_command(folder, text, opts, carry)
                        continue
                    if running(read_job(folder)):
                        con.print("[yellow]A job is running here: /compact once it has finished.[/]")
                        continue
                    if not carry["on"] and not state["history"]:
                        con.print("[yellow]Nothing to compact: this is a new conversation.[/]")
                        continue
                job = read_job(folder)
                if running(job) and not mine(job):
                    busy_view = find_view(job.get("chat")) or {}
                    con.print(f"[yellow]{folder.name} has another chat working in this window: "
                              f"{one_line(job_name(busy_view or job), 40)}. To run this beside it, start it from the ai "
                              f"window or with  ai {slug(folder)} \"your message\"[/]")
                    continue
                if running(job):
                    urgent = text.startswith("!")
                    say(folder, text.lstrip("!").strip() or text, quiet=True, urgent=urgent)
                else:
                    try:
                        if state["history"] and carry["on"]:  # carry on the chat shown (a Claude app one as a copy)
                            v = state["view"]
                            if v["kind"] == "app":
                                tokens, dollars = chats.copy_cost(v["session"], opts["model"])
                                if app_billing(v["session"]) == "credits" and dollars >= chats.COPY_WARN_DOLLARS \
                                        and state.get("cost_ok") != text:
                                    state["cost_ok"] = text  # the same message sent again goes ahead
                                    con.print(f"[yellow]This copies a {tokens // 1000}k-token Claude app chat: about "
                                              f"{money(dollars)} on your API credits for the first message.[/] "
                                              "[dim]Enter again to go ahead, or change the message.[/]")
                                    state["refill"] = text  # back in the box, ready to send again
                                    continue
                                start(folder, text, True, dict(opts), foreground=False, fork_from=v["session"])
                            else:
                                start(folder, text, True, dict(opts), foreground=False, chat=v["chat"])
                        else:
                            start(folder, text, carry["on"], dict(opts), foreground=False,
                                  chat=state["chat"] if carry["on"] else None)
                        opts.pop("billing", None)  # a /plan for a new chat is kept by that chat now
                    except SystemExit as exc:
                        con.print(f"[red]{exc}[/]")
                        state["refill"] = text  # what you typed goes back in the box
                        continue
                    carry["on"] = True
                    state["history"], state["view"] = False, None
                    state["chat"] = (read_job(folder) or {}).get("chat")
                    _VIEWS["at"] = 0.0
                    state["pos"], state["busy"], state["note"] = 0, True, ""
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            state["stop"] = True
            leave_seen()
    con.print("[dim](stopped watching; the job keeps going)[/]")


SLASH_COMMANDS = [  # (command, what it does): the menu that pops up when you type "/"
    ("/effort", "how hard it thinks: low · medium · high · xhigh · max"),
    ("/model", "opus · sonnet · haiku, or a model id"),
    ("/quick", "Sonnet, default effort: cheaper"),
    ("/cap", "spending cap for the next run in dollars (0 = none)"),
    ("/plan", "this chat runs on your Claude plan (Claude app chats do by default)"),
    ("/credits", "this chat runs on your API credits"),
    ("/readonly", "next run only reads and answers"),
    ("/device", "next run may edit, build and use the phone"),
    ("/new", "next message starts fresh (forgets the conversation)"),
    ("/compact", "shrink this chat: the earlier part is summarised (/compact keep the release steps)"),
    ("/report", "open the last job's page"),
    ("/undo", "put the files back as before the last job (/undo steps, /undo 3: before a step)"),
    ("/search", "find any past job across projects: /search glass rim"),
    ("/redo", "reverse the undo"),
    ("/stop", "stop the running job"),
    ("/help", "list the commands"),
    ("/exit", "close this window (the job keeps going)"),
]
CHAT_ONLY = {"/effort", "/model", "/quick", "/cap", "/plan", "/credits", "/readonly", "/device", "/new", "/help", "/exit"}
SLASH_ARGS = {
    "/effort": [("low", "fastest"), ("medium", ""), ("high", "the default"), ("xhigh", ""), ("max", "deepest thinking")],
    "/model": [(f, f"{chats.MODEL_NAMES.get(MODEL_ALIASES[f], MODEL_ALIASES[f])}: {why}") for f, why in
               (("opus", "the strongest"), ("sonnet", "fast, cheaper"), ("haiku", "cheapest"), ("fable", "the most capable"))],
    "/cap": [("5", "dollars"), ("10", "dollars"), ("25", "dollars"), ("50", "dollars"), ("0", "no cap")],
}


_EMOJI: list = []


def emoji_completions(text: str):
    """:shortcode emoji in the box, as in the Claude app: ":rofl" offers 🤣 (Tab or ↓ picks it, Enter keeps it).
    Names as Slack and GitHub use them, from web/emoji.json (shared with the window)."""
    from prompt_toolkit.completion import Completion
    m = re.search(r"(?:^|[\s(]):([a-z0-9_+\-]{2,}):?$", text, re.IGNORECASE)
    if not m:
        return
    if not _EMOJI:
        try:
            _EMOJI.extend(json.loads((HERE / "web" / "emoji.json").read_text())["e"])
        except (OSError, ValueError, KeyError):
            return
    q, typed = m.group(1).lower(), len(m.group(0)) - (1 if m.group(0)[0] in " \t\n(" else 0)
    scored = []
    for i, (glyph, names, words) in enumerate(_EMOJI):
        best = 9
        for n in names.split():
            best = min(best, 0 if n == q else 1 if n.startswith(q) else 2 if any(w.startswith(q) for w in re.split(r"[_-]", n))
                       else 3 if q in n else 9)
        if best > 3 and len(q) > 2 and any(w.startswith(q) for w in words.split()):
            best = 4
        if best < 9:
            scored.append((best, i, glyph, names.split()[0]))
    for _, _, glyph, name in sorted(scored)[:8]:
        yield Completion(glyph, start_position=-typed, display=f"{glyph}  :{name}:")


def slash_completer(chat: bool = False):
    """The pop-up menu for "/" commands (and their choices), like Claude Code's."""
    from prompt_toolkit.completion import Completer, Completion

    commands = [(c, d) for c, d in SLASH_COMMANDS if not chat or c in CHAT_ONLY]

    class Slash(Completer):
        def get_completions(self, document, complete_event):
            text = document.text_before_cursor
            if not text.startswith("/"):
                yield from emoji_completions(text)
                return
            if " " not in text:
                for cmd, what in commands:
                    if cmd.startswith(text.lower()):
                        yield Completion(cmd, start_position=-len(text), display_meta=what)
                return
            word, arg = text.split(" ", 1)
            for choice, what in SLASH_ARGS.get(word.lower(), []):
                if choice.startswith(arg.lower()):
                    yield Completion(choice, start_position=-len(arg), display_meta=what)

    return Slash()


DRAWER_WIDTH = 30          # the optional jobs list down the left of the full-screen window (Ctrl+B)
DRAWER_MIN_COLUMNS = 120   # narrower than this, the log needs the room: the list hides


def save_setting(key: str, value) -> None:
    """Remember a choice in config.json (like the jobs list being on)."""
    safefile.update_json(settings.CONFIG_FILE, lambda d: d.__setitem__(key, value))
    CONFIG[key] = value


def full_window(folder: Path) -> str | None:
    """ai <project> --full: the same window in full screen, with the bar and input pinned at the bottom
    and the log scrolling in its own pane (mouse wheel, PageUp/PageDown, End for the newest).
    Screenshots show as a line here (/shot opens the latest); the normal window draws them inline."""
    import io
    from prompt_toolkit import Application
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.formatted_text import ANSI, HTML
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
    from prompt_toolkit.layout.menus import CompletionsMenu
    from prompt_toolkit.layout.containers import Float, FloatContainer
    from prompt_toolkit.mouse_events import MouseEventType

    global con
    log = log_file(folder)
    RUNS.mkdir(parents=True, exist_ok=True)
    last = read_job(folder) or {}
    opts = {k: last.get(k, DEFAULTS[k]) for k in ("model", "effort", "budget", "mode")}
    carry = {"on": read_job(folder) is not None}
    state = {"pos": 0, "text": "", "shots": [], "offset": 0, "held": "", "drawer": bool(CONFIG.get("drawer")),
             "badge": ("", ""), "badge_at": 0.0, "title": ""}
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    mark_seen(folder)

    def badge() -> tuple[str, str]:
        if time.time() - state["badge_at"] > 1.0:
            state["badge"], state["badge_at"] = waiting_badge(folder), time.time()
            title = f"ai · {folder.name}" + (f" · {state['badge'][0]}" if state["badge"][0] else "")
            if title != state["title"]:
                state["title"] = title
                app.output.write_raw(f"\x1b]2;{title}\x07")
        return state["badge"]

    def refresh_log():
        size = log.stat().st_size if log.exists() else 0
        if size < state["pos"]:
            state.update(pos=0, text="")
        if size > state["pos"]:
            with open(log, "rb") as f:
                f.seek(state["pos"])
                chunk = f.read()
            state["pos"] += len(chunk)
            text = state["held"] + chunk.decode("utf-8", "replace")
            cut = text.rfind("\x1b]7799;")
            if cut >= 0 and "\x07" not in text[cut:]:
                text, state["held"] = text[:cut], text[cut:]
            else:
                state["held"] = ""

            def shot(m):
                state["shots"].append(m.group(1))
                return f"      \x1b[35m🖼  screenshot: {Path(m.group(1)).name}   (/shot opens the latest)\x1b[0m\n"
            state["text"] = (state["text"] + images.MARKER_RE.sub(shot, text))[-400_000:]

    def note(text: str):  # output of commands, shown at the end of the log pane
        state["text"] += "\n" + "".join(f"  \x1b[33m{line}\x1b[0m\n" for line in text.strip().splitlines())
        state["offset"] = 0

    def log_view():
        refresh_log()
        lines = state["text"].split("\n")
        rows = max(5, app.output.get_size().rows - 3)
        end = max(0, len(lines) - state["offset"])
        return ANSI("\n".join(lines[max(0, end - rows):end]))

    def scroll(n):
        lines = state["text"].count("\n")
        state["offset"] = max(0, min(lines - 3, state["offset"] + n))

    def on_mouse(event):
        if event.event_type == MouseEventType.SCROLL_UP:
            scroll(3)
        elif event.event_type == MouseEventType.SCROLL_DOWN:
            scroll(-3)
        else:
            return NotImplemented

    log_control = FormattedTextControl(log_view)
    log_control.mouse_handler = on_mouse

    def bar():
        st = job_status(folder)
        busy = running(read_job(folder))
        left = ""
        if busy and st.get("what") and not st.get("done"):
            spin = frames[int(time.time() * 4) % len(frames)]
            left = f"<ansicyan>{spin} {html.escape(one_line(st['what'].rstrip('…'), 50))}… " \
                   f"{ago(time.time() - st.get('since', time.time()))}</ansicyan>  "
        hint = ("Enter after step · !text now · Esc pause" if busy else
                ("type + Enter follow-up" if read_job(folder) else "type + Enter to start"))
        scrolled = f"  <ansiyellow>↑ {state['offset']} lines up (End: newest)</ansiyellow>" if state["offset"] else ""
        bits = []
        if st.get("model"):
            bits.append(html.escape(st["model"]))
        if st.get("context_pct") is not None:
            pct = st["context_pct"]
            colour = "ansired" if pct >= 85 else ("ansiyellow" if pct >= 70 else "ansigreen")
            bits.append(f"<{colour}>context {pct:.0f}%</{colour}>")
        if st.get("run_cost") is not None:
            bits.append(f"<b>≈ {money(st['run_cost']) or '$0'} plan use</b>" if st.get("plan")
                        else f"<b>{money(st['run_cost']) or '$0'} run</b>")
        waiting_html = (badge()[1] + "  ") if badge()[0] else ""
        return HTML(f" {waiting_html}<b>{html.escape(folder.name)}</b>  {left}{hint} · ← chats · ^B list · /help · "
                    f"Ctrl+C close{scrolled}   " + " · ".join(bits))

    def handle(text: str):
        global con
        text = text.strip()
        if not text:
            app.exit()
            return
        if text.lower() in ("/exit", "/quit"):
            app.exit()
            return
        if text.lower() == "/shot":
            if state["shots"]:
                subprocess.run(["open", state["shots"][-1]])
                note(f"Opened {Path(state['shots'][-1]).name} in Preview.")
            else:
                note("No screenshot in this log yet.")
            return
        captured = io.StringIO()
        real, con = con, Console(file=captured, force_terminal=False, width=100, highlight=False)
        try:
            if text.startswith("/") and not text.startswith("//"):
                window_command(folder, text, opts, carry)
            elif running(read_job(folder)):
                say(folder, text.lstrip("!").strip() or text, quiet=True, urgent=text.startswith("!"))
                note(("⚡ sent as urgent: " if text.startswith("!") else "📨 sent: ") + one_line(text, 100))
            else:
                start(folder, text, carry["on"], dict(opts), foreground=False)
                opts.pop("billing", None)  # /plan or /credits went to that chat, which keeps it
                carry["on"] = True
                state.update(pos=0, text="", offset=0)
        except SystemExit as exc:
            note(str(exc))
        finally:
            con = real
        if captured.getvalue().strip():
            note(captured.getvalue())

    input_buffer = Buffer(completer=slash_completer(), complete_while_typing=True, multiline=False,
                          accept_handler=lambda buf: (handle(buf.text), False)[1])
    keys = KeyBindings()

    @keys.add("escape", eager=True)
    def _(event):
        if running(read_job(folder)):
            say(folder, "!pause", quiet=True)
            note("⏸ pausing: type what it should do, then Enter")

    @keys.add("pageup")
    def _(event):
        scroll(max(5, app.output.get_size().rows - 6))

    @keys.add("pagedown")
    def _(event):
        scroll(-max(5, app.output.get_size().rows - 6))

    @keys.add("end")
    def _(event):
        state["offset"] = 0

    @keys.add("c-c")
    def _(event):
        event.app.exit()

    from prompt_toolkit.filters import Condition
    from prompt_toolkit.layout import ConditionalContainer, VSplit

    @keys.add("left", filter=Condition(lambda: not input_buffer.text))
    def _(event):  # ← on an empty line: every job, grouped
        event.app.exit(result="screen")

    @keys.add("c-b")
    def _(event):  # the jobs list down the left side: on/off, remembered
        state["drawer"] = not state["drawer"]
        save_setting("drawer", state["drawer"])
        if state["drawer"] and app.output.get_size().columns < DRAWER_MIN_COLUMNS:
            note(f"The jobs list needs a window at least {DRAWER_MIN_COLUMNS} columns wide; it shows when you widen it.")

    def drawer_lines():
        return job_list_lines(folder, DRAWER_WIDTH - 1)

    prompt_line = Window(BufferControl(input_buffer), height=1, get_line_prefix=lambda n, w: [
        ("ansicyan bold", ("steer › " if running(read_job(folder)) else ("reply › " if read_job(folder) else "start › ")))])
    main_pane = HSplit([Window(log_control, wrap_lines=False), Window(height=1, char="─", style="ansibrightblack"),
                        prompt_line, Window(FormattedTextControl(bar), height=1, style="reverse")])
    show_drawer = Condition(lambda: state["drawer"] and app.output.get_size().columns >= DRAWER_MIN_COLUMNS)
    body = VSplit([ConditionalContainer(VSplit([Window(FormattedTextControl(drawer_lines), width=DRAWER_WIDTH - 1),
                                               Window(width=1, char="│", style="ansibrightblack")]), filter=show_drawer),
                   main_pane])
    layout = Layout(FloatContainer(body, floats=[Float(xcursor=True, ycursor=True,
                                                       content=CompletionsMenu(max_height=14, scroll_offset=1))]),
                    focused_element=prompt_line)
    app = Application(layout=layout, key_bindings=keys, full_screen=True, mouse_support=True, refresh_interval=0.3)
    result = app.run()
    mark_seen(folder)
    if result == "screen":
        return "screen"
    con.print(f"[dim](closed {folder.name}'s full-screen window; the job keeps going)[/]")


def window_command(folder: Path, line: str, opts: dict, carry: dict) -> None:
    """Slash commands in the one window: the chat ones, plus /report, /undo, /redo, /stop, /help."""
    word = line[1:].split(" ", 1)[0].lower()
    try:
        if word == "report":
            return open_report(folder)
        if word == "search":  # /search glass rim
            return search_jobs(line.strip()[len("/search"):].strip())
        if word == "undo" and " " in line.strip():  # /undo steps · /undo 3
            return undo_steps(folder, line.strip().split(" ", 1)[1].strip())
        if word in ("undo", "redo"):
            return (undo_job if word == "undo" else redo_job)(folder)
        if word == "stop":
            return stop(folder)
        if word in ("help", "?"):
            con.print("  [dim]/effort low…max · /model opus|sonnet|haiku · /quick · /cap 25 · /plan · /credits · /readonly · /device · "
                      "/new (fresh start) · /compact (shrink the chat) · /report · /undo · /redo · /stop · !text = urgent · Esc = pause · "
                      "← = all chats · Ctrl+B = chats list · empty Enter = close the window[/]")
            return
        carry["on"] = chat_command(line, opts, carry["on"])
    except SystemExit as exc:
        con.print(f"  [yellow]{exc}[/]")


def stop_passer(child: subprocess.Popen):
    """ai stop's Ctrl+C for a background job: the agent finishes its current step and exits. `ai stop` signals the
    job's whole process group, so an agent in that group already has it: passing it on as well gave the agent a
    second Ctrl+C mid-shutdown, which could leave it hanging until the 5-second kill (review, 2026-11-07)."""
    def pass_stop(signum, frame):
        try:
            if os.getpgid(child.pid) == os.getpgrp():
                return  # it got this one with us
        except OSError:
            return  # already gone
        child.send_signal(signal.SIGINT)
    return pass_stop


def stop(folder: Path, his: bool = True) -> None:
    """Stop the job running in this lane. his (every Stop he makes: the web page, the old phone page, the project page,
    `ai stop`, /stop, the list's s): the chat's own wake-ups go too, with a note (wakeups.stopped), so ai never starts
    it again for one. ai's own stops (an edit of his last message, a move to ai cloud) pass his=False."""
    job = read_job(folder)
    if not running(job):
        if his and stop_beside((job or {}).get("chat")):
            return  # only the teammate's review of the last turn was running: stopped, nothing goes to the lead
        sys.exit(f"Nothing running in {folder.name}.")
    job["stopping"] = True  # so the list doesn't take it for a crash in the moment between it dying and this writing
    if his:  # his Stop, told from ai's own and from a signal (remote.wake_own drops wake-ups only for his): written
        job["stopped_by"] = "him"  # now, so run_job's own ending (it reads the job again) keeps it
    write_job(folder, job)
    kill = os.killpg if os.getpgid(job["pid"]) == job["pid"] else os.kill
    kill(job["pid"], signal.SIGINT)
    for _ in range(50):
        if not alive(job["pid"]):
            break
        time.sleep(0.1)
    else:
        try:
            kill(job["pid"], signal.SIGTERM)
        except OSError:  # gone meanwhile, or a member of its group can't be signalled: it is ending by itself
            pass
    if his:
        stop_beside(job.get("chat"))
    fresh = read_job(folder) or job  # the job may have written its own ending (answer, cost, report) as it stopped
    fresh.pop("stopping", None)
    if his:
        fresh["stopped_by"] = "him"
    if fresh.get("status") == "running":
        fresh.update(status="stopped", ended=time.time())
    write_job(folder, fresh)
    with chats.locked(RUNS):  # killed before run_job wrote its ending: the chat still gets its conversation
        link_session(folder, fresh)
    fresh = read_job(folder) or fresh
    if fresh.get("workdir") and Path(fresh["workdir"]).is_dir():  # stopped in a copy before it merged (copies.py)
        merge_copy(folder, Path(fresh["workdir"]), fresh)
    if his and fresh.get("chat"):
        try:
            import wakeups
            if wakeups.stopped(RUNS, fresh["chat"]):
                _views_changed()
            import phonequeue  # nor started again when the device it wanted is free: he stopped it
            phonequeue.want_drop(RUNS, fresh["chat"])
        except Exception as exc:  # noqa: BLE001  (the stop itself is done)
            print(f"dropping the stopped chat's wake-ups failed: {exc}", file=sys.stderr)
    con.print(f"Stopped {folder.name}.")


# ---------- running a job ----------

def phone_connected() -> bool:
    """Whether adb has the phone. A phone reached over the network (an address like 100.64.0.10:5555) drops off adb
    whenever the adb server restarts and doesn't come back by itself: on 2026-10-30 adb restarted at 20:08 and every
    job after was told the phone was off while it sat on the desk. So if it isn't listed, ai connects it once first."""
    def listed() -> bool:
        try:
            out = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return False
        return any(line.startswith(PHONE) and line.endswith("device") for line in out.splitlines())
    if listed():
        return True
    if re.fullmatch(r"[\w.-]+:\d+", str(PHONE or "")):  # a network address: try to connect it, then look again
        try:
            subprocess.run(["adb", "connect", PHONE], capture_output=True, text=True, timeout=3)  # an awake phone answers in under a second
        except (OSError, subprocess.TimeoutExpired):
            return False
        return listed()
    return False


def pull_first(folder: Path, timeout: float = 15) -> str:
    """Bring a git project up to date from GitHub before a job, when that's safe (Rohit, 2026-11-13: ai cloud pushes
    its work to GitHub and the Mac must pick it up, and the other way round). Only a fast-forward: nothing happens
    when the project has uncommitted changes, commits not on GitHub yet, no upstream, or no network (offline, slow:
    gives up after `timeout`). Setting "pull_before_job": false turns it off. Returns a line to show, or ""."""
    if CONFIG.get("pull_before_job") is False or not (folder / ".git").exists():
        return ""
    # another chat working in this folder itself (not in a copy of its own): its files never change under it, and its
    # undo snapshot stays true (review, 2026-11-14)
    for lane in lanes(folder):
        other = read_job(lane)
        if running(other) and Path(other.get("workdir") or folder) == Path(folder):
            return ""
    quiet = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}  # never a password prompt
    git = lambda *a, t=10: subprocess.run(["git", "-C", str(folder), *a], capture_output=True, text=True, timeout=t,
                                          stdin=subprocess.DEVNULL, env=quiet)
    try:
        # his own work in progress: never touched (files git doesn't track, like .claude/, don't count; a pull that
        # would overwrite one fails by itself below)
        if git("status", "--porcelain", "--untracked-files=no").stdout.strip():
            return ""
        if git("rev-parse", "--abbrev-ref", "@{u}").returncode != 0:
            return ""  # no upstream
        if git("fetch", "-q", t=timeout).returncode != 0:
            return ""
        behind = git("rev-list", "--count", "HEAD..@{u}").stdout.strip()
        ahead = git("rev-list", "--count", "@{u}..HEAD").stdout.strip()
        if behind in ("", "0") or ahead not in ("", "0"):
            return ""  # up to date, or commits of its own not pushed: left as it is
        # a file the commits add that is already here untracked or ignored (local.properties, a keystore, notes): git
        # overwrites an ignored one without a word and undo can't bring it back (review, 2026-11-14, seen in a probe)
        added = git("diff", "--name-only", "--no-renames", "--diff-filter=A", "HEAD", "@{u}").stdout.splitlines()
        here = [name for name in added if name.strip() and ((folder / name).exists() or (folder / name).is_symlink())]
        if here:
            return (f"⟳ didn't take in {behind} new commit{'' if behind == '1' else 's'} from GitHub: they add "
                    f"{', '.join(here[:3])}{' …' if len(here) > 3 else ''}, already here and not in git (yours is kept)")
        if git("merge", "-q", "--ff-only", "@{u}").returncode != 0:
            return ""
        n = int(behind)
        return f"⟳ took in {n} new commit{'' if n == 1 else 's'} from GitHub first (pushed from ai cloud or another place)"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return ""


def start(folder: Path, task: str, follow_up: bool, opts: dict, foreground: bool, in_chat: bool = False,
          chat: str | None = None, fork_from: str | None = None, billing: str | None = None,
          rewind: dict | None = None, team: bool | None = None, team_round: int = 0, plan: bool = False,
          internal: bool = False, background: bool = False, both: str = "", workers_pick: dict | None = None,
          second_done: bool = False, mate_pick: dict | None = None) -> dict:
    """Start a job. Fresh: a new chat. follow_up: carry on `chat` (default: the project's current chat).
    second_done: Team's second opinion already ran in this reply chain (ai's own follow-ups carry it; his message never).
    mate_pick: {"engine", "model", "effort"}: a new chat's teammate, kept before its job starts (a plan-limit hand-over's
    reviewer: webapp.limit_takeover), for that chat only.
    fork_from: carry on that saved conversation (a Claude app chat) as a copy, in a new chat.
    billing: "plan" or "credits"; None keeps the chat's own choice (a copy of a Claude app chat is on the plan,
    any other new chat on default_billing(): the plan unless config says credits)."""
    if not folder.is_dir():
        sys.exit(f"{folder} no longer exists, so a job can't run there.")
    his_follow_up = follow_up and not internal and not background  # (follow_up can turn False below: a fresh conversation)
    for lane in lanes(folder):  # (the list may not have been built since the Mac restarted: link their conversations)
        old = read_job(lane)
        if dead_job(old):
            with chats.locked(RUNS):
                settle_dead_job(old)
    job = read_job(folder)
    one_job = follow_up and not fork_from  # checked again where the lane is taken (two starts at once: the review)
    if follow_up and not fork_from:  # the chat being carried on: never two jobs on one conversation
        same = chat or (job or {}).get("chat")
        busy_lane = running_lane_of_chat(folder, same)
        if busy_lane is not None:
            sys.exit(f"That chat is still working. Steer it, or stop it first: ai stop {run_key(busy_lane)}")
    resume_id, fork, keep = None, False, False  # keep: the job goes in an existing chat
    carried_from = None  # a conversation the servers reject: the fresh one is given it as text (session_broken)
    if fork_from:
        if not chats.session_file(fork_from):
            sys.exit("That Claude app chat's saved conversation can't be found any more, so it can't be carried on.")
        source = find_view("app-" + fork_from) or {}
        name = source.get("title") or (source.get("topic") if source.get("named") or
                                        chats.app_meta(RUNS).get(fork_from, {}).get("topic") else "")
        record = chats.new(RUNS, folder, task, origin=f"copy of Claude app chat {fork_from}")
        chats.update(RUNS, record["id"], topic=name or "")
        chat, resume_id, fork, follow_up, keep = record["id"], fork_from, True, True, True
    elif follow_up and rewind is not None and chats.load(RUNS, chat):
        # an edited message (webapp.edit_latest): the chat's conversation up to just before it ("at", a transcript
        # entry), or, when it was the chat's first message, a fresh conversation in the same chat
        chat, keep = chat, True
        resume_id = rewind.get("session") if rewind.get("at") else None
        follow_up = bool(resume_id)
    elif follow_up:
        record = chats.load(RUNS, chat) if chat else (chats.load(RUNS, (job or {}).get("chat")) or chats.latest_for(RUNS, folder))
        if record is None and has_session(folder):  # from before chats: give the project's conversation a record
            last_id = json.loads(SESSIONS.read_text()).get(str(folder))
            record = chats.new(RUNS, folder, (job or {}).get("task") or task)
            chats.update(RUNS, record["id"], session=last_id)
            record["session"] = last_id
        if record and is_not_sure(folder) and not is_not_sure(record.get("folder")) and Path(record["folder"]).is_dir():
            folder = Path(record["folder"])  # a Not sure chat that has moved: it carries on in its project
        if record and record.get("session") and record.get("session_broken"):
            chat, keep, follow_up, carried_from = record["id"], True, False, record["session"]
            con.print("[dim](this chat's conversation was rejected by the AI's servers (a broken picture is in it), so "
                      "this message starts a fresh one that carries it over)[/]")
        elif record and record.get("session") and chats.session_file(record["session"]):
            chat, resume_id, keep = record["id"], record["session"], True
        elif record:  # never carry on the project's last conversation instead: it may be another chat's
            chat, keep = record["id"], True
            con.print("[dim](this chat's saved conversation isn't there any more, so this starts a fresh one in it)[/]")
            follow_up = False
        else:
            con.print(f"[dim](no earlier job in {folder.name}, so this one starts fresh)[/]")
            follow_up = False
    made_now = fork or not keep  # a chat made for this message (removed again if the message can't run)
    was_archived = bool((chats.load(RUNS, chat) or {}).get("archived")) if keep and not fork else False
    if not keep:
        chat = chats.new(RUNS, folder, task)["id"]
    chats.update(RUNS, chat, archived=False)  # carried on: back on the lists

    if follow_up and resume_id and task.strip() in ("1", "2", "3"):  # a question card's answer by its number
        options = chats.pending_ask(resume_id)
        pick = options[int(task.strip()) - 1] if len(options) >= int(task.strip()) else ""
        if pick and not pick.endswith(("…", "...")):  # an answer that wants your own words stays a plain number
            task = pick
    # Chat changes this message makes (a held review taken, planning begun or ended) wait until its job is written:
    # a start refused below (an expired sign-in, every lane busy) must not lose them (review, 2026-11-07)
    consume: dict = {}
    # Team mode: a review that asked for changes while his question card was open waited for his reply (run_job);
    # it goes to the lead now, ahead of what he wrote, so the lead weighs both (an "@..." question or a /command
    # leaves it for the next message; Team turned off drops it; ai's own follow-ups never take it)
    his_text = "" if internal else task  # what he wrote, before any note goes in front (his_words)
    held = (chats.load(RUNS, chat) or {}).get("team_pending") if follow_up and keep and not internal else None
    if isinstance(held, dict) and held.get("note"):
        if not (chats.load(RUNS, chat) or {}).get("team"):
            chats.update(RUNS, chat, team_pending=None)
        elif not task.lstrip().startswith(("@", "/")):
            task = held["note"] + "\n\n" + task
            # his reply starts the rounds afresh: the limit stops the two engines going back and forth without him,
            # and here he is in the loop (2026-11-07: three of his decisions used up all three rounds, so the fix
            # after the last one went unreviewed)
            consume["team_pending"] = None
    # Plan first (team.PLAN_START): chosen for this message, or carrying on a chat still planning (its rounds, or his
    # answer to a question the lead asked while planning). Read only until the final plan's answer, so nothing is built
    # before he says so.
    planning = (chats.load(RUNS, chat) or {}).get("plan_state") if follow_up and keep else None
    if isinstance(planning, dict) and not (chats.load(RUNS, chat) or {}).get("team"):
        chats.update(RUNS, chat, plan_state=None)  # Team turned off: no teammate to plan with, so the planning ends
        planning = None
    plan_round, plan_final, together = 0, False, ""
    if both == "together":  # Plan together's last step: the lead merges the two plans into the joint plan card
        plan, plan_round, plan_final = True, 1, True
        consume["plan_state"] = {"round": 1, "final": True}
    elif plan:
        # 🧭 Plan together (team.TOGETHER_START, since 2026-11-09 in place of Plan first): both engines plan it on their
        # own at the same time; run_job then has the teammate judge the lead's plan, and the lead merges the two
        import team as team_mod
        consume["plan_state"] = {"round": 0, "final": False}
        lead_engine = chats.engine_of(opts.get("model")) or "claude"
        task = team_mod.TOGETHER_START.format(owner=NAME, partner=team_mod.NAMES[team_mod.mate_engine(RUNS, chat, lead_engine)]) + "\n\n" + task
        together = "own"
    elif isinstance(planning, dict) and planning.get("awaiting"):
        # his answer to a card asked while planning: "Build it" / "Go ahead" builds, and so does the final plan's first
        # answer; anything else plans on, still read only (2026-11-07: a planning turn asked "Go ahead with the plan?"
        # itself, and its "Go ahead" would have planned on). A plain "Yes, ..." to a question mid-plan plans on.
        options = chats.pending_ask(resume_id) if resume_id else []
        first = bool(options) and " ".join(task.split()).lower() == " ".join(str(options[0]).split()).lower()
        words = re.match(r"^\s*(build it|go ahead|start building|yes,? build)\b", task, re.I)
        final = planning.get("final", True)
        if words or (first and final):
            consume["plan_state"] = None
            opts = {**opts, "mode": DEFAULTS["mode"]}  # building: never the planning's read-only (review, P1)
        elif re.match(r"^\s*plan another round\b", task, re.I):
            # the joint plan card's "Plan another round": the lead revises with his picks, the teammate critiques it
            # (up to "plan_rounds" times, fewer once it agrees), then a new joint plan card (plan_turn, team.plan_note)
            plan, plan_round, plan_final = True, 0, False
            consume["plan_state"] = {"round": plan_round, "final": False}
        else:
            plan, plan_round, plan_final = True, int(planning.get("round") or 0), bool(final)
    elif isinstance(planning, dict):
        plan, plan_round, plan_final = True, int(planning.get("round") or 0), bool(planning.get("final"))
    elif opts.get("mode") in ("read only", "read-only") and (read_job(folder) or {}).get("plan") and not plan:
        opts = {**opts, "mode": DEFAULTS["mode"]}  # carried on from a planning job that has ended: build normally
    if plan:
        opts = {**opts, "mode": "read only"}
        if isinstance(planning, dict) and not task.startswith("(From ") and not task.lstrip().startswith(("@", "/")):
            import team as team_mod  # his own words while it plans (an "@..." question or a /command as they are)
            task = team_mod.PLAN_MORE.format(next=(
                "write him the revised final plan and ask with ask_rohit whether to build it" if plan_final
                else f"revise the plan with what he says; {team_mod.NAMES[team_mod.mate_engine(RUNS, chat, chats.engine_of(opts.get('model')) or 'claude')]} "
                     "critiques it next" if re.match(r"^\s*plan another round\b", task, re.I)
                else "carry on with the plan")) + "\n\n" + task
    # Ask both: every message of an Ask both chat goes to both engines at once (team.ASK_START), not a /command and not
    # ai's own last step ("askmerge": the lead writes the joint answer from the teammate's)
    if is_ask(folder) and both != "askmerge" and not task.lstrip().startswith("/") and not background:
        both = "ask"
    # Both review (team.BOTH_START): his message goes to both engines at once, read only; "merge" is ai's follow-up
    # with the teammate's review, where the lead writes the merged one. Never planning at the same time.
    if both not in ("review", "merge", "together", "ask", "askmerge"):
        both = ""
    if both and both != "together":
        plan = False
        consume.pop("plan_state", None)
        opts = {**opts, "mode": "read only"}
    prompt = task
    if both == "review":
        import team as team_mod
        lead_engine = chats.engine_of(opts.get("model")) or "claude"
        prompt = team_mod.BOTH_START.format(owner=NAME, partner=team_mod.NAMES[team_mod.mate_engine(RUNS, chat, lead_engine)]) + "\n\n" + task
    if both == "ask":
        import team as team_mod
        lead_engine = chats.engine_of(opts.get("model")) or "claude"
        prompt = team_mod.ASK_START.format(owner=NAME, partner=team_mod.NAMES[team_mod.mate_engine(RUNS, chat, lead_engine)]) + "\n\n" + task
    if not internal and not background and both != "ask" and not task.lstrip().startswith("/"):
        try:  # a bug that came back, or "which project had…": the earlier chats about it, any project (seenbefore.py)
            import seenbefore
            seen = seenbefore.note(RUNS, task, folder, chat or "")
            if seen:
                prompt += "\n\n" + seen
        except Exception:  # noqa: BLE001
            pass
        try:  # this chat's own open loose ends, to settle (openlist.turn_note): a carried-on chat keeps its first
            import openlist  # turn's instructions, so they come with each message (2026-11-22)
            if keep and not is_ask(folder):
                mine = openlist.turn_note(RUNS, folder, chat, NAME,
                                          also=[(chats.load(RUNS, chat) or {}).get("continued_from") or ""])
                if mine:
                    prompt += "\n\n" + mine
        except Exception:  # noqa: BLE001
            pass
    if carried_from:  # the broken conversation, as text, so nothing he said is lost; the chat still shows it all
        try:
            import team as team_mod
            said = chats.transcript(carried_from, 2000)[0]
            prompt += (f"\n\n(ai: this chat's earlier conversation can't be carried on: the AI's servers reject it "
                       f"because a broken picture is in it. This is a fresh conversation in the same chat; the message "
                       f"above is {NAME}'s new one. The chat so far, his messages word for word and your latest replies:\n" +
                       team_mod.history_part(said, 30_000) + "\nCarry on from there. Look again at anything you need "
                       "(files, the phone); never look at a picture that may be cut off.)")
        except Exception:  # noqa: BLE001
            pass
        old = chats.load(RUNS, chat) or {}
        chats.update(RUNS, chat, session_broken=False,
                     prior_sessions=[*(old.get("prior_sessions") or []), carried_from][-6:])
    if opts["mode"] == "device" and PHONE and not task.lstrip().startswith("/"):  # not on /compact and the like
        if phone_connected():
            # (until 2026-11-11 it said to leave other devices alone, and agents quoted it back as his rule: "the Pixel
            # by default, but free to use any device", Rohit)
            prompt += (f"\n\n({NAME}'s default device is his phone, adb -s {PHONE}: use it unless the task needs another. "
                       f"Any of his connected devices may be used; name the device in every adb call.)")
        else:
            prompt += (f"\n\n({NAME}'s default device, his phone adb -s {PHONE}, is not connected right now. Don't wait "
                       f"for it: use another of his connected devices if one suits the job, or say so if the job needs the phone.)")
        try:  # every device he has, online or not, with its name and serial (devices.py; he kept pasting addresses)
            import devices
            note = devices.job_note(RUNS, PHONE, NAME)
            if note:
                prompt += "\n\n" + note
        except Exception:  # noqa: BLE001
            pass

    try:  # the terminal tab this was started from, so the notification can bring you back to it
        tty = os.ttyname(sys.stdout.fileno())
    except OSError:
        tty = None
    record = chats.load(RUNS, chat) or {}
    # told at most twice: after that the window's "Changes waiting" stays, but the chat isn't nagged
    left_over = [e for e in (record.get("unmerged") or []) if isinstance(e, dict) and (e.get("noted") or 0) < 2]
    redo_noted = []
    if left_over and not task.lstrip().startswith("/") and opts["mode"] not in ("read only", "read-only") and not plan:
        import copies  # changes from its copies that didn't go in: this run redoes them (kept until it has run)
        prompt += "\n\n" + copies.unmerged_note(left_over)
        redo_noted = [e.get("at") for e in left_over]

    def refuse(message: str):
        if made_now:
            chats.path(RUNS, chat).unlink(missing_ok=True)
        elif was_archived:
            chats.update(RUNS, chat, archived=True)
        _VIEWS["at"] = 0.0
        sys.exit(message)

    # The engine follows the model (gpt-… runs on ChatGPT through Codex, codex_agent.py). A chat keeps the engine its
    # conversation began on: Claude can't carry on a ChatGPT conversation, nor the other way round.
    engine = chats.engine_of(opts["model"])
    had = record.get("engine") or ("claude" if record.get("session") else None)
    if keep and resume_id and had and had != engine:
        if engine != "claude" or not str(opts.get("model") or "").startswith("claude"):
            refuse(f"This chat runs on {ENGINE_NAMES.get(had, 'Claude')}, so it can't carry on with "
                   f"{chats.MODEL_NAMES.get(opts['model'], opts['model'])}. Pick one of its own models, or start a "
                   "new chat for the other.")
        opts = {**opts, "model": (record.get("last") or {}).get("model") or gpt_default()}  # (a stray Claude default)
        engine = had
    if engine != "claude" and fork_from:
        refuse("A Claude app chat can only be carried on by Claude. Pick a Claude model for it.")
    if engine == "chatgpt":  # always on the ChatGPT plan (ai's own Codex sign-in), never credits
        import codex_agent
        # a yes from the last half hour will do (the web app checks again every couple of minutes anyway): a fresh
        # check starts Codex and held a new chat back about a second (2026-11-07); a no is checked again at once
        signed = codex_agent.status(max_age=1800)
        if not signed.get("signed_in"):
            signed = codex_agent.status(max_age=0)  # signed in a moment ago: look again before refusing
        if not signed.get("signed_in"):
            refuse("ChatGPT isn't signed in for ai yet. Sign in once (the web app's Sign in button, or "
                   "`ai chatgpt login`), then send this again. Your Codex app's own sign-in isn't used.")
        billing = "plan"
    if engine == "gemini":  # always on his Google AI Pro plan, through agy's own sign-in (his Antigravity one)
        import agy_server
        signed = agy_server.status(max_age=1800)
        if not signed.get("signed_in"):
            signed = agy_server.status(max_age=0)
        if not signed.get("signed_in"):
            refuse("Gemini isn't signed in for ai yet. Run ~/.local/bin/agy once in a Terminal and sign in with "
                   "Google, then send this again.")
        billing = "plan"
    if billing not in BILLINGS and opts.get("billing") in BILLINGS:  # /plan or /credits typed for the next message
        billing = opts["billing"]
    if billing not in BILLINGS:  # the chat's own choice; a Claude app chat's (set before it was copied) for a copy
        billing = app_billing(fork_from) if fork_from else (chat_billing(record) if keep else default_billing())
    if billing == "plan" and engine == "claude":  # say it now, before a job starts, rather than in a failed job's log
        import planauth
        ok, said = planauth.signed_in(max_age=60, folder=folder)
        if not ok:
            if made_now:
                chats.path(RUNS, chat).unlink(missing_ok=True)
            elif was_archived:
                chats.update(RUNS, chat, archived=True)
            _VIEWS["at"] = 0.0
            sys.exit(planauth.refusal(said))
    if team is None and opts.get("team"):
        team = True
    if plan:  # plan first needs the teammate
        team = True
    if team is not None:  # Team mode chosen for this chat (the window's Team chip, or --team)
        chats.update(RUNS, chat, team=bool(team))
    team_on = bool((chats.load(RUNS, chat) or {}).get("team")) if team is None else bool(team)
    if opts.get("speed") in SPEEDS:  # ChatGPT's speed chosen for this chat (the window's Fast chip)
        chats.update(RUNS, chat, speed=opts["speed"])
    fast = (chats.load(RUNS, chat) or {}).get("speed") == "fast"  # ChatGPT's priority tier, or Claude Code's fast mode
    chats.update(RUNS, chat, **({} if background else {"updated": time.time()}), billing=billing, engine=engine)
    if made_now and not fork:  # its teammate engine: the new-chat screen's (team.keep_mate), never changed by another chat
        try:
            import team as team_mod
            if mate_pick and mate_pick.get("engine") in team_mod.NAMES and mate_pick.get("engine") != engine:
                team_mod.set_chat_mate(RUNS, chat, mate_pick["engine"], mate_pick.get("model") or "", mate_pick.get("effort"), engine)
            else:
                team_mod.keep_mate(RUNS, chat, engine if engine in team_mod.NAMES else "claude")
        except Exception:  # noqa: BLE001
            pass
    if made_now and workers_pick is not None:
        # the workers picked on the screen this message came from, sent with it. Before, a new chat took whatever
        # sat in one shared "new chat" slot, and another screen (or a test run) starting a chat at that moment took
        # it first: Rohit's first Workers chat began with none (2026-11-22: "why is orchestration not working")
        helpers.pick(RUNS, chat, workers_pick.get("n"), "", workers_pick.get("effort") or "",
                     edit=bool(workers_pick.get("edit")), workers=workers_pick.get("workers") or [])
    elif made_now:  # its own helpers: the new-chat screen's pick or the setting, never another chat's
        helpers.adopt_new(RUNS, chat, settings.load())
    job = {
        "chat": chat, "resume_id": resume_id, "fork": fork, "billing": billing, "engine": engine,
        **({"test": True} if quiet() else {}),  # (a chat rebuilt from this job stays a test chat: adopt_job)
        **({"team": True, "team_round": team_round} if team_on else {}),
        **({"his": his_text} if his_text and his_text != task else {}),  # (his own words, under any note put first)
        **({"second_done": True} if team_on and second_done and internal else {}),  # (team.SECOND_ASK: once per chain)
        **({"plan": True, "plan_round": plan_round, "plan_final": plan_final} if plan else {}),
        **({"together": together} if together else {}),
        **({"both": both} if both else {}),
        **({"speed": "fast"} if fast else {}),
        **({"redo_noted": redo_noted} if redo_noted else {}),
        # a background compaction (compact_idle): his messages wait for it; it changes nothing he sees
        **({"background_compact": True, "resume_opts": {"model": (record.get("last") or {}).get("model") or opts["model"],
                                                         "effort": (record.get("last") or {}).get("effort") or DEFAULTS["effort"],
                                                         "mode": DEFAULTS["mode"]}} if background else {}),
        **({"topic": record.get("topic")} if record.get("topic") else {}),
        **({"title": record.get("title")} if record.get("title") else {}),
        "tty": tty, "terminal": os.environ.get("TERM_PROGRAM", ""),
        "folder": str(folder), "task": task, "prompt": prompt, "follow_up": follow_up,
        **({"resume_at": rewind["at"]} if rewind and rewind.get("at") and resume_id else {}),
        "model": opts["model"], "effort": opts["effort"], "budget": opts["budget"], "mode": opts["mode"],
        "status": "running", "started": time.time(), "pid": None,
    }
    if not background:  # work pushed from ai cloud (or the Mac) since: taken in before the job starts
        said = pull_first(folder)
        if said:
            con.print(f"[dim]{said}[/]")
    try:  # the files as they are now, so `ai undo` can put them back (git projects only)
        job["snapshot"] = undo.snapshot(folder, f"before: {one_line(task, 60)}")
    except Exception as exc:
        job["snapshot"] = None
        con.print(f"[dim](no undo snapshot for this job: {one_line(str(exc), 120)})[/]")
    # another chat working in this project: this run gets a separate copy of it (copies.py), so they can't overwrite
    # each other's files (Rohit, 2026-11-08)
    try:
        import copies
        import peers
        others_here = peers.others(folder, "")
        if job.get("snapshot") and copies.should_copy(folder, opts["mode"], task, len(others_here)):
            work = copies.make(folder, job["snapshot"], chat or "chat")
            job.update(workdir=str(work), copy_base=job["snapshot"], copy_for=[p["name"] for p in others_here])
            con.print(f"[dim]Another chat is working in {folder.name}, so this run works in its own copy: {work}[/]")
    except Exception as exc:
        job.pop("workdir", None)
        con.print(f"[dim](couldn't make a separate copy: {one_line(str(exc), 120)}; working in the project)[/]")
    _merge_pending()  # a copy left by a run that died: merged before a new job can take its lane (review)
    holds_copy = lambda j: bool(j and j.get("workdir") and Path(j["workdir"]).is_dir())  # unmerged: not free
    with chats.locked(RUNS):  # the first free lane (this one if it's free), taken before anyone else can
        # the chat started meanwhile by another process (2026-11-24 review: he came back and the phone queue's start of
        # a parked chat raced its own wake-up; both passed the check above and two jobs ran on one conversation)
        busy_now = running_lane_of_chat(folder, chat) if one_job and keep and not fork else None
        free = [lane for lane in [folder] + [in_lane(folder, n) for n in range(1, MAX_LANES + 1)]
                if not running(read_job(lane)) and not dead_job(read_job(lane)) and not holds_copy(read_job(lane))]
        if busy_now is not None:
            _VIEWS["at"] = 0.0
        elif not free:
            if made_now:
                chats.path(RUNS, chat).unlink(missing_ok=True)
            _VIEWS["at"] = 0.0
            sys.exit(f"{folder.name} already has {MAX_LANES} chats working. Wait for one to finish.")
        else:
            folder = free[0]
            job["lane"] = lane_of(folder)
            before = read_job(folder)  # the job that last ran in this lane: its files are kept before they're cleared
            write_job(folder, job)
            if consume:  # the job is written: what this message took from the chat is taken now. Saved directly:
                # this lock is held, and chats.update takes it again on a new file handle, which waits on itself
                # forever (it froze every chat that opened on the phone for 8 hours, 2026-11-08)
                rec = chats.load(RUNS, chat)
                if rec is not None:
                    rec.update(consume)
                    chats.save(RUNS, rec)
    if busy_now is not None:  # (outside the lock: removing a copy runs git)
        if job.get("workdir"):  # the copy made for this run: no run now
            try:
                import copies
                copies.remove(Path(job["workdir"]))
            except Exception:  # noqa: BLE001
                pass
        if was_archived:
            chats.update(RUNS, chat, archived=True)
        sys.exit(f"That chat is still working. Steer it, or stop it first: ai stop {run_key(busy_now)}")
    joblogs.keep(RUNS, run_key(folder), before)  # its log, errors and reason, in runs/joblogs (2026-11-15: wiped here)
    log_file(folder).write_text("")
    for gone in (".job.err", ".codex.log", ".crash.txt"):  # ai's, Codex's and a crash's errors: the last job's
        log_file(folder).with_suffix(gone).unlink(missing_ok=True)
    inbox_file(folder).unlink(missing_ok=True)  # nothing left over from an earlier job
    log_file(folder).with_suffix(".status").unlink(missing_ok=True)  # nor its activity, context and cost
    log_file(folder).with_suffix(".steps.json").unlink(missing_ok=True)  # nor its step snapshots
    log_file(folder).with_suffix(".touched.json").unlink(missing_ok=True)  # nor the files it edited (peers.py)
    # nor a live model, effort or speed change no job read (one made during the honesty check or a Team review was
    # read by this project's next job, from any chat, as "by you": review, 2026-11-07)
    log_file(folder).with_suffix(".control").unlink(missing_ok=True)

    def his_run_began() -> None:
        """His own new run of this chat began: a wait for another chat's reply (peers.wait_for) is over (not before the
        start can still be refused, nor for ai's own follow-ups: the review, 2026-11-22), and so is a wait for a plan
        limit's reset (limitwait.py): he carried it on himself. A run in the terminal too (the second xhigh review
        2026-11-24: `ai chat` returned below before this, so the chat still carried on by itself at the reset)."""
        if not his_follow_up:
            return
        try:
            import peers
            peers.wake_clear(chat or "", RUNS)
        except Exception:  # noqa: BLE001
            pass
        try:
            import limitwait
            limitwait.cancel(RUNS, chat or "")
        except Exception:  # noqa: BLE001
            pass
        try:  # and its own wake-ups count again from none in a row (wakeups.MAX_IN_ROW): only for his own words, not
            import ledger  # ai's restart of a run that died (revive.py: "(From ai: your last run ... stopped")
            import wakeups
            if ledger.his_words(task):
                wakeups.his_message(RUNS, chat or "")
        except Exception:  # noqa: BLE001
            pass
        try:  # and off a device's wants list: he carried it on himself (if it still needs the phone, it waits again)
            import ledger
            import phonequeue
            if ledger.his_words(task):
                phonequeue.want_drop(RUNS, chat or "")
        except Exception:  # noqa: BLE001
            pass

    if foreground:
        his_run_began()  # (the job is written: nothing can refuse it now)
        return run_job(folder, foreground=True, in_chat=in_chat)
    with open(log_file(folder).with_suffix(".job.err"), "w") as job_err:  # this process's own errors (went nowhere)
        proc = subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).resolve()), "_job", str(folder), str(lane_of(folder))],
            start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=job_err,
        )
    job["pid"] = proc.pid
    write_job(folder, job)
    his_run_began()
    remote.ensure_running(CONFIG, Path(__file__).resolve(), sys.executable)  # the phone remote, if it's on
    cap = "on your ChatGPT plan" if engine == "chatgpt" else "on your Google AI Pro plan" if engine == "gemini" else \
        "on your Claude plan" if billing == "plan" else \
        (f"{money(opts['budget'])} cap" if opts["budget"] > 0 else "no cap")
    con.print(f"[bold green]▶[/] [bold]{project_label(folder)}[/]{' [dim](carrying on)[/]' if follow_up else ''}"
              f"  [cyan]{label(opts)} · {opts['mode']} · {cap}[/]")
    con.print(f"  You'll get a notification when it's done.   [dim]watch:[/] [cyan]ai log {run_key(folder)}[/]"
              f"   [dim]answer:[/] [cyan]ai {slug(folder)}[/]")
    return job


def close_plan_runs(session: str) -> None:
    """End any plan run of this conversation that agent.py left open (it was killed before writing the end), so
    plan.py doesn't count later credit replies in it as plan use."""
    import plan
    try:
        records = [json.loads(line) for line in plan.PLAN_RUNS.read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return
    ended = {r.get("from") for r in records if r.get("session") == session and r.get("to")}
    now = time.time()
    with open(plan.PLAN_RUNS, "a") as fh:
        for r in records:
            if r.get("session") == session and not r.get("to") and r.get("from") not in ended:
                fh.write(json.dumps({"session": session, "from": r["from"], "to": now}) + "\n")
                ended.add(r.get("from"))


# An agent ended by one of these, with no stop of his, was killed by the system: a crash, not "stopped"
KILLED_BY = {int(getattr(signal, n)): n for n in ("SIGKILL", "SIGSEGV", "SIGABRT", "SIGBUS") if hasattr(signal, n)}
KILLED_WHY = {"SIGKILL": "most often the machine ran out of memory", "SIGSEGV": "a crash inside the program",
              "SIGABRT": "a crash inside the program", "SIGBUS": "a crash inside the program"}


def loose_ends_at_end(folder: Path, job: dict, record: dict | None) -> None:
    """What a finished job's answer says about the project's loose-ends list (openlist.py): LOOSE END: lines kept,
    LOOSE END FIXED: [id] ticked, LOOSE END GONE: [id] (its own, out of date) taken off, LOOSE END STILL OPEN: [id] (its own, checked) marked checked.
    Never a test chat's."""
    try:
        import openlist
        if job.get("result") and not is_ask(folder) and not (record or {}).get("test") and not quiet():
            chat, name = job.get("chat") or "", job_name({**(record or {}), **job})
            openlist.collect(RUNS, folder, job["result"], chat, name)
            openlist.tick_fixed(RUNS, folder, job["result"], chat)
            openlist.retire(RUNS, folder, job["result"], chat, chat_name=name,
                            also=[(record or {}).get("continued_from") or ""])  # the chat it carried on, too
            openlist.mark_checked(RUNS, folder, job["result"], chat,  # Still current?: the ones it found still apply
                                  also=[(record or {}).get("continued_from") or ""])
    except Exception as exc:  # noqa: BLE001
        print(f"loose ends not kept: {exc}", file=sys.stderr)


def web_on(folder: Path, job: dict) -> bool:
    """A project chat's lead searches the web and reads pages mid-task (2026-11-24, gap G16: current docs, a library's
    latest version): Claude's WebSearch and WebFetch, ChatGPT's live web search (agent.py, codex_agent.py --web).
    Settings › Jobs "web_in_projects", on by default. Ask both has the web anyway (--ask); a background compaction
    never needs it. (The teammate's turns decide the same way: team.consult.)"""
    if job.get("background_compact") or is_ask(folder):
        return False
    return bool(settings.load().get("web_in_projects", True))


def run_job(folder: Path, foreground: bool = False, in_chat: bool = False) -> dict:
    # the path guard (blocks.py) judges deletes and moves against the project: the teammate's review and @-questions
    # run in this process, which the server starts from "/", where every folder passed (review, 2026-11-07)
    job = read_job(folder)
    # a run in a separate copy (copies.py) works there: the agent, its path guard and its commands
    work = Path(job["workdir"]) if job.get("workdir") and Path(job["workdir"]).is_dir() else folder
    os.environ["AI_PROJECT"] = str(work)
    job["pid"] = os.getpid()
    write_job(folder, job)
    if settings.load().get("keep_awake", True):  # the Mac doesn't idle-sleep under a running job (revive.py)
        import revive
        revive.keep_awake(os.getpid())
    result_file = RUNS / f"{run_key(folder)}.result"
    result_file.unlink(missing_ok=True)
    result_file.with_suffix(".session").unlink(missing_ok=True)
    result_file.with_suffix(".move").unlink(missing_ok=True)
    result_file.with_suffix(".handover").unlink(missing_ok=True)  # (the lead's hand_over: agent.handover_tool)

    engine_now = job.get("engine") or chats.engine_of(job.get("model"))
    chatgpt = chats.runs_on_codex_runner(engine_now)  # (Gemini runs in the ChatGPT runner too: agy_server.py)
    gemini = engine_now == "gemini"
    lead = engine_now if engine_now in team_names() else "claude"
    mate = mate_of(job, lead)  # the teammate: either of the other two engines, as this chat picked (team.mate_engine)
    import team
    asked_who, question = team.mention(job.get("task") or "")
    if asked_who and not foreground:  # "@chatgpt ..." / "@claude ...": a question for the other engine first
        if asked_who == lead:  # (its own name: just a message to it)
            pass
        elif not question:
            pass
        else:
            answer = teammate_turn(folder, job, asked_who, lead, "ask", question)
            if answer is None:  # stopped while it answered
                return read_job(folder) or job
            suffix = job["prompt"][len(job.get("task") or ""):] if job["prompt"].startswith(job.get("task") or "") else ""
            text = answer["text"] or ""
            if team.TAKEOVER_MARK.match(text):  # he asked the teammate to do the work: it takes over (Team off too,
                text = team.TAKEOVER_MARK.sub("", text, count=1)    # 2026-11-17; the lead only says so; run_job's end
                job["handover"] = {"note": question}               # starts it)
                suffix = "\n\n" + (team.HANDOVER_LEAD if job.get("team") else team.HANDOVER_LEAD_ALONE).format(
                    name=NAME, partner=team.NAMES[asked_who]) + suffix
            job["prompt"] = team.asked_note(NAME, asked_who, question, text or
                                            f"(no answer: {answer.get('error') or 'it gave none'})") + suffix
            write_job(folder, job)
    cmd = [str(HERE / ".venv" / "bin" / "python"), "-I", "-u", str(HERE / ("codex_agent.py" if chatgpt else "agent.py")),
           str(work), job["prompt"], "--model", job["model"],
           "--budget", "0" if job.get("billing") == "plan" else str(job["budget"]),
           "--result-file", str(result_file), "--log-file", str(log_file(folder)),
           "--reply-hint", "-" if in_chat else f'ai {slug(folder)} + "..."   or   ai chat {slug(folder)}']
    if work != folder:  # its copy: the agent works there, and finds the other chats by the project
        cmd += ["--project", str(folder)]
    if job.get("background_compact"):  # leaves his messages in the inbox for the run that follows it
        cmd.append("--background")
    # "Recommended" (no effort picked) runs at the model's recommended level, said outright: sent nothing, Claude Code
    # ran Opus 5.5 at high, not the app's recommended medium (checked 2026-11-11). A model ai doesn't know gets its own.
    effort = job.get("effort") or chats.recommended_effort(job["model"])
    if effort:
        cmd += ["--effort", effort]
    if job.get("speed") == "fast":  # Codex's priority tier, or Claude Code's fast mode (usage credits)
        cmd += ["--speed", "fast"]
    if job.get("billing") == "plan":
        cmd.append("--plan")
    if gemini:
        cmd += ["--engine", "gemini"]
    if is_ask(folder):  # Ask both: research rules and the web instead of the coding rules (team.ASK_RULES)
        cmd += ["--ask", mate]
    elif web_on(folder, job):  # a project chat looks things up on the web mid-task (Settings: web_in_projects)
        cmd.append("--web")
    if is_not_sure(folder):  # a Not sure chat: Claude finds the project and moves the chat into it
        cmd += ["--projects-root", str(ROOT), "--move-file", str(result_file.with_suffix(".move"))]
    cmd.append("--read-only" if job["mode"] in ("read only", "read-only") else "--device")
    if not job.get("background_compact") and not is_ask(folder):  # helpers and workers (helpers.py): the chat's choice (Ask both: none)
        hp = helpers.choice(RUNS, job.get("chat"), settings.load())
        if hp["n"]:  # (its workers: every model he ticked, and whether they edit)
            cmd += ["--helpers", str(hp["n"]), "--helper-model", hp["model"], "--helper-effort", hp["effort"],
                    "--helper-workers", json.dumps(hp["workers"])] + (["--helper-edit"] if hp["edit"] else [])
    if job.get("team") and not job.get("both") and not job.get("together"):  # Team mode: the lead may ask its teammate mid-task (ask_teammate)
        cmd += ["--team", mate, "--team-chat", job.get("chat") or ""]
    elif job.get("chat") and not job.get("both") and not job.get("together") and not is_ask(folder):
        cmd += ["--hand-to", mate]  # Team off: "@chatgpt take over" mid-run still hands over (hand_over)
    if job.get("resume_id"):  # carry on this chat's own conversation (or a copy of a Claude app chat)
        cmd += ["--resume-id", job["resume_id"]] + (["--fork"] if job.get("fork") and not chatgpt else [])
        if job.get("resume_at"):  # an edited message: only up to just before it
            cmd += ["--resume-at", job["resume_at"]]
    elif job["follow_up"] and not job.get("chat"):  # a job from before chats: the project's last conversation
        cmd.append("--continue")

    both_mate = both_begin(folder, job, work, mate, lead) if job.get("both") == "review" and not foreground \
        else both_begin(folder, job, work, mate, lead, ask=True) if job.get("both") == "ask" and not foreground \
        else both_begin(folder, job, work, mate, lead, plan=True) if job.get("together") == "own" and not foreground \
        else None
    take_mate = take_begin(folder, job, work, mate, lead) if both_mate is None and not foreground \
        and wants_take(job) else None
    with open(log_file(folder), "a") as errors:
        if foreground:
            # The agent draws in this terminal (spinner, colours) and writes the log itself.
            child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
            while True:
                try:
                    code = child.wait()
                    break
                except KeyboardInterrupt:  # Ctrl+C reaches the agent too; wait for it to stop
                    continue
        else:
            child = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=errors, stdin=subprocess.DEVNULL)
            if both_mate is not None:  # (Ask both: the teammate waits to see the lead working: both_begin)
                both_mate["child"] = child
            if take_mate is not None:  # its take goes into this run's inbox if it's ready while the lead still works
                take_mate["child"] = child
                take_deliver(folder, take_mate)

            signal.signal(signal.SIGINT, stop_passer(child))
            # A job still running past "long_run_hours" (2 by default, 0 for never) tells your phone once, with Stop.
            try:
                long_after = float(CONFIG.get("long_run_hours", 2) or 0) * 3600
            except (TypeError, ValueError):
                long_after = 2 * 3600  # a bad setting must not stop the wait for the job
            told = not long_after
            stuck_told = set()  # steps the stuck watch flagged that were already notified
            allow_told = set()  # allow cards (allowask.py) the Mac and the phone already heard about
            while True:
                try:
                    code = child.wait(timeout=10)  # (an allow card waits at most 10 minutes: he hears within seconds)
                    break
                except subprocess.TimeoutExpired:
                    if not told and time.time() - (job.get("started") or time.time()) >= long_after:
                        try:
                            told = remote.notify_long_run(sys.modules[__name__], folder, read_job(folder) or job, long_after / 3600)
                        except Exception as exc:  # never let the push stop the job's wait
                            print(f"long-run push failed: {exc}", file=sys.stderr)
                            told = True
                    try:  # a step agent.py's stuck watch flagged: the Mac and the phone hear once per step
                        stuck = (job_status(folder) or {}).get("stuck")
                        if isinstance(stuck, dict) and stuck.get("step") and stuck["step"] not in stuck_told:
                            stuck_told.add(stuck["step"])
                            tell_stuck(folder, read_job(folder) or job, stuck)
                    except Exception as exc:
                        print(f"stuck notice failed: {exc}", file=sys.stderr)
                    try:  # a step waiting for his tap on an allow card: the Mac and the phone hear once per card
                        card = (job_status(folder) or {}).get("ask")
                        if isinstance(card, dict) and card.get("id") and card["id"] not in allow_told:
                            allow_told.add(card["id"])
                            tell_allow(folder, read_job(folder) or job, card)
                    except Exception as exc:
                        print(f"allow card notice failed: {exc}", file=sys.stderr)
    import peers
    peers.release_all(run_key(folder), pid=child.pid)  # however it ended (a crash, ai stop): its turns are free again
    if work != folder:  # its copy's changes go back into the project, file by file (copies.py)
        merge_copy(folder, work, job)
        os.environ["AI_PROJECT"] = str(folder)  # what follows (a Team review, a carry-on) works in the project
    if job.get("redo_noted") and job.get("chat"):  # it was told to redo a copy's leftovers: done only if the project
        import copies                              # now holds the copy's version of them (review: not on its word)
        rec = chats.load(RUNS, job["chat"]) or {}
        left = []
        for e in rec.get("unmerged") or []:
            if not isinstance(e, dict):
                continue
            if e.get("at") in job["redo_noted"]:
                if copies.holds(Path(e.get("work") or "/nonexistent"), folder, [f for f in e.get("kept") or [] if not f.startswith("(")]):
                    continue  # redone
                e = {**e, "noted": (e.get("noted") or 0) + 1}
            left.append(e)
        chats.update(RUNS, job["chat"], unmerged=left)

    try:
        result = json.loads(result_file.read_text())
        if work != folder and isinstance(result, dict):  # its steps named the copy's paths: the project's now (review)
            result = json.loads(json.dumps(result).replace(json.dumps(str(work))[1:-1], json.dumps(str(folder))[1:-1]))
    except (OSError, ValueError):
        result = {}
    try:  # written by agent.py as its conversation began, so a stopped or crashed run still says which it was
        result.setdefault("session", result_file.with_suffix(".session").read_text().strip() or None)
    except OSError:
        pass
    if job.get("billing") == "plan" and result.get("session"):
        close_plan_runs(result["session"])  # a killed agent never wrote the end of its plan run
    # he asked for the teammate to do the work: the teammate said TAKE OVER (above), or the lead called hand_over
    if is_ask(folder) and result.get("result"):  # Ask both: what the lead learned about him (team.remember_from)
        try:
            team.remember_from(result["result"], lead, job.get("chat"))
        except Exception as exc:
            print(f"remembering failed: {exc}", file=sys.stderr)
    handover = job.get("handover")
    try:
        handover = handover or json.loads(result_file.with_suffix(".handover").read_text())
    except (OSError, ValueError):
        pass
    job = read_job(folder) or job
    job.pop("killed", None)
    if job.get("status") != "stopped":
        if code < 0 and -code in KILLED_BY and not job.get("stopping"):
            # killed by the system, not by him (out of memory, a fault): it said "stopped", as if he had stopped it
            job["status"], job["killed"] = "crashed", KILLED_BY[-code]
        elif code == 130 or code < 0:
            job["status"] = "stopped"
        elif result and not result.get("error"):
            job["status"] = "done"
        elif result.get("error_kind") == "error_max_budget_usd":
            job["status"] = "hit cap"
        elif result.get("error_kind") == "plan_signin":
            job["status"] = "failed"
        elif result.get("error_kind") == "crash":
            job["status"] = "crashed"
        elif result.get("error_kind") == "paused":
            job["status"] = "stopped"  # paused with Esc and left: not a failure
        else:
            job["status"] = "failed"
    try:  # leftovers (procs.py): stray processes stopped, servers kept and noted for the next job
        import procs
        tidied = procs.tidy(os.getpid(), float(job.get("started") or time.time()), [folder, work], str(folder),
                            job.get("chat") or "", RUNS)
        if tidied["stopped"] or tidied["kept"]:
            with open(log_file(folder), "a") as lf:
                for p in tidied["stopped"]:
                    lf.write(f"  🧹 stopped a leftover process: {p['command'][:120]} (pid {p['pid']})\n")
                for p in tidied["kept"]:
                    where = f"port {', '.join(map(str, p['ports']))}" if p["ports"] else "in its own session"
                    lf.write(f"  🖥 left running ({where}): {p['command'][:120]} "
                             f"(pid {p['pid']}); stopped after {procs.KEEP_HOURS} h\n")
    except Exception:  # noqa: BLE001
        pass
    try:  # preview services it set up: which chat, for the chats list's Running section (running.py)
        import running
        running.note_services(float(job.get("started") or time.time()), job.get("chat") or "", str(folder), RUNS)
    except Exception:  # noqa: BLE001
        pass
    try:  # pictures the answer links to from /tmp: kept before the temp file goes (images.keep_linked)
        images.keep_linked(str(result.get("result") or ""), [Path(ROOT).expanduser()])
    except Exception:  # noqa: BLE001
        pass
    if result.get("asked") and not result.get("offered") and reasked_offer(job.get("task") or "", result):
        result["offered"] = True  # his offer asked again after a fix turn (team.REVIEW_CARD): still ai's offer
    job.update(ended=time.time(), exit_code=code, cost=result.get("cost"), conversation_cost=result.get("conversation_cost"),
               honesty=result.get("honesty"), shots=result.get("shots") or [], report=result.get("report"),
               result=result.get("result"), asked=result.get("asked"), offered=result.get("offered"),
               turns=result.get("turns"), steps=result.get("steps"), seconds=result.get("seconds"),
               gave_up=result.get("gave_up"), unanswered=result.get("unanswered"), looped=result.get("looped"))
    if (not job.get("asked") and job["status"] == "done" and job.get("chat")
            and (job.get("task") or "").rstrip().endswith(team.TAKE_TAIL_LATE_CARD.strip() + ")")):
        # its reply to a take that came after it asked him (team.TAKE_TAIL_LATE): that card is still the open one, for
        # the list, the push and the phone, not only in the chat (a tap meanwhile still closes it: answered_q)
        prev = (chats.load(RUNS, job["chat"]) or {}).get("last") or {}
        if prev.get("asked"):
            job["asked"] = prev["asked"]
            job["offered"] = prev.get("offered")  # (ai's offer card stays an offer: card_holds_points)
    if job.get("background_compact"):  # compacted while idle: only its conversation and cost change (compact_idle)
        write_job(folder, job)
        rec = chats.load(RUNS, job.get("chat") or "") or {}
        if rec:
            fields = {"compacted_at": time.time()}
            if result.get("session") and result["session"] != rec.get("session"):
                fields["session"] = result["session"]
            # its line in the chat says it was compacted while idle (chats.was_idle_compact), in either conversation
            chats.mark_idle_compact([rec.get("session"), result.get("session")], float(job.get("started") or time.time()),
                                    time.time())
            if job["status"] != "done":
                fields["compact_failed_at"] = time.time()
            # its cost added to the spend as it is now (an aside may have added to it meanwhile: chats.add_spend)
            chats.add_spend(RUNS, rec["id"], job.get("cost") or 0, job.get("billing") == "plan", **fields)
        _VIEWS["at"] = 0.0
        late = leftover_messages(folder)
        if late:  # sent while it compacted: a normal run now, at the chat's own model and effort
            carry_on_with(folder, {**job, **(job.get("resume_opts") or {})}, late)
        return job
    both_out = None  # Both review: the teammate's own review and its check of the lead's findings (both_end)
    if both_mate is not None and job["status"] == "done" and result.get("result") and not result.get("switch"):
        both_out = both_end(folder, job, both_mate, result)
        if both_out is None:  # stopped while it waited or checked
            job["status"] = "stopped"
            if job.get("together") and job.get("chat"):
                chats.update(RUNS, job["chat"], plan_state=None)
    review = None  # Team mode: the teammate checks the lead's work (team.py)
    stopped_review = False
    job.pop("team_check", None)
    if job.get("team") and job.get("chat") and not (chats.load(RUNS, job["chat"]) or {}).get("team"):
        job.pop("team", None)  # Team turned off while it worked: no review of this job either (review, 2026-11-07)
    elif (not job.get("team") and job.get("chat") and not foreground and not job.get("both") and not job.get("together")
          and not job.get("background_compact") and not is_ask(folder)
          and (chats.load(RUNS, job["chat"]) or {}).get("team")):
        # Team turned ON while it worked: this run is reviewed when it ends, as he expected (Rohit, 2026-11-24: "at
        # least should have gotten 1 review from teammate"; it waited for his next message before)
        job["team"], job["team_round"] = True, 0
    # A job that ends with a question card is reviewed too (2026-11-07: in a device-testing chat every job ended with
    # one, so none of its work was ever reviewed); points asking for changes wait for his reply (below)
    if job.get("plan") and job["status"] != "done" and job.get("chat"):
        chats.update(RUNS, job["chat"], plan_state=None)  # stopped, failed or crashed: the planning ends, nothing stuck
    told_early = False  # a card job's notifications already went out before its review
    plan_crit = None  # Plan first: the teammate's critique of the lead's plan (plan_turn), instead of a review
    beside = None  # a card in Team mode: its review runs beside his reply once the job has ended (review_beside)
    if (job.get("plan") and not foreground and job["status"] == "done" and result.get("result") and not result.get("switch")
            and not result.get("looped") and job.get("both") in (None, "", "together")):  # (looped: his call, not the teammate's)
        if both_out is not None:  # Plan together: the merge step comes next (below), with the teammate's plan
            pass
        elif result.get("asked"):  # a card while planning (the final plan's, or one it asked anyway): his answer decides
            chats.update(RUNS, job.get("chat"), plan_state={"awaiting": True, "final": bool(job.get("plan_final")),
                                                            "round": int(job.get("plan_round") or 0)})
        elif job.get("plan_final"):  # a final plan with no card: nothing to wait for
            chats.update(RUNS, job.get("chat"), plan_state=None)
        else:
            plan_crit = plan_turn(folder, job, mate, lead, result, int(job.get("plan_round") or 0) + 1)
            if plan_crit is None:
                stopped_review = True  # stopped while the teammate read the plan
    early, early_ok = early_review_of(job, result)
    if (job.get("team") and not foreground and job["status"] == "done" and result.get("result") and not job.get("plan")
            and not handover and early_ok):
        try:  # its early review already approved this work, and nothing was changed after it (agent.checkpoint_starter)
            with open(log_file(folder), "a") as lf:
                lf.write(f"  · No end-of-run review: {mate_name(mate)}'s early review approved this work while «"
                         f"{early.get('what') or 'its check'}» ran, and nothing changed after it.\n")
        except OSError:
            pass
    if (job.get("team") and not foreground and job["status"] == "done" and result.get("result") and not job.get("plan")
            and not handover and not early_ok and chain_used(job.get("chat")) >= CHAIN_MAX + (1 if early else 0)
            and is_follow_up_review_due(job, result) and worth_review(folder, job, result)):
        try:  # said where he sees it: the reviews stopped by themselves, and how they start again
            with open(log_file(folder), "a") as lf:
                lf.write(f"  · No review this time: {CHAIN_MAX} reviews ran since your last typed message. "
                         "Type a message to start them again.\n")
        except OSError:
            pass
    if (job.get("team") and not foreground and job["status"] == "done" and result.get("result") and not job.get("plan")
            and not handover  # (handed over: the teammate does the work now, nothing to review)
            and not result.get("switch") and not result.get("looped") and not job.get("both")
            and (job.get("team_round") or 0) < team_rounds() and not early_ok
            and chain_used(job.get("chat")) < CHAIN_MAX + (1 if early else 0)  # (one review with its early one)
            and worth_review(folder, job, result)):
        if review_beside_on() and job.get("chat") and not is_ask(folder) and job["status"] == "done":
            # (2026-11-28, Rohit: "don't like waiting": a turn that ended without a card too. The job ends now, the
            # list shows it as checking and the "done" notice waits for the review (review_beside), and a message he
            # sends meanwhile starts the lead at once; before, it waited for the whole review)
            # It asks him something: the job ends now, his card shown, and the review runs beside his reply, once this
            # job has ended (review_beside, after run_job): his answer starts the lead at once and the review's points
            # reach it mid-run (Rohit, 2026-11-25: "start on what user said..then when gemini responds..chatgpt looks
            # into that... like seamless"). Before, his answer waited for the review.
            beside = {"folder": folder, "job": job, "result": result, "mate": mate, "lead": lead, "take": take_mate}
            if not card_holds_points(result):  # (ai's offer card: as a turn without one, its fix may follow)
                job["checking"] = True  # the list keeps it under Running while the review works (chat_views)
            _BESIDE.clear()
            _BESIDE.update(beside)  # (read by review_beside_pending once run_job returns, whichever way it ends)
        else:
            if result.get("asked"):
                # It asks him something: tell him now, not after the review (minutes; review, 2026-11-07, P1). The job
                # stays "running" on disk, so a reply meanwhile still goes to the held-review path, not a second job; the
                # list shows its card while the review runs ("reviewing").
                write_job(folder, {**job, "status": "running", "reviewing": True})
                try:
                    notify(folder, job)
                    remote.notify_phone(sys.modules[__name__], folder, job)
                    told_early = True
                except Exception as exc:  # a push problem must never stop the review or the job's ending
                    print(f"early notice failed: {exc}", file=sys.stderr)
            take = take_for_review(folder, take_mate)  # its own take, if the lead finished before it arrived
            review = teammate_turn(folder, job, mate, lead, "review", "", result, take=take)
            if review is None:  # stopped during the review: the lead's job still finished, and its cost still counts
                # (returning here skipped the chat's totals, the credits meter's history and search: review, 2026-11-07)
                stopped_review = True
                job["team_check"] = {"partner": mate, "verdict": "error", "round": (job.get("team_round") or 0) + 1,
                                     "error": "You stopped the review before it finished."}
            else:
                job["team_check"] = {k: review.get(k) for k in ("partner", "verdict", "text", "round", "error")}
                if review.get("verdict") in ("changes", "unclear") and review.get("text") and card_holds_points(result):
                    job["team_check"]["held"] = True  # the lead asked him a card: the points go with his reply
                # work he judges by eye no longer waits for his reply (2026-11-20, Rohit: "rather than me having to say
                # carry on"): the points go back at once, his version kept, his calls put to him as a card (team.SHOW_FIRST_ASK)
    # A second opinion at the end (team.SECOND_ASK, 2026-11-24): the teammate approved, so the third family looks once,
    # at most once per reply chain. Off by default (his Settings, or the chat's own toggle in the teammate picker).
    second = None
    if (review and review.get("verdict") == "approved" and not stopped_review and not job.get("second_done")
            and not is_ask(folder) and second_wanted(job)):
        second = second_opinion(folder, job, mate, lead, result, review)
        if second is None:  # stopped during it: as a stopped review, the lead's work and cost still count
            stopped_review = True
            job["team_check"]["second"] = {"partner": team.third_engine(lead, mate) or "", "verdict": "error",
                                           "error": "You stopped the second opinion before it finished."}
        else:
            job["team_check"]["second"] = {k: second.get(k) for k in ("partner", "verdict", "text", "error", "model", "effort")}
            job["team_check"]["second"]["after"] = mate
            if second.get("verdict") in ("changes", "unclear") and second.get("text") and card_holds_points(result):
                job["team_check"]["second"]["held"] = True  # his card is open: its points go with his reply
    # The lead answered before its teammate's own take came back, and no review ran (a turn that only read and answered,
    # so worth_review said no): the take died with this process, unseen (2026-11-10, Rohit: "was it discarded?"). Now it
    # is waited for and goes to the lead as the next message (below): he sees its card, and the lead says what it adds.
    late_take = ""
    if (take_mate is not None and not take_mate.get("delivered") and not stopped_review and job["status"] == "done"
            and not handover and beside is None
            and job.get("team") and result.get("result") and not result.get("switch") and not result.get("looped")):
        if result.get("asked") and not told_early:  # his card goes out now, not after the take (minutes)
            write_job(folder, {**job, "status": "running"})
            try:
                notify(folder, job)
                remote.notify_phone(sys.modules[__name__], folder, job)
                told_early = True
            except Exception as exc:  # a push problem must never stop the take or the job's ending
                print(f"early notice failed: {exc}", file=sys.stderr)
        late_take = take_for_review(folder, take_mate)
    job.pop("take_missing", None)
    limit_wait = None  # a plan limit ended it: the chat carries on by itself when it resets (limitwait.py)
    if job.get("chat") and not foreground:
        try:
            import limitwait
            res = result if isinstance(result, dict) else {}  # (a job with no result: an ending like any other)
            fake = limitwait.test_limit(job, res, chats.load(RUNS, job["chat"]) or {})  # (AI_TEST_PLAN_LIMIT, test chats)
            limit_wait = limitwait.after_job(RUNS, job, res, engine_now, reset=fake)
            if limit_wait and not is_ask(folder) and not job.get("both") and not job.get("together"):
                # who can carry it on now (Rohit, 2026-11-25): the teammate's engine, set up and with room
                limit_wait = limitwait.note_hand(RUNS, job["chat"], limitwait.hand_to(RUNS, job["chat"], engine_now,
                                                                                      unavailable=engine_unavailable)) or limit_wait
            if limit_wait:
                with open(log_file(folder), "a") as lf:
                    lf.write(f"  ⏳ {limitwait.summary(limit_wait)[:1].upper() + limitwait.summary(limit_wait)[1:]}\n")
        except Exception as exc:  # noqa: BLE001  never spoil the job's ending over the wait
            print(f"limit wait not set: {exc}", file=sys.stderr)
    lost = take_lost(take_mate, job, late_take) if beside is None else ""  # (beside: the review takes it)
    if lost:  # shown under the chat (webapp "take_missing"): never silent (2026-11-10)
        job["take_missing"] = lost
    if job.get("gave_up"):  # said in the chat and the notification, not only in the terminal log
        n = job["gave_up"]
        job["why"] = (f"{n} background command{'' if n == 1 else 's'} Claude started {'was' if n == 1 else 'were'} still "
                      f"running when the job ended, and {'it was' if n == 1 else 'they were'} stopped with it")
    elif job.get("looped"):  # the loop breaker stopped it (loops.py): said in the chat and the push
        job["why"] = loops.why(job["looped"])
    elif job.get("killed"):
        job["why"] = (f"the system killed its {ENGINE_NAMES.get(engine_now, 'Claude')} agent ({job['killed']}), not you: "
                      f"{KILLED_WHY.get(job['killed'], 'the system ended it')}")
    elif job.get("status") != "stopped unexpectedly":
        job.pop("why", None)  # an earlier job's reason isn't this one's
    moved = move_chat(job, result_file.with_suffix(".move"), result.get("session"))
    if moved:
        job["moved_to"] = str(moved)
    record = chats.load(RUNS, job.get("chat")) or {}
    switch = result.get("switch") if not foreground else None  # stopped after a step to take a new effort
    if switch:
        job["summary"] = f"Carrying on at {switch.get('effort') or 'the default'} effort"
    elif not stopped_review and (job["status"] != "stopped" or job.get("result")):  # (a stop ends this process in 5 s)
        job["summary"], topic = sessions.summarise(job.get("task", ""), job.get("result") or "", job["status"],
                                                   None if job.get("billing") == "plan" else STATE / "api-key",
                                                   want_topic=not (record.get("topic") or job.get("topic")))
        if topic and not job.get("topic"):
            job["topic"] = topic  # the chat's name: made once, when its first job ends
    if limit_wait:  # said in the notification and the list: when it carries on, or why it won't by itself
        import limitwait
        job["summary"] = one_line(f"{job.get('summary') or 'Plan limit reached'} · {limitwait.summary(limit_wait)}", 220)
    write_job(folder, job)
    if record and (result or {}).get("error_kind") == "broken_picture":
        # the engine's servers reject this conversation (a broken picture is in it): the next message starts a fresh
        # one that carries it over (2026-11-21, «Screenshot animations review»: every turn failed the same way)
        chats.update(RUNS, record["id"], session_broken=True)
    if record:
        ran = max(0.0, (job.get("ended") or 0) - (job.get("started") or job.get("ended") or 0))
        # credits spent, or a plan run's cost (what it would have cost on the API) kept apart: added to the spend as it
        # is now, read again under the lock. The record above was read before the summary's Haiku call (seconds), and
        # an aside's cost added in that time was wiped when this wrote record + job cost (the F2 review, 2026-11-24)
        chats.add_spend(RUNS, record["id"], job.get("cost") or 0, job.get("billing") == "plan",
                        session=result.get("session") or record.get("session"), updated=job["ended"],
                        team_checks=chats.kept_checks(record, job),  # past reviews, drawn under their answers
                        topic=record.get("topic") or job.get("topic") or "",
                        # how long it has worked in all, for the window's chat clock (counted from 2026-11-08 on)
                        worked=round((record.get("worked") or 0) + ran),
                        worked_since=record.get("worked_since") or job.get("started"),
                        last={k: job.get(k) for k in ("status", "started", "ended", "cost", "result", "summary", "model", "team_check",
                                                      "effort", "report", "honesty", "task", "billing", "asked", "offered", "why", "gave_up", "unanswered",
                                                      "looped", "take_missing", "checking")})
    test = bool((record or {}).get("test"))  # a test run's job (AI_QUIET): not searchable, but its cost still counts
    if not test:
        search.remember(RUNS, folder, job)  # every finished job stays findable: ai search <words>
    loose_ends_at_end(folder, job, record)
    with open(HISTORY, "a") as h:
        h.write(json.dumps({"when": job["ended"], "project": folder.name, "task": job["task"],
                            "status": job["status"], "cost": job.get("cost"),
                            "billing": job.get("billing") or "credits",
                            # which chat and engine, for the Usage & cost page (usage.py)
                            "chat": job.get("chat"), "engine": engine_now if chatgpt else "claude",
                            **({"test": True} if test else {})}) + "\n")
    if handover and job["status"] == "done" and job.get("chat") and not foreground:  # (Team off too: alone, 2026-11-17)
        # the takeover, as his tap on "Let ... take over" does (webapp.takeover): a new chat where the teammate leads
        try:
            import webapp
            _VIEWS["at"] = 0.0
            view = find_view(job["chat"])
            code, said = webapp.takeover(sys.modules[__name__], view, {"note": str(handover.get("note") or "")},
                                         tap=True) if view else (404, {"msg": "the chat is gone"})  # (his ask, via the lead)
            print(f"hand-over: {code} {said.get('msg')}", file=sys.stderr)
            if code == 200:
                return job  # the new chat carries it on; its own job tells him when it's done
        except Exception as exc:  # the old chat still ends normally; he can tap the button
            print(f"hand-over failed: {exc}", file=sys.stderr)
    if (limit_wait and limit_wait.get("hand_to") and job.get("chat") and not foreground and not stopped_review
            and (chats.load(RUNS, job["chat"]) or {}).get("team") and CONFIG.get("limit_handover", True)):
        # a plan limit stopped the lead and Team is on: the teammate carries the work on in a new chat at once
        # (webapp.limit_takeover; Rohit 2026-11-25: "when this happens ... automatically give it to teammate")
        late, handed_on = [], False
        try:
            import limitwait
            import webapp
            _VIEWS["at"] = 0.0
            view = find_view(job["chat"])
            late = leftover_messages(folder) if view else []
            words = limitwait.limit_words(limit_wait)
            to_name = ENGINE_NAMES.get(limit_wait.get("hand_to"), "the teammate")
            with open(log_file(folder), "a") as lf:  # (said now: the new chat may take this lane and its log)
                lf.write(f"  🤝 {words[:1].upper() + words[1:]} was reached: handing the work to {to_name} in a new chat\n")
            code, said = webapp.limit_takeover(sys.modules[__name__], view, limit_wait,
                                               [m for m in late if not str(m).lstrip().startswith("(")],
                                               task=his_words(job)) if view else (404, {"msg": "the chat is gone"})
            print(f"limit hand-over: {code} {said.get('msg')}", file=sys.stderr)
            if code == 200:
                handed_on = True
                # Nothing of this job is written to the lane again: the new chat may already have this lane, and its
                # job process reads the lane's job file (the real run 2026-11-25: written here after the start, the
                # old Gemini job ran a second time, hit its limit again and handed over twice)
                job = {**job, "summary": one_line(f"{words[:1].upper() + words[1:]} reached · {said.get('msg')}", 220)}
                rec_last = (chats.load(RUNS, job["chat"]) or {}).get("last") or {}
                chats.update(RUNS, job["chat"], last={**rec_last, "summary": job["summary"]})
                if not told_early:
                    notify(folder, job)
                    remote.notify_phone(sys.modules[__name__], folder, job)
            else:
                with open(log_file(folder), "a") as lf:
                    lf.write(f"  ⏳ The hand-over didn't start ({one_line(str(said.get('msg') or ''), 120)}): it waits for the reset\n")
        except Exception as exc:  # the old chat still ends normally: it waits for the reset, and offers the hand-over
            print(f"limit hand-over failed: {exc}", file=sys.stderr)
        if handed_on:
            return job  # the new chat carries it on; its own job tells him when it's done
        if late:  # (taken off the inbox above, and not handed on) back for the follow-up below
            try:
                with open(inbox_file(folder), "a") as box:
                    box.write("".join(m.replace("\n", "\x1f") + "\n" for m in late))
            except OSError as exc:
                print(f"his unread messages couldn't be put back: {exc}", file=sys.stderr)
    there = moved or folder  # a moved chat goes on in its project: a follow-up or a new effort starts there
    if switch and carry_on_at_effort(folder, job, switch, there):
        return job  # still working, at the new effort: no "finished" notification
    if not foreground and not stopped_review:  # you stopped it: no "finished" notification, no next queued job
        late = leftover_messages(folder)
        if both_out is not None and both_out.get("note"):  # Both review: the lead takes the teammate's review and writes the merged one
            # (Plan together: the teammate's plan, and the lead makes the joint plan card)
            if carry_on_with(there, job, [both_out["note"]] + late,
                             both="together" if job.get("together") else "askmerge" if job.get("both") == "ask" else "merge"):
                return job
        if plan_crit:  # the critique goes to the lead, which revises, or writes the final plan and asks him
            r, rounds = plan_crit["round"], plan_rounds()
            if plan_crit.get("text"):
                note = team.plan_note(plan_crit["partner"], plan_crit["text"], r, rounds, lead=lead)
                final = team.plan_agreed(plan_crit["text"]) or r >= rounds
            else:
                note = (f"(From ai: plan first: {team.NAMES[plan_crit['partner']]} couldn't critique the plan "
                        f"({one_line(plan_crit.get('error') or 'no answer', 160)}). Write Rohit the final plan and ask him "
                        "with ask_rohit whether to build it, with answers like Build it and Change something…)")
                final = True
            chats.update(RUNS, job.get("chat"), plan_state={"round": r, "final": final})
            if carry_on_with(there, job, [note] + late):
                return job
        if review and review.get("verdict") in ("changes", "unclear") and review.get("text"):
            # the teammate wants changes: its review goes to the lead as the next message, with anything Rohit sent
            note = team.review_note(review["partner"], review["text"], review["round"],
                                    rounds_shown(job.get("chat"), review["round"]), lead=lead,
                                    held=card_holds_points(result), mode=review.get("mode") or "",
                                    card=offer_card(result))  # (ai's offer card: asked again after the fix)
            if card_holds_points(result) and not late:
                # the job asked him something and he hasn't answered: the lead mustn't run ahead of his decision, so
                # the points wait and go with his reply, a tap on the card or anything he types (start)
                chats.update(RUNS, job.get("chat"), team_pending={"note": note, "round": review["round"]})
            elif carry_on_with(there, job, [note] + late, team_round=review["round"],
                               second_done=bool(job.get("second_done"))):
                return job
        if second and second.get("verdict") in ("changes", "unclear") and second.get("text"):
            # the second opinion wants changes: its points go to the lead like a review's, labelled as the second
            # opinion's; the teammate checks the fix as a normal round (one more always, even after an approval in the
            # last round), and no second opinion again in this chain
            note = team.review_note(second["partner"], second["text"], review["round"],
                                    rounds_shown(job.get("chat"), review["round"]), lead=lead,
                                    final=chain_used(job.get("chat")) >= CHAIN_MAX,
                                    held=card_holds_points(result), mode=second.get("mode") or "", second_after=mate,
                                    card=offer_card(result))
            if card_holds_points(result) and not late:  # his card is open: they wait for his reply, as a review's do
                chats.update(RUNS, job.get("chat"), team_pending={"note": note, "round": review["round"]})
            elif carry_on_with(there, job, [note] + late, team_round=min(review["round"], team_rounds() - 1),
                               second_done=True):
                return job
        if late_take:  # its own take, after the lead had answered (above): the lead weighs it in a short follow-up
            note = team.take_note(take_mate["partner"], late_take, NAME, late=True, asked=bool(result.get("asked")))
            if carry_on_with(there, job, [note] + late, team_round=job.get("team_round") or 0,
                             second_done=bool(job.get("second_done") or second)):
                return job
        if late and carry_on_with(there, job, late):
            return job  # he is mid-conversation: no "finished" notification; the queue waits for this follow-up
        if job.get("checking"):  # its review works beside (review_beside): told, and the queue moves, once it settles
            return job
        if not told_early:
            notify(folder, job)
            remote.notify_phone(sys.modules[__name__], folder, job)
        if job["status"] in ("done", "hit cap"):
            start_next_in_queue(folder)  # an overnight queue: the next one starts by itself
    return job


def claude_dir(folder: Path) -> Path:
    """Where Claude Code keeps the conversations started in this folder (its path with every other character a -)."""
    return chats.CLAUDE_PROJECTS / re.sub(r"[^A-Za-z0-9]", "-", str(Path(folder)))


def move_chat(job: dict, move_file: Path, session: str | None) -> Path | None:
    """A Not sure chat's move into the project Claude named (move_to_project, written to move_file): the chat is
    listed under the project from now on, and its conversation goes to the project's folder in ~/.claude/projects, so
    the next message carries it on there (Claude Code looks for a conversation by the folder it runs in)."""
    try:
        said = json.loads(move_file.read_text())
    except (OSError, ValueError):
        return None
    move_file.unlink(missing_ok=True)
    target = Path(str(said.get("path") or ""))
    if not is_not_sure(job.get("folder")) or not target.is_dir() or target.parent != Path(ROOT) or not job.get("chat"):
        return None
    session = session or (chats.load(RUNS, job["chat"]) or {}).get("session")
    src = chats.session_file(session) if session else None
    if src and src.parent == chats.CODEX_CHATS:
        src = None  # a ChatGPT chat: Codex finds it by its id wherever it runs, and its copy stays out of Claude's folders
    if src and src.parent != claude_dir(target):
        dest = claude_dir(target)
        dest.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(src), str(dest / src.name))
            if (src.parent / session).is_dir():  # its helpers' conversations and saved tool output, if any
                shutil.move(str(src.parent / session), str(dest / session))
        except OSError as exc:  # left where it was: the chat stays Not sure rather than lose its conversation
            print(f"move to {target.name} failed: {exc}", file=sys.stderr)
            return None
        chats.forget_session_path(session)
    chats.update(RUNS, job["chat"], folder=str(target), moved_from=str(ROOT), moved_at=time.time())
    _VIEWS["at"] = 0.0
    return target


def his_words(job: dict) -> str:
    """What Rohit wrote for this job (start keeps it as "his" before a held review or a plan note goes in front), or
    its task when that's his (not one of ai's own notes, a review or a teammate's message, which begin "(From ..." or
    "(Correction ..."): what a chat that already took this work over must still get."""
    if job.get("his"):
        return str(job["his"]).strip()
    task = str(job.get("task") or "").strip()
    return "" if task.startswith("(") else task


def leftover_messages(folder: Path) -> list[str]:
    """Messages sent while the job ran that it never read. agent.py reads its inbox after each step and once more
    as Claude finishes, but the job then still spends seconds on the honesty check and the summary while it counts as
    running, and a message sent then (Rohit tapped a question card's answer in that gap, 2026-11-02) sat unread
    until the next job deleted it ("Not delivered"). Read here once the agent has exited, and taken off the inbox."""
    out = []
    box = inbox_file(folder)
    for f in (box.with_suffix(".taking"), box):  # .taking: taken by the agent mid-read and never answered
        try:
            text = f.read_text()
            f.unlink()
        except OSError:
            continue
        for line in text.splitlines():
            if line.startswith(("!bump ", "!pause", "!peer ")):  # signals for a running agent, not his words (review,
                continue                                        # 2026-11-07); "!peer": another chat's (peers.py)
            line = line.removeprefix("!urgent ").replace("\x1f", "\n").strip()
            if line:
                out.append(line)
    # ai's "your Pixel is free now" (phonequeue.FREE_NOTE) after his words, so the next run's message starts with his
    # and the note splits off as its own part; and never past a card he hasn't answered: back on the wants list
    import phonequeue
    freed = [m for m in out if phonequeue.FREE_RE.match(m)]
    if freed:
        out = [m for m in out if not phonequeue.FREE_RE.match(m)]
        job = read_job(folder) or {}
        try:
            asked = (json.loads((RUNS / f"{run_key(folder)}.result").read_text()).get("asked") or {}).get("question")
        except (OSError, ValueError):
            asked = None
        if asked and not out:
            phonequeue.want_restore(RUNS, job.get("chat") or "")
        else:
            out += freed[-1:]
    return out


def carry_on_with(folder: Path, job: dict, late: list[str], team_round: int = 0, both: str = "",
                  second_done: bool = False, tell: bool = True) -> bool:
    """Start a follow-up in the same chat with the messages the job never read, as if sent just after it finished.
    team_round: the teammate's review round this follow-up answers (Team mode), so the reviews stop in time.
    both: "merge" for a Both review's last step (the lead merges the two reviews, read only).
    second_done: the second opinion already ran in this chain (team.SECOND_ASK): the follow-up gets none."""
    opts = {k: job.get(k) or DEFAULTS[k] for k in ("model", "effort", "budget", "mode")}
    try:
        start(folder, "\n\n".join(late), True, opts, foreground=False, chat=job.get("chat"), team_round=team_round,
              internal=True, both=both, **({"second_done": True} if second_done else {}))
    except SystemExit as exc:  # refused (a plan chat without a Claude sign-in): say so rather than lose them
        if not tell:  # (a review beside his answer: it looks again, or keeps them for his next message)
            return False
        notify(folder, {**job, "result": f"Your message wasn't read before the job ended, and a follow-up couldn't start: {exc}",
                        "summary": one_line(f"Message not read; follow-up refused: {exc}", 170)})
        return False
    _VIEWS["at"] = 0.0
    return True


# ---------- a card's review beside his reply (Rohit, 2026-11-25) ----------
# "chatgpt asked..i respond now we need to wait for gemini before chatgpt proceed... start on what user said..then when
# gemini responds..chatgpt looks into that... like seamless". When the lead ends its turn on a card in Team mode, the job
# ends at once (his card shown, the lane free), and this same process carries on as the teammate's reviewer: its lines go
# to runs/review-<chat>.log, the page shows them from runs/review-<chat>.json, and its points reach the lead in whatever
# state the chat is in when they're ready (deliver_beside).

_BESIDE: dict = {}  # run_job leaves the review here; review_beside_pending runs it once run_job has returned
_TEAM_LOG: dict = {}  # folder -> the log the teammate's lines go to instead of the lane's (the lane is the next run's)


def team_log(folder: Path) -> Path:
    return _TEAM_LOG.get(str(folder)) or log_file(folder)


def review_beside_on() -> bool:
    """Settings "review_beside" (on): a card's review runs beside his reply instead of holding it."""
    return bool(CONFIG.get("review_beside", True))


def side_review_file(chat: str, pid: int | None = None) -> Path:
    """This process's files for a review beside his answer in this chat (.json for the page, .log, .status, .err): one
    set per process, so a second card's review in the same chat never clears or deletes the first's."""
    return RUNS / f"review-{chat}-{pid or os.getpid()}.json"


def _side_live(d) -> bool:
    """A side review's record is still its running process: alive, and started since this Mac booted (a pid reused after
    a crash or a restart isn't it)."""
    if not isinstance(d, dict) or not alive(d.get("pid")):
        return False
    boot = boot_time()
    return not (boot and float(d.get("began") or 0) < boot)


_REVIEW_NAMES = {"key": None, "names": []}


def _review_files(chat: str) -> list:
    """runs/review-<chat>-*.json, from one listing of the runs folder kept until the folder changes (2026-12-03: a glob
    per chat over its ~2,700 files, 241 chats each time the list was built, was 80% of the chat list's time; Rohit:
    "this loading chats is too slow")."""
    try:
        key = (str(RUNS), os.stat(RUNS).st_mtime_ns)
    except OSError:
        return []
    if _REVIEW_NAMES["key"] != key:
        try:
            names = sorted(n for n in os.listdir(RUNS) if n.startswith("review-") and n.endswith(".json"))
        except OSError:
            names = []
        _REVIEW_NAMES.update(key=key, names=names)
    head = f"review-{chat}-"
    return [RUNS / n for n in _REVIEW_NAMES["names"] if n.startswith(head)]


def side_reviews(chat: str | None) -> list:
    out = []
    for f in _review_files(chat) if chat else []:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if _side_live(d):
            out.append({**d, "_file": f})
    return sorted(out, key=lambda d: float(d.get("began") or 0))


def side_review(chat: str | None) -> dict | None:
    """The review running beside his answer in this chat (the latest, if two), for the page: {"partner", "lead",
    "began", "kind", "what"}; None when there is none, or its process is gone."""
    live = side_reviews(chat)
    if not live:
        return None
    d = live[-1]
    try:
        st = json.loads(d["_file"].with_suffix(".status").read_text())
    except (OSError, ValueError):
        st = {}
    what = str((st or {}).get("what") or "") if not (st or {}).get("done") else ""
    return {"partner": d.get("partner"), "lead": d.get("lead"), "began": d.get("began"), "kind": d.get("kind") or "review",
            "what": what}


def chat_ran_since(chat: str | None, t: float) -> bool:
    """A run of this chat started after t (running now or ended since)."""
    if not chat:
        return False
    rec = chats.load(RUNS, chat) or {}
    if float((rec.get("last") or {}).get("started") or 0) > t:
        return True
    lane = running_lane_of_chat(Path(rec.get("folder") or ROOT), chat)
    return bool(lane is not None and float((read_job(lane) or {}).get("started") or 0) > t)


def stop_beside(chat: str | None) -> bool:
    """His Stop on the chat stops the reviews running beside his answer too (they would otherwise send their points
    on); with nothing else running, his Stop stops them alone. Only a process that is still ai's job process."""
    stopped = False
    for d in side_reviews(chat):
        pid = int(d.get("pid") or 0)
        if not pid or pid == os.getpid():
            continue
        try:
            cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            cmd = ""
        if "ai.py" not in cmd:
            continue
        try:
            os.kill(pid, signal.SIGINT)
            stopped = True
        except OSError:
            pass
    return stopped


def review_beside_pending(own_err: bool = False) -> None:
    """own_err (the job process): its errors go to runs/review-<chat>-<pid>.err from here on, since the lane's .job.err
    is the next run's once his answer starts one (start removes it)."""
    b = dict(_BESIDE)
    _BESIDE.clear()
    if not b:
        return
    chat = b["job"].get("chat")
    try:  # his Stop is a KeyboardInterrupt from here on, wherever it lands (the lead's stop passer is for a dead child now)
        signal.signal(signal.SIGINT, signal.default_int_handler)
    except ValueError:  # (not the main thread: a test)
        pass
    if own_err and chat:
        try:
            err = open(side_review_file(chat).with_suffix(".err"), "a")
            sys.stderr.flush()
            os.dup2(err.fileno(), 2)
        except OSError:
            pass
    where = None
    try:
        where = review_beside(**b)
    except KeyboardInterrupt:  # his Stop (stop_beside): nothing more goes to the lead
        pass
    except Exception:  # noqa: BLE001  (the lead's job has ended already: only the review is lost, and said so)
        import traceback
        print(f"review beside his reply failed:\n{traceback.format_exc()}", file=sys.stderr)
        where = ""  # (a card-less turn is still told as finished below)
    finally:
        _TEAM_LOG.pop(str(b["folder"]), None)
        if b["job"].get("checking"):
            settle_checking(b["folder"], b["job"], where)
        if chat:
            mine = side_review_file(chat)
            mine.unlink(missing_ok=True)
            try:
                err = mine.with_suffix(".err")
                if err.exists() and not err.stat().st_size:
                    err.unlink()
            except OSError:
                pass
            _views_changed()


def settle_checking(folder: Path, job: dict, where: str | None) -> None:
    """A card-less turn's review beside it has ended: the list stops showing it as checking (the lane's job file, while
    it is still this job's), and, when nothing carries the chat on (approved, no points to send, or the review failed)
    and no run of his started meanwhile, the "done" notice that run_job held back, and the overnight queue moves.
    where: deliver_beside's answer, or None when he stopped the review (no notice: he did it)."""
    lane = folder  # (run_job's own lane)
    try:
        with chats.locked(RUNS):  # (start writes a new run to this lane under the same lock: never put back over it)
            on_disk = read_job(lane) or {}
            if on_disk.get("started") == job.get("started") and on_disk.get("checking"):
                on_disk.pop("checking", None)
                write_job(lane, on_disk)
            rec = chats.load(RUNS, job.get("chat") or "") or {}
            last = rec.get("last") or {}
            if rec and last.get("checking") and float(last.get("ended") or 0) == float(job.get("ended") or 0):
                last.pop("checking", None)
                rec["last"] = last
                chats.save(RUNS, rec)
    except Exception as exc:  # noqa: BLE001  (the flag only counts while the review's file lives: side_review)
        print(f"checking flag not cleared: {exc}", file=sys.stderr)
    _views_changed()
    if where not in ("", "held") or chat_ran_since(job.get("chat"), float(job.get("ended") or 0)):
        return  # a follow-up or his run carries the chat on: its own end tells him; or he stopped it
    told = job if where == "" else {**job, "summary": one_line(
        f"{job.get('summary') or 'Done'} · its review's points wait for your next message (the follow-up couldn't start)", 220)}
    try:
        notify(lane, told)
        remote.notify_phone(sys.modules[__name__], lane, told)
    except Exception as exc:  # noqa: BLE001
        print(f"done notice failed: {exc}", file=sys.stderr)
    if job.get("status") in ("done", "hit cap"):
        start_next_in_queue(lane)


def review_beside(folder: Path, job: dict, result: dict, mate: str, lead: str, take: dict | None) -> str | None:
    """The teammate reviews the lead's turn that ended on a card, while his reply (if he sends one) is already being
    worked on; then a second opinion when it approves and that's on. Delivered by deliver_beside. None: he stopped it."""
    import team
    chat = job["chat"]
    log = side_review_file(chat).with_suffix(".log")
    log.write_text("")
    log.with_suffix(".status").unlink(missing_ok=True)
    _TEAM_LOG[str(folder)] = log
    if take is not None:
        take["beside"] = True
    side = {"pid": os.getpid(), "chat": chat, "partner": mate, "lead": lead, "began": time.time(),
            "after": job.get("ended"), "kind": "review"}
    safefile.write_atomic(side_review_file(chat), json.dumps(side))
    _views_changed()
    found_take = take_for_review(folder, take, reraise=True)  # (his Stop meanwhile: review_beside_pending ends it)
    review = teammate_turn(folder, job, mate, lead, "review", "", result, take=found_take, beside=True)
    if review is None:  # he stopped it (his Stop on the chat stops this too): nothing goes to the lead
        return None
    check = {k: review.get(k) for k in ("partner", "verdict", "text", "round", "error")}
    second = None
    if (review.get("verdict") == "approved" and not job.get("second_done") and not is_ask(folder)
            and second_wanted(job)):
        keep_beside_check(job, dict(check))  # its approval shows now, not once the second opinion is done too
        third = team.third_engine(lead, mate) or ""
        safefile.write_atomic(side_review_file(chat), json.dumps({**side, "partner": third, "kind": "second",
                                                                    "began": time.time()}))
        _views_changed()
        second = second_opinion(folder, job, mate, lead, result, review, beside=True)
        if second is None:  # he stopped it: the teammate's approval stays, nothing goes to the lead
            check["second"] = {"partner": third, "verdict": "error", "error": "You stopped the second opinion before it finished."}
            keep_beside_check(job, check)
            return None
        check["second"] = {k: second.get(k) for k in ("partner", "verdict", "text", "error", "model", "effort")}
        check["second"]["after"] = mate
    return deliver_beside(folder, job, review, second, check, lead, mate)
    return check


def keep_beside_check(job: dict, check: dict) -> None:
    """The review's card under the answer it checked, kept in the chat (team_checks, and last while that answer is still
    the last): this job's entry replaced, so the second opinion's verdict joins the teammate's approval drawn earlier.
    A held one (points waiting for his reply) shows on that answer as before ("These points go to … with your reply")."""
    chat = job["chat"]
    with chats.locked(RUNS):
        rec = chats.load(RUNS, chat) or {}
        if not rec:
            return
        at = job.get("ended")
        rec["team_checks"] = [c for c in rec.get("team_checks") or [] if not (isinstance(c, dict) and c.get("at") == at)]
        if float((rec.get("last") or {}).get("ended") or 0) == float(at or 0):
            rec["last"] = {**(rec.get("last") or {}), "team_check": check}
        rec["team_checks"] = chats.kept_checks({**rec, "last": {}}, {"ended": at, "team_check": check,
                                                                     "result": job.get("result")})
        chats.save(RUNS, rec)
    _views_changed()


BESIDE_WAIT = 20.0  # how long a review beside his answer watches for his reply starting a run (start's slow first steps)


def deliver_beside(folder: Path, job: dict, review: dict, second: dict | None, check: dict, lead: str, mate: str) -> str:
    """Where a review that ran beside his reply goes, by the state the chat is in now. Its check is kept for the page
    (drawn under the answer it checked, as an approved one always is). Points for the lead (changes or unclear, from
    the review, or the second opinion's once it approved), only while Team is still on in the chat:
      "working": a run of this chat is working (his reply): into its inbox, read after its current step;
      "pending": he hasn't answered the card yet, or his reply's run ended on a new card: they wait and go with his
                 reply, as before (team_pending), shown on the answer while it's the last;
      "after":   his reply was answered meanwhile (no new card): a short follow-up turn takes them;
      "stopped": the run on his reply was stopped or failed: they wait for his next message (team_pending).
    "" when nothing went to the lead (approved, or Team off)."""
    import team
    chat = job["chat"]
    rec = chats.load(RUNS, chat) or {}
    there = Path(rec.get("folder") or folder)
    src, second_after, round_no = None, "", review.get("round") or 1
    if review.get("verdict") in ("changes", "unclear") and review.get("text"):
        src = review
    elif second and second.get("verdict") in ("changes", "unclear") and second.get("text"):
        src, second_after = second, mate
    if src is None or src is second:  # an approved review (and its second opinion, if any) is drawn under the answer
        keep_beside_check(job, {k: v for k, v in check.items() if not (k == "second" and src is second)})
    if src is None:
        return ""
    if not rec.get("team"):  # Team switched off meanwhile: the chat goes on alone, nothing is sent
        return ""
    rounds = rounds_shown(chat, round_no)

    def note(how: str = "", held: bool = False, card: str = "") -> str:
        return team.review_note(src["partner"], src["text"], round_no, rounds, lead=lead, held=held,
                                mode=src.get("mode") or "", second_after=second_after, beside=how,
                                final=chain_used(chat) >= CHAIN_MAX, card=card)  # (no review can follow: said as the last)
    held_check = ({**check, "held": True} if src is review else
                  {**check, "second": {**(check.get("second") or {}), "held": True}})
    after = float(job.get("ended") or 0)
    deadline = time.time() + BESIDE_WAIT
    while True:
        lane = running_lane_of_chat(there, chat)
        if lane is not None and float((read_job(lane) or {}).get("started") or 0) > after:
            # its job process launched (its pid written): before that, start may still clear the lane's inbox
            for _ in range(60):
                j = read_job(lane) or {}
                if j.get("pid") and alive(j["pid"]):
                    break
                time.sleep(0.5)
            safefile.append_line(inbox_file(lane), note("working").replace("\n", "\x1f"))
            return "working"
        rec = chats.load(RUNS, chat) or {}
        last = rec.get("last") or {}
        if card_holds_points(job) and not chat_ran_since(chat, after) and float(last.get("ended") or 0) <= after + 1:
            # his card is still waiting: the points go with his reply (start reads team_pending), as before
            chats.update(RUNS, chat, team_pending={"note": note(held=True), "round": round_no, "beside": after})
            keep_beside_check(job, held_check)
            # his reply may be starting now (start reads team_pending before its run is written): one that starts
            # without having taken them gets them in its inbox instead
            took = None
            while time.time() < deadline:
                time.sleep(2)
                if chat_ran_since(chat, after):
                    with chats.locked(RUNS):
                        rec = chats.load(RUNS, chat) or {}
                        tp = rec.get("team_pending")
                        took = not (isinstance(tp, dict) and tp.get("beside") == after)
                        if not took:
                            rec.pop("team_pending", None)
                            chats.save(RUNS, rec)
                    break
            if took is None or took:
                return "pending"  # still waiting for him, or his reply took them
            continue
        if last.get("status") in ("done", "hit cap") and not card_holds_points(last):  # (ai's offer card doesn't hold)
            sd = bool(second_after or job.get("second_done"))
            # (a turn without a card, nothing from him since: the points go back as a held review's did, plain)
            how = "after" if chat_ran_since(chat, after) else ""
            if carry_on_with(there, {**job, **{k: last.get(k) for k in ("model", "effort") if last.get(k)}},
                             [note(how, card=offer_card(last))], team_round=min(round_no, rounds - 1) if second_after else round_no,
                             second_done=sd, tell=False):
                return "after"
            if time.time() < deadline:  # a run started meanwhile (refused): look again
                time.sleep(2)
                continue
            # (no early return for a card job: this branch runs for one only after his reply ran, or for ai's offer
            # card; either way the points must not vanish: the second review of the Team offer-card fix, 2026-12-05)
            # a turn without a card: the follow-up couldn't start (a lapsed sign-in, every lane busy). The points wait
            # for his next message, shown on the answer, and the "done" notice says so (the xhigh review 2026-11-28:
            # they were dropped and "done" told as if it had passed)
            chats.update(RUNS, chat, team_pending={"note": note(held=True), "round": round_no, "beside": after})
            keep_beside_check(job, held_check)
            return "held"
        # his reply's run ended on a new card, or was stopped or failed: they wait for his next message
        chats.update(RUNS, chat, team_pending={"note": note(held=True), "round": round_no, "beside": after})
        return "pending" if last.get("asked") else "stopped"

def _outside_work(folder: Path, w: dict) -> bool:
    """An edit to the lead's own notes or a scratch file, not to his project: not worth a review (2026-11-10: a turn
    that only edited Claude's memory notes got a full ChatGPT review about their wording)."""
    path = str(w.get("exact") or "").strip()
    if not path.startswith("/"):
        return False
    notes = str(Path.home() / ".claude") + "/"
    scratch = ("/tmp/", "/private/tmp/", "/private/var/folders/")
    return (path.startswith(notes) or path.startswith(scratch)) and not path.startswith(str(Path(folder).resolve()) + "/")


def _just_stops(w: dict) -> bool:
    """A command that only stops processes or servers (kill, pkill, launchctl unload): nothing to review."""
    cmd = str(w.get("exact") or "").lstrip("$ ").strip()
    parts = [p.strip() for p in re.split(r"&&|;|\|\||\n", cmd) if p.strip()]
    stop = re.compile(r"^(?:sudo\s+)?(?:kill|pkill|killall|launchctl\s+(?:unload|bootout|stop|remove))\b|^(?:sleep|echo|true)\b")
    return bool(parts) and all(stop.match(p) for p in parts)


def worth_review(folder: Path, job: dict, result: dict) -> bool:
    """Whether the teammate should check this job: it changed the project's files, or ran a command that changes
    something (a build, an install on the phone). A turn that only read and answered isn't reviewed (it would cost
    both plans for nothing); his "@..." question for the teammate is answered before it, and he can ask it again."""
    from blocks import only_reads
    if any(w.get("tool") == "Bash" and not only_reads(str(w.get("exact") or "").lstrip("$ ")) and not _just_stops(w)
           or w.get("tool") in ("Edit", "Write", "MultiEdit", "Delete") and not _outside_work(folder, w)
           for w in result.get("work") or []):
        return True
    if not job.get("snapshot"):  # not a git project: no way to tell, so it is reviewed
        return True
    try:  # the files now against the job's start snapshot (a file that was there both times doesn't count)
        return undo.changed_since(folder, job["snapshot"])
    except Exception:
        return True


def plan_rounds() -> int:
    """Plan first: how many times the teammate critiques the plan before the lead shows him the final one (Settings
    "plan_rounds", 2)."""
    try:
        return max(1, min(4, int(CONFIG.get("plan_rounds") or 2)))
    except (TypeError, ValueError):
        return 2


# Both review's teammate, as it works: the window shows it under the lead's working line (2026-11-09, Rohit: "how to
# know if they both working"; its steps went to the log only). runs/<key>.both.json:
# {"partner", "began", "steps", "doing", "phase": "own" | "done" | "check", "at"}
def both_live_file(folder: Path) -> Path:
    return RUNS / f"{run_key(folder)}.both.json"


def both_live(folder: Path) -> dict | None:
    try:
        d = json.loads(both_live_file(folder).read_text())
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _both_live_write(folder: Path, d: dict) -> None:
    try:
        f = both_live_file(folder)
        tmp = f.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps({**d, "at": time.time()}))
        tmp.replace(f)
    except OSError:
        pass  # only the window's line: never the review


BOTH_FILES = re.compile(r"[\w./-]+?\.(?:mjs|cjs|js|jsx|ts|tsx|kt|kts|java|py|swift|json|md|html|css|gradle|xml|sh|go|rs|c|h|cpp)\b")


def both_doing(line: str) -> str:
    """A teammate's step in plain words: which files it reads, or what kind of check it runs."""
    text = " ".join(str(line or "").split())
    names = []
    for m in BOTH_FILES.findall(text):
        base = m.rsplit("/", 1)[-1]
        if base not in names and not base.startswith("."):
            names.append(base)
    if re.search(r"\b(node|python3?|gradlew?|npm|pytest|unittest|swift|kotlinc|go test|cargo)\b", text) and \
            not re.match(r"^(cat|nl|sed|head|tail|wc|rg|grep|ls)\b", text):
        return "running a check" + (f" on {names[0]}" if names else "")
    if names:
        return "reading " + ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")
    if re.match(r"^(rg|grep|find|git grep)\b", text):
        return "searching the code"
    if re.match(r"^git\b", text):
        return "looking at git"
    if re.match(r"^(ls|pwd|cd)\b", text):
        return "looking around the project"
    return "thinking it through" if not re.match(r"^[\w./-]+( |$)", text) else "working"


def wants_take(job: dict) -> bool:
    """Team, one flow (team.TAKE_ASK): the teammate works out its own take on each request of his, beside the lead.
    Not on ai's own follow-ups (a review's points, an answer), an "@..." question, a /command, a one-word reply like
    "Build it" or "ok", or with the setting "team_take" off."""
    task = (job.get("task") or "").strip()
    return bool(job.get("team") and job.get("chat") and not job.get("plan") and not job.get("both")
                and not job.get("together") and not (job.get("team_round") or 0) and CONFIG.get("team_take", True)
                and len(task) >= 25 and not task.startswith(("(From ", "@", "/")))


def take_begin(folder: Path, job: dict, work: Path, partner: str, lead: str) -> dict:
    """The teammate's own take on his request, in a thread of this process beside the lead's run: a fresh
    conversation with his words, the chat so far and the notes on his feedback, nothing of the lead's work. Shown under
    the lead's working line (runs/<key>.both.json, kind "take")."""
    import threading
    import team
    import agent as runner
    out = runner.Out(str(log_file(folder)))
    name = team.NAMES[partner]
    mate = team.partner_choice(RUNS, job.get("chat"), partner, CONFIG)
    holder = {"partner": partner, "lead": lead, "found": None, "began": time.time(), "delivered": False,
              "lock": threading.Lock()}
    history = []
    if job.get("resume_id"):
        try:
            history = chats.transcript(job["resume_id"], 2000)[0]
        except Exception:
            history = []
    task, pics = team.his_pictures((job.get("task") or "").strip()[:6000], NAME)  # his pictures, as pictures
    prompt = team.TAKE_ASK.format(owner=NAME, lead=team.NAMES[lead], task=task,
                                  history=(team.history_part(history, 16_000) + "\n") if history else "",
                                  notes=team.notes_part(folder))
    out.print(f"  [bold]🤝 {name}[/] [dim]works out its own take, at the same time[/]")
    live = holder["live"] = {"partner": name, "began": holder["began"], "steps": 0, "doing": "starting", "phase": "own",
                             "kind": "take"}
    _both_live_write(folder, live)
    job["take"] = True  # the window shows its line under the lead's (webapp._mate_live)
    write_job(folder, job)

    def say(line: str) -> None:
        if holder.get("beside"):  # the review beside his answer waits for it now: the lane is the next run's
            return
        out.print(f"     [dim]{name} (its own take): {one_line(line, 150)}[/]")
        live.update(steps=live["steps"] + 1, doing=both_doing(line))
        _both_live_write(folder, live)

    def go():
        try:
            holder["found"] = team.run_consult(partner, work, prompt, mate["model"], mate["effort"], None, say, NAME,
                                               lead, timeout=20 * 60, meter=(RUNS, job.get("chat")), pictures=pics or None)
        except BaseException as exc:  # (a stop ends this process anyway)
            holder["found"] = {"text": "", "session": None, "steps": [], "error": f"{type(exc).__name__}: {exc}"}
        failed = not ((holder["found"] or {}).get("text") or "").strip()
        live.update(phase="done", doing="didn't finish" if failed else "finished", ended=time.time())
        if not holder.get("beside"):  # (once the review runs beside his reply, the lane's live line is the next run's)
            _both_live_write(folder, live)
        take_deliver(folder, holder)
    holder["thread"] = threading.Thread(target=go, daemon=True)
    holder["thread"].start()
    return holder


def take_deliver(folder: Path, holder: dict) -> bool:
    """Its take into the lead's inbox (read after the lead's current step), once it's ready and while the lead still
    works; once only. A take it never read still reaches it with the review's points (leftover_messages)."""
    import team
    with holder["lock"]:
        text = ((holder.get("found") or {}).get("text") or "").strip()
        child = holder.get("child")
        if holder["delivered"] or not text or child is None or child.poll() is not None:
            return False
        holder["delivered"] = True
    try:
        say(folder, team.take_note(holder["partner"], text, NAME), quiet=True)
    except SystemExit:  # the lead finished in that moment: the review gets it instead
        holder["delivered"] = False
        return False
    import agent as runner
    runner.Out(str(log_file(folder))).print(f"  [bold green]🤝 {team.NAMES[holder['partner']]}'s own take[/] [dim]sent to "
                                            f"{team.NAMES[holder['lead']]} mid-task[/]")
    holder["live"].update(doing="sent")
    _both_live_write(folder, holder["live"])
    return True


def take_lost(holder: dict | None, job: dict, late_take: str = "") -> str:
    """Why the teammate's own take never reached the lead or the review, for a line under the chat; "" when it did, when
    there was none, or when he stopped the run himself."""
    if not holder or job.get("status") == "stopped":
        return ""
    import team
    name = team.NAMES[holder["partner"]]
    found = holder.get("found")
    text = ((found or {}).get("text") or "").strip()
    if text and (holder.get("delivered") or late_take):
        return ""
    if job.get("status") != "done":
        return f"{name}'s own take wasn't used: the run {job.get('status')}"
    if found is None:
        return f"{name}'s own take wasn't used: it was still being worked out when the run ended"
    if not text:
        return f"{name}'s own take didn't come back ({one_line(found.get('error') or 'no answer', 140)})"
    return f"{name}'s own take wasn't used: the run carried on another way"


def take_for_review(folder: Path, holder: dict | None, reraise: bool = False) -> str:
    """The teammate's own take for its review, when the lead finished before it arrived: waited for (at most 10
    minutes; he can stop it). "" when it was delivered, never started, or didn't come back.
    reraise: his Stop ends the caller too (a review beside: else it went on to review and send its points, the xhigh
    review 2026-11-28)."""
    if not holder or holder.get("delivered"):
        return ""
    import team
    import agent as runner
    if holder["thread"].is_alive():
        out = runner.Out(str(team_log(folder)))
        out.working(f"Waiting for {team.NAMES[holder['partner']]}'s own take…")
        old = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            holder["thread"].join(10 * 60)
        except KeyboardInterrupt:
            if reraise:
                raise
            return ""
        finally:
            signal.signal(signal.SIGINT, old)
    with holder["lock"]:
        if holder["delivered"]:
            return ""
        holder["delivered"] = True  # it goes with the review now, not into the inbox as well
    return ((holder.get("found") or {}).get("text") or "").strip()


def ask_mate_session(chat: str | None, partner: str) -> str | None:
    """Ask both: the teammate's own thread in this chat, so a follow-up carries on its conversation."""
    return ((chats.load(RUNS, chat or "") or {}).get("ask_mates") or {}).get(partner)


def keep_ask_mate_session(chat: str | None, partner: str, session: str | None) -> None:
    if chat and session:
        rec = chats.load(RUNS, chat) or {}
        chats.update(RUNS, chat, ask_mates={**(rec.get("ask_mates") or {}), partner: session})


def both_begin(folder: Path, job: dict, work: Path, partner: str, lead: str, plan: bool = False,
               ask: bool = False) -> dict:
    """Both review: the teammate's own review, started beside the lead's job in a thread of this process. It can't
    see the lead's work and the lead can't see its own until both are done (both_end). Its steps go in the job's log
    only: the window's working line is the lead's."""
    import threading
    import team
    import agent as runner
    out = runner.Out(str(log_file(folder)))
    name = team.NAMES[partner]
    mate = team.partner_choice(RUNS, job.get("chat"), partner, CONFIG)
    holder = {"partner": partner, "lead": lead, "found": None, "began": time.time(), "model": mate["model"], "plan": plan,
              "ask": ask}
    task = job.get("task") or ""
    if plan:  # Plan together: its own plan of his request (without ai's note to the lead)
        task = team.TOGETHER_START_RE.sub("", task, count=1)
    if ask and partner == "claude" and team.claude_tight():  # Claude's week nearly out: a lighter Claude answers
        holder["model"] = mate["model"] = team.LIGHT_CLAUDE
        mate["effort"] = None
    if ask:  # Ask both: his message as he wrote it; the teammate's own thread in this chat remembers the rest
        task = team.ASK_START_RE.sub("", task, count=1)
        task, pics = team.his_pictures(task, NAME)  # his pictures go to the teammate as pictures, as they do to the lead
        prompt = team.ASK_MATE.format(owner=NAME, lead=team.NAMES[lead], task=task)
        session = ask_mate_session(job.get("chat"), partner)
        rules = (team.ASK_TEAM_RULES.format(me=name, lead=team.NAMES[lead], owner=NAME, partner=team.NAMES[lead])
                 + "\n\n" + team.ask_memory(NAME))  # his About me and pinned decisions
    else:
        task, pics = team.his_pictures(task, NAME)  # (2026-11-29: only Ask both sent them)
        prompt = (team.TOGETHER_ASK if plan else team.BOTH_ASK).format(owner=NAME, lead=team.NAMES[lead], task=task,
                                                                       notes=team.notes_part(folder))
        session, rules = None, None
    verb = "answers" if ask else "plans" if plan else "reviews"
    out.print(f"  [bold]{'💬' if ask else '🧭' if plan else '🔍'} {name}[/] [dim]{verb} the same thing on its own, at the same time[/]")
    live = holder["live"] = {"partner": name, "began": holder["began"], "steps": 0, "doing": "starting", "phase": "own",
                             **({"kind": "plan"} if plan else {"kind": "ask"} if ask else {})}
    _both_live_write(folder, live)

    def say(line: str) -> None:
        out.print(f"     [dim]{name} (on its own): {one_line(line, 150)}[/]")
        live.update(steps=live["steps"] + 1, doing=both_doing(line))
        _both_live_write(folder, live)

    def lead_asked_first() -> bool:
        """Ask both: wait until the lead is actually working (15 s) before starting, so a card it asks him first
        (team.ASK_START) doesn't leave the teammate researching for nothing; True when it ended on such a card."""
        began = time.time()
        while time.time() - began < 15:
            child = holder.get("child")
            if child is not None and child.poll() is not None:  # the lead already ended: a card first, or a quick answer
                try:
                    return asked_before_answering(json.loads((RUNS / f"{run_key(folder)}.result").read_text()))
                except (OSError, ValueError):
                    return False
            time.sleep(0.5)
        return False

    def go():
        if ask and lead_asked_first():
            holder["found"] = {"text": "", "session": session, "steps": [], "error": None, "skipped": True}
            live.update(phase="done", doing="waits for his answer", ended=time.time())
            _both_live_write(folder, live)
            return
        try:  # a fresh conversation (Ask both: its own thread in this chat): nothing of the lead's; at most 45 minutes
            holder["found"] = team.run_consult(partner, work, prompt, mate["model"], mate["effort"], session, say, NAME,
                                               lead, timeout=45 * 60, meter=(RUNS, job.get("chat")), rules=rules,
                                               web=True if ask else None,  # (None: a project chat's own setting)
                                               pictures=pics or None)
            if ask:
                keep_ask_mate_session(job.get("chat"), partner, (holder["found"] or {}).get("session"))
        except BaseException as exc:  # (a stop ends this process anyway)
            holder["found"] = {"text": "", "session": None, "steps": [], "error": f"{type(exc).__name__}: {exc}"}
        failed = not ((holder["found"] or {}).get("text") or "").strip()
        live.update(phase="done", doing="didn't finish" if failed else "finished", ended=time.time())
        _both_live_write(folder, live)
    holder["thread"] = threading.Thread(target=go, daemon=True)
    holder["thread"].start()
    return holder


# Ask both: a card holds the teammate's answer only when the lead asked him BEFORE answering (team.ASK_START: "call
# ask_rohit right away, before researching"). A card after a full answer (ai's own offer nudge, agent.OFFER_NOTE, or
# one the lead added at the end) must not: on 2026-12-05 a recommendations chat got Claude's 5 picks plus an offer card,
# and ChatGPT's finished answer was hidden "until his reply" (since 6f778b5, 2026-11-16, when the hold came in and
# never looked at the offer cards of 2d68f38). A card from ai's own offer nudge (the runners save "offered": the nudge
# only comes after an answer with no card) = answered first. A card with no step before it (nothing looked up) = asked
# first, however long its explanation (ASK_RULE wants one; a real ask-first run was 566 characters: review round 2).
# After steps: an answer of ASK_FIRST_MAX or more = answered first; a web search alone is not (a lead may look once,
# then ask first: review round 1).
ASK_FIRST_MAX = 600  # characters: an ask-first message is a few lines; an answer is longer
ASK_NOT_STEPS = ("ask_rohit", "answer_rohit")  # (the card itself; codex names them bare, Claude mcp__ai__…)


# A real question about the work can match the offer wording too ("Should I keep the old layout?"; the recommendations
# card's "Mostly skip them"): in Team mode an offer card has the answers OFFER_NOTE asks for, one that starts the new
# work and one that turns it down ("Start it" and "Not now"), each at the start of its label. Any other card is his
# decision and still holds the points (safe: as before this fix).
OFFER_START = re.compile(r"^\s*(start|do it|do that|go ahead|yes|add|build|make|find|write|set (it )?up)\b", re.I)
OFFER_ANSWER = re.compile(r"^\s*(not now|not yet|maybe later|later|no thanks|no need|skip (it|for now))\b", re.I)


def is_offer_card(r: dict | None) -> bool:
    """The run ended on ai's own offer card: asked after the nudge with no message from him since (the runners'
    "offered"), with an answer that starts the offered work and one that turns it down (OFFER_START, OFFER_ANSWER)."""
    asked = (r or {}).get("asked")
    if not ((r or {}).get("offered") and isinstance(asked, dict)):
        return False
    opts = [str(o) for o in asked.get("options") or []]
    return any(OFFER_START.search(o) for o in opts) and any(OFFER_ANSWER.search(o) for o in opts)


def card_holds_points(r: dict | None) -> bool:
    """Team mode: whether the run's open card holds its teammate's points until his reply. ai's own offer card
    (agent.OFFER_NOTE: "Start it / Not now" on new work, is_offer_card) doesn't: the review's points are about the
    work just done, so they go back at once and the lead asks the offer again after the fix (2026-12-05: the review of
    the Ask both fix found the same mistake here; the hold, from 2026-11-07, never told them apart)."""
    return bool((r or {}).get("asked")) and not is_offer_card(r)


def offer_card(r: dict | None) -> str:
    """The question of ai's own offer card the run ended on, for the review note (team.REVIEW_CARD); "" otherwise."""
    return str(r["asked"].get("question") or "") if is_offer_card(r) else ""


def reasked_offer(task: str, result: dict) -> bool:
    """A fix turn's card that asks his offer again (team.REVIEW_CARD told it to, "with the same question"): still ai's
    offer, so a later round's points don't wait on it (the Team fix's review: round 2 was held again). The question
    must match; a reworded one, or any other card, holds as a real one."""
    import team
    m = team.REVIEW_CARD_RE.search(task or "")
    asked = (result or {}).get("asked")
    if not m or not isinstance(asked, dict):
        return False
    norm = lambda s: re.sub(r"\W+", " ", str(s)).strip().lower()  # noqa: E731
    return norm(asked.get("question")) == norm(m.group(1))


def asked_before_answering(result: dict) -> bool:
    """Ask both: True when the lead's run ended on a card it asked before answering (the teammate's answer then waits
    for his reply); False with no card, a card from ai's offer nudge, or one after steps and an answer of
    ASK_FIRST_MAX or more."""
    if not (result or {}).get("asked") or result.get("offered"):
        return False
    looked = any(not str((w or {}).get("tool") or "").endswith(ASK_NOT_STEPS) and (w or {}).get("tool") != "ai"
                 for w in result.get("work") or [])  # ("ai": ai's own notes in a codex lead's steps)
    return not looked or len((result.get("result") or "").strip()) < ASK_FIRST_MAX


def both_end(folder: Path, job: dict, holder: dict, result: dict) -> dict | None:
    """Both review, once the lead is done: wait for the teammate's own review, have it check the lead's findings,
    and return {"note"} for the lead's last step (team.both_note), or None if he stopped it meanwhile."""
    import team
    import agent as runner
    out = runner.Out(str(log_file(folder)))
    partner, lead = holder["partner"], holder["lead"]
    name, lead_name = team.NAMES[partner], team.NAMES[lead]
    plan = bool(holder.get("plan"))  # Plan together: plans, not reviews (same steps)
    ask = bool(holder.get("ask"))  # Ask both: answers
    what, icon = ("answer", "💬") if ask else ("plan", "🧭") if plan else ("review", "🔍")
    asked_first = ask and asked_before_answering(result)  # Ask both: the lead asked him first (team.ASK_START): no merge now
    old = signal.signal(signal.SIGINT, signal.default_int_handler)  # ai stop: stop waiting, cleanly
    try:
        if holder["thread"].is_alive():
            out.print(f"  [dim]{icon} {lead_name} is done; waiting for {name}'s own {what}[/]")
            out.working(f"Waiting for {name}'s own {what}…")
            while holder["thread"].is_alive():
                holder["thread"].join(1)
        found = holder["found"] or {"text": "", "error": "no answer"}
        if ask and (found.get("text") or "").strip():  # what it learned about him (team.remember_from)
            team.remember_from(found["text"], partner, job.get("chat"))
        if asked_first:  # his answer starts the round again; the teammate's own answer stays in its own thread
            out.print(f"  [dim]{icon} {lead_name} asked {NAME} first: {name}'s answer waits for his reply[/]")
            out.finished()
            return {"note": None}
        if not (found.get("text") or "").strip():
            why = one_line(found.get("error") or "no answer", 160)
            out.print(f"  [yellow]? {name}'s own {what} didn't come back: {why}[/]")
            return {"note": team.ask_missing(partner, NAME, why, lead, card=(result.get("asked") or {}).get("question") or "")
                    if ask else team.together_missing(partner, lead, NAME, why)
                    if plan else team.BOTH_MISSING.format(partner=name, why=why, owner=NAME)}
        took_min = (time.time() - holder["began"]) / 60
        out.print(f"  [bold green]{icon} {name} finished its own {what}[/] [dim]({len(found.get('steps') or [])} steps, "
                  f"{took_min:.0f} min)[/]")
        doing = (f"judges {lead_name}'s answer against its own" if ask else f"judges {lead_name}'s plan against its own"
                 if plan else f"checks {lead_name}'s findings against the code")
        out.print(f"  [bold]{icon} {name}[/] [dim]{doing}[/]")
        busy = (f"{name} is judging {lead_name}'s answer" if ask else f"{name} is judging {lead_name}'s plan" if plan
                else f"{name} is checking {lead_name}'s findings")
        out.working(busy + "…")
        _both_live_write(folder, {**holder.get("live", {}), "phase": "check"})  # the working line says it now

        def say(line: str) -> None:
            out.print(f"     [dim]{name} (checking): {one_line(line, 150)}[/]")
            out.working(f"{busy}: {one_line(line, 60)}…")
        mate = team.partner_choice(RUNS, job.get("chat"), partner, CONFIG)
        query = (team.ASK_CHECK.format(lead=lead_name, answer=result.get("result") or "") if ask
                 else team.TOGETHER_CHECK.format(lead=lead_name, plan=result.get("result") or "") if plan
                 else team.BOTH_CHECK.format(lead=lead_name, review=result.get("result") or ""))
        rules = (team.ASK_TEAM_RULES.format(me=name, lead=lead_name, owner=NAME, partner=lead_name) + "\n\n"
                 + team.ask_memory(NAME)) if ask else None
        check = team.run_consult(partner, folder, query, holder["model"], mate["effort"], found.get("session"), say, NAME,
                                 lead, timeout=20 * 60, meter=(RUNS, job.get("chat")), rules=rules,
                                 web=True if ask else None)  # (None: a project chat's own setting, team.consult)
        if ask:
            keep_ask_mate_session(job.get("chat"), partner, check.get("session") or found.get("session"))
    except KeyboardInterrupt:
        out.print(f"  [yellow]■ stopped while waiting for {name}[/]")
        out.finished()
        return None
    finally:
        signal.signal(signal.SIGINT, old)
    if not (check.get("text") or "").strip():
        out.print(f"  [yellow]? {name} couldn't check {'the answer' if ask else 'the plan' if plan else 'the findings'}: "
                  f"{one_line(check.get('error') or 'no answer', 160)}[/]")
    out.finished()
    if ask:
        team.remember_from(check.get("text") or "", partner, job.get("chat"))
        return {"note": team.ask_note(partner, lead, NAME, found["text"], check.get("text") or "",
                                      card=(result.get("asked") or {}).get("question") or "")}
    if plan:
        return {"note": team.together_note(partner, lead, NAME, found["text"], check.get("text") or "")}
    return {"note": team.both_note(partner, lead, NAME, found["text"], check.get("text") or "")}


def his_team_pictures(job: dict, his: list, round_no: int) -> list:
    """His pictures for a teammate's turn: those of the request this job answers, kept on the chat (team_pics) so the
    rounds after it, whose job is the last review's points, and the second opinion, often a family that never saw his
    request, still get them (the review of 2026-11-29). A new request of his, with pictures or none, replaces them."""
    chat = job.get("chat")
    if round_no <= 1:
        if chat:
            chats.update(RUNS, chat, team_pics=[str(p) for p in his] or None)
        return his
    if his or not chat:
        return his
    return [Path(p) for p in (chats.load(RUNS, chat) or {}).get("team_pics") or [] if Path(p).is_file()]


def plan_turn(folder: Path, job: dict, partner: str, lead: str, result: dict, round_no: int) -> dict | None:
    """Plan first: the teammate critiques the lead's plan (team.PLAN_ASK), read-only. None if he stopped it."""
    import team
    import agent as runner
    out = runner.Out(str(log_file(folder)))
    name, lead_name = team.NAMES[partner], team.NAMES[lead]
    session = result.get("session") or job.get("resume_id") or (chats.load(RUNS, job.get("chat") or "") or {}).get("session")
    history = []
    if session and round_no == 1:
        try:
            history = chats.transcript(session, 2000)[0]
        except Exception:
            history = []
    task, his = team.his_pictures((job.get("task") or "")[:5600], NAME)  # his pictures, as pictures
    his = his_team_pictures(job, his, round_no)
    brief = team.briefing(task, result.get("result") or "", result.get("work"), folder, job.get("snapshot"),
                          history, round_no, his, his=len(his))
    prompt = team.PLAN_ASK.format(lead=lead_name, owner=NAME, briefing=brief)
    out.print()
    out.print(f"  [bold]🧭 {name}[/] [dim]critiques {lead_name}'s plan (round {round_no} of {plan_rounds()})[/]")
    out.working(f"{name} is critiquing the plan…")

    def say(line: str) -> None:
        out.print(f"     [dim]{name}: {one_line(line, 150)}[/]")
        out.working(f"{name} is critiquing the plan: {one_line(line, 70)}…")

    old = signal.signal(signal.SIGINT, signal.default_int_handler)  # ai stop: cancel it, cleanly
    try:
        mate = team.partner_choice(RUNS, job.get("chat"), partner, CONFIG)
        found = team.run_consult(partner, folder, prompt, mate["model"], mate["effort"],
                                 team.partner_session(RUNS, job.get("chat") or "", partner), say, NAME, lead,
                                 meter=(RUNS, job.get("chat")), pictures=his or None)
    except KeyboardInterrupt:
        out.print(f"  [yellow]■ stopped while {name} read the plan[/]")
        out.finished()
        return None
    finally:
        signal.signal(signal.SIGINT, old)
    team.remember_partner(RUNS, job.get("chat") or "", partner, found.get("session"))
    text = found.get("text") or ""
    if text:
        out.print(f"  [bold green]🧭 {name}: {'agrees with the plan' if team.plan_agreed(text) else 'suggestions, back to ' + lead_name}[/]")
    else:
        out.print(f"  [yellow]? {name} couldn't critique the plan: {one_line(found.get('error') or 'no answer', 200)}[/]")
    out.finished()
    return {"partner": partner, "text": text, "error": found.get("error"), "round": round_no}


CHAIN_MAX = 4  # reviews between two messages he types, card answers included (same as team.CHAIN_MAX, read by checkpoints)


def chain_used(chat: str | None) -> int:
    """How many teammate reviews ran in this chat since the last message he typed (webapp._send resets it). Card
    answers don't reset it: each one restarted the rounds, and «Record touch dots» ran 28 review rounds on 5 messages."""
    try:
        return int((chats.load(RUNS, chat) or {}).get("review_chain") or 0) if chat else 0
    except (TypeError, ValueError):
        return 0


def rounds_shown(chat: str | None, round_no: int) -> int:
    """The "of M" a review note gives: the round limit, or fewer when the reviews since his last typed message are
    about to run out (then the note is the last round's: disagreements go to him)."""
    return min(team_rounds(), round_no + max(0, CHAIN_MAX - chain_used(chat)))


def is_follow_up_review_due(job: dict, result: dict) -> bool:
    """Everything but the review count would let this run be reviewed (the gate in run_job)."""
    return (not result.get("switch") and not result.get("looped") and not job.get("both")
            and (job.get("team_round") or 0) < team_rounds())


def team_rounds() -> int:
    try:
        return max(1, min(6, int(CONFIG.get("team_rounds") or 3)))
    except (TypeError, ValueError):
        return 3


_PENDING: dict = {}  # copies to merge once the list is built: {copy: the job's folder, lane and all}


def merge_later(folder: Path, job: dict) -> None:
    """A copy left by a run that ended without merging it: merged as soon as the list that found it is out, in this
    process and synchronously (a thread died with short-lived processes such as the menu bar's: review, 2026-11-08).
    Its job keeps "workdir" until it's merged, so any process that lists the chats retries it."""
    if job.get("workdir"):
        _PENDING[str(job["workdir"])] = folder  # the lane path itself: its log and job file are the lane's (review)


def _merge_pending() -> None:
    while _PENDING:
        work, folder = _PENDING.popitem()
        job = read_job(folder) or {}
        if job.get("workdir") == work and not running(job):
            try:
                merge_copy(folder, Path(work), job)
            except Exception as exc:
                print(f"merging a copy failed: {exc}", file=sys.stderr)


def unmerged_keep() -> set:
    """Copies a chat or a job still points at (changes that didn't go in, a merge still to come): never tidied away."""
    keep = {str(j["workdir"]) for j in all_jobs() if j.get("workdir")}
    for rec in chats.all_records(RUNS):
        for e in rec.get("unmerged") or []:
            if isinstance(e, dict) and e.get("work"):
                keep.add(str(e["work"]))
    return keep


def merge_copy(folder: Path, work: Path, job: dict) -> dict:
    """A run that worked in a separate copy has ended: its changes go into the project file by file, each only if it
    merges cleanly (copies.merge_back). The copy goes once all of them are in; otherwise it stays, the chat records
    what's left (its next run is told to redo it; the window shows "Changes waiting"). Never forced, never conflict
    markers in his files."""
    import copies
    held = copies.lock(work)  # one process at a time per copy (a stop, a crash's tidy-up, the job's own end)
    if held is None:
        return {"status": "busy"}
    try:
        now = read_job(folder) or {}
        if not Path(work).is_dir() or (now.get("started") == job.get("started") and now.get("workdir") != str(work)):
            return {"status": "done already"}  # another process merged it (and may have removed it) meanwhile
        out = __import__("agent").Out(str(log_file(folder)))
        res = copies.merge_back(folder, work, job.get("copy_base") or "")
        applied, kept = res.get("applied") or [], res.get("kept") or []
        if res["status"] == "merged":
            out.print(f"  [bold blue]📂 merged its copy into {folder.name}: {len(applied)} file{'' if len(applied) == 1 else 's'} "
                      f"({', '.join(applied[:6])}{'…' if len(applied) > 6 else ''})[/]")
        elif res["status"] == "nothing":
            out.print("  [dim]📂 its copy had no changes to merge[/]")
        else:
            entry = {"work": str(work), "base": res.get("base") or job.get("copy_base"), "final": res.get("final"),
                     "kept": kept or ["(see the copy: " + (res.get("error") or "it couldn't be merged") + ")"],
                     "applied": applied, "error": res.get("error"), "at": time.time()}
            if job.get("chat"):
                rec = chats.load(RUNS, job["chat"]) or {}
                prior = [e for e in (rec.get("unmerged") or []) if isinstance(e, dict)]
                chats.update(RUNS, job["chat"], unmerged=(prior + [entry])[-20:])
            out.print(f"  [bold yellow]📂 its copy: {len(applied)} file{'' if len(applied) == 1 else 's'} merged into "
                      f"{folder.name}; {', '.join(entry['kept'][:6])} not, because they changed there meanwhile. Nothing "
                      f"was overwritten; its version stays in {work}, and its next run redoes them.[/]")
        # the job's record as it is now (the window may have changed its effort or title meanwhile): only these fields
        fresh = read_job(folder) or job
        if fresh.get("started") == job.get("started"):
            fresh["workdir"] = None
            fresh["copy_merge"] = {"status": res["status"], "applied": applied[:40], "kept": kept[:40]}
            write_job(folder, fresh)
        job["workdir"] = None
        job["copy_merge"] = {"status": res["status"], "applied": applied[:40], "kept": kept[:40]}
        if res["status"] in ("merged", "nothing"):  # marked merged first, then removed
            copies.remove(work)
        _VIEWS["at"] = 0.0
        copies.tidy(unmerged_keep())
        return res
    finally:
        held.close()


# AI_TEST_SECOND_CHANGES=1 (real runs only, as limitwait.test_limit's AI_TEST_PLAN_LIMIT): the second opinion is asked to
# find a real point and ask for changes, so the changes path runs for real with real engines. Never for one of his
# chats: AI_QUIET and a test chat are both needed.
SECOND_TEST_ASK = ("\n\n(From ai, a test run (AI_TEST_SECOND_CHANGES): this checks what happens when the second opinion asks "
                   "for changes. Find at least one real point, check it in the code or reproduce it, and answer CHANGES "
                   "NEEDED with it tagged as a must fix, or a should fix he'd hit sometimes. Never make a problem up: "
                   "pick the most useful real one, however small.)")


GROUPS_TEST_ASK = ("\n\n(From ai, a test run (AI_TEST_REVIEW_GROUPS): this checks what happens with check first and later "
                   "points. Besides your other points, look for one real problem you found only by reading the code, "
                   "not seen happen, and tag it check first, and one real small or rare improvement, tagged later. "
                   "Never make a problem up: pick the most useful real ones, however small.)")


CHANGES_TEST_ASK = ("\n\n(From ai, a test run (AI_TEST_REVIEW_CHANGES): this checks what happens when a review asks for "
                    "changes. Find one real thing to improve in this work, however small (a missing edge-case test, a "
                    "clearer name, an unhandled input), tag it [must fix · sometimes · read in code · code · fix now] and "
                    "answer CHANGES NEEDED. Never make a problem up: pick the most useful real one.)")


def second_test_hook(job: dict, var: str = "AI_TEST_SECOND_CHANGES") -> bool:
    """A test hook (AI_TEST_SECOND_CHANGES, AI_TEST_REVIEW_GROUPS) applies to this job: the env var, AI_QUIET, and a
    quiet test chat."""
    if not (os.environ.get(var) and os.environ.get("AI_QUIET")):
        return False
    return bool((chats.load(RUNS, job.get("chat")) or {}).get("test"))


def early_review_of(job: dict, result: dict) -> tuple[dict, bool]:
    """The run's early review (agent.checkpoint_starter.early_result: its teammate reviewed while it waited for a long
    step), and whether it stands for the end-of-run review: it approved, nothing was changed after it, and no second
    opinion waits on a review's approval (that one follows the end-of-run review, which then checks only the change)."""
    early = result.get("early_review") if isinstance(result.get("early_review"), dict) else {}
    if not early.get("verdict"):
        return {}, False
    ok = (early.get("verdict") == "approved" and not early.get("changed_after")
          and not (second_wanted(job) and not job.get("second_done")))  # (one already given in this chain: none waits)
    return early, ok


def mate_name(mate) -> str:
    import team
    return team.NAMES.get(mate or "", "Its teammate")


def second_wanted(job: dict) -> bool:
    """Team's second opinion is on for this job's chat (its own toggle, else the setting second_opinion, off)."""
    import team
    try:
        return team.second_on(RUNS, job.get("chat"), CONFIG)
    except Exception:  # noqa: BLE001  never spoil the job's ending over it
        return False


def engine_unavailable(engine: str) -> str:
    """Why `engine` can't take a turn now ("" when it can, as far as ai knows without asking it): agy or Codex not
    installed or signed out, as their last check saw it."""
    try:
        if engine == "gemini":
            import agy_server
            if not Path(agy_server.binary()).exists():
                return "Gemini isn't set up on this Mac (agy isn't installed)"
            acct = json.loads(agy_server.ACCOUNT_FILE.read_text()) if agy_server.ACCOUNT_FILE.is_file() else {}
            if acct.get("signed_in") is False:
                return "Gemini is signed out (agy)"
        elif engine == "chatgpt":
            import codex_agent
            acct = json.loads(codex_agent.ACCOUNT_FILE.read_text()) if codex_agent.ACCOUNT_FILE.is_file() else {}
            if acct.get("signed_in") is False:
                return "ChatGPT is signed out"
    except (OSError, ValueError, AttributeError):
        return ""
    return ""


def second_opinion(folder: Path, job: dict, mate: str, lead: str, result: dict, review: dict,
                   beside: bool = False) -> dict | None:
    """Team's second opinion at the end (team.SECOND_ASK, Rohit 2026-11-24): the teammate approved, so the third family
    reviews the same work once, read only. A review's dict plus "model" and "effort"; verdict "skipped" with "error"
    (why) when it couldn't run or its call failed: the reply then ends as approved, never blocked. None: he stopped it."""
    import team
    import agent as runner
    third = team.third_engine(lead, mate)
    why = "" if third else "there's no third AI family for this pair"
    pick = None
    if third:
        why = engine_unavailable(third)
        pick = None if why else team.second_choice(RUNS, job.get("chat"), third, CONFIG, models())
        if not why and not pick:
            why = f"no {team.NAMES[third]} model is listed on your plan"
    found = None
    if not why:
        found = teammate_turn(folder, job, third, lead, "second", "", result, after=mate, pick=pick, beside=beside)
        if found is None:
            return None
        if found.get("error") and not found.get("text"):
            why = f"{team.NAMES[third]}'s call failed: {one_line(found['error'], 160)}"
    if why:
        runner.Out(str(team_log(folder))).print(f"  [yellow]🤝 Second opinion skipped: {why}[/]")
        return {"partner": third or "", "verdict": "skipped", "text": "", "error": why, "round": review.get("round"),
                **({"model": pick["model"], "effort": pick["effort"]} if pick else {})}
    return {**found, "model": pick["model"], "effort": pick["effort"]}


def teammate_turn(folder: Path, job: dict, partner: str, lead: str, kind: str, question: str = "",
                  result: dict | None = None, take: str = "", after: str = "", pick: dict | None = None,
                  beside: bool = False) -> dict | None:
    """Team mode (team.py): the teammate reviews the lead's finished job (kind "review"), or answers Rohit's "@..."
    question (kind "ask"). Shown in the job's log and the window's working line as it goes; its conversation is kept
    per chat, so it remembers earlier rounds. None if he stopped it (ai stop) meanwhile.
    kind "second": the third family's second opinion once the teammate `after` approved (team.SECOND_ASK), a review in
    every other way, on `pick` ({"model", "effort"}: second_opinion chose it).
    beside: it runs beside his reply to the lead's question (review_beside): the lead may be working on that reply
    meanwhile, so the files can change under it, and what changes then is the lead's, not the teammate's."""
    import team
    import agent as runner
    out = runner.Out(str(team_log(folder)))
    name, lead_name = team.NAMES[partner], team.NAMES[lead]
    second = kind == "second"
    if second:
        kind = "review"  # the same briefing, rules and verdict as a review
    round_no = (job.get("team_round") or 0) + 1
    rounds = team_rounds()
    session = (result or {}).get("session") or job.get("resume_id") or (chats.load(RUNS, job.get("chat") or "") or {}).get("session")
    history = []
    if session:  # every round: what he said after its last review, mid-run too, reaches it (2026-11-10, Rohit)
        try:
            history = chats.transcript(session, 2000)[0]  # all of it: every message of his goes in (team.history_part)
        except Exception:
            history = []
    # his own pictures first (named in his request), then the screenshots the lead took or looked at: seen, not just named
    if kind == "review":
        task, his = team.his_pictures((job.get("task") or "")[:5600], NAME)  # (cut first: the line naming them stays)
        his = his_team_pictures(job, his, round_no)
        pictures = his + [f for f in team.review_pictures((result or {}).get("shots")) if f not in his]
    else:  # his "@..." question: its pictures too (it came with "[picture: …]" and none, as his request did)
        question, his = team.his_pictures(question, NAME)
        task, pictures = "", his
    early = early_review_of(job, result or {})[0] if kind == "review" and not second else {}  # (the teammate's: the
    # second opinion is the third family, which never saw it, and reviews the whole run as before)
    since = job.get("snapshot") if kind == "review" else None
    if early and early.get("snapshot") and undo.ref_exists(folder, early["snapshot"]):
        since = early["snapshot"]  # it reviewed up to there early: the diff is what changed after
    brief = team.briefing(task if kind == "review" else "(Rohit's question is above)",
                          (result or {}).get("result") or "", (result or {}).get("work"), folder,
                          since, history,
                          round_no if kind == "review" else 1, pictures,
                          (result or {}).get("asked") if kind == "review" else None, take if kind == "review" else "",
                          his=len(his) if kind == "review" else 0)
    kept_back = (job.get("copy_merge") or {}).get("kept") if kind == "review" else None
    if kept_back:  # its copy's changes to these didn't go into the project (copies.py): say so, don't judge them missing
        brief += ("\n\nNOTE FROM ai: the lead worked in a separate copy (another chat was working here), and its changes "
                  "to " + ", ".join(kept_back[:12]) + " couldn't go into the project because the other chat changed "
                  "those files meanwhile. Its next run redoes them; don't count them as missing.")
    if beside and kind == "review":
        brief += ("\n\nNOTE FROM ai: " + NAME + " may already have " + ("answered the lead's question" if (result or {}).get("asked")
                                                               else "written to the lead again")
                  + ", and the lead may be working on that while you review, so files can change under you. Review the "
                  "work of the turn above; your points reach the lead as soon as you're done, and it goes by what he "
                  "wrote where the two differ.")
    if early:  # it reviewed this run early, while the lead waited for a long step (agent.checkpoint_starter.early)
        brief += ("\n\nNOTE FROM ai: you already reviewed this run early, while " + lead_name + " waited for «"
                  + (early.get("what") or "a long step") + "» (your early review is in your conversation above; it "
                  + ("approved" if early.get("verdict") == "approved" else "asked for changes") + "). Check only what "
                  "changed after it" + (" (CODE CHANGES above is that diff)" if early.get("snapshot") and since == early["snapshot"] else "")
                  + ", whether your earlier fix now and check first points were fixed, what the fix broke, and whether "
                  "that step's result supports what the lead says. Anything else is later or FYI.")
    if kind == "review":  # another chat in the project meanwhile (peers.py): its edits aren't the lead's
        try:
            import peers
            others_note = peers.review_note(folder, run_key(folder), job.get("started") or time.time())
            if others_note:
                brief += "\n\n" + others_note
        except Exception:
            pass
    prompt = (team.REVIEW_ASK.format(lead=lead_name, owner=NAME, briefing=brief)
              + (team.SECOND_ASK.format(mate=team.NAMES.get(after, "Your teammate"), lead=lead_name, owner=NAME)
                 if second else "")
              + team.SHOW_FIRST_ASK.format(lead=lead_name, owner=NAME) if kind == "review" else
              team.ASK_TEAMMATE.format(asker=NAME, lead=lead_name, question=question, briefing=brief))
    out.print()
    if second and second_test_hook(job):  # (a quiet test chat only: the changes path for real)
        prompt += SECOND_TEST_ASK
        out.print("  [dim](test run: AI_TEST_SECOND_CHANGES asks the second opinion for a real point)[/]")
    if kind == "review" and not second and second_test_hook(job, "AI_TEST_REVIEW_CHANGES"):  # (a review's points for real)
        prompt += CHANGES_TEST_ASK
        out.print("  [dim](test run: AI_TEST_REVIEW_CHANGES asks the review for a real point to fix)[/]")
    if kind == "review" and not second and second_test_hook(job, "AI_TEST_REVIEW_GROUPS"):  # (the groups for real)
        prompt += GROUPS_TEST_ASK
        out.print("  [dim](test run: AI_TEST_REVIEW_GROUPS asks the review for a check first and a later point)[/]")
    if second:  # (team.SECOND_ASK: one final look once the teammate approved)
        out.print(f"  [bold]🤝 {name}[/] [dim]gives a second opinion on {lead_name}'s work[/]")
        # (2026-11-25, Rohit: "gemini didnt share there review": the teammate's approval wasn't visible until the end)
        label = (f"{team.NAMES[after]} approved · " if after in team.NAMES else "") + f"{name} gives a second opinion on {lead_name}'s work"
    else:
        out.print(f"  [bold]🤝 {name}[/] [dim]{'checks ' + lead_name + chr(39) + 's work' if kind == 'review' else 'answers your question'}"
                  f"{f' (round {round_no} of {rounds})' if kind == 'review' else ''}[/]")
        label = f"{name} is checking {lead_name}'s work" if kind == "review" else f"{name} is answering you"
    out.working(label + "…")

    def say(line: str) -> None:
        out.print(f"     [dim]{name}: {one_line(line, 150)}[/]")
        out.working(f"{label}: {one_line(line, 70)}…")

    # The teammate is told never to edit, but only its file edits are refused: a command (git checkout ., sed -i)
    # could still undo the lead's last, unsnapshotted work. A snapshot first keeps that work restorable with
    # `ai undo <project> steps` (review, 2026-11-07).
    review_began = time.time()
    try:
        before = undo.snapshot(folder, f"before {name}'s {'review' if kind == 'review' else 'answer'}", "ai-steps", 80)
    except Exception:
        before = None
    old = signal.signal(signal.SIGINT, signal.default_int_handler)  # ai stop: cancel the teammate, cleanly
    try:
        mate = pick if second and pick else team.partner_choice(RUNS, job.get("chat"), partner, CONFIG)  # the chat's teammate picker
        found = team.run_consult(partner, folder, prompt, mate["model"], mate["effort"],
                                 team.partner_session(RUNS, job.get("chat") or "", partner),
                                 say, NAME, lead, pictures=pictures, meter=(RUNS, job.get("chat")))
    except KeyboardInterrupt:
        out.print(f"  [yellow]■ stopped while {name} worked[/]")
        out.finished()
        return None
    finally:
        signal.signal(signal.SIGINT, old)
    team.remember_partner(RUNS, job.get("chat") or "", partner, found.get("session"))
    if kind == "review" and job.get("chat") and not (found.get("error") and not found.get("text")) and not early:
        try:  # one more review since his last typed message (CHAIN_MAX; with its early review, counted once)
            chats.update(RUNS, job["chat"], review_chain=chain_used(job["chat"]) + 1)
        except Exception as exc:  # noqa: BLE001
            print(f"review count not kept: {exc}", file=sys.stderr)
    verdict = team.review_verdict(found.get("text") or "") if kind == "review" else None  # by its tagged points
    try:
        touched = undo.changed_files(folder, before) if before else []
    except Exception:
        touched = []
    overlapped = False
    if touched and beside and chat_ran_since(job.get("chat"), float(job.get("ended") or review_began)):
        touched = []  # the lead worked on his answer meanwhile (review_beside): the changes are its, not the teammate's
    if touched:  # files another chat in the project edited meanwhile are its own (peers.py)
        try:
            import peers
            # still working, or finished during the review: their edits are theirs (review, 2026-11-08)
            near = peers.overlapping(folder, run_key(folder), review_began)
            overlapped = bool(near)
            theirs = {peers._rel(p, folder) for o in near for p in o["touched"]}
            touched = [f for f in touched if f not in theirs]
        except Exception:
            pass
    if touched:  # said where you and the lead both see it, with the way back
        # Not "it changed them": Rohit's own marks on a drafts page, saved while ChatGPT reviewed, were blamed on it,
        # and the undo it offered would have wiped them (2026-11-08)
        shown = ", ".join(touched[:6]) + (f" and {len(touched) - 6} more" if len(touched) > 6 else "")
        # Undo puts back the whole project: with another chat working there too it would wipe that chat's work, so
        # the hint is only given when no other chat was (review, 2026-11-08)
        warn = (f"(ai: files changed while {name} {'reviewed' if kind == 'review' else 'answered'}: {shown}. {name} "
                f"shouldn't edit; " + ("another chat was working in this project too, so check these files before "
                                       "undoing anything.)" if overlapped else
                                       f"if it made these changes, rather than you or something else running, `ai undo "
                                       f"{folder.name} steps` puts the files back as they were before its review.)"))
        out.print(f"  [bold yellow]⚠ {warn}[/]")
        found["text"] = ((found.get("text") or "").rstrip() + "\n\n" + warn).strip()
    if found.get("error") and not found.get("text") and not second:  # (second_opinion says it: "skipped")
        out.print(f"  [yellow]? {name} couldn't {'review' if kind == 'review' else 'answer'}: {one_line(found['error'], 200)}[/]")
    mode, text = team.show_first(found.get("text") or "") if kind == "review" else ("", found.get("text") or "")
    if kind == "review" and not (found.get("error") and not found.get("text")):
        how = {"keep": ", his version kept, the fixes as a new one", "decide": ", his calls to him as a card"}.get(mode, "")
        out.print(f"  [bold {'green' if verdict == 'approved' else 'yellow'}]{'✓' if verdict == 'approved' else '↺'} {name}"
                  f"{' (second opinion)' if second else ''}: "
                  f"{'approved' if verdict == 'approved' else 'changes needed: back to ' + lead_name + how}[/]")
    if kind == "review" and text:
        park_later(folder, job, partner, text, out)
    out.finished()
    return {"partner": partner, "verdict": verdict, "text": text, "round": round_no, "mode": mode,
            "error": found.get("error"), "steps": len(found.get("steps") or [])}


def rich_escape(text: str) -> str:
    from rich.markup import escape
    return escape(text)


def park_later(folder: Path, job: dict, partner: str, text: str, out=None) -> list[str]:
    """A review's later points go on the project's Left for later list (openlist.py) by themselves, as the reviewer
    marked them: small or rare, not for the lead to fix now (2026-11-25, Rohit: "so lead will still fix all... even if
    its rare?"). Said in the log; never kept for a test chat (as loose_ends_at_end). The ones newly added."""
    import team
    later = team.later_points(text)
    if not later:
        return []
    name = team.NAMES.get(partner, "the teammate")
    record = chats.load(RUNS, job.get("chat") or "") or {}
    added: list[str] = []
    kept = not record.get("test") and not quiet() and not is_ask(folder)
    why = "" if kept else " (a test chat: not kept)"
    if kept:
        try:
            import openlist
            added = openlist.from_review(RUNS, folder, later, job.get("chat") or "", job_name({**record, **job}))
            if len(added) < len(later):
                why = " (already on the list)" if not added else f" ({len(later) - len(added)} already on the list)"
        except Exception as exc:  # noqa: BLE001
            print(f"left for later not kept: {exc}", file=sys.stderr)
            why = " (couldn't be kept: see the job's errors)"
    if out is not None:
        n = len(later)
        out.print(f"  [dim]📌 {n} point{'' if n == 1 else 's'} from {name}'s review left for later{why}: "
                  f"{rich_escape(one_line('; '.join(later), 160))}[/]")  # ("[file](link)" would read as markup)
    return added


def carry_on_at_effort(folder: Path, job: dict, switch: dict, there: Path | None = None) -> bool:
    """The job stopped after a step because the effort was changed while it worked (agent.py): carry the same chat on
    at once, at the new effort and with the model it had, taking any messages it hadn't read. Its conversation, files
    and task list go on; only the effort changes (2026-11-02, Rohit: change effort mid chat as in Claude Code)."""
    opts = {k: job.get(k) or DEFAULTS[k] for k in ("model", "effort", "budget", "mode")}
    opts["model"] = switch.get("model") or opts["model"]
    opts["effort"] = switch.get("effort") or None
    if not job.get("effort") and opts["effort"] == chats.recommended_effort(opts["model"]):
        opts["effort"] = None  # a model switch on Recommended (webapp.live_switch): the chat stays on Recommended
    late = leftover_messages(folder)
    note = chats.SWITCH_NOTE.format(name=NAME, effort=switch.get("effort") or "its recommended level")
    try:
        start(there or folder, "\n\n".join([note] + late), True, opts, foreground=False, chat=job.get("chat"),
              billing=job.get("billing"), internal=True)
    except SystemExit as exc:
        notify(folder, {**job, "result": f"The effort change couldn't carry the chat on: {exc}. Reply to carry it on.",
                        "summary": one_line(f"Effort change: couldn't carry on: {exc}", 170)})
        return False
    _VIEWS["at"] = 0.0
    return True


def honesty_note(job: dict) -> str:
    h = job.get("honesty") or {}
    if h.get("flags"):
        n = len(h["flags"])
        return f" · ⚠ {n} unbacked claim{'' if n == 1 else 's'}"
    return " · ✓ checked" if h.get("supported") else ""


def quiet() -> bool:
    """AI_QUIET=1: a test run (Rohit, 2026-11-08: "if your testing completions wont notify me"). Its jobs, and the jobs
    they carry on into, notify neither the Mac nor the phone; everything else they do is unchanged."""
    return bool(os.environ.get("AI_QUIET"))


def tell_stuck(folder: Path, job: dict, stuck: dict) -> None:
    """A step that looks frozen (agent.py's stuck watch): a Mac notification and a push, each opening the chat."""
    if quiet():
        return
    what = str(stuck.get("what") or "its current step")
    url = remote.base_url(CONFIG)
    link = (f"{url}/c/{job['chat']}?t={remote.token()}" if job.get("chat") else f"{url}/p/{slug(folder)}?t={remote.token()}") if url else None
    mac_notify(f"{folder.name}: may be stuck", f"{one_line(what, 90)}: no CPU and nothing happening for {stuck.get('minutes', '?')} min", link)
    remote.notify_stuck(sys.modules[__name__], folder, job, stuck)


def tell_allow(folder: Path, job: dict, card: dict) -> None:
    """A step waiting for his OK on an allow card (allowask.py): a Mac notification and a push, each opening the chat.
    Never from a quiet test chat."""
    if quiet():
        return
    who, what = str(card.get("who") or "It"), one_line(str(card.get("command") or ""), 90)
    where = ", ".join(f"{i.get('kind')} {i.get('scope') or 'in ' + str(i.get('where') or i.get('name'))}"
                      for i in card.get("items") or [] if isinstance(i, dict))
    act = "run a command" if (card.get("action") or "run") == "run" else "write a script"
    url = remote.base_url(CONFIG)
    link = (f"{url}/c/{job['chat']}?t={remote.token()}" if job.get("chat") else f"{url}/p/{slug(folder)}?t={remote.token()}") if url else None
    import allowask
    mac_notify(f"{folder.name}: {who} asks to {act}",
               f"{what} ({where}). Allow it in the chat within {allowask.minutes_left(card)} min.", link)
    remote.notify_allow(sys.modules[__name__], folder, job, card)


def unanswered_line(job: dict) -> str:
    """No question left behind: what a job left unanswered, for its notifications."""
    left = job.get("unanswered") or []
    if not left:
        return ""
    first = one_line(str(left[0].get("text") or ""), 80)
    more = f" (+{len(left) - 1} more)" if len(left) > 1 else ""
    return f"Not answered: “{first}”{more}"


def notify(folder: Path, job: dict) -> None:
    if quiet():
        return
    eng = job.get("engine") or chats.engine_of(job.get("model"))
    cost = "" if job.get("cost") is None else (" · ChatGPT plan" if eng == "chatgpt" else " · AI Pro plan" if eng == "gemini"
                                                else " · on plan" if job.get("billing") == "plan"
                                                else f" · {money(job['cost'])}")
    title = f"{project_label(job.get('moved_to') or folder)}: {job['status']}{cost}{honesty_note(job)}"
    body = sessions.summary_line(job, 180) or "No answer; run: ai log " + slug(folder)
    if (job.get("asked") or {}).get("question"):  # it asked you with a card: the notification says so
        body = job["asked"]["question"] + "  (" + " · ".join(job["asked"].get("options") or []) + ")"
    if job.get("unanswered"):  # a message sent while it worked that it never answered: said first, card or not
        body = unanswered_line(job) + "  " + body
    # Started from Ghostty and that tab is still open: Ghostty's own notification (OSC 777),
    # which brings you back to that tab when clicked.
    tty = job.get("tty")
    if job.get("terminal") == "ghostty" and tty and os.path.exists(tty):
        clean = lambda t: "".join(ch for ch in t if ch.isprintable()).replace(";", ",")
        try:
            with open(tty, "w") as term:
                term.write(f"\x1b]777;notify;{clean('ai · ' + title)};{clean(body)}\x07")
            return
        except OSError:
            pass
    url = remote.base_url(CONFIG)
    link = None
    if url:
        link = f"{url}/c/{job['chat']}?t={remote.token()}" if job.get("chat") else f"{url}/p/{slug(folder)}?t={remote.token()}"
    mac_notify(title, body, link)


def web_app() -> str | None:
    """The app a notification's chat opens in: the AI Window Mac app (macwindow/, no Safari bar) when it is installed,
    else the ai window added to the Dock as a Safari web app, found by its start address (any name)."""
    import plistlib
    apps_dirs = (Path.home() / "Applications", Path("/Applications"))
    for apps in apps_dirs:
        for app in apps.glob("*.app"):
            try:
                if plistlib.loads((app / "Contents" / "Info.plist").read_bytes()).get("CFBundleIdentifier") == "com.rohitvarma.ai-window":
                    return str(app)
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
    for apps in apps_dirs:
        for app in apps.glob("*.app"):
            try:
                info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
            start = (info.get("Manifest") or {}).get("start_url", "")
            if info.get("CFBundleIdentifier", "").startswith("com.apple.Safari.WebApp") and f":{remote.PORT}/" in start:
                return str(app)
    return None


def mac_notify(subtitle: str, body: str, link: str | None = None) -> None:
    """A Mac notification. AiMenu posts it when it is running, so a click opens the chat (in the AI web app if
    there is one). osascript is the fallback: macOS counts its notifications as Script Editor's, and a click
    on one opens Script Editor's Open dialog (Rohit found that 2026-10-30)."""
    if quiet():
        return

    def aimenu_can() -> bool:  # AiMenu says every few seconds whether macOS lets it show notifications
        try:
            state = json.loads((RUNS / "aimenu-notify.state").read_text())
            fresh = bool(state.get("allowed")) and time.time() - float(state.get("at") or 0) < 60
        except (OSError, ValueError, TypeError):
            return False
        return fresh and subprocess.run(["pgrep", "-x", "AiMenu"], capture_output=True).returncode == 0

    can = aimenu_can()
    app = STATE / "AiMenu.app"
    if not can and app.exists():
        # AiMenu wasn't running (it stopped at 19:47 one evening and the notifications fell back to Script Editor's),
        # or is still starting (another job's notification just started it): start it if needed, then give it a
        # moment to say it may show notifications
        if subprocess.run(["pgrep", "-x", "AiMenu"], capture_output=True).returncode != 0:
            subprocess.run(["open", "-g", str(app)], capture_output=True)
        for _ in range(25):
            time.sleep(0.2)
            if aimenu_can():
                can = True
                break
    if can:
        queue = RUNS / "notify-queue"
        queue.mkdir(parents=True, exist_ok=True)
        item = {"title": "ai", "subtitle": subtitle, "body": body, "url": link, "app": web_app() if link else None}
        tmp = queue / f".{time.time_ns()}.tmp"
        tmp.write_text(json.dumps(item))
        tmp.rename(queue / f"{time.time_ns()}.json")  # whole files only: AiMenu reads *.json every 2 s
        return
    quote = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    script = f"display notification {quote(body)} with title {quote('ai')} subtitle {quote(subtitle)} sound name \"Glass\""
    subprocess.run(["osascript", "-e", script], capture_output=True)


# ---------- chat ----------

def chat(folder: Path, rest: list[str]) -> None:
    fresh = "new" in rest
    opts, _ = parse_options([a for a in rest if a != "new"])
    job = read_job(folder)
    if running(job):
        sys.exit(f"{folder.name} has a job running in the background. Watch it: ai log {slug(folder)} "
                 f"(chat once it's done, or stop it: ai stop {slug(folder)})")
    try:
        import readline  # noqa: F401  (arrow keys and history in the prompt)
    except ImportError:
        pass

    carrying = has_session(folder) and not fresh
    cap = ("on your Claude plan" if next_billing(folder, opts, carrying) == "plan" else
           f"{money(opts['budget'])} cap per message" if opts["budget"] > 0 else "no cap")
    head = Text()
    head.append(f" {folder.name} ", style="bold black on cyan")
    head.append(f"  chat · {label(opts)} · {opts['mode']} · {cap}", style="cyan")
    con.print(head)
    if carrying and job and job.get("result"):
        con.print(Text("  carrying on from: ", style="dim") + Text(one_line(job["task"], 80), style="italic"))
        con.print(Panel(Markdown(job["result"].strip()), border_style="dim", padding=(0, 2), title="last answer",
                        title_align="left"))
    elif carrying:
        con.print("  [dim]carrying on from the last job here[/]")
    else:
        con.print("  [dim]fresh start[/]")
    con.print("  [dim]Type and press Enter. Ctrl+C while it works stops that answer; "
              "Ctrl+C or Ctrl+D at the prompt leaves.[/]\n")

    from prompt_toolkit import PromptSession
    from prompt_toolkit.formatted_text import HTML
    HTML_PROMPT = HTML("<ansicyan><b>you ›</b></ansicyan> ")
    # pasted text (line breaks too) stays in the box until Enter; piped input falls back to plain lines
    chat_session = PromptSession(completer=slash_completer(chat=True), complete_while_typing=True,
                                 reserve_space_for_menu=10) \
        if sys.stdin.isatty() else None
    spent = 0.0
    while True:
        try:
            message = (chat_session.prompt(HTML_PROMPT) if chat_session else input("you › ")).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not message:
            continue
        if message.lower() in ("exit", "quit", "bye", "/exit", "/quit"):
            break
        if message.startswith("/"):
            carrying = chat_command(message, opts, carrying)
            continue
        con.print()
        try:
            job = start(folder, message, carrying, opts, foreground=True, in_chat=True)
        except SystemExit as exc:  # refused (a plan chat with no Claude subscription sign-in, a busy project)
            con.print(f"  [red]{exc}[/]")
            continue
        opts.pop("billing", None)  # /plan or /credits went to that chat, which keeps it
        carrying = True
        if job.get("billing") != "plan":  # plan runs cost no credits
            spent += job.get("cost") or 0
    con.print(f"\n[dim]Left the chat. This chat cost[/] [bold]{money(spent) or '$0'}[/][dim]. "
              f"Pick it up again any time:[/] [cyan]ai chat {slug(folder)}[/]")


# ---------- dashboard ----------

def all_jobs() -> list[dict]:
    jobs = []
    for f in RUNS.glob("*.json"):
        job = read_job_file(f)
        if isinstance(job, dict) and "folder" in job:
            jobs.append(job)
    # running first, then the most recent
    return sorted(jobs, key=lambda j: (not running(j), -(j.get("ended") or j.get("started") or 0)))


def job_status(folder: Path) -> dict:
    try:
        return json.loads(log_file(folder).with_suffix(".status").read_text())
    except (OSError, ValueError):
        return {}


GROUP_STYLE = {"Pinned": "ansiyellow bold", "Needs you": "ansimagenta bold", "Ready to merge": "ansigreen bold",
               "Running": "ansicyan bold", "Later": "ansiyellow", **{g: "ansibrightblack bold" for g in sessions.TIME_GROUPS}}
GROUP_MARK = {"Pinned": "★", "Needs you": "●", "Ready to merge": "⇡", "Running": "", "Later": "◷",
              **{g: " " for g in sessions.TIME_GROUPS}}


def chat_when(view: dict) -> str:
    """How long ago, short: 40s, 12m, 5h, 3d."""
    t = view.get("started") if view.get("_state") == "running" else sessions.last_used(view)
    if view.get("kind") == "app" and view.get("_state") == "running":  # how long this turn has been working
        t = chats.turn_started(view.get("session")) or sessions.last_used(view)
    if not t:
        return ""
    s_ = max(0, time.time() - t)
    return (f"{int(s_)}s" if s_ < 60 else f"{int(s_ // 60)}m" if s_ < 3600 else
            f"{int(s_ // 3600)}h" if s_ < 86400 else f"{int(s_ // 86400)}d")


CLAUDE_ORANGE = "fg:#e07a52"  # Claude app chats
AI_CYAN = "ansicyan"          # chats run through ai in Ghostty


def chat_block(view: dict, width: int, selected: bool, here: bool, spin: str) -> list:
    """One chat in a narrow list, two lines: its name, then where it lives (a cyan "ai" tag, or Claude's orange
    "Claude app" tag) and its project, with the time on the right. A running chat has a spinner and its time in
    bold green; the chosen chat a bar down its left; the one the window shows is cyan; one that needs you a dot."""
    g, st = view.get("_group"), view.get("_state")
    app = view.get("kind") == "app"
    tag_style = CLAUDE_ORANGE if app else AI_CYAN
    working = st == "running"
    bar = ("ansicyan", "▌") if selected else ("", " ")
    mark = spin if working else ("●" if g == "Needs you" else ("★" if g == "Pinned" else " "))
    mark_style = (tag_style + " bold") if working else ("ansimagenta bold" if g == "Needs you" else "ansiyellow")
    name_style = ("bold " if selected or here or working else "") + \
        ("ansicyan" if here else ("ansimagenta" if g == "Needs you" else ""))
    room = max(6, width - 4)
    name = one_line(job_name(view), room)
    when = chat_when(view)
    if g == "Needs you":
        when = sessions.reason(view, st) if st else when
    tag = "Claude app" if app else "ai"
    sub_room = max(4, width - 7 - len(tag) - len(when))
    sub = one_line(project_name(view), sub_room)
    when_style = "ansigreen bold" if working else ("ansimagenta" if g == "Needs you" else "ansibrightblack")
    return [bar, (mark_style, mark), ("", " "), (name_style, f"{name:<{room}}"[:room]), ("", "\n"),
            bar, ("", "  "), (tag_style + " bold", tag), ("ansibrightblack", " · "),
            ("ansibrightblack", f"{sub:<{sub_room}}"), (when_style, f" {when}"), ("", "\n")]


def job_name(job: dict) -> str:
    """What a chat is called: the name you gave it, else its topic, else what you first asked, else its project."""
    first = " ".join(images.PICTURE_RE.sub("[picture]", job.get("task") or "").split())
    return job.get("title") or job.get("topic") or (one_line(first, 48) if first else Path(job["folder"]).name)


def project_name(job: dict) -> str:
    return project_label(job["folder"])


def job_list_lines(current: Path | None, width: int) -> list:
    """The compact chats list for the full-screen window's left side (Ctrl+B): groups, names, projects, times."""
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    spin = frames[int(time.time() * 4) % len(frames)]
    out = [("bold", " chats"), ("ansibrightblack", "  ← all\n")]
    here_chat = (read_job(current) or {}).get("chat") if current else None
    for group, views in arranged_chats():
        out.append((GROUP_STYLE[group], f"\n {group.upper()}\n"))
        for i, v in enumerate(views):
            if i:
                out.append(("ansibrightblack", " " + "┈" * max(4, width - 2) + "\n"))
            out.extend(chat_block(v, width, False, v["chat"] == here_chat, spin))
    return out


def menu_snapshot(per_group: int = 8) -> dict:
    """What the menu bar app shows: counts, the credit meter, the chats by group, and projects for a new chat."""
    out = {"running": 0, "need": 0, "meter": None, "groups": [], "projects": []}
    credits = credit_status()
    if credits:
        wallet = credits.get("balance")
        if wallet:
            label = "API balance" if wallet.get("console") else "Estimated API balance"
            out["meter"] = f"{label}: ${wallet['left']:.2f}"
            if wallet.get("grant"):
                out["meter"] += " · Subscription: " + wallet["grant"]
        else:
            out["meter"] = f"Monthly API spend: ${credits['used']:.2f} of ${credits['monthly']:g} limit"
    used: dict = {}
    for group, views in arranged_chats():
        # a pinned chat sits under Pinned whatever it is doing, but still counts as running or needing you
        out["running"] += sum(1 for v in views if v.get("_state") == "running")
        chats_out = []
        for v in views:
            st = v.get("_state") or ""
            need = group == "Needs you" or (group == "Pinned" and sessions.needs_you(v, st, RUNS))
            out["need"] += bool(need)
            if group in sessions.TIME_GROUPS and len(chats_out) >= per_group:
                continue
            folder = Path(v["folder"])
            live = bool(v.get("live"))
            chats_out.append({"id": v["chat"], "name": job_name(v), "project": folder.name, "folder": str(folder),
                              "slug": slug(folder), "kind": v.get("kind"), "state": st, "when": chat_when(v),
                              "reason": sessions.reason(v, st) if need and st else "", "need": bool(need),
                              "task": one_line(v.get("last_task") or v.get("task") or "", 70),
                              "summary": sessions.summary_line(v, 80) if v.get("summary") else "",
                              "report": v.get("report") if live else None,
                              "stoppable": live and st == "running" and v.get("kind") == "ai"})
        out["groups"].append({"name": group, "chats": chats_out, "more": max(0, len(views) - len(chats_out))})
    for v in chat_views():
        name = Path(v["folder"]).name
        used[name] = max(used.get(name, 0), sessions.last_used(v) or 0)
    for p in sorted(projects(), key=lambda p: (-used.get(p.name, 0), p.name.lower())):
        out["projects"].append({"name": p.name, "slug": slug(p)})
    return out


def dashboard(back_to: Path | None = None) -> None:
    """ai with nothing after it (or ← on an empty line in a window): every job, grouped by what it needs
    from you. Space peeks at an answer and replies without opening it; Enter opens its window."""
    import io
    import textwrap
    from prompt_toolkit import Application
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
    from prompt_toolkit.layout.dimension import Dimension

    state = {"sel": 0, "key": None, "note": "", "armed": None, "mode": None, "filter": "", "peek_off": 0, "title": ""}
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    styles = {"running": "ansicyan", "done": "ansigreen", "failed": "ansired", "crashed": "ansired",
              "stopped": "ansiyellow", "hit cap": "ansiyellow", "stopped unexpectedly": "ansired"}

    def visible_groups():
        words = state["filter"].lower().split()
        if "archived" in words:  # "/archived": the archived chats (x x brings one back)
            words = [w for w in words if w != "archived"]
            groups = arranged_chats(chat_views(archived=True))
        else:
            groups = arranged_chats()
        if words:
            def match(j):
                hay = " ".join([job_name(j), Path(j["folder"]).name, j.get("task") or "", j.get("summary") or "",
                                "claude app" if j.get("kind") == "app" else ""]).lower()
                return all(w in hay for w in words)
            groups = [(g, [j for j in js if match(j)]) for g, js in groups]
            groups = [(g, js) for g, js in groups if js]
        return groups

    def flat_jobs():
        return [j for _, js in state.get("groups", []) for j in js]

    def chosen_job():
        jobs = flat_jobs()
        return jobs[state["sel"]] if jobs and 0 <= state["sel"] < len(jobs) else None

    def chosen():
        job = chosen_job()
        return job_folder(job) if job else None

    def live_job():
        """The chosen chat, when it is the one its project's job is on (stop, report, steer apply to that)."""
        job = chosen_job()
        return job if job and job.get("live") else None

    def status_text(job, group, spin):
        st = job["_state"]
        folder = job_folder(job)
        if job.get("kind") == "app":
            if st == "running":
                return f"working in the Claude app · last step {chat_when(job)} ago", CLAUDE_ORANGE + " bold"
            return f"Claude app chat · {chat_when(job)} ago", "ansibrightblack"
        if st == "running":
            info = job_status(folder)
            now = one_line((info.get("what") or "starting").rstrip("…"), 38)
            return f"{now}… {ago(time.time() - info.get('since', job['started']))}", "ansicyan"
        waited = ago(time.time() - (job.get("ended") or job["started"]))
        if group == "Needs you":
            why = sessions.reason(job, st)
            return f"{why} · waiting {waited}", ("ansiyellow bold" if why.startswith("⚠") else "ansimagenta")
        if group == "Ready to merge":
            n = sessions.ahead_of_main(folder)
            return f"{n} commit{'' if n == 1 else 's'} to merge · {waited} ago", "ansigreen"
        return f"{st} {waited} ago", styles.get(st, "")

    def list_lines():
        groups = visible_groups()
        state["groups"] = groups
        jobs = flat_jobs()
        if jobs:  # the selection follows the job when it changes group (peeking moves it out of "Needs you")
            keys_now = [j["chat"] for j in jobs]
            if state["key"] in keys_now:
                state["sel"] = keys_now.index(state["key"])
            state["sel"] = max(0, min(state["sel"], len(jobs) - 1))
            state["key"] = jobs[state["sel"]]["chat"]
        size = app.output.get_size()
        width = max(60, size.columns)
        need = sum(len(js) for g, js in groups if g == "Needs you")
        busy = sum(1 for j in jobs if j["_state"] == "running")
        title = "ai" + (f" · ◂ {need} waiting" if need else "")
        if title != state["title"]:
            state["title"] = title
            app.output.write_raw(f"\x1b]2;{title}\x07")
        head = [("bold", " ai "), ("ansibrightblack", "· ")]
        head.append(("ansimagenta bold" if need else "ansibrightblack", f"{need} need you"))
        head.append(("ansibrightblack", f" · {busy} running · {len(jobs)} chat{'' if len(jobs) == 1 else 's'}"))
        if state["filter"]:
            head.append(("ansiyellow", f"   filter: {state['filter']}"))
        out = head + [("", "\n")]
        meter = meter_line()
        if meter:
            out.append(("ansibrightblack", " " + re.sub(r"\[/?[^\]]*\]", "", meter) + "\n"))
        if not jobs:
            out.append(("ansibrightblack", "\n No chats match.\n" if state["filter"] else
                        '\n No jobs yet. Quit (q) and start one:  ai finder "your idea"\n'))
        spin = frames[int(time.time() * 4) % len(frames)]
        n = 0
        rows = []  # (lines, is_selected) so the selected job can be kept on screen
        for group, js in groups:
            rows.append(([("", "\n"), (GROUP_STYLE[group], f" {group.upper()}"),
                          ("ansibrightblack", f"  {len(js)}\n")], False))
            for i, job in enumerate(js):
                folder = job_folder(job)
                sel = n == state["sel"]
                base = ""
                mark = ("▌" if sel else " ")
                if i:
                    rows.append(([("ansibrightblack", "   " + "┈" * max(10, width - 6) + "\n")], False))
                gmark = spin if job["_state"] == "running" else GROUP_MARK[group]
                text, colour = status_text(job, group, spin)
                bits = []
                info = job_status(folder) if job["_state"] == "running" and job.get("kind") != "app" else {}
                model = info.get("model") or label(job)
                if model:
                    bits.append(model)
                if info.get("context_pct") is not None:
                    bits.append(f"context {info['context_pct']:.0f}%")
                cost = info.get("run_cost") if job["_state"] == "running" else job.get("cost")
                if cost is not None:
                    bits.append(paid(cost, job.get("billing")) or "$0")
                queued = len(read_queue(folder)) if job.get("live") else 0
                if queued:
                    bits.append(f"+{queued} queued")
                nw = max(22, min(32, width // 4))  # names get more room in a wide window
                name = one_line(job_name(job), nw)
                left_bar = ("ansicyan bold", f" {mark}")
                left = f" {gmark} {name:<{nw}} "
                right = " · ".join(bits)
                room = max(10, width - len(left) - len(right) - 5)
                gstyle = "ansimagenta bold" if group == "Needs you" else ("ansicyan" if job["_state"] == "running" else "")
                line1 = [left_bar, (gstyle, f" {gmark}"), ("bold" + (" ansicyan" if sel else ""), f" {name:<{nw}} "),
                         (base + colour, f"{one_line(text, room):<{room}}"),
                         (base + "ansibrightblack", f" {right} "), ("", "\n")]
                detail = ((job.get("last_task") or job.get("task") or "") if job["_state"] == "running" else
                          sessions.summary_line(job, width - 8) or job.get("last_task") or job.get("task") or "")
                where = project_name(job) + (" · Claude app" if job.get("kind") == "app" else "")
                detail = f"{where} · {detail}"
                line2 = [left_bar if sel else ("", "  "), ("ansibrightblack" if group != "Needs you" else "",
                                                           f"    {one_line(detail, max(20, width - 8))}\n")]
                rows.append((line1 + line2, sel))
                n += 1
        # keep the selected job in view: drop rows from the top until it fits
        header_rows = sum(t.count("\n") for _, t in out)
        room_rows = max(5, size.rows - header_rows - 1 - (peek_height() + 1 if state["mode"] == "peek" else 0)
                        - (1 if state["mode"] else 0))
        body = []
        for lines, sel in rows:
            body.append((lines, sel))
        def height(lines):
            return sum(t.count("\n") for _, t in lines)
        total = sum(height(l) for l, _ in body)
        start = 0
        if total > room_rows:
            idx = next((i for i, (_, s) in enumerate(body) if s), 0)
            while start < idx and sum(height(l) for l, _ in body[start:idx + 1]) > room_rows:
                start += 1
        for lines, _ in body[start:]:
            out.extend(lines)
        return out

    def peek_height():
        return max(8, int(app.output.get_size().rows * 0.45))

    def peek_lines():
        job = chosen_job()
        if not job:
            return [("ansibrightblack", " nothing chosen")]
        width = max(40, app.output.get_size().columns - 4)
        asked = job.get("last_task") or job.get("task") or ""
        out = [("bold", f" {job_name(job)}  ")]
        if one_line(asked, 60) != job_name(job):
            out.append(("ansibrightblack", one_line(asked, width - 20)))
        out.append(("", "\n"))
        if not job.get("result") and job.get("session") and job["_state"] != "running":
            job["result"] = last_reply_cached(job["session"])  # older chats keep no answer of their own
        text = job.get("result") or ("(still working: replies go to it after its current step; !text = now)"
                                     if job["_state"] == "running" else "(no answer saved)")
        text = re.sub(r"\*\*|__|`", "", text)
        lines = []
        for para in text.strip().splitlines():
            lines.extend(textwrap.wrap(para, width) or [""])
        flags = (job.get("honesty") or {}).get("flags") or []
        if flags:
            lines.append("")
            lines.append(f"⚠ honesty check: {len(flags)} claim(s) not backed by what it did")
            for f in flags:
                lines.extend(textwrap.wrap(f"• {f.get('claim', '')} — {f.get('why', '')}", width))
        rows = peek_height() - 2
        state["peek_off"] = max(0, min(state["peek_off"], max(0, len(lines) - rows)))
        shown = lines[state["peek_off"]:state["peek_off"] + rows]
        for line in shown:
            style = "ansiyellow" if line.startswith(("⚠", "•")) else ""
            out.append((style, f"  {line}\n"))
        if len(lines) > rows:
            out.append(("ansibrightblack", f"  ↕ PageUp/PageDown · {state['peek_off'] + 1}–"
                                           f"{min(len(lines), state['peek_off'] + rows)} of {len(lines)} lines\n"))
        return out

    def footer():
        if state["note"]:
            return [("ansiyellow bold", f" {state['note']}")]
        if state["mode"] == "peek":
            app_chat = (chosen_job() or {}).get("kind") == "app"
            return [("ansibrightblack", (" type + Enter carry it on in ai as a copy" if app_chat else
                                         " type + Enter reply (!text = now while it works)") +
                     " · PageUp/PageDown scroll · Esc close · Tab open its window")]
        if state["mode"] == "rename":
            return [("ansibrightblack", " Enter save the name (empty: back to its own name) · Esc cancel")]
        if state["mode"] == "filter":
            return [("ansibrightblack", " type to filter · Enter keep · Esc clear")]
        extra = ""
        job = chosen_job()
        if job and job.get("_group") == "Ready to merge":
            extra = " · m m merge · d d drop"
        hints = ["↑↓ choose", "Space peek & reply", "Enter open", "p pin", "n name", "/ filter", "r report",
                 "x x bring back" if job and job.get("archived") else "x x archive"]
        hints += (["s s stop"] if live_job() else []) + ([extra.strip(" ·")] if extra else []) + (["← back"] if back_to else [])
        width = app.output.get_size().columns - 2
        while len(" · ".join(hints + ["q quit"])) > width and len(hints) > 2:
            hints.pop(len(hints) // 2)  # narrow window: drop hints from the middle, keep how to quit
        return [("ansibrightblack", " " + " · ".join(hints + ["q quit"]))]

    def capture(fn, *args, **kw):
        """Run a command that prints to the console, showing what it said as the note."""
        global con
        captured = io.StringIO()
        real, con = con, Console(file=captured, force_terminal=False, width=200, highlight=False)
        try:
            fn(*args, **kw)
        except SystemExit as exc:
            captured.write(str(exc))
        finally:
            con = real
        text = " ".join(captured.getvalue().split())
        state["note"] = one_line(text, 200)

    def accept(buf):
        text = buf.text
        mode = state["mode"]
        folder = chosen()
        buf.reset()
        if mode == "filter":
            state["filter"] = text.strip()
            leave_mode()
        elif mode == "rename" and folder:
            set_chat(chosen_job(), title=text.strip())
            leave_mode()
        elif mode == "peek" and folder and text.strip():
            line = text.strip()
            view = chosen_job()
            project_job = read_job(folder)
            if running(project_job) and view.get("live"):
                say(folder, line.lstrip("!").strip() or line, quiet=True, urgent=line.startswith("!"))
                state["note"] = ("⚡ sent now: " if line.startswith("!") else "📨 sent after its step: ") + one_line(line, 80)
            elif running(project_job):
                state["note"] = f"{folder.name} is busy with another chat: a project runs one job at a time"
            else:
                last = project_job or {}
                opts = {k: last.get(k, DEFAULTS[k]) for k in ("model", "effort", "budget", "mode")}
                if view.get("kind") == "app":
                    capture(start, folder, line, True, opts, False, fork_from=view["session"])
                else:
                    capture(start, folder, line, True, opts, False, chat=view["chat"])
                _VIEWS["at"] = 0.0
            leave_mode()
        return False

    input_buffer = Buffer(multiline=False, accept_handler=accept)
    input_buffer.on_text_changed += lambda buf: (state.__setitem__("filter", buf.text.strip())
                                                 if state["mode"] == "filter" else None)
    list_window = Window(FormattedTextControl(list_lines, focusable=True), wrap_lines=False)
    input_window = Window(BufferControl(input_buffer), height=1, get_line_prefix=lambda n, w: [
        ("ansicyan bold", {"peek": ("steer › " if running(read_job(chosen())) else "reply › ") if chosen() else "› ",
                           "rename": "name › ", "filter": "filter › "}.get(state["mode"], "› "))])

    def enter_mode(mode, text=""):
        state["mode"], state["note"], state["peek_off"] = mode, "", 0
        input_buffer.text = text
        input_buffer.cursor_position = len(text)
        app.layout.focus(input_window)

    def leave_mode():
        state["mode"] = None
        app.layout.focus(list_window)

    listing = Condition(lambda: state["mode"] is None)
    keys = KeyBindings()

    def move(d):
        state["sel"] = max(0, min(len(flat_jobs()) - 1, state["sel"] + d))
        job = chosen_job()
        state["key"] = job["chat"] if job else None
        state["armed"], state["note"], state["peek_off"] = None, "", 0
        if state["mode"] == "peek" and job:
            seen(job)  # peeking at it counts as seeing it

    def seen(job):
        if job.get("live"):
            mark_seen(job_folder(job))
        elif job.get("kind") == "ai":
            mark_chat_seen(job["chat"])
        _VIEWS["at"] = 0.0

    @keys.add("up", filter=listing)
    @keys.add("k", filter=listing)
    def _(event):
        move(-1)

    @keys.add("down", filter=listing)
    @keys.add("j", filter=listing)
    def _(event):
        move(1)

    @keys.add("up", filter=~listing)
    def _(event):  # in peek, ↑↓ still choose a job
        if state["mode"] == "peek":
            move(-1)

    @keys.add("down", filter=~listing)
    def _(event):
        if state["mode"] == "peek":
            move(1)

    @keys.add("pageup")
    def _(event):
        state["peek_off"] = max(0, state["peek_off"] - (peek_height() - 3))

    @keys.add("pagedown")
    def _(event):
        state["peek_off"] += peek_height() - 3

    @keys.add("enter", filter=listing)
    def _(event):
        job = chosen_job()
        if job:
            event.app.exit(result=("open", (job_folder(job), job["chat"])))

    @keys.add("tab")
    def _(event):  # from peek: open its window
        job = chosen_job()
        if job:
            event.app.exit(result=("open", (job_folder(job), job["chat"])))

    @keys.add("space", filter=listing)
    def _(event):
        job = chosen_job()
        if job:
            seen(job)
            enter_mode("peek")

    @keys.add("p", filter=listing)
    def _(event):
        job = chosen_job()
        if job:
            set_chat(job, pinned=not job.get("pinned"))
            state["note"] = ("unpinned " if job.get("pinned") else "★ pinned ") + job_name(job)

    @keys.add("n", filter=listing)
    def _(event):
        job = chosen_job()
        if job:
            enter_mode("rename", job.get("title") or "")

    @keys.add("/", filter=listing)
    def _(event):
        enter_mode("filter", state["filter"])

    @keys.add("r", filter=listing)
    def _(event):
        job = chosen_job()
        if job and job.get("kind") == "app":
            state["note"] = "Claude app chats have no report page"
        elif job:
            capture(open_report, job_folder(job), job)

    def armed(key, folder, what):
        if state["armed"] == (key, folder):
            return True
        state["armed"] = (key, folder)
        state["note"] = f"Press {key} again to {what} {folder.name}."
        return False

    @keys.add("s", filter=listing)
    def _(event):
        folder = chosen()
        if not folder:
            return
        if not live_job() or not running(read_job(folder)):
            state["note"] = "That chat isn't running."
        elif armed("s", folder, "stop"):
            state["armed"] = None
            capture(stop, folder)

    @keys.add("x", filter=listing)
    def _(event):  # archive: off the lists (still in ai search; "/archived" shows them, x x brings one back)
        job = chosen_job()
        if not job:
            return
        if job.get("live") and running(read_job(job_folder(job))):
            state["note"] = "That chat is running: stop it first (s s)."
            return
        back = bool(job.get("archived"))
        if state["armed"] == ("x", job["chat"]):
            state["armed"] = None
            set_chat(job, archived=not back)
            state["note"] = ("brought back " if back else "archived ") + job_name(job) + \
                ("" if back else "  (/archived shows archived chats)")
        else:
            state["armed"] = ("x", job["chat"])
            state["note"] = f"Press x again to {'bring back' if back else 'archive'} {one_line(job_name(job), 50)}."

    @keys.add("m", filter=listing)
    def _(event):
        job = chosen_job()
        if job and job.get("_group") == "Ready to merge" and armed("m", Path(job["folder"]), "merge"):
            state["armed"] = None
            capture(merge_side, Path(job["folder"]))

    @keys.add("d", filter=listing)
    def _(event):
        job = chosen_job()
        if job and job.get("_group") == "Ready to merge" and armed("d", Path(job["folder"]), "drop"):
            state["armed"] = None
            capture(drop_side, Path(job["folder"]))

    @keys.add("escape", eager=True)
    def _(event):
        if state["mode"] == "filter":
            state["filter"] = ""
            input_buffer.reset()
            leave_mode()
        elif state["mode"]:
            input_buffer.reset()
            leave_mode()
        elif state["filter"]:  # a kept filter: Esc clears it first
            state["filter"] = ""
        else:
            event.app.exit(result=("back", back_to) if back_to else ("quit", None))

    @keys.add("left", filter=listing)
    def _(event):
        if back_to:
            event.app.exit(result=("back", back_to))

    @keys.add("q", filter=listing)
    @keys.add("c-c")
    def _(event):
        event.app.exit(result=("quit", None))

    peek_on = Condition(lambda: state["mode"] == "peek")
    typing = Condition(lambda: state["mode"] is not None)
    layout = Layout(HSplit([
        list_window,
        ConditionalContainer(HSplit([Window(height=1, char="─", style="ansibrightblack"),
                                     Window(FormattedTextControl(peek_lines), wrap_lines=False,
                                            height=lambda: Dimension.exact(peek_height()))]), filter=peek_on),
        ConditionalContainer(input_window, filter=typing),
        Window(FormattedTextControl(footer), height=1),
    ]), focused_element=list_window)
    app = Application(layout=layout, key_bindings=keys, full_screen=True, refresh_interval=0.5)
    if back_to:  # start on the window you came from
        state["key"] = (read_job(back_to) or {}).get("chat")
    while True:
        state["mode"] = None
        action, folder = app.run()
        state["note"], state["armed"] = "", None
        if action == "quit":
            set_tab_title("")
            return
        result = None
        try:
            if action == "back":
                result, folder = run_window(folder, full=bool(CONFIG.get("full_default")))
                if result != "screen":
                    return  # you came from that window and closed it: back to the shell
                back_to = folder
            elif action == "open":
                folder, chat_id = folder
                result, folder = run_window(folder, chat=chat_id)
        except SystemExit as exc:
            state["note"] = str(exc)


# ---------- help ----------

def show_help() -> None:
    def section(title):
        con.print(f"\n[bold cyan]{title}[/]")

    def row(cmd, what):
        con.print(f"  [bold]{cmd}[/]")
        con.print(f"      [dim]{what}[/]")

    con.print(Panel.fit("[bold]ai[/]  ·  hand a project a job, paid from your Claude API credits\n"
                        f"[dim]Opus 5.5 high · edits, builds and adb on your phone · {money(DEFAULTS['budget']) + ' cap' if DEFAULTS['budget'] else 'no cap'} per run · runs in the background[/]",
                        border_style="cyan"))
    section("Start and follow up")
    row('ai finder "any ideas to make lit glass better?"', "new job in the background; a notification tells you when it's done")
    row('ai finder + "build 1 and 3"', "follow-up: carries on from the last job there, remembering everything")
    row("ai chat finder", "back-and-forth in this window: type, watch, type again (Ctrl+C stops an answer, Ctrl+D leaves)")
    row("ai chat finder new", "chat from a fresh start, forgetting earlier jobs  ·  in chat: /effort max, /model sonnet, /cap 50")
    row('ai + "softer glow"   ·   ai "a whole sentence"', "follow up / start a job in your last project, no name needed")
    row('ai finder say "use teal, not violet"', "tell a job something while it works; it reads it after its current step")
    row('ai finder say! "go ahead, even if Finder is in front"', "urgent: stops its current step (a wait, a build) and reads it now")
    section("Check on it")
    row("ai   (or ← on an empty line in a window)", "every chat, as in Claude's apps: Needs you · Running · Today · Yesterday · "
        "This week · Older, the Claude app's recent chats too; Space peek & reply · Enter open (its whole conversation) · "
        "p pin · n name · x x archive (/archived shows them) · / filter · m/d merge/drop a side copy")
    row("ai search glass rim   ·   /search glass rim", "find any past job across projects: name, when, task, a bit of the answer, its page")
    row("ai undo finder steps   ·   ai undo finder 3", "the files before each step of the last job · back to just before step 3")
    row("Ctrl+B in a window", "the chats list as a Ghostty split on the left: click or Enter a chat there and this window "
        "shows its conversation, a reply carries it on (a Claude app chat as a copy); ＋ new chat; Ctrl+B again closes it")
    row("Shift+Enter in a window", "a new line in your message (Alt+Enter and Ctrl+J too; Shift+Enter needs the Ghostty "
        "line keybind = shift+enter=text:\\x1b\\r)")
    row("Ctrl+V in a window", "paste a picture from the clipboard (a screenshot you copied): it shows as \\[picture 1] and "
        "goes to Claude with the message; text on the clipboard pastes as text")
    row("↑ in a window", "bring back what you said earlier in this chat (↓ goes forward again)")
    row("Ctrl+B in ai <project> --full", "the full-screen version's own list down the left (120+ columns; remembered)")
    row("ai list", "the same as a plain table")
    row("ai finder", "THE window: watch it live and steer it, see its answer and reply, or start a job; /help inside")
    row("ai show finder", "just print its last answer and honesty check")
    row("ai finder --full", "the window in full screen: bar pinned, log scrolls above (wheel, PageUp/Down, End)")
    row("ai log finder", "watch it live with an input box: Enter steers it (! first = urgent) or replies when done; "
        "pasting never sends; Esc pauses it until you write")
    row("ai report finder", "open its last job's page: answer, honesty check, screenshots side by side, every step")
    row('ai queue finder "next idea"', "line up jobs: each starts by itself when the one before finishes (overnight runs)")
    row("ai queue", "see what's waiting   ·   ai queue clear finder   empties it")
    row("ai app", "the ai window as a Mac app: opens it in Safari (File › Add to Dock makes it an app) and keeps its "
        "server running; the same page works on your phone; ai app off stops keeping it running")
    row("ai remote", "the phone remote's link: watch, reply, steer or stop jobs from your phone over Tailscale")
    row("ai theme", "pick a Ghostty theme: ↑↓ previews live, Enter applies it everywhere ( ai theme Dusk  switches directly )")
    row("ai menubar", "AiMenu in the Mac menu bar: every job live, the credit meter, open or stop with a click")
    row("ai digest", "what every job did since the last digest, with a short summary and a page ( --open )")
    row("ai digest --schedule 08:00", "a morning digest each day on your Mac and phone, only when jobs ran ( --unschedule )")
    row("ai stop finder", "stop the job")
    row("ai undo finder", "put the project's files back as they were before its last job ( ai redo finder  reverses it )")
    section("Options (after the message)")
    row('ai finder "..." -r', "read only: looks and answers, changes nothing, doesn't touch the phone")
    row('ai finder "..." -q', "quick and cheaper: Sonnet instead of Opus")
    row('ai finder "..." -b 50', "spending cap in dollars for this run ( -b 0 = no cap; default: \"budget\" in config.json )")
    row('ai finder "..." -f', "run it here in this window instead of the background")
    row('ai finder "try a bolder glow" -w', "in a side copy (finder-2) on its own branch, beside the main job")
    row("ai merge finder-2   ·   ai drop finder-2", "bring a side copy's work into the project · remove the copy (branch kept)")
    row('ai finder "..." -m claude-sonnet-5-5 -e max', "pick the model and effort yourself")
    section("Handy examples")
    row('ai myapp "how does the settings screen save its values?" -r', "a question about the code, nothing changed")
    row('ai myapp "it crashed just now, read the phone logs and tell me why"', "it may read logs on your phone")
    row('ai myapp "fix the lint errors and run the unit tests" -q', "routine fix, cheaper model")
    row('ai myapp + "looks good, now bump the version"', "carry on in the same project")
    section("Your settings  (~/.config/claude-agent/config.json, change any time)")
    on = lambda v: "[green]on[/]" if v else "[dim]off[/]"
    budget = float(CONFIG.get("budget") or 0)
    rows = [
        ("projects", CONFIG["projects"], "where your projects are"),
        ("name / phone", f"{CONFIG['name']} / {CONFIG['phone'] or '(none)'}", "what the agent calls you · your phone's adb address"),
        ("model / effort", f"{label(DEFAULTS)}", "default for new jobs ( -m / -e override; in the window /model, /effort )"),
        ("budget", f"{money(budget)} per run" if budget else "no cap", "default spending cap per run ( -b overrides )"),
        ("credits", f"${float(CONFIG.get('credits') or 0):g} a month, resets on the 1st"
         if CONFIG.get("credits") else "(no meter)", "the meter in  ai"),
        ("allow_push", on(CONFIG.get("allow_push")), "let jobs run git push"),
        ("phone_remote", on(CONFIG.get("phone_remote")), "phone notifications and the reply page ( ai remote )"),
    ]
    for key, value, what in rows:
        con.print(f"  [bold]{key:<14}[/] {value}   [dim]{what}[/]")
    con.print(f"  [dim]ai --version: {VERSION}[/]")
    section("Good to know")
    con.print(f"  [dim]•[/] Projects come from [bold]{CONFIG['projects']}[/]; names are loose (\"gc\" finds GestureControl,")
    con.print("    \"sbd\" Status Bar Date). Settings: ~/.config/claude-agent/config.json")
    con.print("  [dim]•[/] One job per project at a time. Different projects can run together.")
    con.print("  [dim]•[/] It follows your AGENTS.md rules. force-stop, monkey, uninstall, pm clear, uiautomator,")
    con.print("    reboot and changing accessibility services are always refused (blocks.py); git push "
              + ("is allowed (allow_push on)." if CONFIG.get("allow_push") else "too, unless allow_push is on."))
    con.print("  [dim]•[/] Max plan credits refill each billing cycle and don't roll over. Spending: [cyan]platform.claude.com/cost[/]")
    con.print("  [dim]•[/] Your normal Claude Code app keeps using your Max plan; this never touches it.\n")


def chatgpt_cmd(rest: list[str]) -> None:
    """ai chatgpt: whether ai's ChatGPT is signed in and how much of the plan's Codex use is gone.
    ai chatgpt login: sign in in the browser on this Mac; --code: with a code typed at a link, on any device."""
    import codex_agent
    if rest[:1] == ["login"]:
        device = "--code" in rest
        found = codex_agent.start_login(device)
        if found.get("state") == "done":
            con.print("[green]ChatGPT is signed in for ai already.[/]")
            return
        if found.get("state") != "waiting":
            sys.exit(f"Couldn't start the sign-in: {found.get('error') or 'Codex gave no link'}")
        if device:
            con.print(f"Open [cyan]{found.get('url')}[/] on any device, sign in to ChatGPT, and enter the code "
                      f"[bold]{found.get('code')}[/]")
        else:
            con.print(f"Sign in to ChatGPT in the browser (opening it now):\n  [cyan]{found.get('url')}[/]")
            subprocess.run(["open", str(found.get("url"))], capture_output=True)
        con.print("[dim]Waiting for the sign-in (up to 15 minutes; Ctrl+C to stop waiting, the sign-in stays open)…[/]")
        try:
            while True:
                time.sleep(2)
                state = codex_agent.login_state()
                if state.get("state") == "done":
                    con.print(f"[green]Signed in[/] ({state.get('plan') or 'ChatGPT'} plan). New chats can use GPT models: "
                              f"[cyan]ai <project> \"…\" -m astra[/], or pick one in the window.")
                    codex_agent.ACCOUNT_FILE.unlink(missing_ok=True)
                    return
                if state.get("state") == "failed":
                    sys.exit(f"The sign-in didn't finish: {state.get('error')}")
        except KeyboardInterrupt:
            return
    found = codex_agent.status(max_age=0)
    if found.get("signed_in"):
        con.print(f"[green]ChatGPT is signed in for ai[/] · plan {found.get('plan') or '?'}"
                  + (f" · Codex {found['usage']}" if found.get("usage") else ""))
    else:
        con.print("ChatGPT isn't signed in for ai" + (f" ({found['error']})" if found.get("error") else "") +
                  ". Sign in once: [cyan]ai chatgpt login[/] (or [cyan]--code[/] to use your phone). "
                  "Your Codex app's sign-in is separate and stays as it is.")


def chat_command(line: str, opts: dict, carrying: bool) -> bool:
    """/effort, /model, /quick, /cap, /new, /help inside ai chat. Returns whether to carry on."""
    word, _, value = line[1:].partition(" ")
    word, value = word.lower(), value.strip().lower()
    if word == "effort" and value in EFFORTS:
        opts["effort"] = value
    elif word == "effort" and value in ("default", "none", ""):
        opts["effort"] = None
    elif word == "model" and value:
        opts["model"] = model_id(value)
    elif word == "quick":
        opts["model"], opts["effort"] = "claude-sonnet-5-5", None
    elif word in ("cap", "budget") and value.replace(".", "", 1).isdigit():
        opts["budget"] = float(value)
    elif word in ("plan", "credits"):
        opts["billing"] = word
    elif word in ("readonly", "read-only", "ro"):
        opts["mode"] = "read only"
    elif word == "device":
        opts["mode"] = "device"
    elif word == "new":
        con.print("  [dim]next message starts fresh (earlier memory left behind)[/]")
        return False
    else:
        con.print("  [dim]/effort low|medium|high|xhigh|max · /model opus|sonnet|haiku|astra|sol|<id> · /quick · "
                  "/cap 25 (0 = none) · /plan · /credits · /readonly · /device · /new · /exit[/]")
        return carrying
    cap = ("on your Claude plan" if opts.get("billing") == "plan" else
           (f"on credits, {money(opts['budget'])} cap" if opts["budget"] else "on credits, no cap") if opts.get("billing") == "credits"
           else "plan or credits as the chat has it")
    con.print(f"  [cyan]now: {label(opts)} · {opts['mode']} · {cap}[/] [dim](from your next message; "
              "the conversation's memory carries over)[/]")
    return carrying


# ---------- arguments ----------

def parse_options(rest: list[str]) -> tuple[dict, bool]:
    opts = dict(DEFAULTS)
    foreground = False
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "-r":
            opts["mode"] = "read only"
        elif a == "-q":
            opts["model"], opts["effort"] = "sonnet", None
        elif a == "-f":
            foreground = True
        elif a == "-w":
            opts["side"] = True
        elif a in ("--plan", "--credits"):
            opts["billing"] = a[2:]
        elif a in ("--team", "-t"):  # Team mode: the other engine reviews the work (team.py)
            opts["team"] = True
        elif a in ("-b", "-m", "-e") and i + 1 < len(rest):
            value = rest[i + 1]
            i += 1
            if a == "-b":
                opts["budget"] = float(value)
            elif a == "-m":
                opts["model"] = model_id(value)
            else:
                opts["effort"] = value
        else:
            sys.exit(f"Unknown option '{a}'. See: ai help")
        i += 1
    return opts, foreground


def main(argv: list[str]) -> None:
    if not argv and sys.stdin.isatty() and sys.stdout.isatty() and \
            os.environ.get("TERM_PROGRAM", "").lower() == "ghostty":  # like Claude's app: a chat, the chats list beside it
        first = opening_chat()
        if first:
            result, folder = run_window(Path(first["folder"]), chat=first["chat"])
            if result == "screen":  # ← on an empty line: every chat, grouped
                dashboard(back_to=folder)
            return
    if not argv or argv[0] == "list":  # a live dashboard in a terminal; the plain table when piped or with "list"
        return dashboard() if not argv and sys.stdin.isatty() and sys.stdout.isatty() else show_all()
    if argv[0] in ("--version", "-v", "version"):
        return print(f"ai {VERSION}")
    if argv[0] in ("-h", "--help", "help", "h", "?"):
        return show_help()
    if argv[0] == "theme":  # ai theme (picker with live preview) · ai theme "Dusk"
        import themes
        return themes.switch(" ".join(argv[1:]), con) if len(argv) > 1 else themes.pick(con)
    if argv[0] == "_serve":
        return remote.serve(sys.modules[__name__])
    if argv[0] == "_memimport":  # reading a ChatGPT or Claude data export for Ask both's memory (memimport.py)
        import memimport
        return memimport.main(sys.modules[__name__], argv[1:])
    if argv[0] == "_lessons":  # the server's scan for repeated corrections, in its own process (lessons.py)
        import lessons
        return lessons.scan(sys.modules[__name__], say=lambda t: print(t, flush=True))
    if argv[0] == "lessons":  # ai lessons: suggested rules from your repeated corrections · ai lessons scan
        import lessons
        return lessons.main(sys.modules[__name__], argv[1:])
    if argv[0] == "history":  # ai history FILE [LINES]: which chat made each recent change (history.py)
        import history
        return history.main(argv[1:])
    if argv[0] == "remote":
        return show_remote()
    if argv[0] == "plan":  # ai plan · ai plan 41 23 [Thu 09:00]: the Claude plan's use, as Claude reports it
        return plan_cmd(argv[1:])
    if argv[0] == "app":  # ai app: the ai window as an app (Safari, Add to Dock), its server kept running
        return app_window(argv[1:])
    if argv[0] == "menubar":
        return menubar()
    if argv[0] in ("chatgpt", "gpt"):  # ai chatgpt: ChatGPT's sign-in for ai · ai chatgpt login [--code]
        return chatgpt_cmd(argv[1:])
    if argv[0] == "voice" and argv[1:] == ["setup"]:  # ai voice setup: Whisper for the window's mic button (~1.6 GB once)
        import voice
        con.print("Setting up speech to text (Whisper, on this Mac). The model is about 1.6 GB, fetched once…")
        voice.setup()
        con.print("[green]Done.[/] The 🎙 button in the window turns your speech into text on this Mac.")
        return
    if argv[0] == "digest":
        return digest_cmd(argv[1:])
    if argv[0] == "new" and len(argv) == 2:  # ai new <project>: a window on a new conversation there
        folder = find_project(argv[1])
        con.rule(f"[bold green]{folder.name} · new conversation[/]", style="green")
        result, folder = run_window(folder, fresh=True)
        if result == "screen":
            dashboard(back_to=folder)
        return
    if argv[0] == "_menujson":  # the chats as the menu bar app shows them
        return print(json.dumps(menu_snapshot()))
    if argv[0] == "_open" and len(argv) >= 2:  # a window reopening itself on new code: ai _open <folder> [chat]
        result, folder = run_window(Path(argv[1]), chat=(argv[2] if len(argv) > 2 and argv[2] else None))
        if result == "screen":
            dashboard(back_to=folder)
        return
    if argv[0] == "_sidebar":  # the jobs list in its Ghostty split, beside window <pid>
        global RUNS
        if len(argv) > 2:  # the window's own jobs folder (a new Ghostty pane doesn't keep the window's HOME)
            RUNS = Path(argv[2])
        try:
            return sidebar.run(sys.modules[__name__], int(argv[1]))
        except Exception:  # it has no window of its own to show an error in: keep it in runs/sidebar.log
            import traceback
            RUNS.mkdir(parents=True, exist_ok=True)
            with open(RUNS / "sidebar.log", "a") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
            raise
    if argv[0] == "_job":
        run_job(in_lane(argv[1], int(argv[2]) if len(argv) > 2 else 1))
        review_beside_pending(own_err=True)  # a card's review, beside his reply: this process carries on as its reviewer
        return
    if argv[0] == "_wake" and len(argv) >= 3:  # a chat that waited for another chat's reply: it came (remote.wake_waiting)
        wake_chat(argv[1], argv[2])
        return
    if argv[0] == "_carryon" and len(argv) >= 2:  # a plan limit has reset: the chat carries on (limitwait.wake_due)
        carry_on_after_reset(argv[1], argv[2] if len(argv) > 2 else "reset")
    if argv[0] == "_wakeme" and len(argv) >= 3:  # a chat's own wake-up is due (wakeups.tick, from the server)
        wake_me_start(argv[1], argv[2])
        return
    if argv[0] == "_back" and len(argv) >= 3:  # a chat parked while he was away with the phone: he's back (phonequeue)
        wake_chat(argv[1], "", note="(From ai, not from Rohit: " + argv[2] + ")")
        return
    if argv[0] == "_phonefree" and len(argv) >= 3:  # a chat on a device's wants list: it's free now (phonequeue.FREE_NOTE)
        got = wake_chat(argv[1], "", note=argv[2])
        if got == "skipped" and "still working" not in (WAKE_SKIP.get("why") or ""):  # refused (its project's lanes
            import phonequeue  # all busy, a sign-in): back on the list, so a later look carries it on (his own run
            phonequeue.want_restore(RUNS, argv[1])  # that got there first is "still working": nothing to do)
        return
    if argv[0] == "_aside" and len(argv) >= 3:  # his "/btw ..." side question, answered by a copy (aside.py)
        import aside
        aside.run(sys.modules[__name__], argv[1], argv[2])
        return
    if argv[0] == "_askmid" and len(argv) >= 6:  # the teammate answers his mid-run "@..." message (ask_mid_start)
        ask_mid(in_lane(argv[1], int(argv[2])), argv[3], argv[4], argv[5])
        return
    if argv[0] == "queue":  # ai queue · ai queue finder · ai queue finder "msg" [options] · ai queue clear finder
        if len(argv) == 1:
            return show_queue(None)
        if argv[1] == "clear":
            folder = find_project(argv[2]) if len(argv) > 2 else last_project()
            write_queue(folder, [])
            return con.print(f"Cleared {folder.name}'s queue.")
        folder = find_project(argv[1])
        if len(argv) == 2:
            return show_queue(folder)
        opts, _ = parse_options(argv[3:])
        return enqueue(folder, argv[2], opts)
    if argv[0] in ("merge", "drop") and len(argv) == 2:
        side = find_project(argv[1])
        return merge_side(side) if argv[0] == "merge" else drop_side(side)
    if argv[0] == "search":  # ai search glass rim
        return search_jobs(" ".join(argv[1:]))
    if argv[0] == "undo" and len(argv) == 3:  # ai undo <project> steps · ai undo <project> <n>
        return undo_steps(find_project(argv[1]), argv[2])
    if argv[0] in ("log", "stop", "report", "undo", "redo") and len(argv) <= 2:
        folder = find_project(argv[1]) if len(argv) == 2 else last_project()
        if argv[0] == "log":
            result, folder = run_window(folder)
            if result == "screen":
                dashboard(back_to=folder)
            return
        return {"log": follow_log, "stop": stop, "report": open_report, "undo": undo_job, "redo": redo_job}[argv[0]](folder)
    if argv[0] == "chat":  # ai chat [project] [new] [options]; no project: the last one
        rest = argv[1:]
        if rest and rest[0] != "new" and not rest[0].startswith("-"):
            return chat(find_project(rest[0]), rest[1:])
        return chat(last_project(), rest)
    if argv[0] in ("say", "say!") and len(argv) >= 2:
        # ai say "msg" goes to the last project; ai say finder "msg" names one
        if len(argv) >= 3:
            return say(find_project(argv[1]), " ".join(argv[2:]), urgent=argv[0] == "say!")
        return say(last_project(), argv[1], urgent=argv[0] == "say!")
    if argv[0] in ("+", "-c") and len(argv) >= 2 and not argv[1].startswith("-"):
        # ai + "msg": follow up the last job, wherever it was
        opts, foreground = parse_options(argv[2:])
        return start(last_project(), argv[1], True, opts, foreground)
    if " " in argv[0].strip():
        # ai "a whole sentence": a new job in the last project
        opts, foreground = parse_options(argv[1:])
        return start(last_project(), argv[0], False, opts, foreground)

    if argv[0] == "show" and len(argv) <= 2:  # the plain answer view
        return show_one(find_project(argv[1]) if len(argv) == 2 else last_project())
    folder = find_project(argv[0])
    rest = argv[1:]
    if not rest:  # one window: watch, steer, reply or start (plain answer when piped)
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return show_one(folder)
        result, folder = run_window(folder)
        if result == "screen":  # ← on an empty line: every job
            dashboard(back_to=folder)
        return
    if rest[0] in ("--full", "-F", "full"):  # the same window, full screen, bar pinned
        if full_window(folder) == "screen":
            CONFIG["full_default"] = True
            dashboard(back_to=folder)
        return
    if rest[0] == "chat":
        return chat(folder, rest[1:])
    if rest[0] == "report":
        return open_report(folder)
    if rest[0] in ("say", "say!"):
        if len(rest) < 2:
            sys.exit(f'What should it hear?  ai {slug(folder)} say "your message"')
        return say(folder, " ".join(rest[1:]), urgent=rest[0] == "say!")
    follow_up = rest[0] in ("+", "-c")
    if follow_up:
        rest = rest[1:]
    if not rest or rest[0].startswith("-"):
        sys.exit('Put the message in quotes after the project:  ai finder "your message"')
    task, rest = rest[0], rest[1:]
    opts, foreground = parse_options(rest)
    if opts.pop("side", False):
        folder, follow_up = make_side_copy(folder), False
    start(folder, task, follow_up, opts, foreground)


if __name__ == "__main__":
    main(sys.argv[1:])
