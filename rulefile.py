"""A project's rule file that grew too big (Rohit, 2026-11-20: "Lets do it").

GestureControl's AGENTS.md had grown to 707 KB (6,836 lines, about 15 KB a day): every job there read about 300K tokens
before doing anything, and ChatGPT reads only the first 32 KB of a rule file (Codex's project_doc_max_bytes), so his
taste notes further down ("no brown", "same blue/purple") never reached it. Jobs had been writing each round's history
into the rule file.

- check(folder): the project's rule file, its size, and whether it is over LIMIT. The page warns about it in the
  project's sheet, with Tidy it up.
- Tidy it up starts a chat with SPLIT_PROMPT: a short AGENTS.md (his rules, what he likes and doesn't, how to build, an
  index) and docs/notes/<area>.md for the rest, moved word for word. A copy of the old file is kept first (snapshot),
  and lost(snapshot, folder) lists every line of it that isn't in the new files: the job runs that check before it
  ends, and the sheet shows it, with Put them back (recover) if anything is missing.
- From then on, every job in a project with docs/notes/ is told (job_rule) to write history there, not in AGENTS.md.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path

LIMIT = 24_000  # bytes: above this ai warns (ChatGPT reads the first 32 KB, and the rules go first)
CODEX_READS = 32_768  # Codex's project_doc_max_bytes: ChatGPT sees only this much of the project's AGENTS.md
NOTES = "docs/notes"
NAMES = ("AGENTS.md", "CLAUDE.md")
RECOVERED = "recovered.md"


def rule_file(folder: Path) -> Path | None:
    """The project's own rule file: its AGENTS.md, else its CLAUDE.md (the bigger when both are real files)."""
    found = [folder / n for n in NAMES if (folder / n).is_file() and not (folder / n).is_symlink()]
    if not found:
        return None
    return max(found, key=lambda f: f.stat().st_size)


_LINES: dict = {}  # (file, mtime, size) -> line count: the chat header asks every few seconds


def check(folder: Path) -> dict | None:
    """Its size and what that costs, or None when the project has no rule file."""
    f = rule_file(folder)
    if not f:
        return None
    try:
        st = f.stat()
        size = st.st_size
        key = (str(f), st.st_mtime, size)
        lines = _LINES[key] if key in _LINES else f.read_bytes().count(b"\n")
        _LINES.clear() if len(_LINES) > 200 else None
        _LINES[key] = lines
    except OSError:
        return None
    return {"file": f.name, "bytes": size, "lines": lines, "tokens": size // 4, "over": size > LIMIT,
            "codex_share": min(1.0, CODEX_READS / size) if size else 1.0, "notes": (folder / NOTES).is_dir()}


def words(info: dict) -> str:
    """The sheet's line: '707 KB, 6,836 lines. Every job reads all of it (about 177K tokens) and ChatGPT sees only
    the first 32 KB (5%).'"""
    kb = info["bytes"] / 1000
    out = f"{kb:,.0f} KB, {info['lines']:,} lines. Every job reads all of it (about {info['tokens'] // 1000:,}K tokens)"
    if info["bytes"] > CODEX_READS:
        out += f", and ChatGPT sees only the first 32 KB ({info['codex_share']:.0%})"
    return out + "."


# ---------- the kept copy and the every-line check ----------

def _store(runs: Path) -> Path:
    return runs / "rulefile.json"


def records(runs: Path) -> dict:
    try:
        return json.loads(_store(runs).read_text())
    except (OSError, ValueError):
        return {}


def snapshot(runs: Path, folder: Path) -> Path:
    """A copy of the rule file as it is now, before the tidy (runs/rulefile/<project>-<time>.md)."""
    f = rule_file(folder)
    if not f:
        raise FileNotFoundError("no rule file")
    d = runs / "rulefile"
    d.mkdir(parents=True, exist_ok=True)
    copy = d / f"{re.sub(r'[^A-Za-z0-9_.-]+', '-', folder.name)}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    shutil.copy2(f, copy)
    return copy


def note_tidy(runs: Path, folder: Path, copy: Path, chat: str, size: int) -> None:
    import safefile
    safefile.update_json(_store(runs), lambda d: d.update({str(folder): {"snapshot": str(copy), "chat": chat,
                                                                         "at": time.time(), "before": size}}))


def _norm(line: str) -> str:
    return " ".join(line.split())


def new_files(folder: Path) -> list[Path]:
    out = [folder / n for n in NAMES if (folder / n).is_file()]
    notes = folder / NOTES
    if notes.is_dir():
        out += sorted(p for p in notes.rglob("*.md") if p.is_file())
    return out


EDITED = 40  # a long line whose first 40 characters are still there was edited later, not lost


def lost(old: Path, folder: Path) -> list[str]:
    """Every line of the old rule file (blank lines aside) that is in none of the new files, in its old order. A line
    counts as kept wherever it went, with its spacing evened out, and a long line counts as kept when a line starting
    the same way is there: jobs go on editing the notes after the tidy (GestureControl's "(… in test build vc 566,
    uncommitted)" heading became "…; released 0.38.92-dev" two days later and showed as a lost line, 2026-11-22)."""
    have, starts = set(), set()
    for f in new_files(folder):
        try:
            for x in f.read_text(errors="replace").splitlines():
                n = _norm(x)
                have.add(n)
                if len(n) > EDITED:
                    starts.add(n[:EDITED])
        except OSError:
            continue
    out, seen = [], set()
    for x in old.read_text(errors="replace").splitlines():
        n = _norm(x)
        if n and n not in have and n not in seen and not (len(n) > EDITED + 8 and n[:EDITED] in starts):
            seen.add(n)
            out.append(x)
    return out


def recover(old: Path, folder: Path) -> int:
    """Put back: the lines the tidy lost go into docs/notes/recovered.md, word for word, in their old order."""
    missing = lost(old, folder)
    if not missing:
        return 0
    target = folder / NOTES / RECOVERED
    target.parent.mkdir(parents=True, exist_ok=True)
    head = "" if target.exists() else ("# Recovered from the old rule file\n\nLines of the old AGENTS.md that the tidy left "
                                       "out, put back word for word. Move each to the notes file it belongs in.\n\n")
    with target.open("a") as fh:
        fh.write(head + "\n".join(missing) + "\n")
    return len(missing)


_CACHE: dict = {}


def status(runs: Path, folder: Path) -> dict | None:
    """The sheet's tidy state: the last tidy's chat, the size before and now, and how many lines are missing (cached by
    the files' times, so it isn't read again on every poll)."""
    rec = records(runs).get(str(folder))
    if not rec:
        return None
    old = Path(rec["snapshot"])
    if not old.is_file():
        return None
    files = new_files(folder)
    key = (str(folder), tuple((str(f), f.stat().st_mtime, f.stat().st_size) for f in files if f.exists()))
    hit = _CACHE.get(str(folder))
    if hit and hit[0] == key:
        missing = hit[1]
    else:
        missing = lost(old, folder)
        _CACHE[str(folder)] = (key, missing)
    now = check(folder) or {}
    return {"chat": rec.get("chat"), "at": rec.get("at"), "before": rec.get("before"), "now": now.get("bytes"),
            "missing": len(missing), "lines": [x.strip()[:200] for x in missing[:3]], "notes": len([f for f in files if NOTES in str(f)])}


# ---------- what jobs are told ----------

SPLIT_PROMPT = """\
Tidy this project's {file}: it is {size_kb:,} KB ({lines:,} lines). Every job here reads all of it before doing \
anything (about {tokens_k:,}K tokens), and ChatGPT reads only its first 32 KB, so most of what {name} told earlier jobs \
never reaches ChatGPT. Jobs have been writing each round's history into it.

Split it into:
1. A short {file}, under 20 KB, that every job reads in full. In this order:
   - {name}'s rules, word for word (the ⚠️ and "never" sections, the acceptance and release rules, his standing \
instructions and repeated corrections). Shorten nothing he wrote as a rule.
   - What he likes and dislikes: a tight list, one line each, with the verdicts that keep coming back (colours he \
rejected, looks he loved, "already have similar"). Name the notes file with the details.
   - How to build, test and install, briefly.
   - A notes index: one line per docs/notes file saying what's in it and when to read it ("Before any Quick Controls \
work, read docs/notes/quick-controls.md").
   - The rule: history, round notes and investigations go in the area's notes file, never in {file}.
2. docs/notes/<area>.md, one file per area of the app (for example quick-controls, keyboard, dock, unlock, \
visual-recents, screenshots, cursors, devices-and-performance, releases). Move every other section there WORD FOR WORD, \
whole sections with their headings, oldest first. Don't summarise or rewrite them: moving is the job. Use a script \
(cut by heading and line range) rather than retyping, so nothing is changed by hand.

Nothing may be lost. ai kept a copy of the old file at {snapshot}. Before you finish, run:
    python3 {tool} check {snapshot} {folder}
It lists every line of the old file that isn't in {file} or docs/notes/ (blank lines aside). It must print \
"every line kept". Fix anything it lists, then run it again.

Don't start while another chat is changing {file}: if `git status` shows it changed by someone else, ask {name} with a \
card. When it passes, commit only {file} and docs/notes/ in one commit ("Notes: {file} split into docs/notes"), don't \
push, and tell {name} the size before and after, the notes files, and that every line was kept.
"""

JOB_RULE = """\
This project keeps its notes in docs/notes/ and its {file} short: {file} holds {name}'s rules, his likes and dislikes, \
how to build, and a notes index. Before working on an area, read that area's notes file from the index. Write new \
history, round notes and findings to the area's notes file (make one if none fits, and add it to the index), never to \
{file}; {file} gets only a rule he states or a like/dislike, one line each. Keep {file} under 20 KB."""


def split_prompt(folder: Path, copy: Path, name: str) -> str:
    info = check(folder) or {"file": "AGENTS.md", "bytes": 0, "lines": 0, "tokens": 0}
    return SPLIT_PROMPT.format(file=info["file"], size_kb=round(info["bytes"] / 1000), lines=info["lines"],
                               tokens_k=info["tokens"] // 1000, name=name, snapshot=copy, folder=folder,
                               tool=Path(__file__).resolve())


def job_rule(folder: Path | str, name: str) -> str:
    """For every job in a project that keeps docs/notes/ (after a tidy, or set up by hand); "" for the others."""
    folder = Path(folder)
    if not (folder / NOTES).is_dir():
        return ""
    f = rule_file(folder)
    return JOB_RULE.format(file=f.name if f else "AGENTS.md", name=name)


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[1] == "check":
        missing = lost(Path(argv[2]), Path(argv[3]))
        info = check(Path(argv[3])) or {}
        if not missing:
            print(f"every line kept · {info.get('file', 'rule file')} is now {info.get('bytes', 0) / 1000:,.1f} KB")
            return 0
        print(f"{len(missing)} line(s) of the old file are missing from the new files:")
        for x in missing[:200]:
            print("  " + x[:300])
        if len(missing) > 200:
            print(f"  … and {len(missing) - 200} more")
        return 1
    print("usage: rulefile.py check <old copy> <project folder>")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
