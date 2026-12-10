#!/usr/bin/env python3
"""The Team review scorecard (the 2026-11-28 harness review, plan step 5): how good the teammate's reviews are, week by
week, from what ai already keeps. Read-only: it never writes ai's state.

Rohit, 2026-11-28: "chatgpt does through review .. now whats quality of that review and things like that I can't say".
The lead almost never disagreed (about 4 of 356 replies), so "it fixed the point" says nothing about whether the point was
right. Three signals instead, each labelled for what it can and can't show:

  1. What the reviews sent back, by kind (result, code, report) and by group (fix now, check first, later, FYI).
  2. What the lead did with each point, from its own lines (FIXED / NOT REPRODUCED / DISAGREE / LATER, asked since
     2026-11-28): the share it pushed back on.
  3. Approvals followed by a bug he reported in the same chat within 3 days (a word match on his own messages: an
     estimate, never a count of real bugs).

  --grade N  also asks Gemini to judge N review points blind (it never sees the lead's answer), against the code as it was
             when the review was written. This one uses his Gemini plan and takes a few minutes.

Run (from the claude-agent folder):  .venv/bin/python scripts/review_scorecard.py [--weeks 4] [--grade 10]"""

import argparse
import datetime as dt
import json
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import team  # noqa: E402

RUNS = Path.home() / ".config" / "claude-agent" / "runs"
REVIEW = re.compile(r"^\(From (ChatGPT|Claude|Gemini), your teammate in this chat, who reviewed your work[^)]*\)\s*\n")
OUTCOME = re.compile(r"^\s*(?:[-*•]\s*)?\**(FIXED|NOT REPRODUCED|DISAGREE|LATER)\**\s*:", re.M)
BUGGY = re.compile(r"\b(?:not working|doesn'?t work|does not work|still|broken|bug|crash\w*|again|wrong|stuck|black|"
                   r"freez\w*|doesn'?t (?:vibrate|show|open|play)|didn'?t work|isn'?t working)\b", re.I)
TESTY = re.compile(r"^(?:aitest|zz-|scratch-|team\d|proj$|peerproj|speedrepo|ask$)", re.I)


def week_of(t: float) -> str:
    """The Monday of its week, "2026-11-23": sorts by date, across a new year too."""
    d = dt.datetime.fromtimestamp(t)
    return (d - dt.timedelta(days=d.weekday())).strftime("%Y-%m-%d")


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def load(runs: Path) -> tuple[list[dict], dict, list[dict]]:
    """(archive jobs with a "chat" joined from history.jsonl, real chat records by id, his own messages)."""
    archive = read_jsonl(runs / "archive.jsonl")
    chat_at = {round(float(h.get("when") or 0), 3): h for h in read_jsonl(runs / "history.jsonl") if h.get("chat")}
    for j in archive:
        h = chat_at.get(round(float(j.get("when") or 0), 3))
        if h:
            j["chat"], j["test"] = h.get("chat"), bool(h.get("test"))
    chats = {}
    for f in (runs / "chats").glob("*.json"):
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not rec.get("test"):
            chats[rec.get("id")] = rec
    real = [j for j in archive if not j.get("test") and not TESTY.match(str(j.get("project") or ""))
            and (not j.get("chat") or j["chat"] in chats)]
    his = [j for j in real if not str(j.get("task") or "").lstrip().startswith("(")]
    return real, chats, his


def scorecard(runs: Path, weeks: int, now: float) -> str:
    jobs, chats, his = load(runs)
    since = now - weeks * 7 * 86400
    rows = defaultdict(lambda: {"rounds": Counter(), "about": Counter(), "do": Counter(), "outcome": Counter(),
                                "approved": Counter(), "approved_then_bug": 0})
    for j in jobs:
        t = float(j.get("when") or 0)
        m = REVIEW.match(str(j.get("task") or ""))
        if t < since or not m:
            continue
        w = rows[week_of(t)]
        w["rounds"][m.group(1)] += 1
        review = str(j["task"])[m.end():].split("\n\n(From ai:")[0]
        for p in team.review_points(review):
            w["about"][p.get("about") or "untagged"] += 1
            w["do"][p.get("do") or "?"] += 1
        w["outcome"].update(OUTCOME.findall(str(j.get("answer") or "")))
    by_chat = defaultdict(list)
    for j in his:
        if j.get("chat"):
            by_chat[j["chat"]].append(j)
    for cid, rec in chats.items():
        for tc in rec.get("team_checks") or []:
            at = float(tc.get("at") or 0)
            check = tc.get("check") or {}
            if at < since or check.get("verdict") != "approved":
                continue
            w = rows[week_of(at)]
            w["approved"][str(check.get("partner") or "?").capitalize().replace("Chatgpt", "ChatGPT")] += 1
            later = [j for j in by_chat.get(cid, []) if at < float(j.get("when") or 0) <= at + 3 * 86400]
            if any(BUGGY.search(str(j.get("task") or "")) for j in later):
                w["approved_then_bug"] += 1
    lines = [f"Team review scorecard, last {weeks} weeks (read-only, from ~/.config/claude-agent/runs)", ""]
    for wk in sorted(rows):
        w = rows[wk]
        sent = sum(w["rounds"].values())
        pts = sum(w["about"].values())
        appr = sum(w["approved"].values())
        out = sum(w["outcome"].values())
        pct = lambda n, d: f"{round(100 * n / d)}%" if d else "-"
        lines += [f"Week of {dt.datetime.strptime(wk, '%Y-%m-%d').strftime('%d %b %Y')}",
                  f"  Sent back: {sent} rounds ({', '.join(f'{k} {v}' for k, v in w['rounds'].most_common()) or 'none'})",
                  f"  Their points: {pts}: code {w['about']['code']}, result {w['about']['result']}, report "
                  f"{w['about']['report']} ({pct(w['about']['report'], pts)}); sorted by today's rules: fix now "
                  f"{w['do']['fix now']}, check first {w['do']['check first']}, later {w['do']['later']}, FYI {w['do']['fyi']}",
                  f"  The lead's answers: " + (f"fixed {w['outcome']['FIXED']}, not reproduced {w['outcome']['NOT REPRODUCED']}, "
                                               f"disagreed {w['outcome']['DISAGREE']}, later {w['outcome']['LATER']} "
                                               f"(pushed back on {pct(w['outcome']['NOT REPRODUCED'] + w['outcome']['DISAGREE'], out)})"
                                               if out else "no per-point lines yet (asked since 28 Nov)"),
                  f"  Approved: {appr} ({', '.join(f'{k} {v}' for k, v in w['approved'].most_common()) or 'none'}); "
                  f"followed by a bug-sounding message from you within 3 days: {w['approved_then_bug']} "
                  f"(a word match, an estimate)", ""]
    if not rows:
        lines.append("No reviews in that time.")
    return "\n".join(lines)


GRADE_ASK = """\
You are grading one review point another AI wrote about code in this project, as an independent judge. You never see
the lead's answer to it. Check it yourself, read-only: the review was written on {when}, when the project was at commit
{rev} (look at files as they were then with `git show {rev}:<path>`, and at what changed after with `git log -p
{rev}..HEAD -- <path>`). Don't change anything: no git checkout, reset, stash or switch, no edits, no builds that write
into the project; `git show` and `git log` only.

THE POINT
{point}

Answer in exactly three lines:
VERDICT: REAL (a real problem in the work he would hit), MINOR (true but wouldn't matter in his own use), WRONG (not
true), or CAN'T TELL
WHY: one sentence with the evidence (file and line, or what you ran).
FIXED LATER: yes, no, or unknown (from git after {rev})."""


def sample_points(jobs: list[dict], n: int, since: float, seed: int) -> list[dict]:
    pts = []
    for j in jobs:
        m = REVIEW.match(str(j.get("task") or ""))
        if not m or float(j.get("when") or 0) < since or not j.get("folder"):
            continue
        review = str(j["task"])[m.end():].split("\n\n(From ai:")[0]
        for p in team.review_points(review):
            if p.get("blocks") or p.get("do") in ("fix now", "check first"):
                pts.append({"when": float(j["when"]), "folder": j["folder"], "project": j.get("project"),
                            "reviewer": m.group(1), "point": p["line"]})
    random.Random(seed).shuffle(pts)
    return pts[:n]


def grade(jobs: list[dict], n: int, weeks: int, now: float) -> str:
    import ai
    picked = sample_points(jobs, n, now - weeks * 7 * 86400, seed=int(now // 86400))
    mate = team.partner_choice(RUNS, None, "gemini", ai.CONFIG)
    lines, tally = [f"Gemini's blind grading of {len(picked)} review points (it never saw the lead's answers)", ""], Counter()
    for i, p in enumerate(picked, 1):
        folder = Path(p["folder"])
        when = dt.datetime.fromtimestamp(p["when"]).strftime("%Y-%m-%d %H:%M")
        rev = subprocess.run(["git", "-C", str(folder), "rev-list", "-1", f"--before={int(p['when'])}", "HEAD"],
                             capture_output=True, text=True).stdout.strip() or "HEAD"
        found = team.run_consult("gemini", folder, GRADE_ASK.format(when=when, rev=rev[:12], point=p["point"]),
                                 mate["model"], mate["effort"], None, lambda line: None, ai.NAME, "claude", timeout=600)
        text = (found.get("text") or "").strip()
        v = re.search(r"VERDICT:\s*(REAL|MINOR|WRONG|CAN'?T TELL)", text, re.I)
        verdict = v.group(1).upper().replace("CANT", "CAN'T") if v else "NO ANSWER"
        tally[verdict] += 1
        why = re.search(r"WHY:\s*(.+)", text)
        lines.append(f"{i}. {p['project']}, {when}, {p['reviewer']}: {verdict}")
        lines.append(f"   Point: {p['point'][:220]}")
        lines.append(f"   Gemini: {(why.group(1) if why else found.get('error') or text[:200]).strip()[:300]}")
    judged = sum(v for k, v in tally.items() if k in ("REAL", "MINOR", "WRONG"))
    lines += ["", "Tally: " + ", ".join(f"{k.lower()} {v}" for k, v in tally.most_common()),
              f"Real and mattered: {tally['REAL']} of {judged} judged" if judged else "Nothing judged."]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--grade", type=int, default=0, help="also have Gemini judge N review points blind")
    ap.add_argument("--runs", type=Path, default=RUNS)
    a = ap.parse_args(argv)
    now = dt.datetime.now().timestamp()
    print(scorecard(a.runs, a.weeks, now))
    if a.grade:
        jobs, _, _ = load(a.runs)
        print()
        print(grade(jobs, a.grade, a.weeks, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
