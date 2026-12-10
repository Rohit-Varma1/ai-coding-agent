"""Explain for Rohit's study sites (Rohit, 2026-12-06: select a passage on a study page, Claude explains it there).

A study page (https://rohit-*.pages.dev) sends the passage he selected with its page context; the system prompt and
messages are built by the page (shared/app.js "Explain" in StudySites), so this and the site's own /api/explain (on
API credits) answer the same way. Here Claude answers on his **plan**: Claude Code's sign-in on this Mac, through the
Agent SDK, with no tools and no project settings. remote.py routes POST /explain here after checking the remote
token and the page's origin, and streams what this prints.

Run as its own process (remote.py starts it with planauth.clean_env(), so no API key or desktop-app setting can turn
a plan run into a credits run): reads the request JSON on stdin and prints server-sent events on stdout:
    data: {"t": "text"}            for each piece of the answer as it streams
    data: {"done": true, "model": "...", "via": "your plan (Mac)"}
    data: {"error": "..."}
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

MODEL = "claude-opus-5-5"
# The page's Thinking choice (Quick / Balanced / Deep / Deepest; Rohit, 2026-12-07). Anything else is Balanced
# (medium), the default ("keep default to medium").
EFFORTS = ("low", "medium", "high", "max")
MAX_BODY = 200_000
WORKDIR = Path.home() / ".config" / "claude-agent" / "explain"  # beside ai's other state (remote.STATE)
# Exactly Rohit's study sites (StudySites/shared/sites.json) and their local dev server on port 8788. Not a pattern:
# anyone can create a rohit-<anything>.pages.dev project (review, 2026-12-06), and any local dev page could match a
# localhost pattern. A new study site is added here when it starts using Explain.
SITES = ("javascript", "typescript", "nodejs", "angular", "react", "databases", "htmlcss", "systemdesign", "nextjs",
         "deviceapis", "techlead", "aidev", "playwright", "java", "aieng", "cloud", "llm")
ORIGINS = frozenset([f"https://rohit-{s}.pages.dev" for s in SITES] + ["http://localhost:8788", "http://127.0.0.1:8788"])


def allowed_origin(origin: str | None) -> bool:
    """Only Rohit's study sites (and their local dev server) may call /explain from a browser."""
    return origin in ORIGINS


def prompt_from(body: dict) -> tuple[str, str]:
    """The request's system prompt, and its conversation as one prompt (the SDK takes a single user turn)."""
    system = body.get("system")
    messages = body.get("messages")
    if not isinstance(system, str) or not isinstance(messages, list) or not messages:
        raise ValueError("bad request")
    parts = []
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant") or not isinstance(m.get("content"), str):
            raise ValueError("bad request")
        if i == 0:
            parts.append(m["content"])
        elif m["role"] == "assistant":
            parts.append(f"<your_earlier_answer>\n{m['content']}\n</your_earlier_answer>")
        else:
            parts.append(f"<follow_up>\n{m['content']}\n</follow_up>")
    if len(parts) > 1:
        parts.append("Answer the last follow-up, building on your earlier answers.")
    prompt = "\n\n".join(parts)
    if len(prompt) + len(system) > MAX_BODY:
        raise ValueError("request too large")
    return system, prompt


def effort_from(body: dict) -> str:
    """The reader's Thinking choice, only from the fixed list."""
    effort = body.get("effort")
    return effort if effort in EFFORTS else "medium"


def emit(obj: dict) -> None:
    sys.stdout.write(f"data: {json.dumps(obj)}\n\n")
    sys.stdout.flush()


async def answer(system: str, prompt: str, effort: str = "medium") -> None:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, StreamEvent, TextBlock, query

    options = ClaudeAgentOptions(
        system_prompt=system,
        model=MODEL,
        effort=effort,  # the reader's Thinking choice (Balanced = medium by default)
        tools=[],  # no tools: it only reads what the page sent
        max_turns=1,
        setting_sources=[],  # no project or user settings (no CLAUDE.md, hooks or MCP servers)
        include_partial_messages=True,
        env={"ENABLE_CLAUDEAI_MCP_SERVERS": "false"},
        cwd=str(WORKDIR),  # its own folder: Claude Code's transcripts of these runs land under one project, not "/"
    )
    from claude_agent_sdk import SystemMessage

    streamed = False
    model = MODEL
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, SystemMessage) and message.subtype == "init":
            # Plan only: if Claude Code would use an API key or a Console profile, stop before any reply (agent.py
            # checks the same on every plan run).
            source = str((message.data or {}).get("apiKeySource") or "none")
            if source != "none":
                emit({"error": f"Claude Code on the Mac would bill an API key ({source}), not your plan: stopped before any reply"})
                return
            continue
        if isinstance(message, StreamEvent):
            ev = message.event or {}
            delta = ev.get("delta") or {}
            if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
                streamed = True
                emit({"t": delta["text"]})
        elif isinstance(message, AssistantMessage):
            model = getattr(message, "model", None) or model
            if getattr(message, "error", None):  # rate_limit, authentication_failed, billing_error…: never shown as an answer
                emit({"error": f"Claude on the Mac couldn't answer ({message.error})"})
                return
            if not streamed:  # no partial events (older CLI): send the whole text at once
                text = "".join(b.text for b in message.content if isinstance(b, TextBlock))
                if text:
                    emit({"t": text})
        elif isinstance(message, ResultMessage):
            if message.is_error:
                emit({"error": (message.result or "Claude couldn't answer").strip()[:400]})
                return
    emit({"done": True, "model": model, "via": "your plan (Mac)", "effort": effort})  # only reached after the plan checks above


def main() -> int:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    import planauth  # the same check as every plan run: signed in to claude.ai with a subscription, no API key

    ok, said = planauth.signed_in(max_age=300)
    if not ok:
        emit({"error": f"Claude Code on the Mac isn't on your plan ({said}); nothing was spent"})
        return 1
    try:
        body = json.loads(sys.stdin.read(MAX_BODY + 1) or "{}")
        body = body if isinstance(body, dict) else {}
        system, prompt = prompt_from(body)
    except ValueError as e:
        emit({"error": str(e)})
        return 1
    try:
        asyncio.run(answer(system, prompt, effort_from(body)))
    except Exception as e:  # the plan's limit, a lost sign-in, the CLI failing: say what happened
        emit({"error": f"{type(e).__name__}: {str(e)[:300]}"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
