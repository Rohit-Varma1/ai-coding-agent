"""The git safety net (Rohit, 2026-11-18, robustness item 4): Claude Code and Codex have both wiped people's uncommitted
work with `git reset --hard`, `git checkout -- .`, `git clean -f` or a stash.

ai already keeps the project's files before every step that may change them (undo.snapshot, refs/ai-steps/, both
engines). This adds what was missing: when a step was a git command that throws work away and it did discard files,
the chat gets a 🛟 card naming them, with one tap to put just those files back as they were before that command
(nothing else in the project is touched). Records: runs/safety.jsonl.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

_END = r"(?=\s|$)"


def _destructive_git(words: list[str]) -> bool:
    """One git command (its words after `git` and any -C/-c options)."""
    if not words:
        return False
    sub_, rest = words[0], words[1:]
    flags = set(rest)
    if sub_ == "reset":
        return bool(flags & {"--hard", "--merge", "--keep"})
    if sub_ == "checkout":
        return "--" in rest or "." in rest or bool(flags & {"-f", "--force"})
    if sub_ == "restore":
        return "--staged" not in flags or "--worktree" in flags or "-W" in flags
    if sub_ == "clean":
        return any(w.startswith("-") and not w.startswith("--") and "f" in w for w in rest) or "--force" in flags
    if sub_ == "stash":
        return not rest or rest[0] in ("push", "save") or rest[0].startswith("-")
    if sub_ == "switch":
        return bool(flags & {"-f", "--force", "--discard-changes"})
    return False


# A heredoc's body (`python3 - <<'EOF' ... EOF`) is text handed to a program, not shell commands: a line of a script
# reading "git checkout -- ." must not count, and its lines must not split the command around it.
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)


def _segments(command: str):
    """The simple commands in a shell line, as words, heredoc bodies left out."""
    import shlex
    text = _HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command or "")
    for seg in re.split(r"[;&|\n]+", text):
        try:
            words = shlex.split(seg)
        except ValueError:
            words = seg.split()
        opens = closes = 0
        while words and words[0].startswith("("):  # a subshell's opening "(cd x"
            opens += len(words[0]) - len(words[0].lstrip("("))
            words[0] = words[0].lstrip("(")
            if not words[0]:
                words = words[1:]
        while words and words[-1].endswith(")") and "(" not in words[-1]:  # its closing "stash)"
            closes += len(words[-1]) - len(words[-1].rstrip(")"))
            words[-1] = words[-1].rstrip(")")
            if not words[-1]:
                words = words[:-1]
        yield words, opens, closes


def _to(where: Path | None, arg: str) -> Path | None:
    """The folder a cd or -C argument leads to from `where`; None when it can't be told ($W, `cmd`, cd -)."""
    if arg == "-" or "$" in arg or "`" in arg:
        return None
    arg = os.path.expanduser(arg)
    if os.path.isabs(arg):
        return Path(arg)
    return where / arg if where is not None else None


def discards(command: str, start: Path | str | None = None):
    """Each git command in this shell line that throws away uncommitted work (reset --hard, checkout -- / . / -f,
    restore of the worktree, clean -f, stash, switch -f), with the folder it runs in: the shell starts in `start` and
    follows its cd's and git -C (None when that can't be told). A `cd /tmp/copy && git checkout -- app` works on a
    copy, not the project (a GestureControl run, 2026-11-21, got two false 🛟 cards that way)."""
    cwd = Path(start) if start is not None else None
    anchored = False  # cwd came from an absolute path, not from `start`
    outer: list = []  # the folder outside each ( subshell ), back once it ends
    for words, opens, closes in _segments(command):
        outer += [(cwd, anchored)] * opens
        try:
            if not words:
                continue
            if words[0] in ("cd", "pushd"):
                arg = next((w for w in words[1:] if not w.startswith("-") or w == "-"), None)
                cwd = Path.home() if arg is None else _to(cwd, arg)
                anchored = arg is None or os.path.isabs(os.path.expanduser(arg)) or anchored
                continue
            if words[0] != "git":
                continue
            found = _one_git(words, cwd)
            if found:
                absolute = any(a == "-C" and os.path.isabs(os.path.expanduser(b)) for a, b in zip(words, words[1:]))
                yield found[0], found[1] if anchored or absolute else _sure(found[1], start)
        finally:
            for _ in range(closes):
                if outer:
                    cwd, anchored = outer.pop()


def _sure(where: Path | None, start) -> Path | None:
    """The shell's real starting folder may be deeper than `start` (Claude's shell keeps its folder between commands:
    a SnappyWatchFace run's `cd ..` went from tooling/ back to the project, 2026-11-19), so a relative path that
    climbs out of `start` can't be told (None, so it still counts); an absolute one (/tmp/copy) can."""
    if where is None or start is None:
        return where
    norm = Path(os.path.normpath(where))
    try:
        norm.relative_to(os.path.normpath(start))
        return norm
    except ValueError:
        return None


def _one_git(words: list[str], cwd: Path | None):
    """(git's words after its options, the folder it runs in) when this git command throws work away."""
    k, where = 1, cwd
    while k < len(words) and words[k] in ("-C", "-c", "--git-dir", "--work-tree"):
        if words[k] == "-C" and k + 1 < len(words):
            where = _to(where, words[k + 1])
        elif words[k] != "-c":
            where = None  # another repository named another way: can't tell, so it counts
        k += 2
    while k < len(words) and words[k].startswith("-"):
        if words[k].startswith(("--git-dir=", "--work-tree=")):
            where = None
        k += 1
    if _destructive_git(words[k:]):
        return words[k:], where
    return None


def is_destructive(command: str) -> bool:
    """A git command in this shell line that throws away uncommitted work (see discards)."""
    return any(True for _ in discards(command))


def _git_out(top: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(top), *args], capture_output=True).stdout


def _in_repo(where: Path | None, top: Path) -> bool:
    """Whether a git command run in `where` works on the repository at `top` (unknown: yes, so it still counts)."""
    if where is None:
        return True
    if where.is_dir():
        got = _git_out(where, "rev-parse", "--show-toplevel").decode().strip()
        if got:
            return Path(got).resolve() == top
    try:
        where.resolve().relative_to(top)
        return True
    except ValueError:
        return False


def _blobs(top: Path, names: list[str], *how: str) -> dict:
    """path -> blob id, from `git ls-tree -r <rev>` or `git ls-files -s`, for these paths (relative to top)."""
    out: dict = {}
    for i in range(0, len(names), 400):
        raw = _git_out(top, *how, "-z", "--", *names[i:i + 400]).decode("utf-8", "surrogateescape")
        for row in raw.split("\0"):
            if "\t" not in row:
                continue
            meta, path = row.split("\t", 1)
            parts = meta.split()
            out[path] = parts[2] if how[0] == "ls-tree" else parts[1]
    return out


def _thrown_away(top: Path, rel: str, files: list[str], revs: list[str]) -> list[str]:
    """Of the files that differ from the snapshot, the ones git threw away: now exactly as git has them (the last
    commit, the staging area, or a version the command named), or new files that are gone. A file the same command
    wrote into something new (a script's edit, a build's output) is the job's work, not lost, and putting it "back"
    would undo it."""
    prefix = "" if rel in ("", ".") else rel.rstrip("/") + "/"
    full = {prefix + f: f for f in files}
    names = list(full)
    head = _blobs(top, names, "ls-tree", "-r", "HEAD")
    known = [head, _blobs(top, names, "ls-files", "-s")] + [_blobs(top, names, "ls-tree", "-r", r) for r in revs]
    present = [n for n in names if (top / n).is_file() and not (top / n).is_symlink()]
    now = {}
    if present:
        ids = subprocess.run(["git", "-C", str(top), "hash-object", "--stdin-paths"], input="\n".join(present).encode(
            "utf-8", "surrogateescape"), capture_output=True).stdout.decode().split()
        now = dict(zip(present, ids)) if len(ids) == len(present) else {}
    lost = []
    for n in names:
        if not (top / n).exists() and not (top / n).is_symlink():
            if n not in head:  # an untracked file cleaned or stashed away (a tracked one gone was deleted, not reverted)
                lost.append(full[n])
        elif n in now and any(k.get(n) == now[n] for k in known):
            lost.append(full[n])
    return lost


def _revs(top: Path, found: list) -> list[str]:
    """Commits a discarding command names (`git checkout abc123 -- x`, `git reset --hard origin/main`)."""
    revs = []
    for words, _ in found:
        for w in words[1:]:
            if w == "--":
                break
            if w.startswith("-") or len(revs) >= 6:
                continue
            if subprocess.run(["git", "-C", str(top), "rev-parse", "--verify", "-q", w + "^{commit}"],
                              capture_output=True).returncode == 0:
                revs.append(w)
    return revs


def log_file(runs: Path | None = None) -> Path:
    return (runs or Path(os.environ.get("AI_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")) / "safety.jsonl"


def record(folder: Path, chat: str, ref: str, command: str, runs: Path | None = None) -> dict | None:
    """After a destructive git step: the files it threw away since the snapshot just before it. None when it
    discarded nothing here (a clean tree, a reset to where it already was, a git command run on another folder)."""
    import safefile
    import undo
    try:
        top, rel = undo._where(folder)
        found = [(w, where) for w, where in discards(command, folder) if _in_repo(where, top)]
        if not found:
            return None
        lost = _thrown_away(top, rel, undo.changed_files(folder, ref), _revs(top, found))
    except Exception:  # noqa: BLE001
        return None
    if not lost:
        return None
    rec = {"id": os.urandom(5).hex(), "at": time.time(), "chat": chat, "folder": str(folder), "ref": ref,
           "command": command.strip()[:300], "files": lost[:200], "more": max(0, len(lost) - 200), "status": "saved"}
    safefile.append_line(log_file(runs), json.dumps(rec))
    return rec


def records(chat: str, runs: Path | None = None) -> list[dict]:
    """This chat's 🛟 cards, oldest first, with their latest status."""
    out: dict = {}
    try:
        lines = log_file(runs).read_text().splitlines()
    except OSError:
        return []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("id") in out and r.get("update"):
            out[r["id"]].update(r["update"])
        elif r.get("chat") == chat and not r.get("update"):
            out[r["id"]] = r
    # "dismissed": a card found false afterwards (a git command on another folder, before 2026-11-21's fix)
    return sorted((r for r in out.values() if r.get("status") != "dismissed"), key=lambda r: r.get("at") or 0)


def restore(rec_id: str, runs: Path | None = None) -> dict:
    """Put the card's files back as they were just before the command (worktree only; the index and branch untouched).
    The files as they are now are kept first (undo.snapshot), so this can itself be undone."""
    import safefile
    import undo
    rec = next((r for r in _all(runs) if r.get("id") == rec_id), None)
    if not rec:
        return {"ok": False, "msg": "That card is gone."}
    if rec.get("status") == "restored":
        return {"ok": True, "msg": "Already put back.", "rec": rec}
    folder = Path(rec["folder"])
    try:
        top, rel = undo._where(folder)
        before = undo.snapshot(folder, f"before restoring after: {rec['command'][:50]}")
        in_snap = set(undo._names(top, "ls-tree", "-r", "-z", "--name-only", "--full-name", rec["ref"], "--",
                                  rel if rel != "." else "."))
        prefix = "" if rel in ("", ".") else rel.rstrip("/") + "/"
        wanted = [prefix + f for f in rec["files"] if prefix + f in in_snap]
        if wanted:
            p = subprocess.run(["git", "-C", str(top), "restore", "--source", rec["ref"], "--worktree", "--", *wanted],
                               capture_output=True, text=True)
            if p.returncode != 0:
                return {"ok": False, "msg": "Couldn't put them back: " + p.stderr.strip()[:200]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "msg": f"Couldn't put them back: {e}"[:240]}
    upd = {"status": "restored", "restored_at": time.time(), "undo_ref": before, "restored": len(wanted)}
    safefile.append_line(log_file(runs), json.dumps({"id": rec_id, "update": upd}))
    rec.update(upd)
    return {"ok": True, "rec": rec, "msg": f"Put back {len(wanted)} file{'s' if len(wanted) != 1 else ''} as they were "
                                          "before that command."}


def _all(runs: Path | None = None) -> list[dict]:
    out: dict = {}
    try:
        lines = log_file(runs).read_text().splitlines()
    except OSError:
        return []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("update") and r.get("id") in out:
            out[r["id"]].update(r["update"])
        elif not r.get("update"):
            out[r["id"]] = r
    return list(out.values())
