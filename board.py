"""The contract board: workers ask each other (idea 4 of Rohit's orchestration list, 2026-11-22: "Before handing out
pieces, the lead writes a contract board: which worker owns which file, and what each piece exposes (function names,
signatures). Workers can post a question to the board; the owning worker or the lead answers. Joins between pieces are
where runs with several workers break.")

- The lead writes it with the contract_board tool before pieces work at the same time: each piece's title, worker,
  the files it owns and what it exposes to the others, and the conventions they share. A second piece handed out while
  another works and no board is written is held once (workers.Pool.run).
- Each worker's task carries the board (text_for): its own piece, the others', and how to ask. Its own files are held
  for it from its start (helpers.Gate.claim), and a file of a piece that hasn't started is refused to the others.
- A worker asks with a shell command of its own, `…/board-t2 ask P1 "…"` (script_for: one per task, so ai knows who
  asks): it checks the piece exists, writes the question to the board's inbox and says it was posted. ai reads the
  inbox at each step of any worker and every second while the lead waits (drain). At first ai read the command line
  before it ran, and a worker that put the path in a variable (`$B ask P1 "…"`, a real run) was told "posted" while
  nothing was. The owner, while it works, gets the question as a note (workers.Mailbox, which every engine takes in
  during its run) and answers with its own `board-tN answer Q1 "…"`; the answer reaches the asker as a note. A question to the lead, or to a piece that isn't
  working, ends the lead's give_task wait at once (workers.Pool.run: the workers carry on), and the lead answers with
  give_task again: the asker's task number, which is a note for it (Pool.tell). An owner that ends with a question
  unanswered passes it to the lead.
- The board, and each question with its answer, comes back to the lead in the reports (summary_for).
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

TOOL = "contract_board"
CLAUDE_TOOL = "mcp__ai__contract_board"
MARK = "[contract board] "  # a board note in a worker's mailbox (team.worker_note wraps it as the board's)

# A worker's own board command (script_for). It checks what it can (the piece, the form), writes to the inbox and
# says so; ai does the rest (Board.drain).
SCRIPT_TEXT = r"""#!/bin/sh
# ai's contract board for task {n} of one job (board.py): ask another piece's owner or the lead, or answer a question.
exec python3 - "$@" <<'PY'
import json, os, sys, time
board, n = {dir!r}, {n}
args = sys.argv[1:]
usage = 'usage: board ask P1 "your question" (or lead instead of P1)   or   board answer Q1 "your answer"'
if len(args) < 3 or args[0] not in ("ask", "answer") or not " ".join(args[2:]).strip():
    print(usage)
    sys.exit(2)
try:
    known = json.load(open(os.path.join(board, "board.json")))
except Exception:
    known = {{}}
target = args[1].strip().upper()
if args[0] == "ask" and target != "LEAD" and known.get("pieces") and target not in known["pieces"]:
    print("Not posted: there is no piece " + args[1] + " on the board. The pieces: " + ", ".join(known["pieces"]) + ", or lead.")
    sys.exit(1)
if args[0] == "answer" and not target.startswith("Q"):
    print(usage)
    sys.exit(2)
with open(os.path.join(board, "inbox.jsonl"), "a") as fh:
    fh.write(json.dumps({{"task": n, "verb": args[0], "to": args[1], "text": " ".join(args[2:])[:3000], "at": time.time()}}) + "\n")
print("Posted to the contract board. The answer reaches you as a note while you work: carry on with what doesn't depend on it."
      if args[0] == "ask" else "Answer posted to the contract board: ai passes it to the worker who asked.")
PY
"""

DESCRIPTION = (
    "The contract board: before pieces of the job work at the same time, write down who owns what, so the joins "
    "between them fit. For each piece: its title (the one you'll give its task), its worker, the files it owns (only "
    "it changes them), and what it exposes to the other pieces (function names with their signatures, data shapes, "
    "file paths, command-line flags); plus the conventions every piece follows. ai gives every worker the board with "
    "its task, keeps each piece's files to its own worker, and lets workers ask each other questions on it. Call it "
    "again to change it: the workers already working get the change. Workers' questions for you come back as the "
    "result of your give_task wait: answer with give_task, again: the asker's task number, task: your answer.")

SCHEMA = {"type": "object", "properties": {
    "pieces": {"type": "array", "items": {"type": "object", "properties": {
        "title": {"type": "string", "description": "The piece in a few words: the same title you'll give its give_task."},
        "worker": {"type": "string", "description": "Its worker's id, as in give_task."},
        "owns": {"type": "array", "items": {"type": "string"}, "description": "The files only this piece changes."},
        "exposes": {"type": "string", "description": "What the other pieces may rely on: exact names, signatures, "
                                                     "return values and errors, data shapes, paths."}},
        "required": ["title", "owns"]}},
    "shared": {"type": "string", "description": "Conventions every piece follows (naming, error types, formats)."}},
    "required": ["pieces"]}

HELD = ("Not started yet: another worker is already working, and pieces that work at the same time need a contract "
        "board first, so that what one exposes is what the other expects. Call {tool} now: for each piece its worker, "
        "the files it owns and what it exposes to the others (names, signatures, data shapes); the worker already "
        "working gets it as a note. Then give this piece again. If the pieces really don't touch each other, give it "
        "again unchanged: it starts.")
POSTED = ("Posted the contract board ({n} piece{s}). Each worker gets it with its task{told}. Give each piece with "
          "give_task under its title here.")
CARRY_ON = "(From ai: your workers carry on"  # a give_task result that isn't a report: the worker goes on (chats.py)
QUESTION_FOR_LEAD = ("(From ai: your workers carry on{started}.) A worker asks you on the contract board: {qid} from "
                     "task {n} ({name}): \"{text}\". Answer it now with give_task: worker \"{worker}\", again: {n}, task: "
                     "\"{qid}: your answer\" (starting with {qid}; it reaches that worker as a note while it works). Your other give_task calls of this "
                     "step have returned too, so nothing waits on you. Then carry on: collect the reports with give_task "
                     "and waiting: true. Don't start those pieces again.")
OTHER_WAIT = ("(From ai: your workers carry on. This call returned so that you can act on another of your give_task "
              "calls of this step, which came back with a worker's question or a piece held for the contract board: do "
              "what it says, then collect the reports with give_task and waiting: true. Don't start this piece again.)")
LATE_ANSWER = ("Task {n} has already reported, so your answer can't reach it as a note (its question {qid} is closed). "
               "If your answer changes its work, send it back with again: {n} and a whole task saying what to change; "
               "else nothing more is needed.")
NOTE_ASKED = ("{qid}, a question for your piece {pid} on the contract board, from task {n} ({name}): \"{text}\". "
              "Answer it as soon as you can, before you finish: {script} answer {qid} \"your answer\" (it reaches that "
              "worker as a note), then carry on with your piece.")
NOTE_ANSWER = "The answer to your question {qid} on the contract board, from {by}: \"{text}\""
NOTE_CHANGED = "The lead changed the contract board. As it stands now:\n{board}"


def _words(title: str) -> set:
    import re
    return set(re.findall(r"[a-z0-9]+", str(title or "").lower()))


def _same_title(a: str, b: str) -> bool:
    """The same title: the same words, whatever the case and punctuation."""
    wa, wb = _words(a), _words(b)
    return bool(wa) and wa == wb


def _match(title: str, pieces: list) -> dict | None:
    """The piece a title means: the one with the same words, else the only one whose words hold the title's or are
    held by them ("Receipt module" for "receipt module and its tests"), when no other piece is near it too (the medium
    review: "Receipt module tests" took "Receipt module"'s piece and file)."""
    exact = [p for p in pieces if _same_title(p["title"], title)]
    if exact:
        return exact[0]
    w = _words(title)
    near = [p for p in pieces if len(w) >= 2 and len(_words(p["title"])) >= 2
            and (_words(p["title"]) <= w or w <= _words(p["title"]))]
    return near[0] if len(near) == 1 else None


def _paths(items, folder: Path) -> list[str]:
    out = []
    if isinstance(items, str):  # (one path given as a string, not a list: a ChatGPT lead's JS can)
        items = [items]
    for x in items or []:
        x = str(x or "").strip()
        if not x:
            continue
        p = Path(x).expanduser()
        try:
            out.append(str((p if p.is_absolute() else folder / p).resolve()))
        except OSError:
            out.append(str(p))
    return out


class Board:
    """One job's board. pool: its workers.Pool (to reach a working worker's mailbox)."""

    def __init__(self, folder: Path, ids: list[str] | None = None, runs: Path | None = None):
        self.folder = Path(folder).resolve()
        self.dir = (Path(runs) / "workers" / "board" / f"{int(time.time())}-{os.getpid()}-{id(self) % 10000}") \
            if runs else None  # its inbox, its pieces for the workers' commands, and their commands
        self.offset = 0  # how far the inbox was read
        if runs:  # the folders of jobs that ended without removing theirs (a crash) go after two days
            try:
                for old in (Path(runs) / "workers" / "board").iterdir():
                    if old.is_dir() and time.time() - old.stat().st_mtime > 2 * 86400:
                        shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass
        self.ids = list(ids or [])  # the workers' ids, for a check of the lead's pieces
        self.pieces: list[dict] = []  # {"id", "title", "worker", "owns", "exposes", "task", "name", "done"}
        self.shared = ""
        self.version = 0
        self.held = False  # a second piece was held once for want of a board
        self.questions: list[dict] = []  # {"id", "from", "from_name", "to", "text", "answer", "by", "routed", "at"}
        self.for_lead: list[dict] = []  # questions waiting to reach the lead (Pool.run returns with the first)
        self._event = None
        self.round = 0  # questions handed to the lead so far: a wait that began before one returns too (Pool._until)
        self.pool = None

    # the lead
    def post(self, data: dict) -> tuple[str, bool]:
        """contract_board: (its result, whether it was refused)."""
        raw = data.get("pieces") if isinstance(data, dict) else None
        if not isinstance(raw, list) or not raw:
            return "Give the board's pieces: each with its title, its worker and the files it owns.", True
        pieces, seen = [], set()
        used, taken = {p["id"] for p in self.pieces}, set()
        fresh_no = max([int(p["id"][1:]) for p in self.pieces] + [0])
        for k, x in enumerate(raw, start=1):
            if not isinstance(x, dict) or not str(x.get("title") or "").strip():
                return f"Piece {k} has no title: give each piece the title you'll give its task.", True
            title = " ".join(str(x["title"]).split())
            owns = _paths(x.get("owns"), self.folder)
            clash = [o for o in owns if o in seen]
            if clash:
                return f"Two pieces own {clash[0]}: give each file to one piece.", True
            seen.update(owns)
            worker = str(x.get("worker") or "").strip()
            if worker and self.ids and worker not in self.ids:
                return f"No worker \"{worker}\": the workers are {', '.join(self.ids)}.", True
            old = next((p for p in self.pieces if _same_title(p["title"], title) and p["id"] not in taken), None)
            if old is not None:  # the same piece again: its id stays (questions on the way name it)
                taken.add(old["id"])
                pid = old["id"]
            else:
                fresh_no += 1
                while f"P{fresh_no}" in used:
                    fresh_no += 1
                pid = f"P{fresh_no}"
            used.add(pid)
            pieces.append({"id": pid, "title": title, "worker": worker, "owns": owns,
                           "exposes": str(x.get("exposes") or "").strip()[:4000],
                           "task": old["task"] if old else None, "name": old["name"] if old else "",
                           "done": old["done"] if old else False})
        self.pieces, self.shared = pieces, str(data.get("shared") or "").strip()[:3000]
        self.version += 1
        self._link_working()
        self._write_known()
        told = self._tell_working()
        return POSTED.format(n=len(pieces), s="" if len(pieces) == 1 else "s",
                             told=f"; the {told} already working got it as a note" if told else "") + (
            " Its pieces: " + "; ".join(f"{p['id']} = {p['title']}" for p in pieces) + "."), False

    def _link_working(self) -> None:
        """Workers already working when the board is written (the piece handed out before it, the one the hold let
        through): each takes its piece by title or by its worker, so its own files are its own (the xhigh review: the
        first piece was refused its own files, "which hasn't started", for the rest of the job)."""
        pool = self.pool
        if pool is None:
            return
        for key, box in list(pool.boxes.items()):
            if key not in pool.live or not box.n or self._piece_of_task(box.n) is not None:
                continue
            title = str(key[2] if len(key) > 2 else "")
            got = _match(title, [p for p in self.pieces if p["task"] is None]) if title else None
            if got is None:
                free = [p for p in self.pieces if p["task"] is None and p["worker"] == key[0]]
                got = free[0] if len(free) == 1 else None
            if got is not None:
                got.update(task=box.n, name=box.name or key[0], done=False)
        self._hold_working_files()

    def _hold_working_files(self) -> None:
        """Each working piece's files held for its worker (helpers.Gate.claim), the ones a board written or changed
        while it works gives it too (the medium review: linked, they still weren't held, and another worker took
        one)."""
        gate = getattr(self, "gate", None)
        if gate is None:
            return
        for p in self.pieces:
            if p["task"] and not p["done"]:
                for path in p["owns"]:
                    try:
                        gate.claim(f"task {p['task']} ({p['name']})", path)
                    except Exception:  # noqa: BLE001
                        pass

    def _tell_working(self) -> int:
        """The board as it stands now, as a note, to each worker still working (the ones that started without it
        too). The number told."""
        n = 0
        for box in self._boxes():
            piece = self._piece_of_task(box.n)
            if box.put(MARK + NOTE_CHANGED.format(board=self.text_for(piece, with_how=False))):
                n += 1
        return n

    def _boxes(self):
        pool = self.pool
        if pool is None:
            return []
        return [box for key, box in list(pool.boxes.items()) if key in pool.live and box.open and box.n]

    def _box_of(self, n):
        return next((b for b in self._boxes() if b.n == n), None)

    def _piece_of_task(self, n) -> dict | None:
        return next((p for p in self.pieces if p["task"] == n), None) if n else None

    def piece_for(self, title: str, worker: str, task: str = "") -> dict | None:
        """The board's piece a give_task means: by its title (near enough), else a piece of that worker's not started
        whose files the task names, every one (the xhigh review: an unrelated task of a worker with one piece left
        took that piece and its files)."""
        got = _match(title, [p for p in self.pieces if p["task"] is None]) or _match(title, self.pieces)
        if got is None and task:
            named = [p for p in self.pieces if p["task"] is None and p["owns"] and (not p["worker"] or p["worker"] == worker)
                     and all(self._short(o) in task or Path(o).name in task for o in p["owns"])]
            got = named[0] if len(named) == 1 else None
        return got

    def started(self, piece: dict | None, n: int, name: str) -> None:
        if piece is not None:
            piece.update(task=n, name=name, done=False)

    def ended(self, n: int) -> None:
        """Task n's run ended: its piece is done, and questions for it still open go to the lead."""
        piece = self._piece_of_task(n)
        if piece is not None:
            piece["done"] = True
        for q in self.questions:
            if q["answer"] is None and q["routed"] == "piece" and piece is not None and q["to"] == piece["id"] \
                    and not q.get("closed"):
                q["routed"] = "lead"
                self._to_lead(q)
            if q["from"] == n and q["answer"] is None and not q.get("handed"):  # it finished first: nobody waits
                q["closed"] = "the worker finished first"
                if q in self.for_lead:
                    self.for_lead.remove(q)

    def _write_known(self) -> None:
        """The pieces and questions so far, for the workers' commands to check against."""
        if self.dir is None:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / "board.json.new"
            tmp.write_text(json.dumps({"pieces": [p["id"] for p in self.pieces],
                                       "questions": [q["id"] for q in self.questions]}))
            tmp.replace(self.dir / "board.json")
        except OSError:
            pass

    def script_for(self, n: int) -> str:
        """Task n's own board command (written once); "board" when there's no folder for it (tests)."""
        if self.dir is None:
            return "board"
        path = self.dir / f"board-t{n}"
        try:
            if not path.exists():
                self.dir.mkdir(parents=True, exist_ok=True)
                path.write_text(SCRIPT_TEXT.format(n=int(n), dir=str(self.dir)))
                path.chmod(0o755)
        except OSError:
            pass
        return str(path)

    def drain(self) -> int:
        """The workers' board commands since the last look (the inbox): each posted or answered as it says. The
        number taken."""
        if self.dir is None:
            return 0
        inbox = self.dir / "inbox.jsonl"
        try:
            with open(inbox, "rb") as fh:
                fh.seek(self.offset)
                data = fh.read()
        except OSError:
            return 0
        done = data.rfind(b"\n") + 1  # whole lines only (a command may be writing one now)
        self.offset += done
        taken = 0
        for line in data[:done].decode(errors="replace").splitlines():
            try:
                row = json.loads(line)
                n = int(row.get("task") or 0)
            except (ValueError, TypeError, AttributeError):
                continue
            why = self.take(n, self._name_of(n), str(row.get("verb") or ""), str(row.get("to") or ""),
                            str(row.get("text") or ""))
            taken += 1
            if why:  # it was told "posted": what went wrong reaches it as a note
                box = self._box_of(n)
                if box is not None:
                    box.put(MARK + why)
        if taken:
            self._write_known()
        return taken

    def _name_of(self, n) -> str:
        p = self._piece_of_task(n)
        if p is not None and p["name"]:
            return p["name"]
        box = self._box_of(n)
        return getattr(box, "name", "") or f"task {n}"

    def remove(self) -> None:
        """The job ended: its board folder goes (its inbox and the workers' commands)."""
        if self.dir is not None:
            shutil.rmtree(self.dir, ignore_errors=True)

    def text_for(self, piece: dict | None, with_how: bool = True, n: int = 0) -> str:
        """The board as a worker sees it with its task (n: its task number, for its own board command)."""
        lines = []
        for p in self.pieces:
            who = (f"task {p['task']}, {p['name']}" if p["task"] else (f"worker {p['worker']}" if p["worker"] else
                                                                        "not handed out yet"))
            owns = ", ".join(self._short(o) for o in p["owns"]) or "no files"
            mine = " (YOURS)" if piece is not None and p is piece else ""
            lines.append(f"- {p['id']}{mine} \"{p['title']}\" ({who}): owns {owns}."
                         + (f" Exposes: {p['exposes']}" if p["exposes"] else ""))
        text = "\n".join(lines) + (f"\nShared conventions: {self.shared}" if self.shared else "")
        if not with_how:
            return text
        mine = (f"Your piece is {piece['id']}: change only its files" if piece is not None else
                "Your piece isn't on the board: change only the files your task names") + \
            "; another piece's files are refused (ai holds them for their own worker)."
        script = self.script_for(n) if n else "board"
        return (f"(From ai: the contract board for this job, written by the lead. Build to it: what another piece "
                f"exposes is what you may rely on, and what yours exposes is what the others expect.\n{text}\n{mine} "
                f"If you need something from another piece that the board doesn't settle, ask its owner: run "
                f"{script} ask P1 \"your question\" (its id, or lead for the lead). The answer reaches you as a note "
                f"while you work: carry on meanwhile with what doesn't depend on it. A question for you reaches you "
                f"the same way: answer it with {script} answer Q1 \"your answer\".)")

    def _short(self, path: str) -> str:
        try:
            return str(Path(path).relative_to(self.folder))
        except ValueError:
            return path

    # files
    def not_theirs(self, wid: str, path: str) -> bool:
        """(helpers.Gate.shell_changes) a file a worker's shell command wrote that the board gives to another piece:
        never claimed for it, so the owner can still change its own file."""
        import re
        p = self.owner(path)
        m = re.match(r"task (\d+) ", str(wid or ""))
        return p is not None and not p["done"] and (not m or p["task"] != int(m.group(1)))

    def owner(self, path: str) -> dict | None:
        try:
            key = str(Path(path).expanduser().resolve())
        except OSError:
            key = str(path)
        return next((p for p in self.pieces if key in p["owns"]), None)

    def edit_no(self, n: int, path: str, worker: str = "") -> str:
        """Why task n may not change this file ("" when it may): it belongs to another piece that hasn't started (a
        working owner holds its files already: helpers.Gate.claim). The piece's own worker may."""
        p = self.owner(path)
        if p is None or p["task"] == n or p["done"] or p["task"]:
            return ""
        return (f"Not changed: the contract board gives {self._short(str(path))} to piece {p['id']} (\"{p['title']}\"), "
                f"which hasn't started. Leave it: ask on the board ({self.script_for(n) if n else 'board'} ask "
                f"{p['id']} \"…\", or lead) or say in your report what you needed there.")

    # workers' questions and answers (drain)
    def take(self, n: int, name: str, verb: str, to: str, text: str) -> str | None:
        """One board command of task n's: None when it's passed on, else why not (told to the worker)."""
        text = " ".join(str(text or "").split())[:2000]
        if not self.pieces:
            return "Not posted: there's no contract board in this job. Say what you need in your report."
        if verb == "ask":
            target = str(to or "").strip().upper()
            if not text:
                return "Not posted: write the question."
            piece = next((p for p in self.pieces if p["id"] == target), None)
            if target != "LEAD" and piece is None:
                return (f"Your question wasn't posted: there's no piece {to} on the board. The pieces: "
                        + ", ".join(f"{p['id']} \"{p['title']}\"" for p in self.pieces) + "; or ask the lead.")
            if piece is not None and piece["task"] == n:
                return "Your question wasn't posted: that piece is yours. Ask another piece's owner, or the lead."
            q = {"id": f"Q{len(self.questions) + 1}", "from": n, "from_name": name,
                 "to": "lead" if piece is None else piece["id"], "text": text, "answer": None, "by": None,
                 "routed": "lead", "at": time.time()}
            self.questions.append(q)
            box = self._box_of(piece["task"]) if piece is not None and piece["task"] and not piece["done"] else None
            if box is not None and box.put(MARK + NOTE_ASKED.format(qid=q["id"], pid=piece["id"], n=n, name=name,
                                                                    text=text, script=self.script_for(piece["task"]))):
                q["routed"] = "piece"
            else:
                self._to_lead(q)
            return None
        if verb == "answer":
            qid = str(to or "").strip().upper()
            q = next((x for x in self.questions if x["id"] == qid), None)
            if q is None:
                return f"Your answer wasn't posted: there's no question {to} on the board."
            if q["answer"] is not None:
                return f"Your answer to {qid} wasn't posted: it was answered already."
            if not text:
                return "Not posted: write the answer."
            piece = self._piece_of_task(n)
            if piece is None or q["to"] != piece["id"]:
                return (f"Your answer to {qid} wasn't posted: it was asked of "
                        + ("the lead" if q["to"] == "lead" else f"piece {q['to']}") + ", not your piece.")
            if q.get("closed") or self._box_of(q["from"]) is None:  # the asker has reported: nobody can read it
                q["late_answer"] = text
                q.setdefault("closed", "the worker had reported before the answer came")
                return (f"Your answer to {qid} wasn't delivered: task {q['from']}, which asked, has already reported. "
                        f"If it matters, say it in your own report for the lead.")
            self._answer(q, text, f"piece {piece['id']} (task {n}, {name})" if piece is not None else f"task {n} ({name})")
            return None
        return "Not posted: board ask P1 \"your question\", or board answer Q1 \"your answer\"."

    def _answer(self, q: dict, text: str, by: str) -> None:
        q.update(answer=text, by=by)
        if q in self.for_lead:
            self.for_lead.remove(q)
        box = self._box_of(q["from"])
        if box is not None:
            box.put(MARK + NOTE_ANSWER.format(qid=q["id"], by=by, text=text))

    def lead_answered(self, n: int, text: str) -> None:
        """give_task again: n from the lead, a note that reached task n: the answer to the question it names first
        ("Q3: …"), one the lead was shown. A note that names none answers nothing (the medium review: answered in
        another order, Q3's and Q4's answers came out swapped; and the xhigh review: "use blue" passed on swallowed a
        question nobody had read)."""
        import re
        m = re.match(r"\s*(Q\d+)\b", str(text or ""), re.I)
        if not m:
            return
        q = next((x for x in self.questions if x["id"] == m.group(1).upper() and x["from"] == n
                  and x["answer"] is None and x.get("handed") and not x.get("closed")), None)
        if q is not None:
            q.update(answer=str(text).strip()[len(m.group(0)):].lstrip(" :-").strip() or str(text), by="the lead")

    def late_answer(self, n: int) -> str:
        """give_task again: n for a task that has reported, while the lead holds a question of its: said once (the
        question closes), so an answer doesn't become a whole new run of that worker (a real run: "Yes, exactly."
        started Haiku again). "" when there's none."""
        q = next((x for x in self.questions if x["from"] == n and x["answer"] is None and x.get("handed")
                  and not x.get("closed")), None)
        if q is None:
            return ""
        q["closed"] = "the worker had reported before the lead answered"
        return LATE_ANSWER.format(n=n, qid=q["id"])

    # the lead's wait (workers.Pool)
    def _to_lead(self, q: dict) -> None:
        q["routed"] = "lead"
        if q not in self.for_lead:
            self.for_lead.append(q)
        if self._event is not None:
            self._event.set()

    async def question_for_lead(self, since: int | None = None):
        """The next question waiting for the lead, taken off the list (the lead may wait on several workers at once,
        and each wait used to hand it the same question: a real run read Q3 three times; one that loses a race is given
        back, give_back). Or OTHER_WAIT when another of its waits took one since this one began (since: the round
        then): a Claude lead gets no tool result until every call of its step has returned, so the others return too,
        or it couldn't answer until the asker had finished (the xhigh review)."""
        if self._event is None:
            self._event = asyncio.Event()
        while True:
            try:
                self.drain()
            except Exception:  # noqa: BLE001  (a broken inbox never ends the lead's wait)
                pass
            if since is not None and self.round != since:
                return OTHER_WAIT
            if self.for_lead:
                return self.for_lead.pop(0)
            self._event.clear()
            try:
                await asyncio.wait_for(self._event.wait(), 1.0)
            except asyncio.TimeoutError:
                pass

    def release_waits(self) -> None:
        """The lead's give_task waits under way return now (OTHER_WAIT), so it can act on another call of its step."""
        self.round += 1
        if self._event is not None:
            self._event.set()

    def give_back(self, q) -> None:
        """A question taken for a wait that ended another way first: first in line again."""
        if isinstance(q, dict) and q not in self.for_lead and q.get("answer") is None and not q.get("closed"):
            self.for_lead.insert(0, q)
            if self._event is not None:
                self._event.set()

    def hand_to_lead(self, q: dict, worker_id: str, started: str = "") -> str:
        if q in self.for_lead:
            self.for_lead.remove(q)
        if not worker_id:  # (its worker's id from the board when the pool no longer has it)
            worker_id = next((p["worker"] for p in self.pieces if p["task"] == q["from"]), "") or "its worker"
        q["handed"] = time.time()
        self.round += 1  # the lead's other waits return too (question_for_lead)
        if self._event is not None:
            self._event.set()
        return QUESTION_FOR_LEAD.format(qid=q["id"], n=q["from"], name=q["from_name"], text=q["text"],
                                        worker=worker_id, started=started)

    def summary_for(self, n: int) -> str:
        """For the lead, with task n's report: the board questions it asked and was asked, with their answers."""
        try:
            self.drain()
        except Exception:  # noqa: BLE001
            pass
        mine = [q for q in self.questions if q["from"] == n]
        piece = self._piece_of_task(n)
        theirs = [q for q in self.questions if piece is not None and q["to"] == piece["id"]]
        if not mine and not theirs:
            return ""
        say = lambda q: (f"{q['id']} task {q['from']} to {q['to']}: \"{q['text'][:200]}\" — "  # noqa: E731
                         + (f"answered by {q['by']}: \"{q['answer'][:200]}\"" if q["answer"] is not None
                            else (f"not answered: {q['closed']}" + (f" (its owner's answer, too late: \"{q['late_answer'][:200]}\")"
                                                                     if q.get("late_answer") else ""))
                            if q.get("closed") else "not answered yet"))
        return "Board questions: " + " | ".join(say(q) for q in mine + [q for q in theirs if q not in mine]) + "."
