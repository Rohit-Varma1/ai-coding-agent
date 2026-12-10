"""Checks on a job's last report before it reaches Rohit (2026-11-18, from the watch-face chat, ideas 4 to 6):

  4. Open rows lead (lead_gap): the 18:42 report opened "All seven now run on your watch" while its own table held
     "not checked" rows for settings, always-on and the seconds styles, and he found them. A report that opens as if
     the work were ready while its table has rows not checked or still different is sent back once, to open with those.
  5. A clash settled quietly (clash_gap): it hid four of his complications "behind a 'show' option that is off by
     default" to look more like the reference, against his first instruction. A report of a project change that says it
     hid, left out or switched off something is sent back once: put it back, or ask him with a card. (The job's rules
     say the same: agent.VERIFY_RULE.)
  6. Project checks (run_checks): a project with an executable `ai-checks.sh` at its top has it run after a job that
     changed the project, before the report reaches him; a failure sends the job back (twice at most) with the output.
     SnappyWatchFace's would check every complication slot shows by default, no style list sits behind a switch that is
     off, and no face reuses another's preview picture.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

CHECKS_FILE = "ai-checks.sh"
CHECKS_TIMEOUT = 600
CHECKS_TRIES = 2

OPEN_ROW = re.compile(r"not\s+checked|not\s+tested|untested|unverified|not\s+verified|not\s+run\b|only\s+read\s+in\s+code"
                      r"|\bdiffers?\b|\bdifferent\b|not\s+(?:yet\s+)?(?:matching|identical|pixel[- ]perfect)|\bmismatch"
                      r"|\bpending\b|\b(?:fails?|failed|failing)\b|[✗❌⚠]|\bno\b\s*\|", re.I)
SEPARATOR = re.compile(r"^\s*\|?\s*:?-{2,}")
READY = re.compile(r"\b(done|ready|finished|complete[d]?|works?|working|all\s+set|all\s+good|now\s+(?:on|runs?|live|in)|"
                   r"installed|matches|matching|pixel[- ]perfect|fixed|shipped|verified)\b", re.I)
HEDGE = re.compile(r"\b(not|isn't|aren't|wasn't|except|but|still|unverified|untested|unchecked|remains?|open|pending|"
                   r"missing|unknown|fails?|failed|yet|partly|partially|some|known|gap|gaps|differ|differs|close|nearly|"
                   r"rough|early look|80%)\b|n't\b", re.I)
# what the job itself hid or left out (2026-11-18: "hidden text", a publisher's layout, was sent back by the first,
# looser pattern in his RohitNews chat)
CLASH = re.compile(r"\b(?:I|we)\s+(?:have\s+|had\s+)?(?:hid|hidden|left\s+(?:\S+\s+){0,4}?out|switched\s+(?:\S+\s+){0,3}?off|"
                   r"turned\s+(?:\S+\s+){0,3}?off|dropped|skipped\s+your)\b|\b(?:my|your)\s+\w+(?:\s+\w+)?\s+(?:are\s+|is\s+)?hidden\b"
                   r"|\bhidden\s+behind\b|\boff\s+by\s+default\b|\bto\s+match\s+the\s+reference\b", re.I)


def open_rows(text: str) -> list[str]:
    """Table rows (not the header or its line) that say a case isn't checked, differs or fails: their first cell."""
    rows = [ln for ln in (text or "").splitlines() if ln.strip().startswith("|") and ln.strip().endswith("|")]
    out = []
    for i, ln in enumerate(rows):
        if i == 0 or SEPARATOR.match(ln):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 2 and OPEN_ROW.search(" | ".join(cells[1:]) + " |"):
            out.append(cells[0][:80] or "a row")
    return out


def opening(text: str) -> str:
    """The report's first paragraph (headings skipped), where he reads whether it's ready."""
    for para in re.split(r"\n\s*\n", (text or "").strip()):
        p = para.strip()
        if p and not p.startswith(("#", "|")):
            return p[:500]
    return ""


def lead_gap(text: str) -> list[str]:
    """The open rows, when the report opens as if the work were ready without saying what's open; else []."""
    rows = open_rows(text)
    first = opening(text)
    if not rows or not READY.search(first) or HEDGE.search(first):
        return []
    return rows


def lead_note(rows: list[str], name: str = "Rohit") -> str:
    listed = "; ".join(r.replace("(", "").replace(")", "") for r in rows[:6])
    return (f"(From ai, report check: your table has {len(rows)} row{'s' if len(rows) != 1 else ''} not checked or still "
            f"different ({listed}), but your report opens as if the work were ready. {name} reads the opening. Write the "
            "report again with its first lines saying plainly what isn't checked or still differs, then the rest. If "
            "you can check them now, do that first and update the table. Don't call it done, ready or working while "
            "any row is open.)")


def clash_gap(text: str) -> str:
    """The words where the report says it hid, left out or switched off something ("" when it doesn't)."""
    m = CLASH.search(text or "")
    if not m:
        return ""
    a, b = max(0, m.start() - 80), min(len(text), m.end() + 80)
    return " ".join(text[a:b].split())


def clash_note(said: str, name: str = "Rohit") -> str:
    said = said.replace("(", "").replace(")", "")
    return (f"(From ai, report check: your report says «…{said}…». If that hides, leaves out or switches off anything "
            f"{name} asked for, don't settle it yourself: put it back as he asked, or, when two of his instructions pull "
            "against each other, ask him with ask_rohit, one option for each way, and carry on with what doesn't depend "
            "on it. If it goes against nothing he asked, say so in one line and end your turn.)")


def checks_script(folder: Path) -> Path | None:
    p = Path(folder) / CHECKS_FILE
    return p if p.is_file() else None


def run_checks(folder: Path, timeout: float = CHECKS_TIMEOUT) -> dict:
    """Run the project's ai-checks.sh: {"ok": bool, "tail": its last lines, "code": exit code}, or {} when there's
    none. A check that can't run or times out counts as failed, with why."""
    script = checks_script(folder)
    if not script:
        return {}
    env = {**os.environ, "AI_CHECKS": "1"}
    try:
        p = subprocess.run(["bash", str(script)], cwd=str(folder), capture_output=True, text=True, timeout=timeout,
                           env=env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": None, "tail": f"{CHECKS_FILE} didn't finish in {int(timeout)} s"}
    except OSError as exc:
        return {"ok": False, "code": None, "tail": f"{CHECKS_FILE} couldn't run: {exc}"}
    tail = "\n".join(((p.stdout or "") + ("\n" + p.stderr if p.stderr else "")).strip().splitlines()[-60:])
    return {"ok": p.returncode == 0, "code": p.returncode, "tail": tail}


def checks_note(got: dict, n: int) -> str:
    return (f"(From ai, project checks: the project's {CHECKS_FILE} failed (exit {got.get('code')}) after your changes. "
            f"Its last lines:\n```\n{got.get('tail', '')[-4000:]}\n```\nFix what it found before you report, then end "
            "your turn; ai runs it again. If a failure isn't from your work, say which and why in your report. "
            f"(Try {n} of {CHECKS_TRIES}.))")


SHOWN = {"(From ai, report check: your table": "📋 ai sent it back: its report opened as if ready while rows were open",
         "(From ai, report check: your report says": "📋 ai sent it back: it said it hid or left something out",
         "(From ai, project checks:": "🧪 ai sent it back: the project's checks failed"}


def shown(text: str) -> str | None:
    """The chat's note for one of these send-backs (never his words), or None."""
    t = str(text or "").lstrip()
    return next((v for k, v in SHOWN.items() if t.startswith(k)), None)
