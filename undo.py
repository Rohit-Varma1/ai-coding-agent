"""Undo a job: before it starts, the project's files (uncommitted changes and new files too) are
kept as a hidden git snapshot; undo makes the files exactly what they were. It never moves your
branch or rewrites commits: what a job committed comes back as uncommitted changes you can keep
or drop. Undo takes a snapshot of its own first, so it can itself be undone."""

import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

KEEP = 30  # snapshots kept per repository (refs/ai/…, never pushed)


def _git(folder: Path, *args: str, env: dict | None = None, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                            env={**os.environ, **(env or {})})
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()[:300]}")
    return result.stdout.strip()


def _names(top: Path, *args: str, env: dict | None = None) -> list[str]:
    """File names from a git listing run with -z: exact, whatever characters they hold (without -z git quotes a name
    like "café notes.txt", which then matched no file on disk and was never removed, review 2026-11-07)."""
    out = subprocess.run(["git", "-C", str(top), *args], capture_output=True, env={**os.environ, **(env or {})}).stdout
    return [n for n in out.decode("utf-8", "surrogateescape").split("\0") if n]


def _tracked_ignored(top: Path, rel: str) -> list[str]:
    """Files committed in your repository that also match an ignore rule (a gradle-wrapper.jar under "*.jar", a
    folder ignored while still tracked): ignored for new files, but still yours."""
    return _names(top, "ls-files", "-z", "-c", "-i", "--exclude-standard", "--full-name", "--", rel)


def _where(folder: Path) -> tuple[Path, str]:
    """The repository's top folder, and the project's folder inside it ("." when they're the same)."""
    top = Path(_git(folder, "rev-parse", "--show-toplevel")).resolve()
    rel = os.path.relpath(Path(folder).resolve(), top)
    return top, rel


def is_repo(folder: Path) -> bool:
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "--is-inside-work-tree"],
                          capture_output=True, text=True).stdout.strip() == "true"


def _tree(top: Path, rel: str) -> str:
    """The project's files as they are now, as a git tree (new files too, ignored ones not), never touching your
    staging area. Its private index is kept between calls in the repository's git folder, so git reads again only
    the files that changed since last time: from an empty index it reads every file, 5.2 s on GestureControl with
    its 6,000 drafts (2026-11-07), against 0.1 s kept. Each call works on a copy, so two jobs in one project can't
    trip over each other; a damaged copy is simply started again."""
    kept = Path(_git(top, "rev-parse", "--absolute-git-dir")) / f"ai-undo-index-{hashlib.sha1(rel.encode()).hexdigest()[:10]}"
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        try:
            shutil.copy2(kept, index)  # copy2 keeps its time, which git weighs when a file changed in the same instant
        except OSError:
            pass
        env = {"GIT_INDEX_FILE": str(index)}
        try:
            _git(top, "add", "-A", "--", rel, env=env)
        except RuntimeError:
            index.unlink(missing_ok=True)
            _git(top, "add", "-A", "--", rel, env=env)
        # A file ignored since the index was kept stays in it (git never drops a listed file for being ignored), so
        # drop those: the tree then always matches a fresh scan, as when GestureControl's work/ was ignored
        # (2026-11-07). Except files your repository tracks: those are kept, and kept current, even when ignored, or
        # undo deleted them as files "the job created" and the snapshot before undo had no copy (review, 2026-11-07).
        tracked = [n for n in _tracked_ignored(top, rel) if (top / n).is_file()]
        keep = set(tracked)
        drop = [n for n in _names(top, "ls-files", "-z", "-c", "-i", "--exclude-standard", "--full-name", "--", rel, env=env)
                if n not in keep]
        for names, how in ((drop, "--force-remove"), (tracked, "--add")):
            if names:
                subprocess.run(["git", "-C", str(top), "update-index", "-z", how, "--stdin"],
                               input="\0".join(names).encode("utf-8", "surrogateescape"), capture_output=True,
                               env={**os.environ, **env}, check=True)
        tree = _git(top, "write-tree", env=env)
        try:
            spare = kept.with_name(f"{kept.name}.{os.getpid()}")
            shutil.copy2(index, spare)
            os.replace(spare, kept)
        except OSError:
            pass
    return tree


def changed_since(folder: Path, ref: str) -> bool:
    """Whether the project's files differ from a snapshot now, counted the way snapshots are taken (new files
    included, ignored ones not), so a file that was simply there at both moments doesn't count."""
    top, rel = _where(folder)
    tree = _tree(top, rel)
    return bool(_git(top, "diff", "--name-only", ref, tree, "--", rel, check=False).strip())


def changed_files(folder: Path, ref: str) -> list[str]:
    """The files that differ from a snapshot now (as changed_since counts them), as paths inside the project."""
    top, rel = _where(folder)
    tree = _tree(top, rel)
    out = _git(top, "diff", "--name-only", "-z", "--relative=" + rel if rel and rel != "." else "--relative", ref, tree,
               "--", rel, check=False)  # -z: names as they are (unusual characters aren't quoted)
    return [name for name in out.split("\0") if name.strip()]


def ref_exists(folder: Path, ref: str | None) -> bool:
    """A snapshot ref this project's git still has (an early review's, ai.teammate_turn); False outside git."""
    if not ref:
        return False
    try:
        top, _ = _where(folder)
        return bool(_git(top, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}", check=False))
    except Exception:  # noqa: BLE001
        return False


def snapshot(folder: Path, label: str, space: str = "ai", keep: int = KEEP) -> str | None:
    """Record the files as they are now; returns the snapshot's ref, or None outside git. `space` keeps kinds
    apart (refs/ai/ for jobs, refs/ai-steps/ for the steps inside one), each with its own limit."""
    if not is_repo(folder):
        return None
    top, rel = _where(folder)
    tree = _tree(top, rel)  # everything not ignored in the project, new files included; your staging area untouched
    head = _git(top, "rev-parse", "--verify", "-q", "HEAD", check=False)
    parent = ["-p", head] if head else []
    commit = _git(top, "commit-tree", tree, *parent, "-m", f"ai snapshot: {label}",
                  env={"GIT_AUTHOR_NAME": "ai", "GIT_AUTHOR_EMAIL": "ai@localhost",
                       "GIT_COMMITTER_NAME": "ai", "GIT_COMMITTER_EMAIL": "ai@localhost"})
    ref = f"refs/{space}/{time.strftime('%Y%m%d-%H%M%S')}-{commit[:7]}"
    _git(top, "update-ref", ref, commit)  # a ref keeps it from being cleaned away
    old = _git(top, "for-each-ref", "--sort=-refname", "--format=%(refname)", f"refs/{space}/", check=False).splitlines()
    for stale in old[keep:]:  # only the newest snapshots are kept
        _git(top, "update-ref", "-d", stale, check=False)
    return ref


def restore(folder: Path, ref: str) -> dict:
    """Make the files what they were at the snapshot. Returns what changed."""
    top, rel = _where(folder)
    snap = _git(top, "rev-parse", ref)
    before_undo = snapshot(folder, "before undo")
    wanted = set(_names(top, "ls-tree", "-r", "-z", "--name-only", "--full-name", snap, "--", rel))
    present = set(_names(top, "ls-files", "-z", "-c", "-o", "--exclude-standard", "--full-name", "--", rel))
    # never a committed file that matches an ignore rule: an older snapshot may lack it, but it isn't the job's
    removed = sorted(p for p in present - wanted - set(_tracked_ignored(top, rel)) if (top / p).is_file())
    for path in removed:  # files the job created (kept in the "before undo" snapshot)
        (top / path).unlink()
    # what differs between the snapshot and the files now (the "before undo" snapshot): against git's index instead,
    # untracked files that were simply there both times showed as "restored" (review, 2026-11-07)
    changed = _names(top, "diff", "--name-only", "-z", snap, *([before_undo] if before_undo else []), "--", rel)
    if wanted:
        _git(top, "checkout", snap, "--", rel)  # every file back as it was
        _git(top, "reset", "-q", "--", rel, check=False)  # leave the staging area matching your branch
    head_moved = _git(top, "rev-list", "--count", f"{snap}^..HEAD", check=False) if _git(
        top, "rev-parse", "-q", "--verify", f"{snap}^", check=False) else "0"
    return {"restored": sorted(set(changed) - set(removed)), "removed": removed,
            "commits_since": int(head_moved or 0), "redo": before_undo}
