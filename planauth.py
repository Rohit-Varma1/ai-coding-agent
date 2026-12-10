"""Is Claude Code on this Mac signed in to your Claude subscription? (For chats set to run on the plan.)

Asked the supported way, `claude auth status --json`, with the copy of Claude Code the Agent SDK runs and without any
API key or Claude settings in its environment, as a plan run has it. Only a claude.ai login counts: Claude Code can
also be signed in to an Anthropic Console profile (~/.config/anthropic), which bills the API organisation, the same
credits as the API key (found 2026-10-30: this Mac's terminal Claude Code was signed in that way)."""

import glob
import json
import os
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Claude Code settings the Claude desktop app puts in the shells it opens, not named CLAUDE_*. Left in, a plan run
# started from there took 42 s instead of 3 for a one-word reply (USE_STAGING_OAUTH / USE_LOCAL_OAUTH, measured).
LEAKED_SETTINGS = {"USE_STAGING_OAUTH", "USE_LOCAL_OAUTH", "API_TIMEOUT_MS", "DISABLE_MICROCOMPACT", "BAGGAGE"}
_CACHE = {"at": 0.0, "answer": None}


def clean_env(environ=None) -> dict:
    return {k: v for k, v in (environ or os.environ).items()
            if not k.startswith(("ANTHROPIC_", "CLAUDE")) and k not in LEAKED_SETTINGS}


def claude_cli() -> str:
    found = glob.glob(str(HERE / ".venv" / "lib" / "python*" / "site-packages" / "claude_agent_sdk" / "_bundled" / "claude"))
    return found[0] if found else "claude"


def project_key(folder) -> str | None:
    """A project's own Claude settings can name an API key (env ANTHROPIC_API_KEY, an apiKeyHelper); a run there would
    pay with it whatever the sign-in. Returns which file does, or None."""
    for name in ("settings.json", "settings.local.json"):
        f = Path(folder) / ".claude" / name
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        env = data.get("env")
        if data.get("apiKeyHelper") or (isinstance(env, dict) and any(k.startswith("ANTHROPIC_") for k in env)):
            return f".claude/{name}"
    return None


def signed_in(max_age: float = 0, folder=None) -> tuple[bool, str]:
    """(ok, what it is signed in with). max_age: reuse a yes this many seconds old (a no is always asked again, so a
    fresh sign-in counts at once). folder: the project, asked from there with its settings checked too."""
    if folder:
        named = project_key(folder)
        if named:
            return False, f"this project's {named} names an API key, which a run there would use"
    if max_age and _CACHE["answer"] and time.time() - _CACHE["at"] < max_age:
        return _CACHE["answer"]
    try:
        done = subprocess.run([claude_cli(), "auth", "status", "--json"], capture_output=True, text=True, timeout=20,
                              env=clean_env(), stdin=subprocess.DEVNULL, cwd=str(folder) if folder else None)
        state = json.loads(done.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return False, f"couldn't ask Claude Code ({type(exc).__name__})"
    method = state.get("authMethod") or "none"
    if not state.get("loggedIn"):
        return False, "not signed in"
    if method != "claude.ai" or not state.get("subscriptionType"):
        what = {"oauth_token": "an Anthropic Console profile, billed like your API key", "api_key": "an API key"}
        return False, "signed in with " + what.get(method, method)
    if state.get("apiKeySource"):  # a key in the environment or settings would be used instead
        return False, f"an API key ({state['apiKeySource']}) would be used"
    answer = (True, f"{state.get('subscriptionType')} plan, {state.get('email') or ''}".strip(", "))
    _CACHE.update(at=time.time(), answer=answer)
    return answer


def refusal(said: str) -> str:
    return (f"This chat is set to run on your Claude plan, but Claude Code on this Mac isn't signed in to your Claude "
            f"subscription ({said}). Run `claude auth login --claudeai` once in a terminal, or switch this chat to "
            f"credits (/credits). Nothing was spent.")
