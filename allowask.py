"""Allow cards: a command ai would refuse asks Rohit first (2026-12-03, Rohit: "ask user allow or something like how
Claude Code does it ... i can allow always allow commands of type").

Before this, every rule in blocks.py was a flat no: a Gemini job's `chmod 644` in RohitDownloads (outside its own
project) could only fail, and he had to step in by hand. Now the rules come in two kinds (blocks.RULES' fourth field):

  hard      never run, whatever anyone says: force-stop, monkey, uiautomator, his accessibility and auto-rotate
            settings, stop-app, deleting a secret file, anything reaching his whole home folder or the whole disk, a
            delete / move / chmod in a folder too wide to allow (never_here: his home folder or a folder straight in
            it, ~/Library/<x>, the projects folder, near the top of the disk) or in ai's own state
            (~/.config/claude-agent), and writing ai's allow files
  askable   the step waits and the chat shows a card: "Gemini wants to run · chmod in RohitDownloads (outside
            GlassyNotes)" with Allow once, Always allow chmod in ~/AndroidStudioProjects/RohitDownloads, Don't allow.
            Askable: git push (with allow_push off), reboot, uninstall, clearing app data, disabling an app, settings
            reset, adb disconnect / kill-server, running code from the web (Allow once only: NO_ALWAYS), and rm / mv /
            chmod / chown / rmdir / unlink / shred / find -delete / rsync --delete outside the project

Allow once lets that one step run, once: a second run of the same command asks again. (reason_blocked honours it for
GRANT_FOR seconds, so the checks that follow in the same step, such as agent.take_turns' own look, don't misread it.)
Always allow saves (kind, place) in allowed-commands.json for every chat and engine: the place is the project for a
rule ("git push in GlassyNotes"; in a copy run the project, not the copy: AI_RULE_PROJECT) and the repository (or
folder) a path is in for the path guard ("chmod in RohitDownloads": only what's inside it, never the folder itself).
Settings › Allowed commands lists them, each with Remove.

No answer within WAIT (10 minutes) counts as Don't allow, and the job carries on without that step. A stop, an urgent
message or a pause drops the open card (drop()). The job writes the card into its status file (status["ask"]); the
page shows it; his tap is written by the server to the lane's .allow file, which the job reads. One card at a time per
job (others wait in turn, within the same WAIT). The Mac and his phone hear about each card once (ai.run_job's watch),
never from a quiet test chat.

Only a chat's lead asks. A teammate, a worker, a Claude helper and a job with no chat behind it refuse an askable step
as before, with the same reason (what he always allows still runs for them).
"""
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

WAIT = float(os.environ.get("AI_ASK_WAIT") or 600)   # seconds a card waits for his tap; then it counts as Don't allow
GRANT_FOR = 30      # an Allow once is honoured by reason_blocked this long: the rest of the same step's checks
POLL = 0.4          # how often the job looks for his answer
HOOK_ROOM = WAIT + 120  # what a Claude hook that may ask needs as its time limit: never shorter than a card's wait
                        # (a hook that runs out of time lets the step run unchecked)
PATH_KINDS = {"rm", "rmdir", "mv", "chmod", "chown", "unlink", "shred", "find -delete", "rsync --delete"}
NO_ALWAYS = {"run code from the web", "force push"}  # one tap would switch off the guard for every address (or every
                                                    # remote branch) forever (the reviews 2026-12-03)
CARD_WHY = {  # the card's "ai asks first because …", in his words (the rules' own reasons are written to the AI)
    "app uninstall": "uninstalling an app wipes its data",
    "uninstall": "it uninstalls software",
    "clear app data": "it wipes the app's data",
    "settings reset": "it resets many of your settings at once",
    "disable an app": "it disables an app on your device",
    "adb disconnect": "it drops every wireless device, the watch relay included",
    "adb kill-server": "restarting adb drops every device connection, the watch relay included",
    "device reboot": "it reboots a device",
    "reboot": "it may reboot this Mac or a device",
    "force push": "a force push or a branch delete can throw away work on the remote",
    "git push": "pushing needs your go-ahead",
    "run code from the web": "it runs code straight from the web without anyone reading it first",
}


def allow_file() -> Path:
    if os.environ.get("AI_ALLOW_FILE"):  # tests: never his own list
        return Path(os.environ["AI_ALLOW_FILE"])
    if "unittest" in sys.modules:  # any test that didn't say: an empty list of its own, never his (ai itself never
        import tempfile              # imports unittest), so what he always allows can't change a test's result
        return Path(tempfile.gettempdir()) / f"ai-test-allowed-{os.getpid()}.json"
    import settings
    return settings.STATE / "allowed-commands.json"


def _state() -> Path:
    try:
        import settings
        return Path(settings.STATE).resolve()
    except Exception:  # noqa: BLE001
        return (Path.home() / ".config" / "claude-agent").resolve()


def tilde(path) -> str:
    """~/AndroidStudioProjects/RohitDownloads: the full place, short (the card and Settings show it whole)."""
    p, home = str(path), str(Path.home().resolve())
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p


# ---------- what he always allows ----------

def rules() -> list[dict]:
    """His saved rules: [{"kind", "place", "added", "example", "chat"}], oldest first."""
    try:
        got = json.loads(allow_file().read_text())
    except (OSError, ValueError):
        return []
    items = got.get("rules") if isinstance(got, dict) else None
    return [r for r in items or [] if isinstance(r, dict) and r.get("kind") and r.get("place")]


class _Lock:
    """One writer at a time across ai's processes (the server's tap, a job's own save)."""

    def __enter__(self):
        import fcntl
        f = allow_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(f.with_name(f.name + ".lock"), "w")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        try:
            import fcntl
            fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()


def _write(items: list[dict]) -> None:
    f = allow_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.new")
    tmp.write_text(json.dumps({"rules": items}, indent=1) + "\n")
    tmp.replace(f)


def add_rules(new: list[dict], example: str = "", chat: str = "") -> list[dict]:
    """Saves each {"kind", "place"} not saved yet (never a broad place, ai's own state, or a NO_ALWAYS kind). Returns
    the whole list. Nothing new: the file isn't touched."""
    with _Lock():
        items = rules()
        have = {(r["kind"], r["place"]) for r in items}
        added = False
        for r in new:
            kind, place = str(r.get("kind") or ""), str(r.get("place") or "")
            if not kind or not place or (kind, place) in have or kind in NO_ALWAYS or broad(Path(place)):
                continue
            items.append({"kind": kind, "place": place, "added": time.time(), "example": str(example)[:300],
                          "chat": str(chat)[:120]})
            have.add((kind, place))
            added = True
        if added:
            _write(items)
        return items


def remove_rule(kind: str, place: str) -> bool:
    with _Lock():
        items = rules()
        kept = [r for r in items if not (r["kind"] == kind and r["place"] == place)]
        if len(kept) == len(items):
            return False
        _write(kept)
        return True


def broad(place: Path) -> bool:
    """Too wide to always allow, or to ask about at all for a path: the disk, his home folder or a folder straight in it
    (Documents, Library, the projects folder), a folder straight in ~/Library (Preferences…), a system folder near the
    top (/usr/local), or ai's own state (~/.config/claude-agent and below)."""
    try:
        place = Path(place).resolve()
        home = Path.home().resolve()
    except (OSError, RuntimeError):
        return True
    if place == home or place in home.parents or place.parent == home:
        return True
    if place.parent == home / "Library":
        return True
    state = _state()
    if place == state or state in place.parents:
        return True
    try:
        import settings
        if place == Path(settings.load()["projects_path"]).resolve():
            return True
    except Exception:  # noqa: BLE001
        pass
    if home not in place.parents:
        return len(place.parts) <= 3  # "/", "usr", "local"
    return False


def never_here(target: Path, place: Path) -> bool:
    """A delete, move or chmod here is never asked about, only refused (blocks.path_problems): too wide a folder, or ai's
    own state, which a job never touches outside its worktrees (the xhigh review 2026-12-03: "rm -rf
    ~/.config/claude-agent/runs" offered "Always allow rm in runs")."""
    state = _state()
    target = Path(target)
    return broad(place) or target == state or state in target.parents


_places: dict = {}


def place_for(target: Path) -> Path:
    """The folder an Always allow for a path covers: the git repository the path is in (RohitDownloads for
    RohitDownloads/glassy-notes/x.shortcut), else the folder it's in."""
    target = Path(target)
    probe = target if target.is_dir() else target.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    key = str(probe)
    if key not in _places:
        top = ""
        try:
            top = subprocess.run(["git", "-C", key, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                                 timeout=5).stdout.strip()
        except Exception:  # noqa: BLE001
            pass
        _places[key] = Path(top).resolve() if top else probe.resolve()
    return _places[key]


def allowed(problem) -> bool:
    """He always allows this kind of step here. For a path: only inside the place, never the place itself ("rm in
    RohitDownloads" never deletes RohitDownloads: the xhigh review 2026-12-03)."""
    if problem.kind is None or problem.target is None or problem.kind in NO_ALWAYS:
        return False
    target = Path(problem.target)
    for r in rules():
        if r["kind"] != problem.kind:
            continue
        place = Path(r["place"])
        if broad(place):
            continue
        if place in target.parents or (problem.kind not in PATH_KINDS and target == place):
            return True
    return False


def left(command: str, project: Path | None = None, script: bool = False) -> list:
    """The command's problems (blocks.problems) that what he always allows doesn't cover."""
    import blocks
    return [p for p in blocks.problems(command, project, script) if p.kind is None or not allowed(p)]


# ---------- Allow once ----------

_grants: dict = {}


def _key(command: str) -> str:
    import blocks
    return blocks.joined(command).strip()


def grant(command: str) -> None:
    _grants[_key(command)] = time.time() + GRANT_FOR


def granted(command: str) -> bool:
    """An Allow once he gave this very command moments ago, still unused."""
    return _grants.get(_key(command), 0) > time.time()


def use_grant(command: str) -> bool:
    """reason_blocked's look at an Allow once: used up by it, so the step's own later check (agent.take_turns) sees it
    once and a helper, teammate or worker repeating the command doesn't ride on it (the reviews 2026-12-03)."""
    return _grants.pop(_key(command), 0) > time.time()


# ---------- the card ----------

ASKER = None  # the job's Asker (set_asker); None: nothing can ask, so askable steps are refused as before


def set_asker(asker) -> None:
    global ASKER
    ASKER = asker


def drop() -> None:
    """A stop, an urgent message or a pause: the open card, and any waiting their turn, end as not run."""
    if ASKER is not None:
        ASKER.drop()


def card_items(problems: list) -> list[dict]:
    """What the card names: each kind and place once."""
    seen, out = set(), []
    for p in problems:
        key = (p.kind, str(p.place))
        if key in seen:
            continue
        seen.add(key)
        name = Path(str(p.place)).name or str(p.place)
        out.append({"kind": p.kind, "place": str(p.place), "name": name, "where": tilde(p.place),
                    "scope": scope(p.kind, p.place), "target": str(p.target), "path": p.kind in PATH_KINDS,
                    "broad": broad(Path(str(p.place))) or p.kind in NO_ALWAYS or bool(getattr(p, "whole", False))})
    return out


def scope(kind: str, place) -> str:
    """What an Always rule covers, in words: a path rule, what's inside a folder ("in ~/…/RohitDownloads"); a rule
    kind, every such command in that project's chats, wherever it points ("from GlassyNotes chats": the bug hunt
    2026-12-03 found "git push in GlassyNotes" read as pushing that repo only)."""
    return f"in {tilde(place)}" if kind in PATH_KINDS else f"from {Path(str(place)).name or place} chats"


def always_label(items: list[dict]) -> str:
    """"Always allow chmod in ~/AndroidStudioProjects/RohitDownloads", "Always allow git push from GlassyNotes chats";
    "" when it can't be always allowed."""
    if not items or any(i["broad"] for i in items):
        return ""
    if len(items) == 1:
        return f"Always allow {items[0]['kind']} {items[0]['scope']}"
    return "Always allow these: " + ", ".join(f"{i['kind']} {i['scope']}" for i in items)


def card_why(problems: list, project: str) -> str:
    """Why ai asks, for the card: in his words, not the AI's."""
    said = []
    for p in problems:
        one = (f"it would {p.kind} something outside {project or 'the project'}" if p.kind in PATH_KINDS
               else CARD_WHY.get(p.kind) or p.why)
        if one not in said:
            said.append(one)
    return "; ".join(said)


def no_note(name: str, why: str, how: str) -> str:
    """The reason a step he didn't allow gets back."""
    why = why.rstrip(".")
    if how == "timeout":
        return (f"{name} didn't answer the allow card in time, so it wasn't run ({why}). Carry on without it; if it's "
                "really needed, say so in your answer")
    if how == "busy":
        return (f"another allow card was waiting for {name}, so this one wasn't asked in time and it wasn't run ({why}). "
                "Try it again once, or carry on without it")
    if how == "stopped":
        return f"the step was stopped before {name} answered its allow card, so it wasn't run ({why})"
    if how == "nochat":
        return why
    return (f"{name} said no to this on the allow card ({why}). Don't run it another way; carry on without it, "
            "or explain in your answer why it's needed")


async def gate(command: str, who: str, action: str = "run", project: Path | None = None,
               name: str = "Rohit", ask: bool = True, script: bool = False) -> str | None:
    """Why this command may not run, or None. A hard rule refuses at once; an askable one waits for his tap on an allow
    card (ASKER), or is refused as before when nothing can ask (or ask=False: a helper, a teammate). action: "run" a
    command, or "write deploy.sh, which holds" a script."""
    import blocks
    try:
        problems = await asyncio.to_thread(left, command, project, script)
    except Exception:  # noqa: BLE001  never let the allow list stop the check itself
        problems = blocks.problems(command, project, script)
    if not problems:
        return None
    hard = [p for p in problems if p.kind is None]
    if hard:
        return hard[0].why
    asker = ASKER
    if asker is None or not ask:
        return problems[0].why
    try:
        how = await asker.ask(command, problems, who, action, project, script)
    except Exception:  # noqa: BLE001  the card itself failed: refused, as before
        return problems[0].why
    if how in ("once", "always"):
        grant(command)
        return None
    if how == "hard":  # a hard problem showed up on the second look (the folder changed meanwhile)
        again = [p for p in await asyncio.to_thread(left, command, project, script) if p.kind is None]
        return again[0].why if again else problems[0].why
    return no_note(asker.name or name, problems[0].why, how)


class Asker:
    """A job's allow cards: shown through `show` (the status file's "ask"), answered through the lane's .allow file.
    has_chat: whether a chat is behind the job (a CLI job has none: nobody could tap)."""

    def __init__(self, answer_file: Path, show, say, name: str = "Rohit", project: str = "", chat: str = "",
                 wait: float | None = None, has_chat=None):
        self.answer_file = Path(answer_file)
        self.show, self.say = show, say
        self.name, self.project, self.chat = name or "Rohit", project, chat
        self.wait = WAIT if wait is None else wait
        self.has_chat = has_chat
        self.lock = asyncio.Lock()
        self.open: dict | None = None
        self.epoch = 0  # drop() moves it on: cards opened (or waiting) before end as "stopped"

    def drop(self) -> None:
        self.epoch += 1

    async def ask(self, command: str, problems: list, who: str, action: str = "run", project: Path | None = None,
                  script: bool = False) -> str:
        """"once", "always", "no", "timeout" (no tap in time), "busy" (another card held the turn too long), "stopped"
        (a stop or an urgent message meanwhile), "nochat" (nobody to ask) or "hard"."""
        if self.has_chat is not None:
            try:
                if not self.has_chat():
                    return "nochat"
            except Exception:  # noqa: BLE001
                pass
        epoch = self.epoch
        until = time.time() + self.wait
        while True:  # its turn: within the card's own wait, and given up on a stop
            try:
                await asyncio.wait_for(self.lock.acquire(), timeout=1.0)
                break
            except asyncio.TimeoutError:
                if self.epoch != epoch:
                    return "stopped"
                if time.time() >= until:
                    return "busy"
        try:
            if self.epoch != epoch:
                return "stopped"
            if until - time.time() < min(5.0, self.wait / 2):  # its wait used up queuing: no card he couldn't answer
                return "busy"
            fresh = await asyncio.to_thread(left, command, project, script)
            if not fresh:
                return "always"  # an Always allow saved meanwhile covers it
            if any(p.kind is None for p in fresh):
                return "hard"
            problems = fresh
            items = card_items(problems)
            card = {"id": uuid.uuid4().hex[:12], "who": who, "action": action, "command": command[:3000],
                    "why": card_why(problems, self.project), "items": items, "always": always_label(items),
                    "project": self.project, "at": time.time(), "until": until}
            self.open = card
            try:
                self.answer_file.unlink(missing_ok=True)
            except OSError:
                pass
            self.show(card)
            where = ", ".join(f"{i['kind']} {i['scope']}" for i in items)
            self.say(f"🔐 {who} wants to {action}: {command[:200]}  ({where}) · waiting for {self.name}'s OK on the "
                     f"allow card, up to {max(1, round((until - time.time()) / 60))} min")
            how = "timeout"
            while time.time() < until:
                got = self._read(card["id"])
                if got:
                    how = got
                    break
                if self.epoch != epoch:
                    how = "stopped"
                    break
                await asyncio.sleep(POLL)
            if how == "timeout":  # the card goes first (the server then turns a tap down), then one last look for a
                self.show(None)   # tap that landed after the previous one: the server already told him it went through
                how = self._read(card["id"]) or how
            if how == "always":
                try:  # (the server saved it already, webapp.allow_answer: this only fills a gap; nothing new, no write)
                    await asyncio.to_thread(add_rules, [{"kind": i["kind"], "place": i["place"]} for i in items],
                                            command, self.chat)
                except Exception:  # noqa: BLE001
                    pass
            self.say({"once": f"✓ {self.name} allowed it once", "always": f"✓ {self.name} always allows {where} now",
                      "no": f"✋ {self.name} said no: not run", "stopped": "✋ the step was stopped: its card is gone",
                      "timeout": f"⌛ no answer in {max(1, round(self.wait / 60))} min: not run"}.get(how, how))
            return how
        finally:
            self.open = None
            try:
                self.show(None)
            except Exception:  # noqa: BLE001
                pass
            self.lock.release()

    def _read(self, card_id: str) -> str | None:
        try:
            got = json.loads(self.answer_file.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(got, dict) or got.get("id") != card_id:
            return None
        answer = str(got.get("answer") or "")
        if answer not in ("once", "always", "no"):
            return None
        try:
            self.answer_file.unlink(missing_ok=True)
        except OSError:
            pass
        return answer


def answer(answer_file: Path, status_card: dict | None, card_id: str, how: str, chat: str = "") -> tuple[int, str]:
    """The server's side of his tap (webapp): checked against the card the job shows now, written for the job to read,
    and an Always allow saved at once. Returns (http code, message)."""
    if how not in ("once", "always", "no"):
        return 400, "Pick Allow once, Always allow or Don't allow."
    if not isinstance(status_card, dict) or status_card.get("id") != card_id:
        return 409, "That card isn't waiting any more."
    if how == "always":
        if not status_card.get("always"):
            return 400, "That can't be always allowed: Allow once instead."
        add_rules([{"kind": i.get("kind"), "place": i.get("place")} for i in status_card.get("items") or []],
                  status_card.get("command") or "", chat)
    f = Path(answer_file)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.new")
    tmp.write_text(json.dumps({"id": card_id, "answer": how, "at": time.time()}))
    tmp.replace(f)
    return 200, {"once": "Allowed once.", "always": status_card.get("always", "Always allowed") + ": saved.",
                 "no": "Not allowed: it carries on without it."}[how]


def minutes_left(card: dict) -> int:
    """For the Mac and phone notices: how long this card still waits (it may have queued behind another)."""
    try:
        return max(1, round((float(card.get("until") or 0) - time.time()) / 60))
    except (TypeError, ValueError):
        return max(1, round(WAIT / 60))
