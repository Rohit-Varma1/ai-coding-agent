"""Workers that come through ai's give_task tool: ChatGPT and Gemini workers for a Claude lead, and every worker (a
Claude one too) for a ChatGPT or Gemini lead, which has no Agent tool (2026-11-22, the same day). First written as:
ChatGPT and Gemini workers for a Claude lead (Rohit, 2026-11-22: "giving work to other models like opus sonnet gpt
gemini to do"). The picks, the Claude workers and the rules every worker shares are in helpers.py.

The lead hands a piece of the job to one with the give_task tool. ai runs it as one turn of that engine in the job's
own folder (team.consult, with a worker that may edit), on Rohit's plan for it, and the tool's result is its report,
the files it changed and what ai refused. Every command and every file change comes to ai first:
- commands: blocks.py as for any job, then the workers' own rules (helpers.Gate.shell_no: no builds, phone, installs
  or git changes), and a copy run's rules;
- file changes: inside the job's folder only, never a file another worker is changing (helpers.Gate.claim), never a
  secret, and a script's new lines are checked like a command.
It counts in the chat's limit of workers at once (helpers.Gate.take), the job's undo keeps the files as they were
before each of its changes, and the chat shows it as a worker card (chats.py), with its steps so far from
runs/workers/<key>.json while it works.

While one works, the lead can pass it a note (give_task with again: its task number; 2026-11-22, Rohit: "once work
given to worker and i ask lead question, does lead tell workers if any update needed?": it couldn't, so a correction
of his reached a worker only after it had built the old version). The note goes into the worker's own turn (team.py:
ChatGPT and Claude take it in at their next step, Gemini when its current pass ends) and its work so far is kept. And a
message of his reaches the lead at once while the lead only waits for its workers (Pool.lead_waiting): stopping that
wait costs nothing, the workers carry on.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

import helpers

MINUTES = 30  # the longest one task may take (setting "worker_minutes")
TOOL = helpers.TASK_TOOL
META_OPEN, META_CLOSE = "<worker-meta>", "</worker-meta>"  # the card's facts, at the end of the tool's result

RULES = """\
You are {me}, a worker: the lead agent ({lead}) working for {owner} gave you one piece of a job in this project. Do
only that piece, then report back to the lead.
- You may read, search, edit and create files in this folder, and run commands that check your own work (unit tests,
  a script, a linter).
- Refused, because the lead does them once after every worker has reported: Gradle builds, adb and anything on the
  phone, installs, and git commands that change anything (commit, push, checkout, reset, stash…). Don't try another
  way round a refused step; say in your report what should be run.
- Other workers are changing other files at the same time: change only the files your task names, and change them
  with your file-editing tool, not with shell commands (sed -i, cat >, a script that rewrites them): ai keeps two
  workers off one file by watching the edits. If you need a change in another file, or an edit is refused because another worker is changing that file, leave it and say so in
  your report.
- Don't edit CASES.md, AGENTS.md, CLAUDE.md or notes: put the cases you'd add in your report.
- You can't ask {owner} anything, and no tool of yours reaches him; if the piece can't be done, say why.
End with a short, concrete report for the lead, not {owner}: each file you changed and what changed in it, what you
ran and what it showed, what you couldn't check, and what the lead must still do (a build, a phone test)."""

READ_RULES = """\
You are {me}, a helper: the lead agent ({lead}) working for {owner} sent you on one piece of a job in this project. Do
only that piece, then report back to the lead: what you found (file paths with line numbers), what you ran and what it
showed, and what you couldn't check. You only read and search here: nothing that changes a file, no builds, no phone.
You can't ask {owner} anything. Keep the report short and concrete: the lead reads it, not {owner}."""

DESCRIPTION_READ = (
    "Send a ChatGPT or Gemini helper Rohit picked for this chat on one piece of the job. It reads and searches this "
    "job's folder on its own plan (no edits, builds or phone) and its report comes back as this tool's result. It "
    "doesn't see this conversation: write the task in full. Takes minutes; call it together with your other helpers "
    "so they work at the same time.")

DESCRIPTION = (
    "Give one piece of the job to a ChatGPT or Gemini worker Rohit picked for this chat. It works in this job's "
    "folder on its own plan: it reads, edits the files your task names and runs checks of its own work (no builds, "
    "phone, installs or git), then its report comes back as this tool's result, with the files it changed. It "
    "doesn't see this conversation: write the task in full (what to change, in which files, the facts and paths it "
    "needs, how to check it). Takes minutes; call it together with your other workers so they work at the same time.")


AGAIN = ("Optional: the number ai gave a task of this worker (\"task 2\"). Still working on it: your task text reaches "
         "it as a note at its next step and it keeps what it did, so say only what changes (Rohit corrected something, "
         "a fact it needs). Already reported: it carries on in that conversation, so say only what to fix.")

WAITING = {"type": "boolean", "description": (
    "True, with nothing else: collect the reports of workers that carried on while a message of Rohit's stopped your "
    "step (ai says so with his message). Their work isn't lost and they aren't started again.")}


def schema(outside: list[dict]) -> dict:
    import chats
    names = ", ".join(f"\"{o['id']}\" ({chats.MODEL_NAMES.get(o['model'], o['model'])})" for o in outside)
    return {"type": "object", "properties": {
        "worker": {"type": "string", "enum": [o["id"] for o in outside], "description": f"Which worker: {names}."},
        "title": {"type": "string", "description": "The piece in a few words, for its card."},
        "task": {"type": "string", "description": "The whole task: it knows nothing else."},
        "again": {"type": "integer", "description": AGAIN},
        "waiting": WAITING},
        "required": []}


# For a ChatGPT or Gemini lead (codex_agent.py). Codex fixes a conversation's tools when it begins, so every one gets
# this, whatever the chat's workers are then; who the workers are is said in each turn's instructions.
SCHEMA = {"type": "object", "properties": {
    "worker": {"type": "string", "description": "Which worker: its id from ai's Workers note in your instructions."},
    "title": {"type": "string", "description": "The piece in a few words, for its card."},
    "task": {"type": "string", "description": "The whole task: it knows nothing else."},
    "again": {"type": "integer", "description": AGAIN},
    "waiting": WAITING},
    "required": []}
DESCRIPTION_ANY = (
    "Workers (only when ai's instructions for this chat list workers; else it's refused): give one piece of the job "
    "to a worker Rohit picked. It works in this job's folder on its own plan: it reads, and where ai says workers "
    "edit, it edits the files your task names and runs checks of its own work (no builds, phone, installs or git), "
    "then its report comes back as this tool's result. It doesn't see this conversation: write the task in full. "
    "Takes minutes; call it for several pieces at once so they work at the same time.")
OFF = ("Workers are off in this chat, so there's nobody to give this to: do it yourself. (Rohit turns them on with the "
       "👥 chip under the message box.)")
NO_TOOL = ("Rohit set this chat up with workers, but this conversation began before ai gave ChatGPT chats the "
           "give_task tool, and a conversation's tools can't be changed: do the work yourself, and tell him in a "
           "line that a new chat will have workers.")


# The war room (WarRoom, web/app.html warRoomHtml; 2026-11-23, idea 1 of his orchestration list): his message to one
# worker, his pause, and his hand-off of its piece to another model, while the lead carries on.
ROHIT = "[from Rohit] "  # his message to one worker in its Mailbox (team.worker_note wraps it as his)
STEP_NOTES = ("📨", "📋", "🔀", "⏵")  # lines on its card that aren't its own steps: notes, the board, a hand-off
GONE_NO = "Not run: Rohit handed this piece to another model, or its run ended."
PAUSE_MAX = 2 * 3600 - 300  # seconds a pause may last: under team.HOLD_MAX, the hooks that hold a Claude worker's step
HANDED_NOTE = ("(From ai: Rohit handed this piece to you from {old}, which had done {steps} steps of it. Its changes "
               "so far are in the files ({files}): read them first (git diff and the files themselves) and carry on "
               "from them. Don't start over or undo what fits; finish the piece and report on all of it, saying what "
               "you kept of {old}'s work.)")


def _kind_of(line: str) -> str:
    """A step's tick in the war room: "b" the contract board, "m" a message (his or the lead's), "h" a hand-off,
    "s" its own step."""
    line = str(line)
    return "b" if line.startswith("📋") else "m" if line.startswith("📨") else "h" if line.startswith("🔀") else "s"


def _short_path(path, folder) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(folder).resolve()))
    except (ValueError, OSError):
        return Path(str(path)).name


def key_of(task: str) -> str:
    """A task's name for its progress file: the card finds it by the task's own words (chats.py)."""
    return hashlib.sha1(str(task or "").strip()[:2000].encode()).hexdigest()[:16]


def progress_dir(runs: Path) -> Path:
    return Path(runs) / "workers"


def progress(runs: Path, task: str) -> dict:
    try:
        got = json.loads((progress_dir(runs) / f"{key_of(task)}.json").read_text())
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_progress(runs: Path, task: str, steps: int, now: str, edit: bool = True, extra: dict | None = None) -> None:
    """extra: the war room's lane (give): its task number (tn), model, last lines, files, paused, how it ended. Two
    pieces with the same brief share one file (the card finds it by its task's words): each is marked shared, so the
    page offers no controls that could reach the other worker (the xhigh review)."""
    try:
        folder = progress_dir(runs)
        folder.mkdir(parents=True, exist_ok=True)
        if extra and extra.get("tn"):  # every piece writing this file lately, by task number and job
            was, now = progress(runs, task), time.time()
            who = {k: v for k, v in (was.get("writers") or {}).items()
                   if isinstance(v, dict) and not v.get("end") and now - float(v.get("at") or 0) < 900}
            me = f"{extra.get('pid', '')}:{extra['tn']}"
            if extra.get("end"):
                who.pop(me, None)
            else:
                who[me] = {"at": now}
            extra = {**extra, "writers": who}
            if len(who) > 1 or (extra.get("end") and who):  # (the medium review: the mark dropped after one step)
                extra["shared"] = True
        tmp = folder / f"{key_of(task)}.json.new"
        tmp.write_text(json.dumps({**(extra or {}), "steps": steps, "now": " ".join(str(now).split())[:120],
                                   "at": time.time(), "edit": edit}))
        tmp.replace(folder / f"{key_of(task)}.json")
    except OSError:
        pass  # only the card's "step 3 · …" line


def _sweep_progress(runs: Path) -> None:
    """Progress files are kept after a run ends (its card says how it ended until the lead collects the report): the
    ones older than two days go."""
    try:
        old = time.time() - 2 * 86400
        for f in progress_dir(runs).glob("*.json"):
            if f.stat().st_mtime < old:
                f.unlink()
    except OSError:
        pass


def _clear_progress(runs: Path, task: str) -> None:
    try:
        (progress_dir(runs) / f"{key_of(task)}.json").unlink()
    except OSError:
        pass


def _trace(runs: Path, event: str, n: int, worker: str) -> None:
    """When each outside task started and ended (runs/workers/trace.log): whether workers really overlapped."""
    try:
        f = progress_dir(runs) / "trace.log"
        if f.exists() and f.stat().st_size > 500_000:
            f.unlink()
        with open(f, "a") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {event} task {n} {worker}\n")
    except OSError:
        pass


def meta_of(text: str) -> tuple[str, dict]:
    """A give_task result as (what the worker reported, the card's facts)."""
    text = str(text or "")
    at = text.rfind(META_OPEN)
    if at < 0:
        return text.strip(), {}
    end = text.find(META_CLOSE, at)
    try:
        meta = json.loads(text[at + len(META_OPEN):end if end > 0 else None])
    except ValueError:
        meta = {}
    return text[:at].strip(), meta if isinstance(meta, dict) else {}


class Outside:
    """One ChatGPT or Gemini worker's say on its own steps (team._consult_chatgpt asks before each)."""

    def __init__(self, wid: str, gate: helpers.Gate, folder: Path, project: Path, in_copy: bool, snapshot=None,
                 touched=None):
        self.wid, self.gate, self.folder, self.project, self.in_copy = wid, gate, Path(folder), Path(project), in_copy
        self.snapshot, self.touched = snapshot, touched
        self.last_snap = 0.0
        self.shell_since = None  # when its last shell step that may change files began (sweep)
        self.files: list = []  # what it changed: the edits ai let through, and what its shell steps wrote
        self.wrote = 0  # characters of code it wrote (payoff.py: what the lead alone would have had to write)
        self.n, self.name, self.worker_id = 0, "", ""  # its task, model and worker id (the contract board)
        self.box = None  # its Mailbox: paused from the war room, it waits here before its next step (hold)
        self.dead = False  # its run was handed on or ended: a step of its still waiting is refused (the xhigh review:
        # Codex's and agy's questions run as tasks of their own that outlive the run, and one parked in a pause went on
        # for the next worker after Resume, claiming files and counting code for an edit that never ran)

    async def hold(self) -> None:
        """Paused from the war room (web/app.html): its next step waits here until he resumes it, or hands its piece
        to another model (give() then stops this run)."""
        if self.box is not None:
            await self.box.hold()

    async def sweep(self) -> None:
        """What its shell steps changed since the last look is its own from now on (helpers.Gate.shell_changes):
        looked at before its next step and when it reports, since ai isn't told when a command of its ends."""
        since, self.shell_since = self.shell_since, None
        if since is None:
            return
        try:
            for path in await asyncio.to_thread(self.gate.shell_changes, self.wid, since):
                if path not in self.files:
                    self.files.append(path)
                    try:  # what it wrote (payoff.py); a figure never costs a file its claim
                        import payoff
                        self.wrote += await asyncio.to_thread(payoff.added_chars, self.folder, path)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:
            pass

    def _board_news(self) -> None:
        """The contract board's inbox, at each of its steps: questions and answers workers posted reach their owner
        or asker as soon as possible (board.Board.drain)."""
        board = getattr(self.gate, "board", None)
        if board is not None:
            try:
                board.drain()
            except Exception:  # noqa: BLE001  (never a step over it)
                pass

    async def _snap(self, what: str, always: bool = False) -> None:
        if not self.snapshot or (not always and time.time() - self.last_snap < 10):
            return
        self.last_snap = time.time()
        try:
            await self.snapshot(what)
        except Exception:
            pass  # never stop a step over the undo

    async def command(self, plain: str) -> str | None:
        """Why this command isn't run (None when it is). blocks.reason_blocked was asked already."""
        from blocks import interactive_reason, only_reads
        await self.hold()
        if self.dead:
            return GONE_NO
        await self.sweep()
        self._board_news()
        why = interactive_reason(plain) or self.gate.shell_no(plain)
        if why:
            return why
        if self.in_copy:
            import copies
            if copies.aims_at_project(plain, self.project) and not only_reads(plain):
                return (f"Not run: this job works in a separate copy at {self.folder}, not in {self.project}; use the "
                        f"copy's paths.")
        if not only_reads(plain):
            await self._snap(plain, always=True)
            self.shell_since = time.time()
        return None

    async def edit(self, changes: list[dict]) -> str | None:
        """Why this file change isn't made (None when it is)."""
        from blocks import SCRIPT_FILES, SECRET, reason_blocked
        import codex_agent
        await self.hold()
        if self.dead:
            return GONE_NO
        await self.sweep()
        self._board_news()
        paths = []
        for change in changes or []:
            path = str(change.get("path") or "")
            kind = change.get("kind") if isinstance(change.get("kind"), dict) else {}
            moved_to = str(kind.get("move_path") or "")
            for one in [x for x in (path, moved_to) if x]:
                if self.in_copy:
                    import copies
                    if copies.aims_at_project(one, self.project):
                        return (f"Not changed: this job works in a separate copy at {self.folder}, not in "
                                f"{self.project}; edit the copy's files instead of {one}.")
                if not self.gate.inside(one):
                    return helpers.OUTSIDE_NO.format(path=one, folder=self.folder)
                if SECRET.search(one):
                    return f"Not changed: {one} looks like a secret (a key, keystore or .env file): jobs don't write those."
                from blocks import ALLOW_STATE
                if ALLOW_STATE.search(one):
                    return "Not changed: only Rohit answers ai's allow cards and changes the commands he always allows."
                if one.endswith(SCRIPT_FILES):  # a script's new lines are checked like a command
                    added = codex_agent.diff_sides(change.get("diff") or "")[1]
                    why = reason_blocked(added if added.strip() else (change.get("diff") or ""), script=True)
                    if why:
                        return why
                paths.append(one)
            if not path:
                return "ai couldn't see which file this edit changes, so it wasn't applied; try it again."
        board = getattr(self.gate, "board", None)
        for one in paths:  # all or none: a claim is taken only when the whole change may go in
            if self.gate.holder(self.wid, one):
                return helpers.CLAIMED_NO.format(other="Another worker", path=one)
            why = board.edit_no(self.n, one, self.worker_id) if board is not None else ""
            if why:  # another piece's file on the contract board, that piece not started yet
                return why
        for one in paths:
            self.gate.claim(self.wid, one)
            if one not in self.files:
                self.files.append(one)
        try:  # what it wrote, for the run's payoff line (payoff.py)
            import payoff
            self.wrote += sum(len(payoff.added_text(c)) for c in changes or [])
        except Exception:  # noqa: BLE001  (never an edit over a figure)
            pass
        await self._snap("edit " + ", ".join(Path(p).name for p in paths[:3]))
        if self.touched:
            try:
                await self.touched(paths)
            except Exception:
                pass
        return None


FACTS = "(From ai: "


def result_text(name: str, n: int, found: dict, ms: int, model: str, edit: bool = True) -> tuple[str, bool]:
    """What the lead reads as give_task's result, and whether it failed. A worker that failed or ran out of time may
    still have changed files: the lead is told which."""
    text, error = str(found.get("text") or "").strip(), found.get("error")
    files, refused, steps = found.get("files") or [], found.get("refused") or [], found.get("steps") or []
    failed = bool(error) and not text
    parts = []
    if failed:
        parts.append(f"{name} couldn't do task {n}: {error}. Do this piece yourself or give it to another worker."
                     + (" It had already changed files (below): read their diff first." if files else ""))
    else:
        parts.append(f"Task {n}, {name}'s report:\n\n{text}")
        if error:
            parts.append(f"(It ended early: {error}.)")
    cost = found.get("cost")
    facts = [f"{FACTS}{name} took {max(1, ms // 1000)} s and {len(steps)} step{'' if len(steps) == 1 else 's'}"
             + (f", about {cost:.2f} dollars of use at API prices" if cost else "") + "."]
    if edit:
        facts.append("Files it changed, as far as ai saw: " + (", ".join(files) if files else "none") + ".")
    if refused:
        facts.append("Steps ai refused: " + " | ".join(" ".join(str(x).split()) for x in refused[:8]) + ".")
    import board as board_mod  # the contract board's notes aren't the lead's: its questions are said apart
    others = (board_mod.MARK, ROHIT)  # the board's notes, and his own from the war room, are said apart
    told = [x for x in found.get("told") or [] if not str(x).startswith(others)]
    got = [x for x in found.get("got") or [] if not str(x).startswith(others)]
    his = [str(x)[len(ROHIT):] for x in found.get("told") or [] if str(x).startswith(ROHIT)]
    his_got = [str(x)[len(ROHIT):] for x in found.get("got") or [] if str(x).startswith(ROHIT)]
    if found.get("handed"):  # the war room: he moved the piece to another model while it worked
        h = found["handed"]
        facts.append(" ".join(f"Rohit handed this piece from {x['from']} to {x['to']} after {x['steps']} steps."
                              for x in h) + f" {h[-1]['to']} carried on from the changes before it; this is its report. "
                     f"What the piece cost before {'each' if len(h) > 1 else 'the'} hand-off isn't known.")
    if found.get("late_hand"):
        facts.append(f"Rohit asked to hand this piece to {found['late_hand']} just as it finished: its own report "
                     f"stands." if found.get("late_hand_report") else
                     f"Rohit asked to hand this piece to {found['late_hand']} as this run ended without a report: give "
                     f"it to {found['late_hand']} yourself if it's still needed.")
    if found.get("paused"):
        p = int(found["paused"])
        facts.append((f"Rohit paused it for {p // 60}m {p % 60}s." if p >= 60 else f"Rohit paused it for {p} s.")
                     + (" ai resumed it then: a pause can't last longer than 2 hours." if found.get("auto_resumed") else ""))
    if his_got:
        facts.append("Rohit's messages to it from the war room, which it took in: " + " | ".join(
            " ".join(x.split())[:200] for x in his_got[:6]) + ". Check its report covers them.")
    his_lost = [x for x in his if x not in his_got]
    if his_lost:
        facts.append("Rohit's messages to it that never reached it (its turn ended first): " + " | ".join(
            " ".join(x.split())[:200] for x in his_lost[:6]) + ". Act on them yourself.")
    if found.get("board"):
        facts.append(str(found["board"]))
    if got:  # the lead's notes while it worked: check its report covers them
        facts.append("Your notes it got while it worked: " + " | ".join(" ".join(str(x).split())[:160] for x in got[:6])
                     + ". Check its report covers them.")
    lost = [x for x in told if x not in got]
    if lost:  # accepted, but its turn ended (or failed) before they went in: the lead must send them again
        facts.append("Your notes that never reached it (its turn ended first): " + " | ".join(
            " ".join(str(x).split())[:160] for x in lost[:6]) + (f". Send them with again: {n}." if found.get("session") else "."))
    if steps:  # each on one line: the card finds the end of the report by this block
        shown = [" ".join(str(x).split())[:140] for x in steps[:30]] + (
            [f"… and {len(steps) - 30} more"] if len(steps) > 30 else [])
        facts.append("Its steps: " + "; ".join(shown) + ".")
    facts.append("Check its work yourself before you rely on it."
                 + (f" To send it back with points: {helpers.TASK_TOOL} with again: {n}." if found.get("session") else "")
                 + ")")
    parts.append(" ".join(facts))
    meta = {"n": n, "state": "failed" if failed else "done", "ms": ms, "steps": len(steps), "model": model,
            "files": files[:40], "edit": edit, **({"cost": round(float(cost), 4)} if cost else {}),
            **({"told": len(got)} if got else {}),
            **({"rohit": [" ".join(x.split())[:300] for x in his[:6]], "rohit_got": len(his_got)} if his else {}),
            **({"from": [x["from"] for x in found["handed"]]} if found.get("handed") else {}),
            **({"paused": int(found["paused"])} if found.get("paused") else {}),
            **({"kinds": str(found["kinds"])[-80:]} if found.get("kinds") else {}),
            **({"worker0": str(found["worker0"])} if found.get("worker0") else {})}
    return "\n\n".join(parts) + f"\n{META_OPEN}{json.dumps(meta)}{META_CLOSE}", failed


def for_check(text: str, limit: int = 2400) -> str:
    """A give_task result for the honesty check's work log, which keeps only its start: ai's own facts (the files,
    the steps, what was refused) first, then the report (as helpers.record does for a Claude worker)."""
    body, _ = meta_of(text)
    at = body.rfind("\n\n" + FACTS)
    if at < 0:
        return body[:limit]
    return (body[at + 2:] + "\n" + body[:at])[:limit]


def with_worker(data: dict, outside: list[dict], state: dict) -> dict:
    """A piece sent back with again: n and no worker goes to task n's own worker (a ChatGPT lead left it out in three
    runs). The callers fill it in before Pool.run too, so the pool keys and names the piece by that worker, not as a
    new piece named "None" (seen in a real run, 2026-11-23: "task 4, None" in ai's note to the lead)."""
    if str(data.get("worker") or "").strip() or not data.get("again"):
        return data
    try:
        earlier = (state.get("sessions") or {}).get(int(data.get("again") or 0))
    except (TypeError, ValueError, AttributeError):
        earlier = None
    worker = next((o for o in outside if earlier and o["id"] == earlier[0]), None)
    return {**data, "worker": worker["id"]} if worker else data


async def give(data: dict, *, outside: list[dict], gate: helpers.Gate, folder: Path, project: Path, in_copy: bool,
               owner: str, runs: Path, chat: str | None, state: dict, say=None, snapshot=None, touched=None,
               minutes: float | None = None, consult=None, edit: bool = True,
               limit_seconds: float | None = None, lead: str = "claude", mailbox: "Mailbox | None" = None) -> tuple[str, bool]:
    """The give_task tool: (its result's text, whether it's an error). state: this job's tasks so far
    ({"n", "sessions": {task number: (worker id, its conversation)}}). consult: team.consult (tests pass their own).
    edit: False when the chat's workers only read (the engine's own read-only run, nothing put to a guard).
    lead: the engine leading the chat (a ChatGPT or Gemini lead's workers all come this way, Claude ones too).
    mailbox: the lead's notes for it while it works (Pool.run makes one per piece; give_task with again: n)."""
    import board as board_mod
    import chats
    import team
    data = with_worker(data, outside, state)
    worker = next((o for o in outside if o["id"] == str(data.get("worker") or "").strip()), None)
    if not worker:
        return ("No such worker. Rohit picked: " + ", ".join(
            f"\"{o['id']}\" ({chats.MODEL_NAMES.get(o['model'], o['model'])})" for o in outside) + "."), True
    task = str(data.get("task") or "").strip()
    if not task:
        return "Write the task: the worker knows nothing else.", True
    session = None
    try:
        again = int(data.get("again") or 0)
    except (TypeError, ValueError):
        again = 0
    if again:
        earlier = state.setdefault("sessions", {}).get(again)
        if not earlier:
            return (f"Task {again} left no conversation to carry on (it failed, ran out of time, or was in an earlier "
                    f"message of his): leave out \"again\" and write the whole task."), True
        if earlier[0] != worker["id"]:
            return (f"Task {again} wasn't this worker's: leave out \"again\" and write the whole task, or name the "
                    f"worker that did it."), True
        session = earlier[1]
    why = gate.take()
    if why:
        return why, True
    state["n"] = n = state.get("n", 0) + 1
    name = chats.MODEL_NAMES.get(worker["model"], worker["model"])
    metered = {"done": gate.meter is None}  # did the workers pay off? (payoff.py): each worker counted once
    if gate.meter is not None:
        try:
            gate.meter.worker_started()
        except Exception:  # noqa: BLE001
            metered["done"] = True
    wid = f"task {n} ({name})"  # (the piece's own: its file claims stay with it after a hand-off)
    lines: list = []  # its steps, kept here too: a worker that runs out of time still did them
    cur = {"name": name}  # its worker's name now (a hand-off from the war room changes it)
    live = {"tn": n, "model": worker["model"], "began": time.time(), "kinds": [], "recent": [], "from": "",
            "worker": worker["id"], "pid": os.getpid()}  # the war room's lane (web/app.html), in its progress file
    # ("pid": the job that runs it. A job that died never wrote how its pieces ended: chats.task_progress reads a dead
    # pid as stopped, and WarRoom refuses a control from a lane of another job, whose task numbers start at 1 too)
    first_id = worker["id"]  # (its card is the lead's call for this worker: a collected report finds it so)
    guard = None

    def progress_now(now: str) -> None:
        files = [_short_path(f, folder) for f in (guard.files if guard is not None else [])]
        _write_progress(runs, task, len(lines), now, edit,
                        {**live, "paused": bool(mailbox is not None and mailbox.paused), "files": files[:12]})

    def step(line: str) -> None:
        lines.append(line)
        live["kinds"] = (live["kinds"] + [_kind_of(line)])[-80:]
        live["recent"] = (live["recent"] + [" ".join(str(line).split())[:140]])[-3:]
        live["last"] = time.time()  # (its lane: "no step for 3m")
        progress_now(line)
        if say:
            say(cur["name"], line)
    gate.began(wid)  # (a finished task's files are free for a task begun after it: helpers.Gate._free_for)
    board = getattr(gate, "board", None) if edit else None  # the contract board (board.py), when the lead wrote one
    prompt, piece = task, None
    try:  # (never a worker's place over the board: gate.give() is in the finally below)
        piece = board.piece_for(str(data.get("title") or ""), worker["id"], task) if board is not None and board.pieces else None
        if board is not None and board.pieces:
            board.started(piece, n, name)
            for path in (piece or {}).get("owns") or []:  # its files are its own from its start
                gate.claim(wid, path)
            prompt = task + "\n\n" + board.text_for(piece, n=n)
    except Exception:  # noqa: BLE001
        board, prompt = None, task
    if mailbox is not None:
        mailbox.n, mailbox.name, mailbox.worker = n, name, worker["id"]
        mailbox.on_told = lambda note: step(
            ("📋 contract board: " + " ".join(note[len(board_mod.MARK):].split())[:150]) if note.startswith(board_mod.MARK)
            else ("📨 you: " + " ".join(note[len(ROHIT):].split())[:150]) if note.startswith(ROHIT)
            else ("📨 note from the lead: " + " ".join(note.split())[:150]))
        def state_now():  # paused or resumed: its lane at once; "no step for 3m" counts from the resume
            if not mailbox.paused:
                live["last"] = time.time()
            progress_now(lines[-1] if lines else "starting")
        mailbox.on_state = state_now
    _sweep_progress(runs)
    progress_now("starting")
    started = time.time()
    _trace(runs, "start", n, worker["id"])
    try:
        limit = max(1.0, min(120.0, float(minutes or MINUTES))) * 60
    except (TypeError, ValueError):
        limit = MINUTES * 60
    if limit_seconds:  # (tests)
        limit = limit_seconds
    lead_name = {"chatgpt": "ChatGPT", "gemini": "Gemini"}.get(lead, "Claude")
    handed: list = []  # his hand-offs of this piece from the war room: {"from", "to", "steps", "at"}
    ended_ok = {"yes": False}  # it returned a report (its progress file says so until the lead collects it)
    auto_resumed = {"yes": False}  # ai ended a pause at its 2-hour limit (PAUSE_MAX)
    seg = {"start": started, "paused": 0.0, "wrote": 0}  # the current worker's run: its own time limit
    try:
        if snapshot and edit:  # the files as they are before this worker touches anything
            try:
                await snapshot(f"{helpers.TASK_TOOL}: {name}: {str(data.get('title') or task)[:60]}")
            except Exception:
                pass
        guard = Outside(wid, gate, folder, project, in_copy, snapshot, touched) if edit else None
        if guard is not None:
            guard.n, guard.name, guard.worker_id, guard.box = n, name, worker["id"], mailbox
        found = None
        while found is None:
            rules = (RULES if edit else READ_RULES).format(me=name, lead=lead_name, owner=owner)
            run = asyncio.ensure_future(
                (consult or team.consult)(worker["engine"], folder, prompt, worker["model"], worker["effort"] or None,
                                          session, step, owner, lead, rules=rules,
                                          meter=(runs, chat) if chat else None, worker=guard,
                                          read_only=not edit, strict_read=not edit,
                                          **({"inbox": mailbox} if mailbox is not None else {})))
            hand = asyncio.ensure_future(mailbox.handed.wait()) if mailbox is not None and edit else None
            try:
                while True:  # its time limit, less the time he had it paused
                    used = time.time() - seg["start"] - ((mailbox.paused_for() if mailbox is not None else 0.0) - seg["paused"])
                    if used >= limit:
                        break
                    done, _ = await asyncio.wait({run} | ({hand} if hand is not None else set()),
                                                 timeout=min(limit - used, 5.0), return_when=asyncio.FIRST_COMPLETED)
                    if done:
                        break
                    if mailbox is not None and mailbox.paused and time.time() - (mailbox.paused_since or time.time()) > PAUSE_MAX:
                        mailbox.resume()  # (a Claude worker's step waits in hooks that give up after team.HOLD_MAX)
                        auto_resumed["yes"] = True
                        step("⏵ resumed by ai: a pause can't last longer than 2 hours")
            except asyncio.CancelledError:
                run.cancel()
                raise
            finally:
                if hand is not None and not hand.done():
                    hand.cancel()
            if run.done():
                try:
                    found = run.result()
                except asyncio.CancelledError:
                    found = {"text": "", "session": None, "steps": lines, "error": "its run was stopped"}
                except Exception as exc:  # a missing codex, a Codex error: the lead is told, the job goes on
                    found = {"text": "", "session": None, "steps": lines, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
                continue
            handing = hand is not None and hand.done() and mailbox.hand is not None
            if handing:  # his notes now wait for the next worker; a pause waits until it has started
                mailbox.handing = True
            run.cancel()  # out of time, or handed to another model: this worker's run ends here
            await asyncio.wait({run}, timeout=15)
            if not handing:
                found = {"text": "", "session": None, "steps": lines,
                         "error": f"no report within {max(1, int(limit // 60))} minutes"}
                continue
            # his hand-off (the war room): the next model carries the piece on from what this one changed
            new = mailbox.hand
            mailbox.hand = None
            mailbox.handed.clear()
            if guard is not None:
                await guard.sweep()
                guard.dead = True  # a step of the old run still waiting (a pause) is refused, never run for the next
                was, guard = guard, Outside(wid, gate, folder, project, in_copy, snapshot, touched)
                guard.files, guard.wrote, guard.n, guard.box = list(was.files), was.wrote, n, mailbox
            old, old_model, old_engine = name, worker["model"], worker["engine"]
            wrote = guard.wrote if guard is not None else 0
            if gate.meter is not None:  # its time and code count; its cost isn't known (its run was stopped)
                try:
                    gate.meter.worker(old, old_model, old_engine, seg["start"], time.time(), None, wrote - seg["wrote"])
                    gate.meter.worker_started()
                except Exception:  # noqa: BLE001
                    pass
            worker, session = new, None
            name = cur["name"] = chats.MODEL_NAMES.get(worker["model"], worker["model"])
            own = sum(1 for x in lines if not str(x).startswith(STEP_NOTES))
            handed.append({"from": old, "to": name, "steps": own, "at": len(lines)})
            live.update(model=worker["model"], worker=worker["id"], **{"from": old})
            if guard is not None:
                guard.name, guard.worker_id = name, worker["id"]
            # (the board keeps the piece's first name: its claims are by that name, task n (first model), the xhigh review)
            mailbox.epoch += 1  # the old run, however slow to stop, no longer closes it or keeps its notes (team._mine)
            mailbox.name, mailbox.worker, mailbox.open = name, worker["id"], True
            for note in mailbox.held + mailbox.sent:  # notes the first never took in: the next one's first step
                mailbox.q.put_nowait(note)
            mailbox.held, mailbox.sent = [], []
            if mailbox.on_rename:
                try:
                    mailbox.on_rename(name)
                except Exception:  # noqa: BLE001
                    pass
            changed = guard.files if guard is not None else []
            prompt = (task + ("\n\n" + board.text_for(piece, n=n) if board is not None and board.pieces else "") + "\n\n"
                      + HANDED_NOTE.format(old=old, steps=own, files=", ".join(_short_path(f, folder) for f in changed)
                                           if changed else "none yet"))
            seg.update(start=time.time(), paused=mailbox.paused_for(), wrote=wrote)
            mailbox.resume()  # a pause ends with the worker it held
            mailbox.handing = False
            step(f"🔀 handed to {name} by you: it carries on from {old}'s changes")
        if mailbox is not None and mailbox.hand is not None:  # he handed it on just as it finished: its report stands
            found["late_hand"] = chats.MODEL_NAMES.get(mailbox.hand.get("model"), mailbox.hand.get("model"))
            found["late_hand_report"] = bool(str(found.get("text") or "").strip())
            mailbox.hand = None
        if guard is not None:
            await guard.sweep()
            found["files"] = list(guard.files)  # also when it failed or ran out of time partway
        if found.get("cost"):  # for the run's last line (helpers.Gate.summary)
            gate.spent(name, float(found["cost"]), claude=worker["engine"] == "claude" and lead == "claude")
        if found.get("session"):
            state.setdefault("sessions", {})[n] = (worker["id"], found["session"])
        if mailbox is not None:
            found["told"], found["got"] = list(mailbox.told), list(mailbox.got)
            if mailbox.paused_for() >= 1:
                found["paused"] = mailbox.paused_for()
            found["auto_resumed"] = auto_resumed["yes"]
        found["kinds"] = "".join(live["kinds"])  # (its lane's ticks once it has reported: the war room)
        if handed:
            found["handed"] = handed
            if found.get("steps") is not lines:  # (an error's found already holds every step)
                found["steps"] = [x for x in lines[:handed[-1]["at"]] if not str(x).startswith(STEP_NOTES)] \
                    + list(found.get("steps") or [])
        found["worker0"] = first_id
        if board is not None and board.pieces:
            try:  # its piece is done; a question for it still open goes to the lead
                board.ended(n)
                found["board"] = board.summary_for(n)
            except Exception:  # noqa: BLE001  (never a worker's report over the board)
                pass
        if not metered["done"]:  # did the workers pay off? (payoff.py). No cost reported (it failed or ran out
            metered["done"] = True  # of time before its engine said): not known, never $0 (the medium review)
            try:
                gate.meter.worker(name, worker["model"], worker["engine"], seg["start"], time.time(), found.get("cost"),
                                  (guard.wrote if guard is not None else 0) - seg["wrote"])
            except Exception:  # noqa: BLE001
                pass
        ended_ok["yes"] = True
        return result_text(name, n, found, int((time.time() - started) * 1000), worker["model"], edit)
    finally:
        gate.ended_task(wid)
        if board is not None and board.pieces:
            try:
                board.ended(n)
            except Exception:  # noqa: BLE001
                pass
        if not metered["done"]:  # stopped (the job ended or Stop): its time and code count, its cost isn't known
            try:
                gate.meter.worker(name, worker["model"], worker["engine"], seg["start"], time.time(), None,
                                  (guard.wrote if guard is not None else 0) - seg["wrote"])
            except Exception:  # noqa: BLE001
                pass
        if guard is not None:
            guard.dead = True  # (a step still waiting in a pause is refused as the pause lets go)
        if mailbox is not None:
            mailbox.open = mailbox.handing = False
            mailbox.go.set()  # (nothing waits on a pause once its run has ended)
        gate.give()
        try:  # its card, until the lead collects the report: reported (waiting for the lead), or stopped
            _write_progress(runs, task, len(lines), lines[-1] if lines else "", edit,
                            {**live, "paused": False, "end": "reported" if ended_ok["yes"] else "stopped"})
        except Exception:  # noqa: BLE001
            _clear_progress(runs, task)
        _trace(runs, "end", n, worker["id"])


UNCOLLECTED = ("(From ai, not from Rohit: your turn ended, but workers you gave pieces to carried on while your step "
               "was stopped and their reports are not collected: {names}. Call give_task with waiting: true (nothing "
               "else) now, check what they did as for any worker, then finish the job and give Rohit one answer "
               "that covers it.)")

CARRIED = ("(From ai: this worker was already on this piece and carried on while your step was stopped. This is its "
           "report of that same run, not a second one.)\n\n")
NONE_WAITING = "No worker is still working or waiting to be collected."
TOLD = ("Told task {n} ({name}): it takes your note in {when} and keeps what it did so far. Its report still comes "
        "back to you: collect it with give_task and waiting: true (nothing else) when you're ready, and check it covers "
        "the note.")
TOO_LATE = ("Task {n} ({name}) had already finished before your note, so it didn't get it. Collect its report (give_task, "
            "waiting: true), then send it back with again: {n} and only the change.")
NOT_YOURS = "Task {n} is {owner}'s, not {worker}'s: name its worker, or leave out worker."


def read_now(messages, urgent: bool, paused: bool, pool, other_steps: int = 0, helpers_live: int = 0) -> bool:
    """His message is read at once, as if urgent: the lead is only waiting for its give_task workers, and nothing else
    of its runs that stopping the step would end (other_steps: its other steps under way; helpers_live: the helper
    gate's count, give_task workers included). The xhigh review, 2026-11-22: never while a step of its own runs."""
    return bool(messages and not urgent and not paused and pool is not None and pool.lead_waiting()
                and not other_steps and helpers_live <= len(pool.live))


class Mailbox:
    """The lead's notes for one worker while it works (give_task with again: its task number). team.consult takes
    them into the worker's own turn: ChatGPT and Claude at their next step, Gemini when its current pass ends. A note
    counts as delivered only once the turn that carried it completed (deliver_turn); one that missed its turn waits in
    held for one more turn (team.py), and one that never got in is listed in the report as such."""

    def __init__(self):
        self.q: asyncio.Queue = asyncio.Queue()
        self.n = 0  # its task number, once give() has given it one
        self.name = ""
        self.open = True  # False once its run has ended: a note then can't reach it
        self.told: list[str] = []  # accepted from the lead
        self.got: list[str] = []  # taken in by a turn that completed: the report says which didn't reach it
        self.sent: list[str] = []  # gone into the turn under way, not yet counted (its turn may still fail)
        self.held: list[str] = []  # missed the turn: for one more turn after it (team.py)
        self.on_told = None  # give(): the note as a step on its card and in the lead's log
        # the war room (WarRoom, web/app.html): his pause, and his hand-off of its piece to another model
        self.go = asyncio.Event()
        self.go.set()  # cleared while he has it paused: its next step waits (Outside.hold)
        self.paused_since: float | None = None
        self.paused_s = 0.0  # seconds it spent paused: its time limit doesn't run then (give)
        self.hand: dict | None = None  # the worker he handed its piece to, until give() takes it over
        self.handing = False  # give() is starting that worker: notes wait for it (put), a pause is refused
        self.epoch = 0  # which run owns it: one more with each hand-off (team._mine)
        self.handed = asyncio.Event()
        self.worker = ""  # its worker's id now (a hand-off changes it)
        self.on_state = None  # give(): its progress file again (paused, resumed)
        self.on_rename = None  # Pool: its name in the notes to the lead, after a hand-off

    @property
    def paused(self) -> bool:
        return not self.go.is_set()

    def paused_for(self) -> float:
        """Seconds paused so far, the pause under way included."""
        return self.paused_s + (time.time() - self.paused_since if self.paused_since else 0.0)

    async def hold(self) -> None:
        await self.go.wait()

    def pause(self) -> bool:
        if not self.open or self.paused or self.handing or self.hand is not None:
            return False
        self.go.clear()
        self.paused_since = time.time()
        self._state()
        return True

    def resume(self) -> bool:
        if not self.paused:
            return False
        self.paused_s = self.paused_for()
        self.paused_since = None
        self.go.set()
        self._state()
        return True

    def hand_to(self, worker: dict) -> bool:
        """His tap on "Hand its piece to …": give() stops this worker's run and starts that one on the piece."""
        if not self.open or self.hand is not None:
            return False
        self.hand = worker
        self.handed.set()
        return True

    def _state(self) -> None:
        if self.on_state:
            try:
                self.on_state()
            except Exception:  # noqa: BLE001 (its card's line is never worth the pause)
                pass

    def into_turn(self, note: str) -> None:
        self.sent.append(note)

    def turn_done(self, ok: bool) -> None:
        """The turn that carried sent notes ended: completed, they're delivered; failed, they wait for another turn."""
        (self.got if ok else self.held).extend(self.sent)
        self.sent.clear()

    def drain(self) -> list[str]:
        """Every note not yet in a turn: held ones and those still queued."""
        out, self.held = list(self.held), []
        while not self.q.empty():
            out.append(self.q.get_nowait())
        return out

    def put(self, note: str) -> bool:
        if not self.open and not self.handing:
            return False
        self.q.put_nowait(note)
        self.told.append(note)
        if self.on_told:
            try:
                self.on_told(note)
            except Exception:  # noqa: BLE001 (a card that can't be written never loses the note)
                pass
        return True
SEP = "\n\n-----\n\n"  # between the reports of one collection (chats.py gives each back to its own card)


class WarRoom:
    """His controls from the war room on the page (web/app.html warRoomHtml, webapp.worker_control): a JSON line each
    in runs/<lane>.workers ({"id", "n", "do": "say" | "pause" | "resume" | "hand", "text", "to"}), read every second
    while a worker works, and each answered in runs/<lane>.workers.ack ({"id", "ok", "said"}) for the page to say."""

    def __init__(self, pool: "Pool", path: Path, outside: list[dict], edit: bool = True):
        self.pool, self.path, self.outside, self.edit = pool, Path(path), list(outside), edit
        self.ack = Path(str(path) + ".ack")
        self.task = None
        self.rev = 0  # controls applied: the job's status says it (notify), so the page's stamp changes and it redraws
        self.notify = None  # (a pause with no new step changed nothing the page's stamp counted: seen in two real runs)
        for f in (self.path, self.ack):  # nothing left over from an earlier job of this lane
            try:
                f.unlink()
            except OSError:
                pass

    def wake(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self._run())

    async def _run(self) -> None:
        try:
            while True:
                await asyncio.sleep(0)  # (a piece just started takes its task number first)
                for c in self.take():
                    try:
                        ok, said = self.apply(c)
                    except Exception as exc:  # noqa: BLE001 (one control that broke never stops the reader: the
                        ok, said = False, f"ai couldn't apply that ({type(exc).__name__}); try again."  # medium review)
                    self.answer(c, ok, said)
                    if ok and self.notify:
                        self.rev += 1
                        try:
                            self.notify(self.rev)
                        except Exception:  # noqa: BLE001
                            pass
                if not self.pool.live:
                    return
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 (never a job over the war room)
            pass

    def take(self) -> list[dict]:
        import safefile
        try:
            with safefile.locked(self.path):
                raw = self.path.read_text().splitlines()
                self.path.unlink()
        except OSError:
            return []
        out = []
        for line in raw:
            try:
                c = json.loads(line)
            except ValueError:
                continue
            if isinstance(c, dict):
                out.append(c)
        return out

    def apply(self, c: dict) -> tuple[bool, str]:
        import chats
        try:
            n = int(c.get("n") or 0)
        except (TypeError, ValueError):
            n = 0
        do = str(c.get("do") or "")
        if str(c.get("job") or "") not in ("", str(os.getpid())):  # a lane of an earlier job (the medium review)
            return False, f"That lane is from an earlier run: its worker isn't working any more."
        got = next(((k, b) for k, b in self.pool.boxes.items() if b.n == n), None)
        if got is None:
            return False, f"Task {n} isn't working in this run any more: tell the lead instead."
        key, box = got
        name = box.name or key[0]
        if key not in self.pool.live or not (box.open or box.handing):
            return False, f"{name} (task {n}) had already reported: tell the lead instead."
        if box.hand is not None or box.handing:  # handed on a moment ago: the next worker is starting
            name = chats.MODEL_NAMES.get((box.hand or {}).get("model"), name) if box.hand else name
            if do != "say":
                return False, f"Task {n} is being handed to another model: try again once it has started."
        now = next((o for o in self.outside if o["id"] == (box.worker or key[0])), None) or {}
        if do == "say":
            text = str(c.get("text") or "").strip()[:2000]
            if not text:
                return False, "Write the message first."
            if not box.put(ROHIT + text):
                return False, f"{name} (task {n}) had already reported: tell the lead instead."
            when = "when its current pass ends" if now.get("engine") == "gemini" else "at its next step"
            return True, (f"Sent to {name} only: it takes it in {when}" + (", once you resume it" if box.paused else "")
                          + ". The lead reads it in its report.")
        if do == "pause":
            if not self.edit:
                return False, "Only workers that edit can be paused: a helper that only reads has no step ai holds."
            if box.paused:
                return True, f"{name} is already paused."
            if not box.pause():
                return False, f"{name} (task {n}) had already reported."
            return True, (f"{name} stops before its next command or edit and waits (it may finish reading first); what "
                          f"it did is kept. The lead and the others carry on.")
        if do == "resume":
            return True, f"{name} carries on from where it stopped." if box.resume() else f"{name} wasn't paused."
        if do == "hand":
            if not self.edit:
                return False, "Only workers that edit can be handed on."
            to = next((o for o in self.outside if o["id"] == str(c.get("to") or "")), None)
            if to is None:
                return False, "That model isn't one of this chat's workers."
            if to["id"] == (box.worker or key[0]):
                return False, f"{name} has it already."
            if not box.hand_to(to):
                return False, "This piece is already being handed on."
            new = chats.MODEL_NAMES.get(to["model"], to["model"])
            return True, f"Handing task {n} to {new}: {name} stops and {new} carries on from what it changed. The lead gets {new}'s report."
        return False, "ai doesn't know that control."

    def answer(self, c: dict, ok: bool, said: str) -> None:
        import safefile
        try:
            safefile.append_line(self.ack, json.dumps({"id": str(c.get("id") or ""), "ok": ok, "said": said}))
            with safefile.locked(self.ack):  # (after append_line has let go of it: a lock is never taken twice)
                lines = self.ack.read_text().splitlines()
                if len(lines) > 40:
                    safefile.write_atomic(self.ack, "\n".join(lines[-20:]) + "\n")
        except OSError:
            pass


def _start(start, box: Mailbox):
    """The worker's run, given its mailbox when start takes one (both engines' start(box); tests' may not)."""
    import inspect
    try:
        takes = bool(inspect.signature(start).parameters)
    except (TypeError, ValueError):
        takes = False
    return start(box) if takes else start()


class Pool:
    """A job's give_task workers, kept apart from the lead's own step. A message of Rohit's that stops the lead's step
    (urgent, a pause) used to stop its workers with it: on 2026-11-22 two workers were cut off 90 s into their drafts
    and the lead started both again ("i did mark urgent… u cant even do 1 thing properly"). Now the tool call is
    cancelled and the worker's own run goes on (asyncio.shield); the lead collects its report afterwards, with
    give_task waiting, or by asking for the same piece again, which hands over the run already under way.

    live: a piece's key -> its running task. kept: a finished piece nobody was waiting for -> its (text, failed)."""

    def __init__(self):
        self.live: dict = {}
        self.kept: dict = {}
        self.names: dict = {}  # a key -> "GPT-6.2 Astra: Pill drafts", for the notes
        self.boxes: dict = {}  # a key -> its Mailbox: the lead's notes while it works, and its task number
        self.waiting = 0  # give_task calls under way that are waiting for a worker (lead_waiting)
        self.on_change = None  # told lead_waiting() whenever it may have changed: the job's status, for the page
        self.reminded = 0  # times the lead was sent back to collect before its run could end
        self.meter = None  # payoff.Meter: the lead's waits, briefs and reports (did the workers pay off?)
        self.board = None  # board.Board: the contract board, when the lead can write one (edit workers)
        self.court = None  # court.Court: the plan court, when the lead can hold one (edit workers)
        self.started_at: dict = {}  # a piece's key -> when its worker started (a brief written while one worked)
        self.room = None  # WarRoom: his controls from the page while its workers work

    def _changed(self) -> None:
        self._meter("waiting", self.waiting)
        if self.on_change:
            try:
                self.on_change(self.lead_waiting())
            except Exception:  # noqa: BLE001 (the status line is never worth a worker)
                pass

    def lead_waiting(self) -> bool:
        """The lead is only waiting for its workers right now: a message of his can stop that wait at once (agent.py,
        codex_agent.py), since the workers carry on. Before, it waited for the workers' reports, so a correction of
        his reached a worker only after it had built the old version."""
        return self.waiting > 0 and bool(self.live)

    def has_task(self, n) -> bool:
        """Task n is one of this pool's pieces and still working: give_task with again: n is a note for it."""
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            return False
        return bool(n) and any(box.n == n and k in self.live and (box.open or box.handing) for k, box in self.boxes.items())

    def tell(self, data: dict) -> tuple[str, bool] | None:
        """give_task with again: n for a piece that is still working, or finished and not collected: the note goes
        to it (or the lead is told it's too late). None: not one of this pool's pieces (again's old meaning: send a
        reported piece back)."""
        try:
            n = int(data.get("again") or 0)
        except (TypeError, ValueError):
            return None
        if not n:
            return None
        for key, box in self.boxes.items():
            if box.n != n:
                continue
            worker, owner = str(data.get("worker") or "").strip(), box.worker or key[0]  # (handed on: its new worker)
            if worker and worker != owner:
                return NOT_YOURS.format(n=n, owner=owner, worker=worker), True
            note = str(data.get("task") or "").strip()
            if not note:
                return "Write the note: what changes for that worker.", True
            name = box.name or key[0]
            if key in self.live and box.put(note):
                when = "when its current pass ends" if "gemini" in (box.worker or key[0]).lower() or "Gemini" in name else "at its next step"
                return TOLD.format(n=n, name=name, when=when), False
            if key in self.live or key in self.kept:
                return TOO_LATE.format(n=n, name=name), True
        return None

    @staticmethod
    def _title(data: dict) -> str:
        return " ".join(str(data.get("title") or "").lower().split())

    def _find(self, data: dict):
        """The piece this call means: one already under way or kept for this worker with the same task or the same
        title (the lead rewords a task it asks for again), else a new one."""
        worker, task, title = str(data.get("worker") or "").strip(), key_of(data.get("task") or ""), self._title(data)
        for k in list(self.live) + list(self.kept):
            if k[0] == worker and (k[1] == task or (title and k[2] == title)):
                return k
        return (worker, task, title)

    def pending(self) -> list[str]:
        out = []
        for k in list(self.live) + list(self.kept):
            n = getattr(self.boxes.get(k), "n", 0)
            out.append((f"task {n}, " if n else "") + self.names.get(k, k[0])
                       + ("" if k in self.live else " (finished, report waiting)"))
        return out

    def note(self) -> str:
        """Said with a message of his while workers are on their pieces (his message stopped the lead's step, or will
        be read after it): how to tell a worker his change, and to collect them after."""
        names = self.pending()
        if not names:
            return ""
        working = bool(self.live)
        return ("\n\n(From ai: your workers carry on. " + "; ".join(names[:6]) + ". "
                + ("If what Rohit says changes a piece a worker is still working on, tell that worker now: give_task "
                   "with its worker, again: its task number, and task: only the change (it takes it in at its next step "
                   "and keeps what it did). " if working else "")
                + "Answer Rohit, then collect their reports with give_task and waiting: true (nothing else). Don't "
                "start those pieces again: that work is not lost.)")

    def _done(self, key, task) -> None:
        self.live.pop(key, None)
        self.started_at.pop(key, None)
        self._changed()
        box = self.boxes.get(key)
        if box is not None:
            box.open = False
        if task.cancelled():
            self.names.pop(key, None)
            self.boxes.pop(key, None)
            return
        exc = task.exception()
        self.kept[key] = ((f"The worker's run broke: {type(exc).__name__}: {str(exc)[:200]}. Do this piece yourself "
                           f"or give it to another worker."), True) if exc else task.result()

    async def run(self, data: dict, start, label: str = "") -> tuple[str, bool]:
        """One give_task call. start(): the coroutine that runs the worker (workers.give)."""
        if data.get("waiting"):
            return self._read(await self.collect())
        late = ""
        if self.board is not None and data.get("again") and not self.has_task(data.get("again")):
            try:  # the answer to a board question of a worker that has reported: said once, not a new run
                late = self.board.late_answer(int(data.get("again") or 0))
            except (TypeError, ValueError):
                late = ""
        if late:
            return late, True
        told = self.tell(data)  # again: n for a piece still working: a note for it, never a second run
        if told is not None:
            if not told[1]:
                self._meter("brief", str(data.get("task") or ""), True)
                if self.board is not None:  # the lead's answer to a board question of that worker's
                    self.board.lead_answered(int(data.get("again") or 0), str(data.get("task") or ""))
            return told
        key = self._find(data)
        court = self.court
        if court is not None and court.wanted() and key not in self.live and key not in self.kept:
            import court as court_mod  # pieces at the same time, and no plan court yet: held, as for the board
            no_board = self.board is not None and not self.board.pieces
            if key in court.held_keys:  # given again unchanged: it starts (no court for this job, if it hadn't sat)
                if court.state == "none":
                    court.skipped = True
                if no_board:
                    self.board.held = True
                    self.board.held_keys = getattr(self.board, "held_keys", set()) | {key}
            elif self.live or (self.board is not None and len(self.board.pieces) >= 2):
                court.held_keys.add(key)
                if self.board is not None:
                    self.board.release_waits()  # the running pieces' waits return: the lead acts now
                if court.state == "asked":  # it sat: its answers are owed, not a plan
                    return court_mod.WAITING.format(tool=court_mod.TOOL, ids=", ".join(
                        o["id"] for o in court.objections)) + " Then give this piece again.", True
                return court_mod.HELD.format(
                    tool=court_mod.TOOL, working=" (the worker already working carries on)" if self.live else "",
                    board=", then write the contract board" if no_board else "",
                    neither="neither" if no_board else "no court"), True
        if self.board is not None and not self.board.pieces and key not in self.live and key not in self.kept:
            import board as board_mod  # a second piece at the same time and no contract board: held once
            held = getattr(self.board, "held_keys", None)
            if held is None:
                held = self.board.held_keys = set()
            if key in held:  # given again unchanged: it starts (and so do the others held with it, when given)
                self.board.held = True
            elif self.live and not self.board.held:
                held.add(key)  # every new piece until the board, or until the lead gives a held one again
                self.board.release_waits()  # the running pieces' waits return, so the lead can write it now
                return board_mod.HELD.format(tool=board_mod.TOOL), True
        if str(data.get("task") or "").strip():  # what the lead wrote to hand it out. Written while a worker worked
            # only if one had started a few seconds before: pieces handed out together (a ChatGPT lead starts them in
            # one exec cell) were all written before any worker started (the xhigh review)
            now = time.time()
            self._meter("brief", str(data.get("task") or ""),
                        any(now - at >= 3 for k, at in self.started_at.items() if k in self.live))
        if key in self.kept:
            text, failed = self.kept.pop(key)
            self.names.pop(key, None)
            self.boxes.pop(key, None)
            return self._read((CARRIED + text, failed))
        carried = key in self.live
        if not carried:
            box = self.boxes[key] = Mailbox()
            self.started_at[key] = time.time()
            task = asyncio.ensure_future(_start(start, box))
            self.live[key] = task
            self.names[key] = (label or "").strip().rstrip(":").strip() or key[0]  # ("sonnet: " when it had no title)
            task.add_done_callback(lambda t, k=key: self._done(k, t))
            title = " ".join(str(data.get("title") or "").split())[:60]
            box.on_rename = lambda name, k=key, t=title: self.names.__setitem__(k, f"{name}: {t}" if t else name)
            if self.room is not None:
                self.room.wake()
        # shielded: when this call is cancelled (his message stopped the lead's step), the worker's run goes on
        self.waiting += 1
        self._changed()
        try:
            got, question = await self._until(asyncio.shield(self.live[key]))
            if isinstance(question, str):  # another of its waits brought a question: this one returns too
                return self._read((question, False))
            if question is not None:  # a worker asks the lead on the contract board: answered now, workers carry on
                n = getattr(self.boxes.get(key), "n", 0)
                started = f"; task {n} ({self.names.get(key, key[0])}) is working on this piece" if not carried and n else ""
                return self._read((self.board.hand_to_lead(question, self._worker_of(question["from"]), started), False))
            text, failed = got
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the worker's run broke: the lead is told, the job goes on
            text, failed = self.kept.get(key) or (f"The worker's run broke: {type(exc).__name__}: {str(exc)[:200]}. "
                                                  f"Do this piece yourself or give it to another worker.", True)
        finally:
            self.waiting -= 1
            self._changed()
        self.kept.pop(key, None)
        self.names.pop(key, None)
        self.boxes.pop(key, None)
        return self._read(((CARRIED if carried else "") + text, failed))

    async def _until(self, shielded):
        """(the worker's result, None), or (None, a board question for the lead) when one comes first: the lead
        answers it while its workers carry on (board.py)."""
        board = self.board
        if board is None:  # (a board with no pieces yet still releases the wait for a held piece: board.release_waits)
            return await shielded, None
        await asyncio.sleep(0)  # (a worker just started takes its task number first: the lead is told which it is)
        ask = asyncio.ensure_future(board.question_for_lead(board.round))

        def give_back():  # a question this wait took but won't hand over goes back to the board
            if ask.done() and not ask.cancelled() and ask.exception() is None:
                board.give_back(ask.result())
            else:
                ask.cancel()
        try:
            done, _ = await asyncio.wait({shielded, ask}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            give_back()
            raise
        if shielded in done:
            give_back()
            return shielded.result(), None
        shielded.cancel()  # (only the shield: the worker's own run goes on)
        return None, ask.result()

    def _worker_of(self, n) -> str:
        return next((box.worker or k[0] for k, box in self.boxes.items() if box.n == n), "")

    def _read(self, got: tuple[str, bool]) -> tuple[str, bool]:
        """A result the lead reads: into its context (payoff.py counts what that costs it)."""
        self._meter("report", meta_of(got[0])[0])
        return got

    def _meter(self, what: str, *args) -> None:
        """Tell payoff.Meter; a figure is never worth a worker's report or the lead's step."""
        if self.meter is None:
            return
        try:
            getattr(self.meter, what)(*args)
        except Exception:  # noqa: BLE001
            pass

    async def collect(self) -> tuple[str, bool]:
        """Every piece still working (waited for) or kept: their reports, one after the other."""
        if not self.live and not self.kept:
            return NONE_WAITING, False
        if self.live:
            self.waiting += 1
            self._changed()
            try:
                _, question = await self._until(asyncio.shield(asyncio.gather(*list(self.live.values()),
                                                                              return_exceptions=True)))
                if isinstance(question, str):
                    return question, False
                if question is not None:  # a worker asks the lead on the contract board (board.py)
                    return self.board.hand_to_lead(question, self._worker_of(question["from"])), False
            finally:
                self.waiting -= 1
                self._changed()
            await asyncio.sleep(0)  # (their done-callbacks have put the reports in kept)
        got = list(self.kept.items())
        self.kept.clear()
        for k, _ in got:
            self.names.pop(k, None)
            self.boxes.pop(k, None)
        text = SEP.join(CARRIED + t for _, (t, _f) in got) or NONE_WAITING
        return text, bool(got) and all(f for _, (_t, f) in got)

    def close(self) -> None:
        """The job ends (or Stop): no worker runs on."""
        for task in list(self.live.values()):
            task.cancel()
