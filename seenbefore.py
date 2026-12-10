"""Seen before: a bug that comes back, or a feature he remembers building somewhere, finds its earlier chat
(2026-11-20).

His words, three weeks of them: "I thought we had fixed it… why this problem keeps happening", "i thought this issue
was fixed long back", "check with the chat which worked on it", "which project of ours… had audio volume per app"
(asked twice). Jobs were linked to earlier chats only by the files they changed, so a new chat started from scratch.

When his message reads like a bug report or a "which project had…" question, ai ranks every earlier chat, in every
project, by the words they share with it (the chat's name, its tasks, what each job said it did) and tells the job the
best few, with their ids for ask_earlier_chat. No model is asked: it's word overlap, weighted by how rare a word is.
"""

from __future__ import annotations

import math
import re
import time
from pathlib import Path

BUGGY = re.compile(
    r"\b(again|still|keeps?|kept|came back|comes back|back again|regress\w*|broke|broken|not working|n[o']t work\w*|"
    r"stopped working|doesn'?t|isn'?t|bug|issue|problem|crash\w*|glitch\w*|flicker\w*|stuck|wrong|"
    r"fixed (it |this |that )?(before|already|earlier|long back)|thought (we|it|u|you)('?d| had| have)? fixed)\b", re.I)
RECALL = re.compile(r"\b(which (project|app|chat)|we (did|built|had|made|tried) (this|that|it|something|one)|"
                    r"did (we|u|you) (ever )?(build|make|do|try)|like (we|u|you) did (in|for|before)|remember when)\b", re.I)
STOP = set("""a an the and or but if then so to of in on at by for with from as is are was were be been being it its
this that these those i me my we our you your u ur he she they them his her their what which who whom when where why
how all any both each few more most other some such no nor not only own same than too very can will just don should
now pls please bro also like get got do does did done have has had having into out up down over again still keeps keep
kept back fixed fix issue problem bug thought see seen think know make made one way time thing things it's i'm don't
didn't isn't doesn't wasn't lol yeah ok okay hai bhi nahi kya hai ko ki se aur""".split())
LIMIT = 3
MIN_SCORE = 6.0
MIN_SHARED = 2  # distinct words in common, so one rare word can't make a match
# His own questions and personal matters live here: never offered to a coding job (2026-11-21: an Alarmy job was told
# about «Desk lamp brightness» in ask, matched on loose words)
PRIVATE = {"ask", "ask both"}


def wants(text: str) -> str:
    """"bug" or "recall" when his message is that kind; "" otherwise."""
    t = text or ""
    if RECALL.search(t):
        return "recall"
    return "bug" if BUGGY.search(t) else ""


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z0-9]{2,}", (text or "").lower()) if w not in STOP]


def corpus(runs: Path, now: float | None = None) -> list[dict]:
    """Every earlier chat: its id, project, name, when, and its text (name, tasks, what its jobs did and said)."""
    import history
    import search
    now = now or time.time()
    chats = {}
    for r in history.records(runs):
        if r.get("kind") not in (None, "ai") or r.get("test") or not r.get("session"):
            continue
        chats[r["id"]] = {"id": r["id"], "folder": r.get("folder", ""), "project": Path(r.get("folder", "")).name,
                          "name": history.chat_name(r), "when": float(r.get("updated") or r.get("created") or 0),
                          "text": [history.chat_name(r), str(r.get("task") or "")],
                          "did": ""}
    by_name = {(c["folder"], c["name"].casefold()): c for c in chats.values()}
    for j in search.records(runs):
        c = by_name.get((j.get("folder") or "", str(j.get("topic") or "").casefold()))
        if not c:
            continue
        c["text"] += [str(j.get("task") or "")[:600], str(j.get("summary") or ""), str(j.get("answer") or "")[:800]]
        if j.get("summary") and not c["did"]:
            c["did"] = str(j["summary"])
    return list(chats.values())


def rank(message: str, chats: list[dict], me: str = "", limit: int = LIMIT) -> list[tuple[float, dict]]:
    want = set(words(message))
    if not want or not chats:
        return []
    docs = [(c, set(words(" ".join(c["text"])) + words(c["name"]) * 2), set(words(c["name"]))) for c in chats if c["id"] != me]
    n = len(docs)
    df = {w: sum(1 for _c, ws, _n in docs if w in ws) for w in want}
    out = []
    for c, ws, name_ws in docs:
        score = 0.0
        for w in want & ws:
            idf = math.log(1 + n / (1 + df[w]))
            score += idf * (2.0 if w in name_ws else 1.0)
        if score >= MIN_SCORE and len(want & ws) >= MIN_SHARED:
            out.append((score, c))
    out.sort(key=lambda x: (-x[0], -x[1]["when"]))
    return out[:limit]


def _when(ts: float) -> str:
    return time.strftime("%b %d", time.localtime(ts)) if ts else "?"


def note(runs: Path, message: str, folder: Path | str, me: str = "", chats: list[dict] | None = None) -> str:
    """What the job is told ("" when his message isn't that kind or nothing earlier is close)."""
    kind = wants(message)
    if not kind:
        return ""
    try:
        pool = corpus(runs) if chats is None else chats
        pool = [c for c in pool if str(c.get("project") or "").strip().lower() not in PRIVATE]
        if kind == "bug":  # a bug that came back is this project's: other projects only for "which project had…"
            pool = [c for c in pool if str(c.get("folder")) == str(folder)]
        hits = rank(message, pool, me)
    except Exception:  # noqa: BLE001  never hold a job over this
        return ""
    if not hits:
        return ""
    lines = []
    for _s, c in hits:
        where = "this project" if str(c["folder"]) == str(folder) else c["project"]
        did = f": {c['did'][:220]}" if c["did"] else ""
        lines.append(f"- «{c['name']}» in {where}, {_when(c['when'])} (chat {c['id']}){did}")
    head = ("(ai: this sounds like something seen before. Earlier chats that look related, closest first:"
            if kind == "bug" else "(ai: earlier chats that may be what he's remembering, closest first:")
    tail = ("If one is about the same thing, ask it with ask_earlier_chat (its chat id works for any project) before "
            "changing code: what it found, what it changed and how it tested. A bug that came back means that fix was "
            "incomplete: find why it came back. If none is related, ignore this." if kind == "bug" else
            "Tell him which project and chat it was (ask it with ask_earlier_chat, by id, if you need the details). If "
            "none fits, ignore this.")
    return head + "\n" + "\n".join(lines) + "\n" + tail + ")"
