"""The finish bar: "don't come back until…" (Rohit, 2026-11-18). In the watch-face chat he said "unless each and every
one is pixel perfect..dont come to me", promised back, and the job still ended twice with "not pixel perfect yet".

When one of his messages sets a bar (detect), the chat keeps it (runs/finish-bars.json; a 🎯 strip above the reply box
shows it, × clears it). When a job in that chat is about to end, a checker (Claude Sonnet, no tools) reads the bar, his
latest request and the job's report: if the report itself says the bar isn't met, and doesn't say it needs him or
can't be done, ai sends the job back to keep going (SEND_BACKS a job), with his words and the gaps. A report that
meets the bar clears it. A checker that fails never holds a job.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

SEND_BACKS = 3  # a job is sent back at most this many times
CHECKER_MODEL = "claude-sonnet-5-5"
PREFIX = "(From ai, your finish bar:"

_NEG = r"(?:don'?t|dont|do\s+not|never|no\s+need\s+to)"
_COME = r"(?:come|get\s+back|report|return|reply|ping|message|show\s+me|bother\s+me)"
BAR_RE = re.compile(
    rf"{_NEG}\s+{_COME}\b[^.?!\n]{{0,40}}?\b(?:until|till|til|unless|before)\b"  # dont come back until / to me unless
    rf"|\bunless\b[^\n]{{3,240}}?{_NEG}\s+(?:come|report|return|ping|show|bother)\b"  # unless X .. dont come to me
    r"|\b(?:only|just)\s+(?:come\s+back|come\s+to\s+me|return|report\s+back|get\s+back(?:\s+to\s+me)?)\s+(?:once|when|after|if)\b"
    r"|\b(?:come\s+back|return|report\s+back|get\s+back\s+to\s+me)\s+only\s+(?:once|when|after|if)\b"
    rf"|{_NEG}\s+stop\s+(?:working\s+)?(?:until|till|unless)\b"
    r"|\bkeep\s+(?:going|working|at\s+it)\s+(?:until|till)\b",
    re.I)

CHECKER = """You decide whether an AI coding agent may end its turn. Its user set a finish bar: the agent must not come
back to him until the bar is met. You get the BAR (his words), his LATEST REQUEST, and the agent's FINAL REPORT.
Judge from the report's own words only:
- applies: does the bar govern the work this report is about? false when the report is about something else.
- met: does the report say the bar is fully met? false when it admits anything the bar covers is still different,
  unchecked, untested, approximate ("close", "nearly", "not identical", "not pixel perfect yet", "known differences",
  "not checked"), or left for later.
- blocked: does it say plainly it cannot go further without him (a decision only he can make, his device, something
  he must do) or that the bar can't be met, and why? Merely offering to continue is not blocked.
Reply with JSON only: {"applies": true|false, "met": true|false, "blocked": true|false, "gaps": ["short gap", ...]}
(at most 5 gaps, from the report)."""

NOTE = ("(From ai, your finish bar: {name} said «{bar}». Your report says it isn't met yet:\n{gaps}\n"
        "Don't end your turn yet: keep working until the bar is met, checking each point yourself. End early only if you truly can't go further without him, and then say "
        "exactly what you need from him. (Sent back {n} of {most}.))")


def file(runs: Path) -> Path:
    return runs / "finish-bars.json"


def _runs(runs: Path | None) -> Path:
    import os
    return runs or Path(os.environ.get("AI_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")


def detect(text: str) -> str | None:
    """His words that set a bar, or None. The sentence around the match (his whole message when it's short)."""
    t = " ".join(str(text or "").split())
    m = BAR_RE.search(t)
    if not m:
        return None
    if len(t) <= 400:
        return t
    a = max(0, max(t.rfind(".", 0, m.start()), t.rfind("?", 0, m.start()), t.rfind("!", 0, m.start())) + 1)
    b = min(len(t), m.end() + 200)
    return t[a:b].strip()[:400]


def bar_of(chat: str, runs: Path | None = None) -> dict | None:
    if not chat:
        return None
    try:
        return (json.loads(file(_runs(runs)).read_text()).get(chat)) or None
    except (OSError, ValueError):
        return None


def note(chat: str, text: str, runs: Path | None = None) -> dict | None:
    """One of his messages: when it sets a bar, the chat keeps it (a newer bar replaces an older one)."""
    try:  # ai's own notes added to his message (the phone note) aren't his bar
        import chats
        text = chats.PHONE_NOTE.sub("", "\n\n" + str(text or "")).strip()
    except Exception:  # noqa: BLE001
        pass
    bar = detect(text)
    if not chat or not bar:
        return None
    import safefile
    rec = {"text": bar, "at": time.time()}
    safefile.update_json(file(_runs(runs)), lambda d: d.__setitem__(chat, rec))
    return rec


def clear(chat: str, runs: Path | None = None, why: str = "") -> bool:
    if not chat or not bar_of(chat, runs):
        return False
    import safefile
    def drop(d):  # (update_json writes back whatever fn returns: d.pop's value would replace the file)
        d.pop(chat, None)
    safefile.update_json(file(_runs(runs)), drop)
    return True


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


async def _ask_claude(prompt: str) -> str:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query
    options = ClaudeAgentOptions(model=CHECKER_MODEL, tools=[], allowed_tools=[], system_prompt=CHECKER,
                                 setting_sources=[], max_turns=1, max_budget_usd=0.5)
    text = ""
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            text += "".join(b.text for b in message.content if isinstance(b, TextBlock))
        elif isinstance(message, ResultMessage):
            text = message.result or text
    return text


async def judge(bar: str, request: str, report: str, ask=None) -> dict:
    """{"applies", "met", "blocked", "gaps"} or {"error": ...}. Never raises."""
    import asyncio
    prompt = (f"BAR: {bar}\n\nLATEST REQUEST: {' '.join(str(request or '').split())[:2000] or '(none)'}\n\n"
              f"FINAL REPORT:\n{str(report or '')[-12000:]}")
    try:
        text = await asyncio.wait_for((ask or _ask_claude)(prompt), timeout=180)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    d = _json(text)
    if not d or "met" not in d:
        return {"error": "no verdict"}
    gaps = [" ".join(str(g).split())[:200] for g in (d.get("gaps") or []) if str(g).strip()][:5]
    return {"applies": d.get("applies") is not False, "met": bool(d.get("met")), "blocked": bool(d.get("blocked")),
            "gaps": gaps}


def send_back_note(bar: str, gaps: list[str], n: int, name: str = "Rohit") -> str:
    lines = "\n".join(f"- {g}" for g in gaps) or "- (it says the bar isn't met)"
    return NOTE.format(name=name, bar=bar.replace("(", "").replace(")", ""), gaps=lines, n=n, most=SEND_BACKS)


async def at_end(chat: str, request: str, report: str, tries: int, runs: Path | None = None, ask=None,
                 name: str = "Rohit") -> dict:
    """The job is about to end. {"action": "end"|"send_back"|"met"|"short"|"blocked", "note": the send-back text,
    "line": what the chat's log says, "verdict": ...}. "end" when there's no bar or it doesn't apply or can't be
    checked (the job ends as before)."""
    bar = bar_of(chat, runs)
    if not bar or not str(report or "").strip():
        return {"action": "end"}
    v = await judge(bar["text"], request, report, ask)
    if v.get("error"):
        return {"action": "end", "verdict": v, "line": f"🎯 couldn't check your finish bar ({v['error'][:80]})"}
    if not v["applies"]:
        return {"action": "end", "verdict": v}
    if v["met"]:
        clear(chat, runs, "met")
        return {"action": "met", "verdict": v, "line": "🎯 your finish bar is met, by its own report: bar cleared"}
    if v["blocked"]:
        return {"action": "blocked", "verdict": v,
                "line": "🎯 it stopped short of your finish bar: it says it needs you or can't go further"}
    if tries >= SEND_BACKS:
        return {"action": "short", "verdict": v,
                "line": f"🎯 still short of your finish bar after {SEND_BACKS} send-backs: over to you"}
    return {"action": "send_back", "verdict": v, "note": send_back_note(bar["text"], v["gaps"], tries + 1, name),
            "line": f"🎯 it was about to come back short of your finish bar: sent it back to keep going "
                    f"({tries + 1} of {SEND_BACKS})"}


def shown(text: str) -> str | None:
    """The chat's note for a send-back turn (never his words), or None when it isn't one."""
    t = str(text or "").lstrip()
    if not t.startswith(PREFIX):
        return None
    m = re.search(r"\(Sent back (\d+) of (\d+)\.\)", t)
    gaps = [g[2:].strip() for g in t.splitlines() if g.startswith("- ")][:3]
    return ("🎯 ai sent it back: your finish bar isn't met yet" + (f" ({m.group(1)} of {m.group(2)})" if m else "")
            + (": " + "; ".join(gaps) if gaps else ""))
