"""A separate copy of the project for a chat that starts while another chat is working there (Rohit, 2026-11-08: the
two chats editing one folder could overwrite each other's files).

The copy is a git worktree at the project's HEAD with the project's working files laid over it (his uncommitted and new
files included, so `git status` in the copy reads as it does in the project), plus the ignored local files a build
needs (local.properties, keystore.properties...). The chat works there for one run. When the run ends, its changes go
back into the project file by file, each merged three ways (the project as it was when the copy was made, the copy, and
the project now): a file goes in only when that merge is clean and the project's file hasn't changed since it was read.
Files that don't go in stay in the copy, his project is never given conflict markers, and the chat's next run is told
to redo them. Changed or new ignored files (drafts in an ignored folder, local.properties) come back the same way.

Not given a copy (they work in the project as before): runs that commit, push or release (their commits must be on its
branch), read-only runs, projects outside git, and projects that are a folder inside a bigger repository.

Reviewed 2026-11-08 (xhigh): the first version applied one patch with `git apply`, which can put a change into a
repeated block (Compose rows) at the wrong place, held back every file over one clash, dropped work in ignored files and
hid his uncommitted work inside the copy's HEAD.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import undo

COPIES = Path(os.environ.get("AI_COPIES") or Path.home() / ".config" / "claude-agent" / "copies")
KEEP_DAYS = 3  # a copy whose changes all went in is removed at once; one holding changes that didn't, after this
# build output and caches: never copied in, never merged back (a draft folder's own out/ or tmp/ is not one of these)
BUILD_DIRS = {"build", ".gradle", ".idea", "node_modules", ".cxx", "captures", ".externalNativeBuild", "__pycache__",
              ".venv", "venv", "Pods", "DerivedData", ".claude", ".git", ".kotlin", ".dart_tool", ".next"}
COPY_IN_MAX = 1_000_000  # ignored config files (local.properties...) are copied in up to this size
# output a build leaves at the top of a project (inside a drafts folder an out/ or tmp/ is a draft), and files no one
# keeps: never merged back, never "changes waiting" (review: a site's dist/ pinned the copy as kept forever)
TOP_OUTPUT = {"dist", "out", "target", "tmp", "coverage", ".wrangler", ".pytest_cache", ".mypy_cache", ".turbo",
              ".parcel-cache", ".svelte-kit", ".nuxt", ".output", ".angular", ".expo", ".cache"}
JUNK = re.compile(r"(\.hprof|\.log|\.tmp|\.swp|~|\.DS_Store)$|(^|/)hs_err_pid\d+|(^|/)\.\#")


def _skipped(rel: str) -> bool:
    parts = Path(rel).parts
    return any(p in BUILD_DIRS for p in parts) or (parts and parts[0] in TOP_OUTPUT) or bool(JUNK.search(rel))
# his message asks for commits, a push, a release: it works on the project's own branch. Wide on purpose: a false
# match only means that run works in the project, as every run did before copies
GIT_WORDS = re.compile(r"(?i)\b(commit\w*|push\w*|releas\w*|publish\w*|deploy\w*|upload\w*|ship\w*|tag|merge\w*|"
                       r"rebase|pull request|PR|check(ed)? in|cherry.?pick|amend|squash|git)\b")


def _git(cwd: Path, *args, check: bool = True, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-c", "core.quotepath=false", "-C", str(cwd), *args], input=stdin, capture_output=True,
                       timeout=180)
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).decode(errors="replace").strip()[:400] or f"git {args[0]} failed")
    return r


def wants_git(task: str) -> bool:
    return bool(GIT_WORDS.search(task or ""))


def should_copy(folder: Path, mode: str, task: str, others_working: int) -> bool:
    if others_working <= 0 or mode in ("read only", "read-only") or wants_git(task) or not undo.is_repo(folder):
        return False
    try:
        return undo._where(folder)[1] in ("", ".")  # the repository's own folder: a subfolder's copy would lack the rest
    except Exception:
        return False


def _sha(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


NOT_A_FILE = b"\0ai:not-a-file\0"  # a folder, or a file that can't be read: never planned over (review)


def _read(path: Path) -> bytes | None:
    """A file's bytes, "symlink:<target>" for a link, None if nothing is there, NOT_A_FILE for anything else."""
    try:
        if path.is_symlink():
            return b"symlink:" + os.readlink(path).encode()
        if path.is_file():
            return path.read_bytes()
        return NOT_A_FILE if path.exists() else None
    except OSError:
        return NOT_A_FILE


def _ignored(root: Path, expand: bool = True) -> dict[str, Path]:
    """The ignored files under root (never build output or caches: BUILD_DIRS). With expand, the files inside wholly
    ignored folders too (drafts in work/), with no limit: it's used on a copy, which holds only what was copied in and
    what its run made. Without, only loose ignored files (local.properties, keystore.properties)."""
    try:
        out = _git(root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").stdout
    except Exception:
        return {}
    found: dict[str, Path] = {}
    for rel in out.decode(errors="replace").split("\0"):
        if not rel or _skipped(rel.rstrip("/")):
            continue
        p = root / rel
        if rel.endswith("/"):
            if not expand:
                continue
            for d, dirs, files in os.walk(p):
                dirs[:] = [x for x in dirs if x not in BUILD_DIRS]
                for f in files:
                    fp = Path(d) / f
                    r = str(fp.relative_to(root))
                    if (fp.is_file() or fp.is_symlink()) and not _skipped(r):
                        found[r] = fp
            continue
        if p.is_file() or p.is_symlink():
            found[rel] = p
    return found


def _manifest(work: Path) -> Path:
    return COPIES / f"{Path(work).name}.json"


def lock(work: Path):
    """A lock per copy, across processes: a copy is merged by one process at a time (a stop, a crash's tidy-up, the
    job's own end). Returns the open lock file, or None if another process holds it."""
    import fcntl
    COPIES.mkdir(parents=True, exist_ok=True)
    fh = open(COPIES / f"{Path(work).name}.lock", "a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def make(folder: Path, base: str, chat: str) -> Path:
    """A worktree of the project for this chat: at the snapshot's parent (the HEAD the snapshot was made on), with the
    project's working files (snapshot `base`) laid over it, and its loose ignored config files copied in."""
    folder = Path(folder)
    top, rel = undo._where(folder)
    if rel not in ("", "."):
        raise RuntimeError("the project is a folder inside a bigger repository")
    base_sha = _git(top, "rev-parse", "--verify", base + "^{commit}").stdout.decode().strip()
    head = _git(top, "rev-parse", "--verify", "-q", base_sha + "^", check=False).stdout.decode().strip()
    if not head:
        raise RuntimeError("the repository has no commits yet")
    COPIES.mkdir(parents=True, exist_ok=True)
    name = f"{re.sub(r'[^a-z0-9]', '', folder.name.lower())}-{chat or 'chat'}-{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    path = COPIES / name
    _git(top, "worktree", "add", "--detach", str(path), head)
    try:
        _git(path, "read-tree", "-u", "--reset", base_sha)  # the project's working files, uncommitted and new ones too
        _git(path, "reset", "-q", "--mixed", head)  # the index back at HEAD: `git status` shows his changes, as it does there
        ignored = {}
        for r, src in _ignored(folder, expand=False).items():  # config a build needs, never his draft folders
            try:
                if src.is_symlink() or src.stat().st_size > COPY_IN_MAX:
                    continue
                (path / r).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, path / r)
                ignored[r] = _sha(src.read_bytes())
            except OSError:
                pass
        # the base stays reachable (refs/ai is pruned to the newest few) for as long as this copy exists
        _git(top, "update-ref", f"refs/ai-copy-keep/{name}", base_sha)
        _manifest(path).write_text(json.dumps({"project": str(folder), "base": base_sha, "head": head, "chat": chat,
                                               "ignored": ignored, "made": time.time()}))
    except Exception:
        _git(top, "worktree", "remove", "--force", str(path), check=False)
        _git(top, "update-ref", "-d", f"refs/ai-copy-keep/{name}", check=False)
        shutil.rmtree(path, ignore_errors=True)
        _manifest(path).unlink(missing_ok=True)
        raise
    return path


def _base_file(top: Path, base: str, rel: str) -> bytes | None:
    """A file as the project held it on disk when the copy was made: the snapshot's blob through the repository's
    filters (line endings, LFS), so it compares with the bytes on disk (review: CRLF files never merged)."""
    r = _git(top, "ls-tree", "-z", base, "--", rel, check=False)
    entry = r.stdout.decode(errors="replace").split("\0")[0]
    if not entry:
        return None
    mode, kind, sha = entry.partition("\t")[0].split()
    if kind != "blob":
        return None
    if mode == "120000":
        return b"symlink:" + _git(top, "cat-file", "blob", sha).stdout
    got = _git(top, "cat-file", "--filters", f"--path={rel}", sha, check=False)
    return got.stdout if got.returncode == 0 else _git(top, "cat-file", "blob", sha).stdout


def _write(path: Path, data: bytes | None, mode_from: Path | None, expect: bytes | None) -> bool:
    """Put a file into the project, but only if it still holds what was read (`expect`): False if it changed meanwhile.
    The file's mode follows the copy's (mode_from)."""
    if _read(path) != expect:
        return False
    if data is None:
        if path.is_symlink() or path.exists():
            path.unlink()
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    if data.startswith(b"symlink:"):
        if path.is_symlink() or path.exists():
            path.unlink()
        os.symlink(data[len(b"symlink:"):].decode(), path)
        return True
    tmp = path.with_name(f".{path.name}.ai-merge-{os.getpid()}")
    try:
        tmp.write_bytes(data)
        src_mode = mode_from.stat().st_mode & 0o777 if mode_from and mode_from.exists() and not mode_from.is_symlink() else None
        if src_mode is not None:
            tmp.chmod(src_mode)
        elif path.exists() and not path.is_symlink():
            tmp.chmod(path.stat().st_mode & 0o777)
        if _read(path) != expect:  # once more, as close to the swap as possible
            return False
        tmp.replace(path)
        return True
    finally:
        tmp.unlink(missing_ok=True)


def _merge3(ours: bytes, base: bytes, theirs: bytes) -> bytes | None:
    """git merge-file: the merged text when clean, else None. Binary content and links never merge."""
    if any(b"\0" in x or x.startswith(b"symlink:") for x in (ours, base, theirs)):
        return None
    with tempfile.TemporaryDirectory() as d:
        o, b, t = Path(d, "ours"), Path(d, "base"), Path(d, "theirs")
        o.write_bytes(ours), b.write_bytes(base), t.write_bytes(theirs)
        r = subprocess.run(["git", "merge-file", "-p", "-q", str(o), str(b), str(t)], capture_output=True, timeout=60)
    return r.stdout if r.returncode == 0 else None


def merge_back(folder: Path, work: Path, base: str) -> dict:
    """Bring the copy's changes into the project. {"status": "merged" | "partial" | "conflict" | "nothing" | "error",
    "applied": [...], "kept": [...]}: "kept" stays only in the copy.

    Tracked files go all together or not at all (half a refactor in the project would break the other chat's build:
    review), each merged three ways and written only if the project's file still holds what was read. Ignored files (his
    drafts, local.properties) come back one by one, each only where the project's version is untouched."""
    folder, work = Path(folder), Path(work)
    try:
        man = json.loads(_manifest(work).read_text()) if _manifest(work).exists() else {}
        base = man.get("base") or base
        top = undo._where(folder)[0]
        snap = undo.snapshot(work, "the copy's changes", "ai-copies", 40)
        if snap:
            snap = _git(top, "rev-parse", snap).stdout.decode().strip()
            _git(top, "update-ref", f"refs/ai-copy-keep/{work.name}-final", snap)
        names = _git(top, "diff-tree", "-r", "-z", "--no-renames", "--name-only", base, snap).stdout if snap else b""
        tracked = [n for n in names.decode(errors="replace").split("\0") if n]
        # one file under two spellings (a case-only rename on a case-blind disk): never decided here (review: the
        # "deleted" spelling unlinked the renamed file)
        folded: dict[str, int] = {}
        for n in tracked:
            folded[n.casefold()] = folded.get(n.casefold(), 0) + 1
        plan, kept = [], []
        for rel in tracked:
            if folded[rel.casefold()] > 1:
                kept.append(rel)
                continue
            try:
                b_data = _base_file(top, base, rel)
                c_path = work / rel
                c_data = _read(c_path)
                p_data = _read(folder / rel)
                if NOT_A_FILE in (p_data, c_data, b_data):  # a folder where a file goes, or unreadable: never decided
                    kept.append(rel)
                    continue
                if p_data == c_data:
                    plan.append((rel, None, p_data, "same"))
                elif p_data == b_data:
                    plan.append((rel, c_data, p_data, "take"))
                elif None not in (p_data, b_data, c_data) and (merged := _merge3(p_data, b_data, c_data)) is not None:
                    plan.append((rel, merged, p_data, "merge"))
                else:
                    kept.append(rel)
            except Exception:
                kept.append(rel)
        applied = []
        if not kept:  # all of them merge: written now, each checked once more against what was read
            for i, (rel, data, expect, how) in enumerate(plan):
                if how == "same":
                    applied.append(rel)
                    continue
                try:
                    ok = _write(folder / rel, data, work / rel if data is not None else None, expect)
                except Exception:
                    ok = False
                if ok:
                    applied.append(rel)
                else:  # changed under us part way: what's written stays, the rest is kept for the redo
                    kept += [r for r, *_ in plan[i:]]
                    break
        else:
            kept = sorted(set(kept) | {r for r, *_ in plan if r not in applied})
        # ignored files: copied in at the start (manifest) or made by the run
        for rel, cpath in _ignored(work).items():
            try:
                c_data = _read(cpath)
                was = (man.get("ignored") or {}).get(rel)
                if was and c_data is not None and _sha(c_data) == was:
                    continue  # unchanged in the copy
                p_path = folder / rel
                p_data = _read(p_path)
                if p_data == c_data:
                    continue
                untouched = (p_data is None and not was) or (p_data is not None and was and _sha(p_data) == was)
                ok = bool(untouched) and _write(p_path, c_data, cpath, p_data)
            except Exception:
                ok = False
            (applied if ok else kept).append(rel)
        files = applied + kept
        status = ("nothing" if not files else "merged" if not kept else "partial" if applied else "conflict")
        return {"status": status, "applied": applied, "kept": kept, "files": files, "clash": kept,
                "final": snap, "base": base}
    except Exception as exc:
        return {"status": "error", "applied": [], "kept": [], "files": [], "clash": [], "error": str(exc)[:400]}


def holds(work: Path, folder: Path, files: list[str]) -> bool:
    """Whether the project now holds the copy's version of these files (its leftovers were redone)."""
    try:
        return all(_read(Path(folder) / f) == _read(Path(work) / f) for f in files)
    except Exception:
        return False


def remove(work: Path) -> None:
    """Remove a copy: its worktree, its folder, its manifest and its kept refs. Only folders directly in COPIES."""
    work = Path(work)
    top = work
    while top.parent != COPIES and top.parent != top:
        top = top.parent
    if top.parent != COPIES:
        return
    man = _manifest(top)
    try:
        project = Path(json.loads(man.read_text()).get("project")) if man.exists() else None
    except (OSError, ValueError):
        project = None
    if project and undo.is_repo(project):
        _git(project, "worktree", "remove", "--force", str(top), check=False)
        for ref in (f"refs/ai-copy-keep/{top.name}", f"refs/ai-copy-keep/{top.name}-final"):
            _git(project, "update-ref", "-d", ref, check=False)
    if top.exists():
        gone = top.with_name(top.name + ".removing")  # renamed first: a half-removed copy is never taken for a copy
        try:
            top.rename(gone)
            shutil.rmtree(gone, ignore_errors=True)
        except OSError:
            shutil.rmtree(top, ignore_errors=True)
    man.unlink(missing_ok=True)


def tidy(keep: set[str] | None = None) -> None:
    """Copies older than KEEP_DAYS go, except ones a chat still points at (its changes didn't go in: `keep`)."""
    keep = keep or set()
    try:
        for f in list(COPIES.glob("*.json")) + list(COPIES.glob("*.lock")):  # left by a copy that's gone
            if not (COPIES / f.stem).exists() and time.time() - f.stat().st_mtime > 3600:
                f.unlink(missing_ok=True)
        for d in COPIES.iterdir():
            if not d.is_dir() or d.name.endswith(".removing"):  # (and .json/.lock files: handled above)
                if d.name.endswith(".removing"):
                    shutil.rmtree(d, ignore_errors=True)
                continue
            if str(d) in keep or any(k.startswith(str(d) + os.sep) for k in keep):
                continue
            if time.time() - d.stat().st_mtime > KEEP_DAYS * 86400:
                remove(d)
    except OSError:
        pass


def rules_outside(project: Path) -> list[str]:
    """The instruction files above the project's repository (his ~/AndroidStudioProjects/AGENTS.md): a run in a copy
    can't find them by walking up from the copy, so they're given to it (review, 2026-11-08)."""
    out, seen = [], set()
    try:
        top = undo._where(project)[0]
    except Exception:
        top = Path(project)
    for d in [Path(top).parent, *Path(top).parent.parents]:
        if d == Path.home().parent:
            break
        for name in ("CLAUDE.md", "AGENTS.md"):
            f = d / name
            try:
                if f.is_file() and f.resolve() not in seen:
                    seen.add(f.resolve())
                    out.append(f"Instructions from {f} (follow them; they override your defaults):\n\n"
                               f"{f.read_text(errors='replace')[:60_000]}")
            except OSError:
                pass
    return out


def aims_at_project(text: str, project: Path) -> bool:
    """A path or command that points into the project itself (not the copy): turned down in a copy run (review: old
    paths in its conversation could edit or build the project instead of the copy)."""
    if not text:
        return False
    home = str(Path.home())
    forms = {str(project), str(Path(project).resolve())}
    forms |= {"~" + f[len(home):] for f in list(forms) if f.startswith(home + "/")}
    forms |= {"$HOME" + f[len(home):] for f in list(forms) if f.startswith(home + "/")}
    return any(re.search(re.escape(f) + r"(?![\w.-])", text) for f in forms)


def note_for_run(work: Path, project: Path, others: list[str]) -> str:
    """What the chat is told when it works in a copy."""
    who = ", ".join(f"«{n}»" for n in others[:3]) or "another chat"
    return (f"This run works in a separate copy of the project, at {work}, because {who} is working in {project} at the "
            f"same time: you can't overwrite each other's files. This run's working folder is that copy, {work}, even "
            f"where your environment details or an earlier turn name {project} (a carried-on chat's say where it "
            f"began). Work only in the copy: use its paths, never {project}'s "
            f"(ai turns down edits and commands aimed at the project). When this run ends, ai brings your changes into "
            f"the project file by file, each only if it merges cleanly with what the other chat did; any that don't, "
            f"your next run is told to redo. Don't commit, push or switch branches from the copy (ai turns that down): a "
            f"run Rohit asks to commit, push or release works in the project itself. Builds here start from scratch the "
            f"first time, so the first one is slower. His ignored folders (drafts, work/, assets) aren't in the copy: "
            f"read them in {project} (reading is fine there, with the Read tool or commands that only read); anything "
            f"you make goes in the copy, and ignored files you make come back into the project too.")


def unmerged_note(entries: list[dict]) -> str:
    """Told to the chat's next run when changes from its copies didn't go in."""
    parts = []
    for info in entries[-3:]:
        files = ", ".join((info.get("kept") or info.get("clash") or info.get("files") or ["(see the copy)"])[:12])
        parts.append(f"{files} (your version is in {info.get('work')}; see `git -C {info.get('work')} diff`)")
    return ("(From ai: an earlier run of yours worked in a separate copy, and some of its changes couldn't go into the "
            "project, because those files changed there meanwhile (the other chat): " + "; ".join(parts) + ". Nothing "
            "of theirs was overwritten. Redo those changes on the project's current files first, then tell Rohit in a "
            "line.)")
