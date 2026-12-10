"""Gemini as ai's third engine (Rohit, 2026-11-20: "neon... hydrogen..carbon... GEMI"): Google's Gemini 4 models,
run by the Antigravity CLI (`agy`, ~/.local/bin/agy) on his Google AI Pro plan, the sign-in his Antigravity app uses.

codex_agent.py drives ChatGPT through `codex app-server`. This file gives it the same face for Gemini: AgyServer talks
the Agent Client Protocol to `agy acp` (JSON-RPC over stdio, the protocol editors use) and translates both ways, so the
whole ChatGPT runner (its checks on every command and edit, phone turns, hands-off, undo snapshots, cards, the finish
bar, report checks, the chat's record) runs a Gemini chat unchanged:

- ai's requests (thread/start, turn/start, turn/interrupt…) become ACP's (session/new, session/prompt, session/cancel);
- ACP's updates (message chunks, tool calls, plans, usage) become Codex's notifications (item/started, item/completed,
  turn/completed, thread/tokenUsage/updated);
- ACP's permission question before each command and edit (the session runs in agy's "default" mode, which asks for
  both) goes to the runner as Codex's approval request, so blocks.py and the rest decide;
- ai's own tools (ask_rohit, answer_message, message_other_chat, the history and Google tools) reach Gemini as an MCP
  server: agy starts `agy_server.py --mcp <socket>`, which hands each call back to the runner over a Unix socket.

What ACP can't do: steer a turn under way (a message sent while it works is held and given to it as soon as its current
turn ends, before ai sees the turn end), fork a conversation at an edited message (it carries on the chat instead), and
report rate limits (the plan's limits aren't shown).
"""

from __future__ import annotations

import asyncio
import base64
import difflib
import json
import os
import re
import shutil
import signal
import sys
import time
import uuid
from pathlib import Path

AGY = Path.home() / ".local" / "bin" / "agy"
STATE = Path.home() / ".config" / "claude-agent"
ACCOUNT_FILE = STATE / "runs" / "agy-account.json"  # the sign-in as last checked (status)
# ai's own agy profile (~/.gemini/ai-agy), apart from his: its settings make agy ask ai before every command and every
# file write. agy's default lets its own Flash Lite safety model wave through any command it finds "routine": in the
# first real test it ran `adb -s emulator-5554 reboot` without asking, which ai's rules block (2026-11-20). "strict"
# plus "ask" rules: every one comes to ai (checked with echo, adb reboot, ls and a file write).
APP_DIR = "ai-agy"
APP_SETTINGS = {"toolPermission": "strict",
                "permissions": {"ask": ["command(*)", "write_file(*)", "write_file(/)"]}}
SERVER = "ai"  # the MCP server's name: Gemini sees ai's tools as mcp_ai_<tool>
TOOL_PREFIX = f"mcp_{SERVER}_"
CONTEXT = 1_048_576  # what agy reports for Gemini 4 (usage_update size), until it says otherwise
MODELS = {  # ai's model ids (agy's own, without the effort) and the names the pickers show
    "gemini-4-neon": "Gemini 4 Neon", "gemini-4-hydrogen": "Gemini 4 Hydrogen", "gemini-4-argon": "Gemini 4 Argon",
    "gemini-3.8-flash": "Gemini 3.8 Flash",
}
EFFORTS = {"gemini-4-neon": ("low", "medium", "high", "xhigh"), "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
           "gemini-4-argon": ("low", "medium", "high"), "gemini-3.8-flash": ("low", "medium", "high")}
RECOMMENDED = {"gemini-4-neon": "high", "gemini-4-hydrogen": "high", "gemini-4-argon": "medium",
               "gemini-3.8-flash": "medium"}  # agy's own default for each (its first listed level)
# Google's API prices, $ per million tokens: input, cached input, output (thinking included), read from
# aistudio.google.com/docs/pricing on 2026-11-20. His plan charges nothing per job: this is the "≈ $ of plan use" the
# Usage tab and the chat show, as for Claude and ChatGPT. (Argon doubles on 2026-12-01, Flash on 2027-01-01.)
PRICES = {"gemini-4-neon": [(0, 3.00, 0.15, 15.00)],
          "gemini-4-hydrogen": [(0, 1.50, 0.075, 7.50)],
          "gemini-4-argon": [(0, 2.00, 0.10, 10.00), (1796083200, 4.00, 0.20, 20.00)],
          "gemini-4-carbon": [(0, 2.00, 0.10, 10.00), (1796083200, 4.00, 0.20, 20.00)],
          "gemini-3.8-flash": [(0, 0.75, 0.075, 3.75), (1798761600, 1.50, 0.15, 7.50)]}


def cost_of(model: str, usage: dict, when: float | None = None) -> float | None:
    """≈ $ of one prompt's tokens (agy's usage: inputTokens uncached, cachedReadTokens, outputTokens with thinking)."""
    steps = PRICES.get(model)
    if not steps:
        return None
    when = when or time.time()
    _, inp, cached, out = [st for st in steps if st[0] <= when][-1]
    return (int(usage.get("inputTokens") or 0) * inp + int(usage.get("cachedReadTokens") or 0) * cached
            + int(usage.get("outputTokens") or 0) * out) / 1_000_000


# agy's tools as the chat's record names them (the window draws Read, Grep… as it does for Claude)
TOOL_NAMES = {"view_file": "Read", "read_file": "Read", "list_dir": "LS", "grep_search": "Grep", "find_by_name": "Glob",
              "search_web": "WebSearch", "read_url_content": "WebFetch", "command_status": "BashOutput",
              "send_command_input": "BashInput"}


# Told to Gemini with ai's rules: agy has its own question tool, which his window and phone can't answer as a card (in
# the first real test it asked with that one: a plain list in the chat, 2026-11-20). Any call to it still becomes ai's
# card (AgyServer._agy_ask), this keeps it from being the first choice.
READ_ONLY_RULE = ("This run is READ ONLY: don't create, change or delete any file, don't commit, and don't touch the "
                  "phone or run builds. Only read, search and run commands that just read. ai refuses anything else.")
RULE = ("ai's tools reach you as mcp_ai_<name> (mcp_ai_ask_rohit, mcp_ai_answer_rohit, mcp_ai_message_other_chat…). To "
        "ask Rohit anything, call mcp_ai_ask_rohit: it becomes the card he taps in ai's window and on his phone. Never "
        "use your built-in ask_question tool, and don't end with a question you didn't ask with mcp_ai_ask_rohit.")


def ask_args(args: dict) -> dict:
    """agy's own ask_question call as ai's ask_rohit (2 or 3 answers: label, then what it means)."""
    q = ((args.get("questions") or [{}])[0]) if isinstance(args.get("questions"), list) else args
    options = []
    for o in (q.get("options") or [])[:3]:
        text = str(o.get("label") if isinstance(o, dict) else o).strip()
        text = text.removeprefix("(Recommended)").strip()
        label, _, desc = text.partition(" — ")
        if not desc:
            label, _, desc = text.partition(" - ")
        options.append({"label": label.strip()[:60] or text[:60], "description": (desc or label).strip()})
    while len(options) < 2:
        options.append({"label": "Something else…", "description": "Type what you want instead."})
    return {"question": str(q.get("question") or "").strip(), "options": options}


# agy's tools ai lets through without a question to the runner: they only read or look (the review, 2026-11-20: with
# ai's strict profile every tool asks, so this list is the only gate for anything that isn't a command or an edit).
# Everything else that isn't a command, an edit or ai's own tool is refused: run_workflow (its own python3 process),
# send_command_input and manage_task's send_input (typing into a running process: blocks.interactive_reason's job),
# subagents, the browser, notebooks, schedules, images, other MCP servers.
READ_TOOLS = {"view_file", "read_file", "list_dir", "grep_search", "find_by_name", "view_code_item", "view_file_outline",
              "search_web", "read_url_content", "command_status", "list_resources", "read_resource", "notify_user",
              "task_boundary", "codebase_search", "search_in_file"}
REFUSED = ("ai doesn't let Gemini use its {name} tool here (it isn't a plain command or file edit ai can check). "
           "Use run_command for commands, the file tools for edits, or ai's own mcp_ai_ tools.")
READ_ONLY_NO = ("Not done: this run is read only (no file changes, nothing that writes, no phone or builds). Only "
                "commands that just read files or git run.")


def manage_ok(args: dict) -> bool:
    """manage_task checking on or stopping its own background command, never typing input into one."""
    words = " ".join(f"{k} {v}" for k, v in (args or {}).items() if isinstance(v, (str, int, float))).lower()
    return "input" not in words


# agy hands an API error back as Gemini's own message ("⚠ INVALID_ARGUMENT (code 400): Unable to process input: the
# file or media data is empty, corrupted, or malformed."): ai showed it as the answer, asked it for a case table and
# called the chat done (2026-11-21). It is a failed turn.
API_ERROR_RE = re.compile(r"^\W{0,3}[A-Z][A-Z_]{3,}\s*\(code\s*\d{3}\)\s*:", re.S)
# agy hands a plan limit back the same way, without a code (2026-11-25, «Dock backgrounds»: "⚠ Individual quota reached.
# Please upgrade your subscription to increase your limits. Resets in 2h31m40s." came three times as Gemini's answer, ai
# reminded it to answer him and called the job done, so nothing waited for the reset or handed the work on). A short
# message that starts with the warning sign and names a quota or exhausted resource is a failed turn too, so it reaches
# limitwait as Gemini's plan limit (codex_agent.limit_kind reads "quota" as one).
QUOTA_ERROR_RE = re.compile(r"^\W{0,3}⚠|^\s*(?:individual|daily|weekly|model)?\s*quota\s+(?:reached|exceeded|exhausted)", re.I)
QUOTA_WORDS_RE = re.compile(r"quota\s+(?:reached|exceeded|exhausted)|resource.?exhausted|upgrade your subscription to increase your limits", re.I)
# ...and words only agy's own message has (a Gemini answer about a Firestore quota, the review 2026-11-25, has none)
QUOTA_OWN_RE = re.compile(r"\bresets?\s+in\s+\d|upgrade your subscription|individual quota|RESOURCE_EXHAUSTED", re.I)


def quota_error(text: str) -> bool:
    """agy's plan-limit message, sent as if Gemini said it ("⚠ Individual quota reached ... Resets in 2h31m40s.")."""
    t = (text or "").strip()
    return len(t) <= 600 and bool(QUOTA_ERROR_RE.search(t)) and bool(QUOTA_WORDS_RE.search(t)) and bool(QUOTA_OWN_RE.search(t))


MEDIA_ERROR_RE = re.compile(r"file or media data|media data is|image (is )?(empty|corrupt|invalid)|unable to process input", re.I)


def api_error_words(raw: str) -> str:
    raw = " ".join(raw.lstrip("⚠ ").split())[:300]
    if quota_error(raw) or QUOTA_WORDS_RE.search(raw):
        return f"Gemini's plan limit: {raw}"
    if MEDIA_ERROR_RE.search(raw):
        return ("Gemini's servers rejected this conversation: a picture in it is broken or empty, so every turn fails "
                f"({raw}). ai starts this chat's next message in a fresh Gemini conversation that carries this one over.")
    return f"Gemini's servers returned an error: {raw}"


class AgyError(Exception):
    pass


LEVELS = ("low", "medium", "high", "xhigh")


def catalog() -> tuple[dict, dict]:
    """(names, efforts) of the Gemini models his plan offers, from agy's own list as last checked (status), so a new
    one (Carbon on Ultra, a newer Flash) shows in the pickers by itself; MODELS/EFFORTS until agy has been asked.
    Orchestrators (agy's multi-agent modes) are left out: ai runs one agent."""
    try:
        d = json.loads(ACCOUNT_FILE.read_text())
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}  # whatever is in the file, never a crash: every ai process starts here
    saved = d.get("names") if isinstance(d.get("names"), dict) else {}
    names, efforts = {}, {}
    for slug in d.get("models") if isinstance(d.get("models"), list) else []:
        if not isinstance(slug, str) or "orchestrator" in slug:
            continue
        base, _, level = slug.rpartition("-")
        if level not in LEVELS or not base.startswith("gemini-"):
            continue
        shown = str(saved.get(slug) or "").split(" (")[0].strip()
        names.setdefault(base, shown or MODELS.get(base) or base)
        efforts.setdefault(base, set()).add(level)
    if not names:
        return dict(MODELS), {k: tuple(v) for k, v in EFFORTS.items()}
    # ai's order for the models it knows (MODELS); one it doesn't goes right after the model agy lists before it, so
    # Carbon (agy: Neon, Carbon, Argon…) sits by Neon instead of after Flash
    known, order, prev = list(MODELS), {}, -1
    for pos, base in enumerate(names):  # agy's order
        if base in MODELS:
            prev = known.index(base)
            order[base] = (prev, 0, 0)
        else:
            order[base] = (prev, 1, pos)
    names = dict(sorted(names.items(), key=lambda kv: order[kv[0]]))
    return names, {k: tuple(lv for lv in LEVELS if lv in efforts[k]) for k in names}


# Rohit, 2026-11-23: "why is gemini carbon not present in model list... just today it got included.. is it hardcoded?"
# It wasn't, but ai only asked agy again when a Gemini chat started, and the server read the answer once at start.
# Google turns a model on for his plan when it likes (Carbon reached his account between 16:43 and 16:45 that day),
# and `agy models` is one quick call: the server looks every 10 minutes (remote.serve) and asks agy once the saved list
# is 50 minutes old, so a new model is in the pickers within the hour (the reviews: an hourly look at an hour's age
# could leave it two hours behind), with no restart.
CATALOG_MAX_AGE = 50 * 60


def refresh_catalog(max_age: float = CATALOG_MAX_AGE) -> list[str]:
    """Ask agy again which Gemini models his plan offers once the saved list is older than max_age (status), then
    put the saved list in this process's pickers (chats.apply_gemini_catalog), also when a job's own check saved it.
    The ids new to the pickers."""
    status(max_age=max_age)
    import chats
    return chats.apply_gemini_catalog()


def binary() -> str:
    return str(AGY) if AGY.exists() else (shutil.which("agy") or str(AGY))


def ensure_profile() -> None:
    """ai's agy profile with its settings (written each start, so a change in agy's own UI can't loosen them)."""
    folder = Path.home() / ".gemini" / APP_DIR
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "settings.json"
    try:
        current = json.loads(f.read_text())
    except (OSError, ValueError):
        current = {}
    want = {**current, **APP_SETTINGS}
    if current != want:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(want, fh, indent=2)


def env() -> dict:
    e = dict(os.environ)
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH"):  # his plan's sign-in only, never a key
        e.pop(k, None)
    return e


def effort_of(model: str, effort: str | None) -> str | None:
    """agy's thinking level for an effort ai offers (max and ultra are Claude's and ChatGPT's: the highest it has)."""
    levels = catalog()[1].get(model) or EFFORTS.get(model) or ("low", "medium", "high")
    if not effort:
        return None
    if effort in levels:
        return effort
    return levels[-1] if effort in ("xhigh", "max", "ultra") else None


def _diff(old: str | None, new: str, path: str) -> str:
    """A change as Codex gives it: a new file's plain content, else a unified diff (codex_agent.diff_sides reads it)."""
    if old is None:
        return new
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), path, path))


def _changes(tool: dict) -> list[dict]:
    """An edit's files from agy's tool call: its diff blocks when it sent them, else what its arguments say."""
    out = []
    for c in tool.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "diff" and c.get("path"):
            old = c.get("oldText")
            out.append({"path": c["path"], "kind": {"type": "add" if old is None else "update"},
                        "diff": _diff(old, c.get("newText") or "", c["path"])})
    if out:
        return out
    args = tool.get("rawInput") or tool.get("args") or {}
    path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or ""
    for loc in tool.get("locations") or []:
        path = path or loc.get("path") or ""
    if not path:
        return []
    if "Content" in args or "CodeContent" in args:
        body = args.get("Content", args.get("CodeContent")) or ""
        existed = Path(path).is_file()
        try:
            before = Path(path).read_text(errors="replace") if existed else None
        except OSError:  # (a directory, no permission: never the end of the job)
            before = ""
        return [{"path": path, "kind": {"type": "update" if existed else "add"}, "diff": _diff(before, body, path)}]
    if tool.get("kind") in ("move", "delete"):  # a rename's new name is checked like its old one (codex_agent)
        dest = next((str(v) for k, v in args.items() if k != "toolSummary" and isinstance(v, str) and v.startswith("/")
                     and str(v) != path), "")
        return [{"path": path, "kind": {"type": "delete" if tool.get("kind") == "delete" else "update",
                                        **({"move_path": dest} if dest else {})}, "diff": ""}]
    old = args.get("TargetContent") or args.get("OldString") or ""
    new = args.get("ReplacementContent") or args.get("NewString") or ""
    if not (old or new) and isinstance(args.get("ReplacementChunks"), list):
        old = "\n".join(str(ch.get("TargetContent") or "") for ch in args["ReplacementChunks"])
        new = "\n".join(str(ch.get("ReplacementContent") or "") for ch in args["ReplacementChunks"])
    return [{"path": path, "kind": {"type": "update"}, "diff": _diff(old, new, path)}]


def _command(tool: dict) -> str:
    args = tool.get("rawInput") or tool.get("args") or {}
    # never the step's title: ai checks the command that runs, or refuses one it can't see (the review, 2026-11-20)
    return str(args.get("CommandLine") or args.get("command") or args.get("Command") or "")


def _output(tool: dict) -> tuple[str, int | None]:
    raw = tool.get("rawOutput") if isinstance(tool.get("rawOutput"), dict) else {}
    text = raw.get("output")
    if text is None:
        text = "\n".join(str((c.get("content") or {}).get("text") or "") for c in tool.get("content") or []
                         if isinstance(c, dict) and c.get("type") == "content")
    text = str(text or "")
    if "Command output:\n" in text:  # agy's header (times, "Command exited with code 0.") before the output
        text = text.split("Command output:\n", 1)[1]
    code = raw.get("exit_code")
    return text.replace("\r\n", "\n"), (int(code) if isinstance(code, (int, float)) else None)


# agy cancels its whole step when ai refuses one tool call, and a tool call it had queued beside it (two commands
# asked at once) is reported "failed", with no output, though it never asked and never ran. Seen twice: Rohit's
# GlassyNotes chat (2026-12-02: chmod ... && deploy-pages.sh refused, ./gradlew ... beside it) and GestureControl
# (2026-11-27: a refused accessibility change, adb wait-for-device beside it); agy's own log has each refusal followed
# by its CancelCascadeInvocation within a millisecond, and the build never ran. ai stopped both runs as "ran a step
# without asking". Traced for real (2026-12-02): the cancelled step's only message is a tool_call already "failed",
# rawOutput {"output": ""}, empty content; every step that runs, asked or not, is first announced "in_progress". So
# only a step whose very first message is that empty failure, within moments of a refusal this turn, is excused
# (_tool_update passes first); anything announced before, with any output or exit code, or "completed" still stops
# the run (the review: agy's header without an exit code, an error under another key, a step killed mid-run).
CANCEL_WINDOW = 10.0
CANCELLED_WITH = ("Not run: Gemini's agy cancelled this step together with the step ai refused just before it. "
                  "Ask for it again on its own if it's still needed.")


def cancelled_with_refusal(status: str | None, update: dict, refused_at: float, now: float | None = None) -> bool:
    """A step agy dropped when ai refused the one beside it: failed at once, nothing run (see CANCEL_WINDOW)."""
    if status != "failed" or not refused_at:
        return False
    if (now if now is not None else time.monotonic()) - refused_at > CANCEL_WINDOW:
        return False
    raw = update.get("rawOutput")
    if raw is not None and (not isinstance(raw, dict) or any(v not in ("", None) for v in raw.values())):
        return False  # the raw message, never _output's (which drops agy's header and reads only "output")
    for c in update.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "diff":
            continue  # an edit's proposed change, not anything it did
        inner = c.get("content") if isinstance(c, dict) else None
        if not isinstance(inner, dict) or inner.get("type") != "text" or str(inner.get("text") or "").strip():
            return False
    return True


def _status_word(status: str | None, declined: bool) -> str:
    if declined:
        return "declined"
    return {"completed": "completed", "failed": "failed"}.get(status or "", "completed")


class AgyServer:
    """`agy acp` with codex_agent.AppServer's face: request(), notify(), events, close()."""

    def __init__(self, folder: Path, handler, peek=None, err_file: Path | None = None):
        self.folder, self.handler, self.peek, self.err_file = folder, handler, peek, err_file
        self.events: asyncio.Queue = asyncio.Queue()
        self.pending: dict = {}
        self.next_id = 0
        self.proc = None
        self.sid: str | None = None
        self.turn: str | None = None
        self.prompting: asyncio.Task | None = None
        self.steers: list[list] = []  # messages sent while it worked: the next prompt as soon as this one ends
        self.cancelled = False
        self.msg: dict | None = None  # the reply being written: {"id", "text"}
        self.items: dict = {}  # toolCallId -> what was announced (type, started, declined)
        self.model: str | None = None
        self.effort: str | None = None
        self.tools: list[dict] = []
        self.sock_path: str | None = None
        self.sock_server = None
        self.window = CONTEXT
        self.tier = ""
        self.total = 0  # tokens so far (each report is new: codex_agent.fresh_usage dedups on it)
        self.reader = None
        self.read_only = False
        self.leftover: list[list] = []  # his messages from a turn that was stopped: given with the next one
        self.violation = ""  # agy ran a command or an edit without asking ai: the turn is stopped
        self.refused_at = 0.0  # when ai last refused a step this turn (agy then cancels the steps queued with it)
        self.spec_file: Path | None = None

    # ----- the process -----

    async def start(self) -> None:
        err = asyncio.subprocess.DEVNULL
        if self.err_file:
            try:
                err = open(self.err_file, "ab")
            except OSError:
                pass
        ensure_profile()
        self.proc = await asyncio.create_subprocess_exec(
            binary(), "acp", "--app-data-dir", APP_DIR, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=err,
            cwd=str(self.folder), env=env(), limit=64 * 1024 * 1024, start_new_session=True)
        if err is not asyncio.subprocess.DEVNULL:
            err.close()
        self.reader = asyncio.create_task(self._read())
        # ai's tools: agy's MCP server process calls back here (short path: a Unix socket's name is at most 104 bytes)
        self.sock_path = f"/tmp/ai-agy-{os.getpid()}-{uuid.uuid4().hex[:6]}.sock"
        self.sock_server = await asyncio.start_unix_server(self._tool_call, path=self.sock_path)
        os.chmod(self.sock_path, 0o600)

    async def _read(self) -> None:
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "method" in msg and "id" in msg:
                    asyncio.create_task(self._serve(msg))
                elif "method" in msg:
                    await self._update(msg)
                elif msg.get("id") in self.pending:
                    fut = self.pending.pop(msg["id"])
                    if not fut.done():
                        fut.set_result(msg)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(AgyError("agy stopped"))
            await self.events.put({"method": "_closed", "params": {}})

    def _send(self, obj: dict) -> None:
        if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
            self.proc.stdin.write((json.dumps(obj) + "\n").encode())

    async def _acp(self, method: str, params: dict, timeout: float | None = 120) -> dict:
        self.next_id += 1
        rid = self.next_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = fut
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        msg = await (asyncio.wait_for(fut, timeout) if timeout else fut)
        if "error" in msg:
            err = msg["error"] or {}
            raise AgyError(str(err.get("message") or err) + (f": {err.get('data')}" if err.get("data") else ""))
        return msg.get("result") or {}

    async def _emit(self, method: str, params: dict) -> None:
        params = {"threadId": self.sid, **({"turnId": self.turn} if self.turn else {}), **params}
        msg = {"method": method, "params": params}
        if self.peek:
            self.peek(msg)
        await self.events.put(msg)

    async def close(self, wait: float = 3) -> None:
        try:  # the tool list given to agy's MCP server (_mcp_server)
            if self.spec_file:
                self.spec_file.unlink(missing_ok=True)
        except OSError:
            pass
        if self.sock_server:
            self.sock_server.close()
        if self.sock_path:
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass
        if not self.proc:
            return
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(self.proc.wait(), wait)
        except (asyncio.TimeoutError, ProcessLookupError):
            pass
        try:  # and whatever agy left running in its group (a background command, a workflow)
            os.killpg(self.proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

    # ----- ai's requests, as Codex's -----

    async def request(self, method: str, params: dict, timeout: float = 120) -> dict:
        if method == "initialize":
            res = await self._acp("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, timeout)
            if not (res.get("agentCapabilities") or {}).get("_meta", {}).get("antigravity"):
                pass  # (another ACP agent would do too, without the appended rules)
            return {}
        if method == "account/read":
            return {"account": (await asyncio.to_thread(status, 1800)).get("account")}
        if method in ("account/rateLimits/read", "model/list"):
            raise AgyError("agy doesn't report this")
        if method in ("thread/start", "thread/resume"):
            self.tools = list(params.get("dynamicTools") or self.tools or [])
            # Codex enforces read only with its own sandbox; agy has none, so ai refuses every write here (_permission)
            self.read_only = params.get("sandbox") == "read-only" or params.get("approvalPolicy") == "never"
            servers = [self._mcp_server()]
            rules = RULE + ("\n\n" + READ_ONLY_RULE if self.read_only else "")
            meta = {"antigravity": {"systemPrompt": {"append": rules + "\n\n" + (params.get("developerInstructions") or "")}}}
            if method == "thread/start":
                res = await self._acp("session/new", {"cwd": str(self.folder), "mcpServers": servers, "_meta": meta}, 120)
                self.sid = res.get("sessionId")
            else:
                self.sid = params["threadId"]
                res = await self._acp("session/resume", {"sessionId": self.sid, "cwd": str(self.folder),
                                                         "mcpServers": servers, "_meta": meta}, 120)
            tier = ((res.get("_meta") or {}).get("antigravity") or {}).get("tier") or {}
            self.tier = tier.get("name") or ""
            await self._set_model(params.get("model"), params.get("effort"))
            return {"thread": {"id": self.sid}}
        if method == "thread/fork":
            raise AgyError("Gemini can't copy a chat at an earlier message")
        if method == "turn/start":
            await self._set_model(params.get("model"), params.get("effort"))
            self.turn = "turn-" + uuid.uuid4().hex[:12]
            self.cancelled = False
            self.violation = ""
            self.refused_at = 0.0
            await self._emit("turn/started", {"turn": {"id": self.turn}})
            blocks = [b for s in self.leftover for b in s] + self._blocks(params.get("input") or [])
            self.leftover.clear()
            self.prompting = asyncio.create_task(self._prompt(self.turn, blocks))
            return {"turn": {"id": self.turn}}
        if method == "turn/steer":
            if not self.prompting or self.prompting.done():
                raise AgyError("no turn under way")
            self.steers.append(self._blocks(params.get("input") or []))
            return {}
        if method == "turn/interrupt":
            self.leftover += self.steers  # (shown to him as sent: they go with the next turn, never lost)
            self.steers.clear()
            self.cancelled = True
            if self.sid:
                self._send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.sid}})
            return {}
        if method == "thread/compact/start":  # agy's own /compact, as a turn of its own
            self.turn = "turn-" + uuid.uuid4().hex[:12]
            await self._emit("turn/started", {"turn": {"id": self.turn}})
            self.prompting = asyncio.create_task(self._prompt(self.turn, [{"type": "text", "text": "/compact"}]))
            return {}
        raise AgyError(f"{method} isn't something Gemini's agy does")

    def notify(self, method: str, params: dict) -> None:
        pass  # ("initialized": ACP needs none)

    async def _set_model(self, model: str | None, effort: str | None) -> None:
        if model and model != self.model and self.sid:
            await self._acp("session/set_config_option", {"sessionId": self.sid, "configId": "model", "value": model}, 60)
            self.model = model
            self.effort = None  # each model starts at its own level
        level = effort_of(self.model or model or "", effort) or RECOMMENDED.get(self.model or model or "")
        if level and level != self.effort and self.sid:
            try:
                await self._acp("session/set_config_option", {"sessionId": self.sid, "configId": "thought_level",
                                                              "value": level}, 60)
                self.effort = level
            except AgyError:
                pass  # a level this model hasn't: its own

    def _blocks(self, items: list) -> list[dict]:
        """Codex's input items as ACP's prompt blocks (pictures sent as their data)."""
        out = []
        for it in items:
            kind = it.get("type")
            if kind == "text":
                out.append({"type": "text", "text": it.get("text") or ""})
            elif kind == "localImage":
                p = Path(str(it.get("path") or ""))
                mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                        ".gif": "image/gif"}.get(p.suffix.lower(), "image/png")
                try:
                    out.append({"type": "image", "mimeType": mime, "data": base64.b64encode(p.read_bytes()).decode()})
                except OSError:
                    out.append({"type": "text", "text": f"(a picture that couldn't be read: {p})"})
            elif kind == "image" and str(it.get("url") or "").startswith("data:"):
                head, data = it["url"].split(",", 1)
                out.append({"type": "image", "mimeType": head[5:].split(";")[0], "data": data})
        return out or [{"type": "text", "text": ""}]

    async def _prompt(self, turn: str, blocks: list[dict]) -> None:
        """One turn: the prompt, then each message sent meanwhile, then turn/completed as Codex sends it."""
        status, error, usage = "completed", None, {}
        try:
            while True:
                res = await self._acp("session/prompt", {"sessionId": self.sid, "prompt": blocks}, None)
                usage = res.get("usage") or {}
                await self._flush_message()
                await self._usage(usage)
                reason = res.get("stopReason")
                if self.violation:
                    status, error = "failed", {"message": self.violation}
                    break
                if reason == "cancelled" or self.cancelled:
                    status = "interrupted"
                    break
                if reason == "refusal":
                    status, error = "failed", {"message": "Gemini refused to carry on with this"}
                    break
                if reason == "max_tokens":
                    status, error = "failed", {"message": "Gemini's answer hit its length limit"}
                    break
                if getattr(self, "api_error", ""):
                    status, error = "failed", {"message": api_error_words(self.api_error)}
                    self.api_error = ""
                    break
                if not self.steers:
                    break
                blocks = [b for s in self.steers for b in s]  # his messages from while it worked
                self.steers.clear()
        except AgyError as exc:
            status, error = "failed", {"message": str(exc)}
            await self._flush_message()
        if status != "completed":
            self.leftover += self.steers
        self.steers.clear()
        await self._emit("turn/completed", {"turn": {"id": turn, "status": status, **({"error": error} if error else {})}})

    # ----- agy's updates, as Codex's notifications -----

    async def _flush_message(self) -> None:
        if self.msg and (API_ERROR_RE.match(self.msg["text"].strip()) or quota_error(self.msg["text"])):
            # agy's API error or plan limit, sent as if Gemini said it
            self.api_error = self.msg["text"].strip()
            self.msg = None
            return
        if self.msg and self.msg["text"].strip():
            await self._emit("item/completed", {"item": {"type": "agentMessage", "id": self.msg["id"],
                                                         "text": self.msg["text"]}})
        self.msg = None

    async def _usage(self, usage: dict, used: int | None = None, size: int | None = None) -> None:
        if size:
            self.window = int(size)
        if used is None and not usage:
            return
        out_tokens = int(usage.get("outputTokens") or 0)  # (agy's outputTokens already hold the thinking)
        size_now = int(used if used is not None else (usage.get("inputTokens") or 0) + int(usage.get("cachedReadTokens") or 0))
        self.total += max(1, out_tokens) if used is None else 1
        # cost: only a prompt's own report is priced (a usage_update is the context size so far, not new tokens)
        cost = (cost_of(self.model or "", usage) or 0.0) if used is None else 0.0
        await self._emit("thread/tokenUsage/updated", {"tokenUsage": {
            "last": {"inputTokens": size_now, "cachedInputTokens": 0, "outputTokens": out_tokens if used is None else 0},
            "total": {"totalTokens": self.total}, "modelContextWindow": self.window}, "cost": cost,
            "priced": self.model in PRICES})

    async def _update(self, msg: dict) -> None:
        if msg.get("method") != "session/update":
            return
        u = (msg.get("params") or {}).get("update") or {}
        kind = u.get("sessionUpdate")
        if kind == "agent_message_chunk":
            text = (u.get("content") or {}).get("text") or ""
            if not self.msg:
                self.msg = {"id": "msg-" + uuid.uuid4().hex[:12], "text": ""}
            self.msg["text"] += text
            await self._emit("item/agentMessage/delta", {"itemId": self.msg["id"], "delta": text})
        elif kind == "agent_thought_chunk":
            await self._emit("item/reasoning/summaryTextDelta", {"delta": (u.get("content") or {}).get("text") or ""})
        elif kind in ("tool_call", "tool_call_update"):
            await self._tool_update(u)
        elif kind == "plan":
            steps = [{"step": e.get("content") or "", "status": {"in_progress": "inProgress"}.get(e.get("status"), e.get("status") or "pending")}
                     for e in u.get("entries") or []]
            await self._emit("turn/plan/updated", {"plan": steps})
        elif kind == "usage_update":
            await self._usage({}, used=int(u.get("used") or 0), size=int(u.get("size") or 0) or None)

    def _item(self, tid: str, tool: dict) -> dict:
        """What a tool call is, in Codex's terms."""
        name = str(tool.get("name") or "")
        kind = tool.get("kind")
        args = tool.get("rawInput") or tool.get("args") or {}
        if name.startswith(TOOL_PREFIX):
            return {"type": "ours"}  # ai's own tool: shown by _tool_call, as Codex shows a dynamic tool
        if name == "call_mcp_tool":  # agy's lazy MCP call: ai's own server only, never another one
            server = str(args.get("ServerName") or args.get("server") or args.get("Server") or "")
            if server == SERVER:
                return {"type": "ours"}
            return {"type": "refused", "id": tid, "name": f"{server or 'another'} MCP server", "input": {}}
        if name == "ask_question":
            return {"type": "agyAsk"}  # agy's own question tool: made ai's card (_agy_ask)
        if name == "run_command" or (kind == "execute" and name not in ("send_command_input", "manage_task")):
            return {"type": "commandExecution", "id": tid, "command": _command(tool)}
        if kind in ("edit", "delete", "move") or name in ("write_file", "write_to_file", "edit_file", "delete_file",
                                                          "replace_file_content", "multi_replace_file_content"):
            return {"type": "fileChange", "id": tid, "changes": _changes(tool)}
        if name not in READ_TOOLS and not (name == "manage_task" and manage_ok(args)):
            return {"type": "refused", "id": tid, "name": name or "unknown", "input": {}}
        args = {k: v for k, v in args.items() if k != "toolSummary"}
        shown = TOOL_NAMES.get(name, name or "tool")
        if shown == "Read":
            args = {"file_path": args.get("AbsolutePath") or args.get("Path") or args.get("TargetFile") or ""}
        elif shown == "WebSearch":
            args = {"query": args.get("query") or args.get("Query") or ""}
        elif shown == "WebFetch":  # (agy names its arguments in PascalCase, as Query and AbsolutePath above; the step
            # line, the honesty check's log and the page's list read "url": 2026-11-24 review)
            args = {"url": str(args.get("url") or args.get("Url") or args.get("URL") or args.get("Uri")
                               or args.get("uri") or "")}
        return {"type": "agyTool", "id": tid, "name": shown, "input": args, "title": tool.get("title") or ""}

    async def _tool_update(self, u: dict) -> None:
        tid = u.get("toolCallId") or uuid.uuid4().hex
        seen = self.items.get(tid)
        first = seen is None  # agy's first word on this step (a cancelled one is never announced: cancelled_with_refusal)
        if seen is None:
            seen = self.items[tid] = {**self._item(tid, u), "started": False, "declined": False}
        if seen["type"] == "ours":
            return
        if seen["type"] == "agyAsk":
            if not seen.get("asked") and (u.get("rawInput") or u.get("args")):
                seen["asked"] = True
                await self._our_tool("ask_rohit", ask_args(u.get("rawInput") or u.get("args") or {}))
            return
        status = u.get("status")
        if not seen["started"] and seen["type"] != "fileChange":  # an edit is announced with its diff (_permission)
            await self._flush_message()
            seen["started"] = True
            await self._emit("item/started", {"item": {k: v for k, v in seen.items() if k not in ("started", "declined")}})
        if status not in ("completed", "failed"):
            return
        if seen.get("done"):
            return
        seen["done"] = True
        if (seen["type"] in ("commandExecution", "fileChange") and not seen.get("asked_ai") and not self.violation
                and first and cancelled_with_refusal(status, u, self.refused_at)):
            seen["declined"] = True  # agy cancelled it with the step ai refused: it never ran, so nothing ran unasked
            seen["why"] = CANCELLED_WITH
        if seen["type"] in ("commandExecution", "fileChange") and not seen.get("asked_ai") and not self.violation \
                and not seen["declined"]:
            # strict mode makes agy ask before each one; one that ran without asking means that barrier is gone
            # (an agy update, a changed profile): stopped at once, never carried on unchecked (the review, 2026-11-20)
            what = seen.get("command") or ", ".join(str(c.get("path")) for c in seen.get("changes") or []) or "a step"
            self.violation = (f"Gemini's agy ran a step without asking ai first ({what[:160]}), so ai stopped the run. "
                              "ai's safety checks only work when agy asks before every command and edit.")
            print(self.violation, file=sys.stderr)
            if self.sid:
                self._send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.sid}})
        word = _status_word(status, seen["declined"])
        if seen["type"] == "refused":
            await self._emit("item/completed", {"item": {"type": "agyTool", "id": tid, "name": seen["name"], "input": {},
                                                         "status": "declined",
                                                         "output": "Blocked by claude-agent: " + REFUSED.format(name=seen["name"])}})
            return
        if seen["type"] == "commandExecution":
            text, code = _output(u)
            await self._emit("item/completed", {"item": {"type": "commandExecution", "id": tid, "command": seen["command"],
                                                         "status": word, "aggregatedOutput": text,
                                                         "exitCode": code if word != "declined" else None,
                                                         **({"blockedWhy": seen["why"]} if seen.get("why") else {})}})
        elif seen["type"] == "fileChange":
            if not seen["started"]:
                await self._flush_message()
                seen["started"] = True
                changes = _changes(u) or seen["changes"]
                await self._emit("item/started", {"item": {"type": "fileChange", "id": tid, "changes": changes}})
            await self._emit("item/completed", {"item": {"type": "fileChange", "id": tid, "status": word,
                                                         "changes": seen.get("changes") or _changes(u),
                                                         **({"blockedWhy": seen["why"]} if seen.get("why") else {})}})
        else:
            text, _ = _output(u)
            if seen.get("why"):  # refused by ai (a broken picture): the reason is what it shows
                text = "Blocked by claude-agent: " + seen["why"]
            await self._emit("item/completed", {"item": {"type": "agyTool", "id": tid, "name": seen["name"],
                                                         "input": seen["input"], "status": word, "output": text}})

    async def _serve(self, msg: dict) -> None:
        """agy's questions to us: a permission before a command or an edit (decided by the runner), nothing else."""
        result: dict = {}
        try:
            if msg["method"] == "session/request_permission":
                result = await self._permission(msg.get("params") or {})
            else:
                self._send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not offered"}})
                return
        except Exception as exc:  # never leave agy waiting
            print(f"agy request {msg.get('method')} failed: {exc}", file=sys.stderr)
            result = {"outcome": {"outcome": "selected", "optionId": "deny"}}
            self.refused_at = time.monotonic()  # a refusal too: agy cancels what it queued beside it
        self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})

    async def _permission(self, p: dict) -> dict:
        tool = p.get("toolCall") or {}
        tid = tool.get("toolCallId") or uuid.uuid4().hex
        options = p.get("options") or []
        allow = next((o["optionId"] for o in options if o.get("kind") == "allow_once"), None) or \
            next((o["optionId"] for o in options if str(o.get("kind", "")).startswith("allow")), "allow")
        deny = next((o["optionId"] for o in options if o.get("kind") == "reject_once"), None) or \
            next((o["optionId"] for o in options if str(o.get("kind", "")).startswith("reject")), "deny")
        seen = self.items.get(tid)
        if seen is None:
            seen = self.items[tid] = {**self._item(tid, tool), "started": False, "declined": False}
        seen["asked_ai"] = True
        refuse = {"outcome": {"outcome": "selected", "optionId": deny}}
        result = await self._decide(seen, tool, tid, allow, refuse)
        if result is refuse or (result.get("outcome") or {}).get("optionId") == deny:
            self.refused_at = time.monotonic()  # agy cancels the steps it queued with this one (cancelled_with_refusal)
        return result

    async def _decide(self, seen: dict, tool: dict, tid: str, allow: str, refuse: dict) -> dict:
        deny = refuse["outcome"]["optionId"]
        if seen["type"] == "refused":
            seen["declined"] = True
            return refuse
        if seen["type"] == "commandExecution":
            seen["command"] = _command(tool) or seen.get("command") or ""  # what this question says will run
            if self.read_only:
                import team
                if not seen["command"].strip() or not team.reads_only(seen["command"]):
                    seen["declined"] = True
                    seen["why"] = READ_ONLY_NO
                    return refuse
            if not seen["started"]:
                await self._flush_message()
                seen["started"] = True
                await self._emit("item/started", {"item": {"type": "commandExecution", "id": tid, "command": seen["command"]}})
            got = await self.handler("item/commandExecution/requestApproval", {"itemId": tid, "command": seen["command"],
                                                                                "threadId": self.sid, "turnId": self.turn})
        elif seen["type"] == "fileChange":
            seen["changes"] = _changes(tool) or seen.get("changes") or []
            if self.read_only:
                seen["declined"] = True
                seen["why"] = READ_ONLY_NO
                return refuse
            if not seen["changes"] or not all(c.get("path") for c in seen["changes"]):
                seen["declined"] = True  # an edit ai can't see is never applied unchecked
                seen["why"] = "ai couldn't see what this edit changes, so it wasn't applied; try it again"
                return refuse
            if not seen["started"]:
                await self._flush_message()
                seen["started"] = True
                await self._emit("item/started", {"item": {"type": "fileChange", "id": tid, "changes": seen["changes"]}})
            got = await self.handler("item/fileChange/requestApproval", {"itemId": tid, "threadId": self.sid,
                                                                         "turnId": self.turn})
        else:
            if seen["type"] == "agyTool" and seen.get("name") == "Read":  # a broken picture is never sent (images.broken)
                import images
                path = str((seen.get("input") or {}).get("file_path") or "")
                why = images.broken(path)
                if why:
                    seen["declined"] = True
                    seen["why"] = images.broken_note(path, why)
                    return refuse
            return {"outcome": {"outcome": "selected", "optionId": allow}}  # READ_TOOLS, ai's own tools, its card
        ok = (got or {}).get("decision") == "accept"
        seen["declined"] = not ok
        return {"outcome": {"outcome": "selected", "optionId": allow if ok else deny}}

    # ----- ai's own tools, through the MCP server agy starts -----

    def _mcp_server(self) -> dict:
        spec = self.spec_file = self.spec_file or STATE / "runs" / f"agy-tools-{os.getpid()}-{uuid.uuid4().hex[:6]}.json"
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(json.dumps([{"name": t["name"], "description": t.get("description") or "",
                                     "inputSchema": t.get("inputSchema") or {"type": "object"}} for t in self.tools]))
        here = Path(__file__).resolve().parent
        py = here / ".venv" / "bin" / "python"
        return {"name": SERVER, "command": str(py if py.exists() else sys.executable),
                "args": ["-I", str(here / "agy_server.py"), "--mcp", self.sock_path or "", str(spec)], "env": []}

    async def _our_tool(self, name: str, args: dict) -> dict:
        """One of ai's tools, run by the runner and shown as Codex shows a dynamic tool."""
        iid = "tool-" + uuid.uuid4().hex[:12]
        await self._flush_message()
        await self._emit("item/started", {"item": {"type": "dynamicToolCall", "id": iid, "tool": name, "arguments": args}})
        try:
            res = await self.handler("item/tool/call", {"tool": name, "arguments": args, "threadId": self.sid,
                                                        "turnId": self.turn}) or {}
        except Exception as exc:  # noqa: BLE001
            res = {"success": False, "contentItems": [{"type": "inputText", "text": f"ai couldn't run this: {exc}"}]}
        await self._emit("item/completed", {"item": {"type": "dynamicToolCall", "id": iid, "tool": name,
                                                     "arguments": args, "success": res.get("success", True),
                                                     "contentItems": res.get("contentItems") or []}})
        return res

    async def _tool_call(self, reader, writer) -> None:
        try:
            req = json.loads(await reader.readline())
            res = await self._our_tool(req.get("name") or "", req.get("arguments") or {})
            writer.write((json.dumps(res) + "\n").encode())
            await writer.drain()
        except Exception as exc:  # noqa: BLE001
            try:
                writer.write((json.dumps({"success": False, "contentItems": [{"type": "inputText",
                                                                              "text": f"ai's tool failed: {exc}"}]}) + "\n").encode())
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()


# ---------- the sign-in ----------

def status(max_age: float = 60) -> dict:
    """{"signed_in", "account": {"type": "google", "plan"}, "plan", "at"}: agy's sign-in (his Antigravity one), kept
    for max_age seconds. Checked by listing its models, which needs a signed-in session."""
    import subprocess
    old = {}
    try:
        old = json.loads(ACCOUNT_FILE.read_text())
        if time.time() - float(old.get("at") or 0) < max_age:
            return old
    except (OSError, ValueError, TypeError, AttributeError):
        old = old if isinstance(old, dict) else {}
    d = {"signed_in": False, "account": None, "plan": "", "at": time.time()}
    if not Path(binary()).exists():
        d["why"] = "agy isn't installed"
    else:
        try:
            r = subprocess.run([binary(), "models"], capture_output=True, text=True, timeout=60, env=env())
            if r.returncode == 0 and "gemini-" in r.stdout:
                rows = [ln.split("\t", 1) for ln in r.stdout.splitlines() if ln.startswith("gemini-") and "\t" in ln]
                d.update(signed_in=True, account={"type": "google"}, models=[slug for slug, _ in rows],
                         names={slug: name.strip() for slug, name in rows})
                if not rows:  # signed in, but agy's list read as nothing: its format changed? the last list stays
                    d["why"] = "agy models: no model rows read: " + r.stdout.strip()[-160:]
            else:
                d["why"] = (r.stderr or r.stdout).strip()[-200:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            d["why"] = str(exc)[:200]
    kept = [m for m in old.get("models") or [] if isinstance(m, str)] if isinstance(old.get("models"), list) else []
    if not d.get("models") and kept:
        # a failed check (no network, agy mid-update, signed out) keeps the last list: it wrote none, so the server's
        # next start fell back to MODELS and a model like Carbon left the pickers
        d.update(models=kept, names=old.get("names") if isinstance(old.get("names"), dict) else {})
    try:
        import safefile  # whole or not at all: a job process reading it mid-write fell back to MODELS too
        safefile.write_atomic(ACCOUNT_FILE, json.dumps(d))
    except OSError:
        pass
    return d


def session_folder(session: str) -> str:
    """The folder a Gemini conversation was begun in: the first entry its record (codex_agent's Mirror) wrote with one.
    agy runs every later command there, whatever folder a resume names (2026-11-25, his «Gemini takes over: Native
    recents» chat: begun in a temporary copy of GestureControl, which ai removed after merging it back, and every
    command after failed with "no such directory"). "" when it's not known."""
    f = STATE / "runs" / "codex-chats" / f"{session}.jsonl"
    try:
        with open(f, errors="replace") as fh:
            for raw in fh:
                if '"cwd"' not in raw:
                    continue
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("cwd"):
                    return str(d["cwd"])
    except OSError:
        pass
    return ""


def transcript_text(session: str, limit: int = 40_000) -> str:
    """A Gemini chat's conversation as plain text (its record in Claude's format, codex_agent's Mirror): what an
    earlier chat answers from when asked (history.py), since agy can't copy a conversation."""
    f = STATE / "runs" / "codex-chats" / f"{session}.jsonl"
    lines = []
    try:
        for raw in f.read_text(errors="replace").splitlines():
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if d.get("type") not in ("user", "assistant"):
                continue
            content = (d.get("message") or {}).get("content")
            texts = [content] if isinstance(content, str) else [
                c.get("text") or "" for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
            text = "\n".join(t for t in texts if t.strip())
            if d["type"] == "user":  # ai's notes on a turn's message aren't his words (turnnotes.py)
                import turnnotes
                text = turnnotes.strip(text)
            if text.strip():
                lines.append(("Rohit: " if d["type"] == "user" else "You: ") + text.strip())
    except OSError:
        return ""
    out = "\n\n".join(lines)
    return out[-limit:]


# ---------- the plan's limits (agy -p /usage) ----------

USAGE_FILE = STATE / "runs" / "agy-usage.json"
LIMIT_RE = r"quota|resource.?exhausted|usage limit|limit (?:reached|exceeded)|rate.?limit|429"


def usage(max_age: float = 300) -> dict:
    """His Google AI Pro plan's limits as agy reports them: {"at", "groups": [{"name", "models", "buckets": [{"id",
    "window" ("weekly"/"5h"), "used" (percent), "resets" (epoch)}]}]}, kept max_age seconds. {} when agy can't say."""
    import subprocess
    import datetime
    try:
        d = json.loads(USAGE_FILE.read_text())
        if time.time() - float(d.get("at") or 0) < max_age:
            return d
    except (OSError, ValueError):
        d = {}
    asked = time.time()  # the reading's time: when agy was asked (a run that ends after a refresh read the old window)
    try:
        r = subprocess.run([binary(), "-p", "/usage", "--output-format", "json"], capture_output=True, text=True,
                           timeout=60, env=env(), cwd=str(Path.home()))
        data = ((json.loads(r.stdout or "{}").get("command") or {}).get("data") or {})
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return d
    groups = []
    for g in data.get("groups") or []:
        buckets = []
        for b in g.get("buckets") or []:
            try:
                resets = datetime.datetime.fromisoformat(str(b.get("reset_time")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                resets = None
            frac = b.get("remaining_fraction")
            if frac is None:
                continue
            buckets.append({"id": b.get("id"), "window": b.get("window"), "name": b.get("name"),
                            "used": round(100 * (1 - float(frac)), 2), "resets": resets})
        groups.append({"name": g.get("name"), "models": str(g.get("description") or "").split(":", 1)[-1].strip(),
                       "buckets": buckets})
    if not groups:
        return d
    d = {"at": asked, "groups": groups}
    try:
        USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        USAGE_FILE.write_text(json.dumps(d))
    except OSError:
        pass
    return d


_REFRESHING = {"on": False}


def usage_now(max_age: float = 300) -> dict:
    """The last limits read, at once (a page never waits on agy), refreshed in the background when older than max_age."""
    try:
        d = json.loads(USAGE_FILE.read_text())
    except (OSError, ValueError):
        d = {}
    if time.time() - float(d.get("at") or 0) >= max_age and not _REFRESHING["on"] and Path(binary()).exists():
        import threading
        _REFRESHING["on"] = True

        def go():
            try:
                usage(0)
            finally:
                _REFRESHING["on"] = False
        threading.Thread(target=go, daemon=True).start()
    return d


def gemini_buckets(d: dict | None = None) -> list[dict]:
    """The Gemini models' limits (weekly, then 5-hour): the ones ai's Gemini chats use."""
    d = usage() if d is None else d
    for g in d.get("groups") or []:
        if str(g.get("name") or "").lower().startswith("gemini models"):
            return sorted(g.get("buckets") or [], key=lambda b: 0 if b.get("window") == "weekly" else 1)
    return []


def _when(ts: float | None) -> str:
    if not ts:
        return ""
    left = ts - time.time()
    if left <= 0:
        return "now"
    h = left / 3600
    return f"in {int(left // 60)} min" if h < 1 else f"in {h:.0f} h" if h < 36 else f"in {h / 24:.0f} days"


def plan_words(d: dict | None = None) -> str:
    """"weekly 3% used · 5-hour 6% used (resets in 4 h)": the line the chat and the window show."""
    parts = []
    for b in gemini_buckets(d):
        label = "weekly" if b.get("window") == "weekly" else "5-hour" if b.get("window") == "5h" else (b.get("name") or "")
        parts.append(f"{label} {b['used']:.0f}% used")
    return " · ".join(parts)


def limit_words(d: dict | None = None) -> str:
    """When the limit that ran out comes back: "the 5-hour limit resets in 3 h"."""
    full = [b for b in gemini_buckets(d) if b.get("used", 0) >= 99.5]
    b = full[0] if full else None
    if not b:
        return ""
    label = "weekly" if b.get("window") == "weekly" else "5-hour"
    return f"the {label} limit resets {_when(b.get('resets'))}"


# ---------- the MCP server agy starts (python agy_server.py --mcp <socket> <tools.json>) ----------

def mcp_main(sock: str, spec: str) -> None:
    import socket
    try:
        tools = json.loads(Path(spec).read_text())
    except (OSError, ValueError):
        tools = []

    def say(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if "id" not in m:
            continue
        method, mid = m.get("method"), m["id"]
        if method == "initialize":
            say({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": (m.get("params") or {}).get("protocolVersion") or "2025-06-18",
                "capabilities": {"tools": {}}, "serverInfo": {"name": SERVER, "version": "1"}}})
        elif method == "tools/list":
            say({"jsonrpc": "2.0", "id": mid, "result": {"tools": tools}})
        elif method == "tools/call":
            p = m.get("params") or {}
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(sock)
                s.sendall((json.dumps({"name": p.get("name"), "arguments": p.get("arguments") or {}}) + "\n").encode())
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                s.close()
                res = json.loads(buf or b"{}")
            except (OSError, ValueError) as exc:
                res = {"success": False, "contentItems": [{"type": "inputText", "text": f"ai isn't reachable: {exc}"}]}
            text = "\n".join(str(c.get("text") or "") for c in res.get("contentItems") or [] if isinstance(c, dict))
            say({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}],
                                                          "isError": res.get("success") is False}})
        elif method == "ping":
            say({"jsonrpc": "2.0", "id": mid, "result": {}})
        else:
            say({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "not offered"}})


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--mcp":
        mcp_main(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 2 and sys.argv[1] == "--status":
        print(json.dumps(status(0)))
