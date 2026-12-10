"""Where a project stands between his phone and RohitDownloads, and a one-tap Ship (2026-11-20).

15% of his project messages asked "is everything committed, pushed, released, on my Pixel?" (the reviewer's count over
three weeks). The project sheet now says it in one look: uncommitted files, commits not pushed, commits since the
published build, and which build each of his phones has. Ship starts one release chat that gathers the other chats'
finished work first, then follows RohitDownloads/RELEASING.md.

The project's app on RohitDownloads comes from RELEASING.md's table (slug, source repository); its published build
from <slug>-latest.json when the app has one, else its homepage card's version line; its package from apps.json.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

_CACHE: dict = {}
# Untracked files the agents leave that are never app work: the sheet showed "3 uncommitted" and Ship again right after
# a release, for .claude/ (worktrees), .codex-attachments/ and an October handover note (Rohit, 2026-11-22)
LEFTOVER = re.compile(r"^(\.claude/|\.codex-attachments/|\.codex/|\.agents/|handover-[0-9-]+\.md$)")
# Commits that only add notes don't change the app: a release chat's "Notes: … published" commit after publishing
NOTES_ONLY = (":(exclude)docs/notes", ":(exclude)AGENTS.md", ":(exclude)CLAUDE.md", ":(exclude)CASES.md")
TTL = 20.0  # s: the sheet asks again at most this often (git and adb calls)


def _git(folder: Path, *args: str, timeout: float = 6.0) -> str:
    try:
        # --no-optional-locks: a plain status can lock the repository for a moment while a job is committing
        p = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), *args], capture_output=True, text=True,
                           timeout=timeout)
        return p.stdout if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def downloads_dir(projects: Path) -> Path:
    return projects / "RohitDownloads"


def app_of(folder: Path, downloads: Path) -> dict | None:
    """{"slug", "name", "package"} for the project's app on RohitDownloads, from RELEASING.md's table and apps.json."""
    try:
        text = (downloads / "RELEASING.md").read_text()
    except OSError:
        return None
    slug = name = None
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[1].startswith("`") and cells[2].strip("`") == folder.name:
            name, slug = re.sub(r"\s*\(.*\)$", "", cells[0]), cells[1].strip("`")
            break
    if not slug:  # an app missing from the table (ai itself): its release page named after the folder
        guess = re.sub(r"[^a-z0-9]+", "-", folder.name.lower()).strip("-")
        if not (downloads / f"{guess}-release-notes.html").is_file():
            return None
        slug, name = guess, folder.name
    package = ""
    try:
        for a in json.loads((downloads / "apps.json").read_text()).get("apps", []):
            if a.get("slug") == slug:
                package = a.get("packageName") or ""
    except (OSError, ValueError):
        pass
    return {"slug": slug, "name": name, "package": package}


def published(downloads: Path, slug: str) -> dict | None:
    """The build on RohitDownloads: {"version", "commit"}, from the manifest, else the homepage card."""
    try:
        m = json.loads((downloads / f"{slug}-latest.json").read_text())
        return {"version": m.get("versionName", ""), "commit": m.get("commit", "")}
    except (OSError, ValueError):
        pass
    try:
        html = (downloads / "index.html").read_text()
    except OSError:
        return None
    i = html.find(f"{slug}-release-notes")
    head = html.rfind('<article class="app-card">', 0, i) if i > 0 else -1
    m = re.search(r"Version ([0-9][\w.\-]*)\.([0-9a-f]{7})\b", html[head:i]) if head >= 0 else None
    return {"version": m.group(1), "commit": m.group(2)} if m else None


def on_device(serial: str, package: str, timeout: float = 5.0) -> str:
    """The versionName of the package on a device ("" when it isn't there or the device doesn't answer)."""
    import os
    try:
        out = subprocess.run([os.environ.get("AI_REAL_ADB") or "adb", "-s", serial, "shell",
                              f"dumpsys package {package} | grep -m1 versionName"],
                             capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"versionName=(\S+)", out)
    return m.group(1) if m else ""


def state(folder: Path, projects: Path, phones: list[dict] | None = None, fresh: bool = False) -> dict:
    """The sheet's ship line, cached TTL seconds. phones: online devices [{"serial", "name"}] to ask for the app."""
    key = str(folder)
    hit = _CACHE.get(key)
    if hit and not fresh and time.time() - hit[0] < TTL:
        return hit[1]
    out: dict = {"git": False}
    if _git(folder, "rev-parse", "--is-inside-work-tree").strip() == "true":
        every = [x for x in _git(folder, "status", "--porcelain").splitlines() if x.strip()]
        left = [x for x in every if x.startswith("?? ") and LEFTOVER.match(x[3:].strip('"'))]
        status = [x for x in every if x not in left]
        out["leftovers"] = [x[3:] for x in left[:6]]
        branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD").strip()
        ahead = _git(folder, "rev-list", "--count", "@{u}..HEAD").strip()
        out.update(git=True, branch=branch, uncommitted=len(status),
                   unpushed=int(ahead) if ahead.isdigit() else None,  # None: no upstream
                   head=_git(folder, "rev-parse", "--short=7", "HEAD").strip(),
                   files=[x[3:] for x in status[:8]])
    downloads = downloads_dir(projects)
    app = app_of(folder, downloads)
    if app:
        out["app"] = app
        pub = published(downloads, app["slug"])
        if pub:
            out["published"] = pub
            if out.get("git") and pub.get("commit"):
                every = _git(folder, "rev-list", "--count", f"{pub['commit']}..HEAD").strip()
                app_only = _git(folder, "rev-list", "--count", f"{pub['commit']}..HEAD", "--", ".", *NOTES_ONLY).strip()
                out["since"] = int(app_only) if app_only.isdigit() else None
                if every.isdigit() and app_only.isdigit():
                    out["notes_since"] = int(every) - int(app_only)
        if app.get("package") and phones:
            out["devices"] = [{"name": p["name"], "version": on_device(p["serial"], app["package"])} for p in phones]
    out["shipped"] = shipped(out)
    _CACHE[key] = (time.time(), out)
    return out


def shipped(st: dict) -> bool:
    """Nothing left to ship: nothing uncommitted or unpushed, no app commit since the published build, and every phone
    asked has that build."""
    pub = st.get("published") or {}
    return bool(st.get("git") and pub and st.get("uncommitted") == 0 and st.get("unpushed") == 0
                and st.get("since") == 0 and all(d.get("version") == pub.get("version") for d in st.get("devices") or []))


def words(st: dict) -> str:
    """'2 uncommitted · 3 not pushed · 5 commits since 0.38.86-dev · Pixel 11 Pro: 0.38.86-dev'"""
    bits = []
    if st.get("git"):
        bits.append(f"{st['uncommitted']} uncommitted" if st["uncommitted"] else "nothing uncommitted")
        if st.get("unpushed") is None:
            bits.append("no remote branch")
        else:
            bits.append(f"{st['unpushed']} not pushed" if st["unpushed"] else "all pushed")
    pub = st.get("published")
    if pub:
        n = st.get("since")
        notes = st.get("notes_since") or 0
        tail = f" (and {notes} notes commit{'s' if notes != 1 else ''})" if notes else ""
        bits.append(f"published {pub['version']}" + (f", {n} commit{'s' if n != 1 else ''} since{tail}" if n else
                                                     f", nothing since{tail}" if n == 0 else ""))
    for d in st.get("devices") or []:
        bits.append(f"{d['name']}: {d['version'] or 'not installed'}")
    return " · ".join(bits)


SHIP_PROMPT = """\
{name} tapped Ship for {project}. That is his go-ahead to commit, push and publish what he has accepted on his phone, \
so don't ask again for that. Where it stands now: {where}.

1. Other chats first: check which chats worked in this project lately (message_other_chat / the project's recent \
history) and whether any is still running. Don't ship another chat's unfinished work: if a running chat has changes \
in the tree, ask it (message_other_chat) whether they're ready, or wait for it.
2. Commit only finished work, in sensible commits, and push.
3. Release by RohitDownloads/RELEASING.md, step by step (the app's own AGENTS.md rules for builds and tests apply): \
upload, the card, release notes, the update manifest if the app has one, validate, deploy, the production checks.
4. Install the published build on his phone with data kept (adb install -r), as his rules say.

If something isn't clear (a change nobody claims, a test build on his phone that differs from what you'd publish), \
ask {name} with one card. End with the links, what shipped, what's on his phone, and anything not done.
"""


def ship_prompt(project: str, st: dict, name: str) -> str:
    return SHIP_PROMPT.format(name=name, project=project, where=words(st) or "unknown")
