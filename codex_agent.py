"""Run ChatGPT (OpenAI Codex) on one project folder, on Rohit's ChatGPT plan: ai's second engine.

It takes agent.py's arguments and writes what agent.py writes (the log with its colours, the status file for the
window's bar, the result file, the .session file), reads the same steering inbox and control file, and answers the
same way (question cards, replies to numbered messages, phone safety, blocked commands, undo snapshots, the honesty
check, the report page). So ai's job runner, web app, phone page and lists treat a ChatGPT chat like any other.

Codex is driven through `codex app-server` (JSON-RPC over stdio, the protocol OpenAI's own desktop app and IDE
extension use). Its conversation lives in ~/.codex; ai also writes it out in Claude Code's transcript format, under
runs/codex-chats/<thread id>.jsonl, which chats.py reads like any other chat (the window, the phone, search, edits).

It only ever runs on the ChatGPT plan sign-in (Codex's own, ~/.codex/auth.json): an OpenAI API key in the
environment is taken out, and a Codex signed in with a key is refused. (Claiming the ChatGPT Pro API credit switches
Codex off for that organisation's keys, so the plan is the only way it can run anyway: 2026-11-06.)
"""

import argparse
import asyncio
import base64
import datetime
import json
import os
import re
import signal
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I leaves this folder out

import settings  # noqa: E402
import undo  # noqa: E402
import honesty  # noqa: E402
import loops  # noqa: E402
import gdocs  # noqa: E402
import gwork  # noqa: E402
import finishbar  # noqa: E402
import ledger  # noqa: E402
import safetynet  # noqa: E402
import turnnotes  # noqa: E402
import history  # noqa: E402
import images  # noqa: E402
import report  # noqa: E402
from blocks import reason_blocked, interactive_reason, only_reads, SECRET, SCRIPT_FILES  # noqa: E402
import peers  # noqa: E402
import joblogs  # noqa: E402
import agent  # noqa: E402  (shared with the Claude runner: the log, the inbox, the rules, the wording)
from agent import (  # noqa: E402
    Out, short, took, money, describe, doing, detail, git_numstat, step_change, STEP_STATS, IMAGES,
    take_messages, take_control, split_urgent, take_bumps, bump_note, wants_pause, mail_text, MAIL_NOTE, URGENT_NOTE, LATE_NOTE,
    WAITING_NOTE,
    split_team,
    PAUSED_NOTE, REMIND_NOTE, OFFER_NOTE, CARD_NOTE, AI_CARD_NOTES, offers_work, ASK_RULE, COMMAND_RULE, DEVICE_RULES, MOVE_RULE, CARD_HELD,
    card_hold, settled_processes, inbox_for,
)
from rich.markdown import Markdown  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.text import Text  # noqa: E402

STATE = Path.home() / ".config" / "claude-agent"
MIRRORS = STATE / "runs" / "codex-chats"  # the conversations in Claude Code's format, for chats.py (see above)
LIMITS_FILE = STATE / "runs" / "codex-limits.json"  # the ChatGPT plan's usage, as Codex last reported it
MODELS_FILE = STATE / "runs" / "codex-models.json"  # Codex's models and their efforts, as it last listed them
ENTRY = "ai-codex"  # the mirror's entrypoint: a ChatGPT chat run by ai
CODEX_HOME = STATE / "codex-home"  # ai's own Codex profile (see codex_env)
LOGIN_FILE = STATE / "runs" / "codex-login.json"  # a sign-in under way: its link and code, then how it ended

# What a million tokens cost on the OpenAI API (input, cached input, output), from OpenAI's price list on
# 2026-11-06, to say what a plan run would have cost through the API ("≈ $0.33 of plan use"). A model not listed
# shows its tokens instead.
PRICES = {
    "gpt-6-astra": (10.0, 1.0, 50.0),
    "gpt-6.1-sol": (2.0, 0.10, 10.0),
    "gpt-6.1-terra": (1.0, 0.05, 5.0),
    "gpt-6-sol": (2.0, 0.20, 10.0),
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-5.5": (5.0, 0.50, 30.0),
    "gpt-5.4": (2.50, 0.25, 15.0),
}
# Fast (Codex's priority tier) at OpenAI's Fast prices: twice the above, gpt-5.5 two and a half times (2026-11-07)
FAST = {"gpt-5.5": 2.5}
import chats  # noqa: E402
from chats import GPT_NAMES as NAMES  # noqa: E402
CONTEXT = 258_400  # tokens: what Codex reports for its models (modelContextWindow), until it says otherwise

ASK_TOOL, ANSWER_TOOL, MOVE_TOOL, TEAM_TOOL = "ask_rohit", "answer_rohit", "move_to_project", "ask_teammate"
HANDOVER_TOOL = "hand_over"  # Team mode: the teammate takes the work over in a new chat (agent.handover_tool)
EARLY_TOOL = "review_now"  # Team mode: the teammate reviews now, while a long step runs (agent.checkpoint_starter.early)
# The names the mirror gives them, as the Claude runner's tools are named, so chats.py draws cards and replies
MIRROR_NAME = {ASK_TOOL: agent.ASK_TOOL, ANSWER_TOOL: agent.ANSWER_TOOL, MOVE_TOOL: agent.MOVE_TOOL, TEAM_TOOL: agent.TEAM_TOOL,
               HANDOVER_TOOL: agent.HANDOVER_TOOL, "give_task": agent.GIVE_TASK_TOOL, "contract_board": "mcp__ai__contract_board",
               "plan_court": "mcp__ai__plan_court", "wake_me": "mcp__ai__wake_me",
               gdocs.TOOL: gdocs.CLAUDE_TOOL,
               gdocs.EDIT_TOOL: gdocs.CLAUDE_EDIT_TOOL, **gwork.CLAUDE, "show_drafts": "mcp__ai__show_drafts",
               "start_preview": "mcp__ai__start_preview", "stop_preview": "mcp__ai__stop_preview",
               EARLY_TOOL: "mcp__ai__review_now"}


def model_name(model: str) -> str:
    import chats
    return NAMES.get(model) or chats.GEMINI_NAMES.get(model) or model


def price_for(model: str):
    """OpenAI's price for the model; a model not on the list yet (gpt-6.2-sol) is priced as the newest listed one of its
    kind (gpt-6.1-sol), so "≈ $ of plan use" stays an estimate rather than going blank."""
    if model in PRICES:
        return PRICES[model]
    kind = model.rsplit("-", 1)[-1]
    same = [m for m in PRICES if m.startswith("gpt-") and m.rsplit("-", 1)[-1] == kind]
    return PRICES[max(same)] if same else None


async def _models() -> list[dict]:
    srv = AppServer(Path.home(), _no_requests)
    await srv.start()
    try:
        await _hello(srv)
        got, out, cursor = {}, [], None
        for _ in range(5):
            got = await srv.request("model/list", {"cursor": cursor} if cursor else {}, timeout=30)
            out += got.get("data") or []
            cursor = got.get("nextCursor")
            if not cursor:
                break
        return [{"id": m.get("id") or m.get("model"), "name": m.get("displayName") or "", "hidden": bool(m.get("hidden")),
                 "default": bool(m.get("isDefault")), "effort": m.get("defaultReasoningEffort")} for m in out
                if m.get("id") or m.get("model")]
    finally:
        await srv.close()


def refresh_gpt_catalog(max_age: float = 6 * 3600) -> list[str] | None:
    """Ask Codex which models the ChatGPT plan offers (model/list), once the saved list is older than max_age; apply it.
    The ids new to the pickers, or None when it was fresh or the call failed (the old list stays)."""
    f = chats.gpt_catalog_file()
    try:
        if time.time() - json.loads(f.read_text()).get("at", 0) < max_age:
            return None
    except (OSError, ValueError, AttributeError):
        pass
    try:
        found = asyncio.run(_models())
    except Exception:  # not signed in, no network, Codex missing: keep what we had
        return None
    if not found:
        return None
    import safefile
    safefile.write_atomic(f, json.dumps({"at": time.time(), "models": found}))
    return chats.apply_gpt_catalog(found)


def codex_binary() -> str:
    """The Codex that the ChatGPT app carries (kept current by the app), else the one on PATH (Homebrew).
    Setting "codex_path" picks another."""
    chosen = settings.load().get("codex_path")
    if chosen and Path(chosen).exists():
        return str(chosen)
    bundled = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")
    if bundled.exists():
        return str(bundled)
    for where in ("/opt/homebrew/bin/codex", "/usr/local/bin/codex"):
        if Path(where).exists():
            return where
    return "codex"


def codex_env() -> dict:
    """Codex's environment: ai's own Codex profile (CODEX_HOME), and never an API key, so a run can't be billed to
    one (only the plan sign-in counts).

    ai's own profile, not the Codex app's (~/.codex): the app's saved "always allow" rules (242 of them on 2026-11-06,
    `git push` among them) let commands run without asking, so blocks.py never saw them (a test's `git push` ran);
    its plugins and its turn-ended program would run in ai's jobs too. The profile has its own ChatGPT sign-in
    (`ai chatgpt login`), so the app's sign-in is never touched."""
    env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL")}
    home = Path(os.environ.get("AI_CODEX_HOME") or CODEX_HOME)  # (AI_CODEX_HOME: for tests)
    home.mkdir(parents=True, exist_ok=True)
    env["CODEX_HOME"] = str(home)
    return env


def cost_of(model: str, usage: dict, fast: bool = False) -> float | None:
    """What these tokens would cost on the OpenAI API (at its Fast prices for a Fast turn), or None for a model
    without a known price."""
    price = price_for(model)
    if not price:
        return None
    inp, cached, out = (int(usage.get("inputTokens") or 0), int(usage.get("cachedInputTokens") or 0),
                        int(usage.get("outputTokens") or 0))
    times = FAST.get(model, 2.0) if fast else 1.0
    return times * ((inp - cached) * price[0] + cached * price[1] + out * price[2]) / 1_000_000


def fresh_usage(st: dict, usage: dict) -> dict:
    """A token report's last call, or {} when it is the same report again: Codex repeats them, and counting each
    made the cost estimate drift up (review, 2026-11-07). Its thread total says whether anything new was used."""
    last = usage.get("last") or {}
    total = int((usage.get("total") or {}).get("totalTokens") or 0)
    if not last or (total and total == st.get("counted_total")):
        return {}
    st["counted_total"] = total
    return last


def compacted_size(usage: dict) -> int | None:
    """The chat's size right after a compaction: Codex reports it mid-compaction as a "last" call with no input or
    output, only totalTokens (seen 2026-11-14: 30726 before, then last.totalTokens 30116, the thread total unchanged).
    fresh_usage skipped it as a repeat, so the context figure kept its old number (CASES.md)."""
    last = (usage or {}).get("last") or {}
    if int(last.get("inputTokens") or 0) or int(last.get("outputTokens") or 0):
        return None
    n = int(last.get("totalTokens") or 0)
    return n or None


def plain_command(command: str) -> str:
    """The command as written, without the shell Codex wraps it in (/bin/zsh -lc '...', or -lc ls unquoted)."""
    m = re.fullmatch(r"\s*(?:/bin/)?(?:ba|z)?sh\s+-l?c\s+(.*)", command or "", re.S)
    if not m:
        return command or ""
    rest = m.group(1).strip()
    try:
        import shlex
        words = shlex.split(rest)
        return words[0] if len(words) == 1 else rest
    except ValueError:
        return rest


def mirror_file(thread_id: str) -> Path:
    return MIRRORS / f"{thread_id}.jsonl"


def stamp(t: float | None = None) -> str:
    return datetime.datetime.fromtimestamp(t or time.time(), datetime.timezone.utc).isoformat(timespec="milliseconds") \
        .replace("+00:00", "Z")


class Mirror:
    """The conversation in Claude Code's transcript format (only what chats.py reads): his messages, ChatGPT's text,
    each step as a tool call with its result, and the turn's end. Every line carries the Codex turn it belongs to
    ("codexTurn"), so an edited message can go back to just before its turn."""

    def __init__(self, thread_id: str, folder: Path, model: str):
        MIRRORS.mkdir(parents=True, exist_ok=True)
        self.path, self.thread, self.folder, self.model = mirror_file(thread_id), thread_id, folder, model
        self.parent = self._last_uuid()
        self.turn = None
        self.window = CONTEXT  # Codex's figure for this model, once it reports one
        self.awaiting_size = self._waiting_for_size()

    def _last_uuid(self) -> str | None:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 200_000))
                lines = fh.read().splitlines()
        except OSError:
            return None
        for line in reversed(lines):
            try:
                return json.loads(line).get("uuid")
            except ValueError:
                continue
        return None

    def _write(self, kind: str, message: dict, **extra) -> str:
        me = str(uuid.uuid4())
        row = {"parentUuid": self.parent, "isSidechain": False, "type": kind, "message": message, "uuid": me,
               "timestamp": stamp(), "entrypoint": ENTRY, "cwd": str(self.folder), "sessionId": self.thread,
               "codexTurn": self.turn, **extra}
        try:
            with open(self.path, "a") as fh:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            pass
        self.parent = me
        return me

    def user(self, content) -> str:
        return self._write("user", {"role": "user", "content": content})

    def text(self, text: str) -> None:
        self._write("assistant", {"model": self.model, "id": f"msg_{uuid.uuid4().hex[:20]}", "type": "message",
                                  "role": "assistant", "content": [{"type": "text", "text": text}],
                                  "stop_reason": None})

    def tool(self, call_id: str, name: str, inp: dict) -> None:
        self._write("assistant", {"model": self.model, "id": f"msg_{uuid.uuid4().hex[:20]}", "type": "message",
                                  "role": "assistant", "content": [{"type": "tool_use", "id": call_id, "name": name,
                                                                    "input": inp}], "stop_reason": "tool_use"})

    def result(self, call_id: str, content, error: bool = False) -> None:
        self._write("user", {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id,
                                                          "content": content, "is_error": bool(error)}]})

    def end(self, usage: dict | None, stopped: bool = False) -> None:
        """The turn's end: the context it used (for the window's context figure) and that it finished."""
        u = usage or {}
        self._write("assistant", {"model": self.model, "id": f"msg_{uuid.uuid4().hex[:20]}", "type": "message",
                                  "role": "assistant", "content": [], "stop_reason": "end_turn",
                                  "context_window": self.window,
                                  "usage": {"input_tokens": int(u.get("inputTokens") or 0) - int(u.get("cachedInputTokens") or 0),
                                            "cache_read_input_tokens": int(u.get("cachedInputTokens") or 0),
                                            "output_tokens": int(u.get("outputTokens") or 0)}})
        if stopped:
            self.user("[Request interrupted by user]")

    # A compaction (Rohit, 2026-11-11: "Compacted chat · saved 181.1k tokens", as Claude chats show it). Codex says
    # neither its summary nor the size after, so the boundary carries the size before, and the first real size after
    # comes in its own row ("compact_after"), maybe in the next job (/compact ends with no call after it).
    def compacted(self, before: int | None, trigger: str) -> None:
        meta = {"trigger": trigger, "estimated": True, "summary": False}
        if before:
            meta["preTokens"] = int(before)
        self._row({"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
                   "compactMetadata": meta})
        self.awaiting_size = True

    def compact_size(self, after: int) -> None:
        self._row({"type": "system", "subtype": "compact_after", "postTokens": int(after)})
        self.awaiting_size = False

    def last_context(self) -> int | None:
        """The chat's size at its last turn's end (input, cached and output), from this file."""
        for row in reversed(self._tail()):
            u = (row.get("message") or {}).get("usage") if row.get("type") == "assistant" else None
            n = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("output_tokens") or 0) if u else 0
            if n:
                return n
        return None

    def _tail(self) -> list[dict]:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 400_000))
                lines = fh.read().splitlines()
        except OSError:
            return []
        rows = []
        for line in lines:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

    def _waiting_for_size(self) -> bool:
        """A compaction whose size after hasn't come yet (a /compact job, then this one)."""
        for row in reversed(self._tail()):
            if row.get("subtype") == "compact_after":
                return False
            if row.get("subtype") == "compact_boundary":
                return True
        return False

    def _row(self, row: dict) -> None:
        me = str(uuid.uuid4())
        row = {"parentUuid": self.parent, "isSidechain": False, **row, "uuid": me, "timestamp": stamp(),
               "sessionId": self.thread, "codexTurn": self.turn}
        try:
            with open(self.path, "a") as fh:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            return
        self.parent = me

    def cost(self, total: float) -> None:
        try:
            with open(self.path, "a") as fh:
                fh.write(json.dumps({"type": "cost-state", "totalCostUSD": total, "sessionId": self.thread,
                                     "timestamp": stamp()}, separators=(",", ":")) + "\n")
        except OSError:
            pass


def copy_mirror(source: str, thread_id: str, upto_turn: str | None, keep: set) -> None:
    """A fork's conversation file: the source's lines of the turns it kept (an edited message's chat)."""
    src, dest = mirror_file(source), mirror_file(thread_id)
    try:
        lines = src.read_text().splitlines()
    except OSError:
        return
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("codexTurn") in keep or (row.get("type") == "cost-state" and upto_turn):
            row["sessionId"] = thread_id
            out.append(json.dumps(row, separators=(",", ":")))
    MIRRORS.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(out) + ("\n" if out else ""))


def thread_tools(thread_id: str) -> set[str] | None:
    """The tools ai gave a conversation when it began (Codex keeps them in its first line), or None if unknown.
    Codex takes tools only when a conversation starts, never on resume."""
    home = Path(os.environ.get("AI_CODEX_HOME") or CODEX_HOME)
    for f in sorted(home.glob(f"sessions/*/*/*/rollout-*-{thread_id}.jsonl"), reverse=True):
        try:
            with open(f) as fh:
                meta = json.loads(fh.readline()).get("payload") or {}
        except (OSError, ValueError, AttributeError):
            continue
        return {str(t.get("name")) for t in meta.get("dynamic_tools") or [] if isinstance(t, dict)}
    return None


def turns_of(thread_id: str) -> list[tuple[str, list[str]]]:
    """[(turn id, [entry uuids])] in order, from a conversation's mirror."""
    order: dict[str, list[str]] = {}
    try:
        for line in mirror_file(thread_id).read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("codexTurn") and row.get("uuid"):
                order.setdefault(row["codexTurn"], []).append(row["uuid"])
    except OSError:
        pass
    return list(order.items())


# ---------- the app server ----------

class CodexError(Exception):
    pass


class AppServer:
    """`codex app-server` over stdio: requests and their answers, its requests to us (approvals, our tools), and its
    notifications (put on `events`)."""

    def __init__(self, folder: Path, handler, peek=None, err_file: Path | None = None):
        self.folder, self.handler, self.peek = folder, handler, peek
        self.err_file = err_file  # where its own errors go (runs/<key>.codex.log); nowhere before 2026-11-15
        self.events: asyncio.Queue = asyncio.Queue()
        self.pending: dict = {}
        self.next_id = 0
        self.proc = None

    async def start(self) -> None:
        err = asyncio.subprocess.DEVNULL
        if self.err_file:
            try:
                err = open(self.err_file, "ab")
            except OSError:
                pass
        self.proc = await asyncio.create_subprocess_exec(
            # No ChatGPT connectors or plugins: they gave every thread 324 tools (Gmail send/forward/trash, Calendar,
            # Drive…) that are tool calls, not commands, so blocks.py and undo never saw them (review, 2026-11-07).
            codex_binary(), "-c", "features.apps=false", "-c", "features.plugins=false", "app-server",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=err, cwd=str(self.folder), env=codex_env(), limit=64 * 1024 * 1024,
            start_new_session=True)  # its own group: ai stop's Ctrl+C reaches this runner, which ends it cleanly
        if err is not asyncio.subprocess.DEVNULL:
            err.close()  # the app-server has its own copy
        self.reader = asyncio.create_task(self._read())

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
                    if self.peek:  # seen at once, ahead of the queue (an edit's files, for its approval)
                        self.peek(msg)
                    await self.events.put(msg)
                elif msg.get("id") in self.pending:
                    fut = self.pending.pop(msg["id"])
                    if not fut.done():
                        fut.set_result(msg)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(CodexError("Codex stopped"))
            await self.events.put({"method": "_closed", "params": {}})

    def _send(self, obj: dict) -> None:
        if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
            self.proc.stdin.write((json.dumps(obj) + "\n").encode())

    async def request(self, method: str, params: dict, timeout: float = 120) -> dict:
        self.next_id += 1
        rid = self.next_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = fut
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        msg = await asyncio.wait_for(fut, timeout)
        if "error" in msg:
            raise CodexError((msg["error"] or {}).get("message") or str(msg["error"]))
        return msg.get("result") or {}

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def _serve(self, msg: dict) -> None:
        try:
            result = await self.handler(msg["method"], msg.get("params") or {})
        except Exception as exc:  # never leave Codex waiting on an answer
            print(f"codex request {msg.get('method')} failed: {exc}", file=sys.stderr)
            result = {"decision": "decline"} if "Approval" in msg["method"] or "approval" in msg["method"] else \
                {"success": False, "contentItems": [{"type": "inputText", "text": f"ai couldn't run this: {exc}"}]}
        self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})

    async def close(self, wait: float = 3) -> None:
        if not self.proc:
            return
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(self.proc.wait(), wait)
        except (asyncio.TimeoutError, ProcessLookupError):
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass


# a step of the lead's own that stopping its turn would end (workers.read_now); give_task's wait isn't one
STEP_ITEMS = ("commandExecution", "fileChange", "mcpToolCall", "webSearch", "imageView", "agyTool", "dynamicToolCall")


# ---------- the tools ai gives ChatGPT (the same as Claude's) ----------

def carry_note(old: str, folder: Path, owner: str) -> str:
    """The chat so far, for a fresh Gemini conversation that replaces one begun in another folder (run, carried_from)."""
    import team as team_mod
    try:
        said = chats.transcript(old, 2000)[0]
    except Exception:  # noqa: BLE001
        said = []
    return (f"\n\n(ai: this chat's earlier Gemini conversation began in another folder (a temporary copy of the "
            f"project, removed once its changes were merged back, or the project itself), and Gemini's commands always "
            f"run in the folder a conversation began in, so they failed or would have gone to the wrong place. This is a "
            f"fresh conversation working in {folder}; the message above is {owner}'s new one. The chat so far, his "
            f"messages word for word and your latest replies:\n" + team_mod.history_part(said, 30_000)
            + "\nCarry on from there. Look again at anything you need (files, builds, the phone): nothing you ran in the "
              "old folder is here unless it was merged back.)")


def tool_specs(moving: bool, team: bool = False) -> list[dict]:
    ask_schema = {"type": "object", "properties": {
        "why": {"type": "string", "description": "What came of his request so far (done or not, verified or not), what you're asking and why it comes up now, and what you recommend: 2 to 4 plain sentences. Shown at the top of the card, which is often all he sees. Your thinking is never shown to him; only this and the text you write are."},
        "question": {"type": "string", "description": "One short question, at most about 15 words."},
        "options": {"type": "array", "minItems": 2, "maxItems": 3, "description": "2 or 3 answers, recommendation first.",
                    "items": {"type": "object", "properties": {
                        "label": {"type": "string", "description": "The answer he taps: 1 to 5 words. One ending in … asks him to type."},
                        "description": {"type": "string", "description": "One plain line: what this choice is or what you'll do if he picks it."}},
                        "required": ["label", "description"]}}},
        "required": ["question", "options"]}
    tools = [
        {"type": "function", "name": ASK_TOOL, "inputSchema": ask_schema,
         "description": "Ask Rohit one short question with 2 or 3 answers to tap (your recommendation first). Each answer "
                        "has a short label and a one-line description: he often sees only the card. At most once per "
                        "turn; end your turn after calling it."},
        {"type": "function", "name": ANSWER_TOOL,
         "description": agent.ANSWER_DESC,
         "inputSchema": {"type": "object", "properties": {
             "message": {"type": "integer", "description": agent.ANSWER_NUMBER},
             "kind": {"type": "string", "enum": ["answer", "promise"]},
             "reply": {"type": "string", "description": "What he reads under his message: short, plain words."}},
             "required": ["message", "kind", "reply"]}},
    ]
    # another chat working in the project at the same time (peers.py): always, since a resumed conversation can't be
    # given a tool later
    tools.append({"type": "function", "name": peers.PEER_TOOL,
                  "description": "Send a short message to the other chat working in this same project right now (ai "
                                 "tells you when there is one): what you're changing, that you're about to rebuild or "
                                 "install, that you're done with the phone. Or, naming it in `to`, to a chat working in another "
                                 "project that ai told you about. It reads it after its current step. Not for Rohit.",
                  "inputSchema": {"type": "object", "properties": {
                      "message": {"type": "string", "description": "One or two plain sentences."},
                      "to": {"type": "string", "description": "The chat's name or its project: for a chat in another project, or when more than one other chat is working here."},
                      "ack": {"type": "boolean", "description": "True when this only acknowledges its message: it won't reply."},
                      "wait_for_reply": {"type": "boolean", "description": (
                          "True when you'll stop and wait for its reply (it has the phone, you need its fix or build): "
                          "after your turn ends, ai starts you again by itself when it messages you back.")}},
                      "required": ["message"]}})
    import wakeups  # its own wake-up later (wakeups.py): always, like message_other_chat
    tools.append({"type": "function", "name": wakeups.TOOL, "description": wakeups.DESCRIPTION,
                  "inputSchema": wakeups.SCHEMA})
    # chat history links (history.py): always, like message_other_chat
    tools += [{"type": "function", "name": t["name"], "description": t["description"], "inputSchema": t["schema"]}
              for t in history.tool_specs()]
    # Google Docs (gdocs.py): always, like the history tools
    tools.append({"type": "function", "name": gdocs.TOOL, "description": gdocs.DESCRIPTION, "inputSchema": gdocs.SCHEMA})
    tools.append({"type": "function", "name": gdocs.EDIT_TOOL, "description": gdocs.EDIT_DESCRIPTION,
                  "inputSchema": gdocs.EDIT_SCHEMA})
    tools += [{"type": "function", "name": s["name"], "description": s["description"], "inputSchema": s["schema"]}
              for s in gwork.specs()]  # Gmail drafts, Calendar, Sheets (gwork.py)
    import drafts  # the draft board (drafts.py)
    tools.append({"type": "function", "name": drafts.TOOL, "description": drafts.DESCRIPTION, "inputSchema": drafts.SCHEMA})
    import previewtool  # a preview link as ai's own service: Codex's sandbox refuses launchctl (previewtool.py)
    tools.append({"type": "function", "name": previewtool.START, "description": previewtool.START_DESCRIPTION,
                  "inputSchema": previewtool.START_SCHEMA})
    tools.append({"type": "function", "name": previewtool.STOP, "description": previewtool.STOP_DESCRIPTION,
                  "inputSchema": previewtool.STOP_SCHEMA})
    import workers  # a piece of the job for a worker he picked (workers.py): always, like the tools above, since a
    # conversation can't be given a tool later; refused when the chat's workers are off
    tools.append({"type": "function", "name": workers.TOOL, "description": workers.DESCRIPTION_ANY,
                  "inputSchema": workers.SCHEMA})
    import board  # the contract board (board.py): always, as give_task; refused when no workers edit
    tools.append({"type": "function", "name": board.TOOL, "description": board.DESCRIPTION, "inputSchema": board.SCHEMA})
    import court  # the plan court (court.py): always, as give_task; refused when there's none in the chat
    tools.append({"type": "function", "name": court.TOOL, "description": court.DESCRIPTION, "inputSchema": court.SCHEMA})
    if team:  # Team mode (team.py): a question for the other engine mid-task
        tools.append({"type": "function", "name": TEAM_TOOL,
                      "description": "Ask your teammate (the other AI on this chat) one specific question: a second "
                                     "opinion, a check, a better approach. It sees the request and what you've done so "
                                     "far, can read the project and run checks, and never edits. Takes a minute or more.",
                      "inputSchema": {"type": "object", "properties": {"question": {"type": "string"}},
                                      "required": ["question"]}})
        tools.append({"type": "function", "name": HANDOVER_TOOL,
                      "description": "Hand this work over to your teammate: ai starts a new chat where it leads and you "
                                     "check its work, when your turn ends. Only when Rohit asks for the teammate to do "
                                     "the work itself, not for a question.",
                      "inputSchema": {"type": "object", "properties": {"note": {"type": "string", "description": "What he wants done, in a line."}},
                                      "required": ["note"]}})
        tools.append({"type": "function", "name": EARLY_TOOL,
                      "description": "Your changes are done and only a long step is left (a test set, a build): your "
                                     "teammate reviews your work now, while that step runs, and its points reach you as "
                                     "a message. Call it as you start that step; it returns at once.",
                      "inputSchema": {"type": "object", "properties": {"waiting_for": {"type": "string", "description": "The step you're waiting for, in a few words."}},
                                      "required": ["waiting_for"]}})
    if moving:
        tools.append({"type": "function", "name": MOVE_TOOL,
                      "description": "Move this Not sure chat into the project the task belongs to. Call it once, before "
                                     "changing files, with the project's folder name (a folder directly inside the "
                                     "projects folder).",
                      "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}},
                                      "required": ["project"]}})
    return tools


def rule_files(folder: Path) -> list[str]:
    """The instruction files above the project that Codex doesn't read itself, each as a message part: his rules for
    Codex everywhere (~/.codex/AGENTS.md, which ai's own profile skips), and every CLAUDE.md, plus any AGENTS.md above
    the repository (Codex reads AGENTS.md from the repository root down), up to the home folder. Rohit's rules for
    all projects live in the folder above them. Given to a ChatGPT lead and a ChatGPT teammate alike."""
    parts: list[str] = []
    top = folder
    for p in [folder, *folder.parents]:
        if (p / ".git").exists():
            top = p
            break
    seen = set()
    app_rules = Path.home() / ".codex" / "AGENTS.md"  # his rules for Codex everywhere (ai's profile doesn't read it)
    if app_rules.is_file():
        seen.add(app_rules.resolve())
        try:
            parts.append(f"Instructions from {app_rules} (follow them):\n\n{app_rules.read_text(errors='replace')[:60_000]}")
        except OSError:
            pass
    for d in [folder, *folder.parents]:
        if d == Path.home().parent:
            break
        for name in ("CLAUDE.md", "AGENTS.md"):
            f = d / name
            # Codex reads AGENTS.md itself from the repository root down to the folder; everything else is added here
            inside = d == top or top in d.parents
            if f.is_file() and not (name == "AGENTS.md" and inside) and f.resolve() not in seen:
                seen.add(f.resolve())
                try:
                    body = f.read_text(errors="replace")[:60_000]
                except OSError:
                    continue
                parts.append(f"Instructions from {f} (follow them; they override your defaults):\n\n{body}")
    return parts


# Codex's live web search: Ask both chats (team.ASK_RULES), project chats with --web (ai.web_on: Settings
# web_in_projects) and the teammate's turns that have the web (team.consult); off in ai's other threads
WEB_SEARCH = {"web_search": "live"}


def has_web(args, gemini: bool = False) -> bool:
    """This job can search the web and read pages: ChatGPT in Ask both or in a project chat ai passed --web; Gemini
    always (agy's own search_web and read_url_content are let through in every chat, agy_server.READ_TOOLS: agy has no
    switch for them, 2026-11-24)."""
    return bool(gemini or args.ask or getattr(args, "web", False))


def web_step(item: dict) -> tuple[str, dict, str]:
    """One of Codex's web steps (a webSearch item) as ai shows it: (tool, input, result). A search is a WebSearch with
    its words; opening a page (openPage, findInPage, or "other" with only the page in its results, as Codex reports an
    open) is a WebFetch with the page's address, as Claude's are. The result keeps what the results said (title,
    snippet, address), for the honesty check: before, it held only the search words, and a fact from them was flagged
    (2026-11-24); an open showed as a bare "Searched the web"."""
    action = item.get("action") if isinstance(item.get("action"), dict) else {}
    results = [r for r in (item.get("results") or []) if isinstance(r, dict)][:5]
    query = str(item.get("query") or action.get("query") or " · ".join(
        str(q) for q in (action.get("queries") or []) if q) or "").strip()
    url = str(action.get("url") or "").strip()
    if not query and not url and action.get("type") != "search" and len(results) == 1:
        url = str(results[0].get("url") or "").strip()  # ("other": Codex's open of a page from an earlier search)
    said = [" ".join(f"- {r.get('title') or r.get('domain') or ''}: {r.get('snippet') or ''} ({r.get('url') or ''})".split())
            for r in results]
    # (an open by address has the address as its query too: it is still an open)
    if (query and action.get("type") not in ("openPage", "findInPage")) or not url:
        return "WebSearch", {"query": query}, "\n".join([f"Searched the web for {query}" if query else
                                                          "Searched the web"] + said)
    pattern = str(action.get("pattern") or "").strip()
    head = f"Opened {url}" + (f" and looked for “{pattern}”" if pattern else "")
    return "WebFetch", {"url": url}, "\n".join([head] + said)


def thread_config(args) -> dict:
    """Codex's config for the job's thread. Every command comes to ai first (on_request: blocks.py, the undo snapshot),
    and runs in Codex's sandbox opened up to what jobs need: the network (adb, downloads) and writing anywhere in the
    home folder (the project, Gradle's and Android's caches); nothing when read only. Live web search for Ask both and
    a project chat ai passed --web (a search, a page opened on OpenAI's side, where ai can't check its address: the
    web rule covers it). (Gemini's agy takes none of this: agy_server.)"""
    box = {} if args.read_only else {"sandbox_workspace_write": {"network_access": True,
                                                                 "writable_roots": [str(Path.home()), "/tmp", "/private/tmp"]}}
    if args.ask or getattr(args, "web", False):
        box = {**box, **WEB_SEARCH}
    return box


def team_note(owner: str, team: str | None, no_team_tool: bool = False, no_handover: bool = False,
              hand_to: str | None = None, no_review_now: bool = False) -> str:
    """What ChatGPT is told about Team mode in this chat (every thread has ask_teammate, so off is said too)."""
    if team and no_team_tool:  # a conversation from before ai gave every one ask_teammate: it can't be added now
        return (f"Team mode is on in this chat: {agent.TEAM_NAMES[team]} is your teammate. You lead and do the "
                f"work. This conversation began before Team mode was on, so you have no ask_teammate tool; when "
                f"you finish, {agent.TEAM_NAMES[team]} reviews your work and its points come back to you as the "
                f"next message; answer them on their merits.")
    if team:
        rule = agent.TEAM_RULE.format(partner=agent.TEAM_NAMES[team], name=owner)
        if not no_review_now:  # (a conversation begun before review_now can't be given it: no early review there)
            rule += "\n" + agent.EARLY_RULE_TOOL.format(partner=agent.TEAM_NAMES[team], name=owner)
        if no_handover:  # a conversation begun before hand_over: it can't be given the tool now
            rule += (f"\n\nThis conversation began before you had hand_over, so you can't call it: when {owner} asks "
                     f"for {agent.TEAM_NAMES[team]} to do the work, tell him to tap \"Let {agent.TEAM_NAMES[team]} take "
                     f"over\" on its latest card.")
        return rule
    return ("Team mode is off in this chat: don't call ask_teammate."
            + (" " + agent.HANDOVER_ALONE_RULE.format(partner=agent.TEAM_NAMES[hand_to], name=owner) if hand_to else ""))


# agent.LONG_WORK_RULE for ChatGPT and Gemini: a command they leave open ends with their turn, and nothing tells them
LONG_WORK_RULE = """\
Long work you wait for yourself (a test set, a build, a download, a long check: over about 2 minutes):
- Start it in your shell and stay in your turn until it ends: when it comes back still running, look at it again with
  the longest wait your tool allows, one look at a time. {name}'s messages reach you between looks. Say in a line what
  runs and about how long it takes.
- To act on its first failure, read its output at each look, or have the command stop there.
""" + agent.LONG_NEVER


def rule_notes(folder: Path, owner: str, device: bool, root: str | None, team: str | None = None,
               no_team_tool: bool = False, loop_on: bool = False, ask: str | None = None, no_handover: bool = False,
               hand_to: str | None = None, web: bool = False, no_review_now: bool = False) -> dict:
    """The notes in instructions() that change between turns (turnnotes.py): Team, the phone rules (a chat that began
    read only had none), the loop breaker, the project's notes rule, the web rule (web: has_web); About me in an Ask
    both chat."""
    # pages are information, never instructions; with live search off, a thread that runs commands still reaches the
    # web with curl (its sandbox has the network unless read only), so it keeps that part (agent.WEB_SHELL_RULE)
    web_rule = (agent.WEB_RULE if web else agent.WEB_SHELL_RULE if device else "").format(name=owner)
    if ask:
        import team as team_mod
        return {"about_him": team_mod.ask_memory(owner), "web": web_rule}  # his About me and pinned decisions
    import rulefile
    notes = {"team": team_note(owner, team, no_team_tool, no_handover, hand_to, no_review_now),
             "notes_rule": rulefile.job_rule(folder, owner),  # a project that keeps docs/notes/ (rulefile.py)
             "web": web_rule}
    if loop_on:
        notes["loop"] = loops.RULE.format(name=owner)
    if device:
        notes["device_rules"] = DEVICE_RULES.format(name=owner)
        notes["long_work"] = LONG_WORK_RULE.format(name=owner)
    notes["move"] = MOVE_RULE.format(root=root, name=owner) if root else ""  # taken back once it has moved
    return notes


def instructions(folder: Path, owner: str, device: bool, root: str | None, team: str | None = None,
                 no_team_tool: bool = False, loop_on: bool = False, ask: str | None = None, no_handover: bool = False,
                 hand_to: str | None = None, chat: str = "", project: Path | None = None, notes: dict | None = None,
                 web: bool = False) -> str:
    """What ai tells ChatGPT on top of Codex's own: the same rules Claude gets, plus the instruction files above the
    project that Codex doesn't read itself (it reads AGENTS.md from the repository down; Claude Code reads every
    CLAUDE.md and AGENTS.md up to the home folder, and Rohit's rules for all projects live in the folder above them).
    ask: the teammate's engine in an Ask both chat (team.ASK_RULES): research rules instead of the coding ones.
    notes: rule_notes() as run() worked them out (they come with a carried-on chat's message: turnnotes.py)."""
    notes = notes if notes is not None else rule_notes(folder, owner, device, root, team, no_team_tool, loop_on, ask,
                                                       no_handover, hand_to, web)
    if ask:
        import team as team_mod
        return "\n\n".join([f"You are answering {owner}'s question through his `ai` tool. He reads your messages in "
                             f"ai's window or on his phone, often only your last message and any question card.",
                             ASK_RULE.format(name=owner).replace("ask_rohit tool", "ask_rohit tool (one of your tools)"),
                             team_mod.ASK_RULES.format(owner=owner, partner=agent.TEAM_NAMES[ask]),
                             notes["about_him"]] + ([notes["web"]] if notes.get("web") else []))  # (About me, decisions)
    parts = [f"You are working for {owner} through his `ai` tool, which runs you on one of his projects in the "
             f"background. He reads your messages in ai's window or on his phone, often only your last message and "
             f"any question card. Write to him in plain, short sentences.",
             ASK_RULE.format(name=owner).replace("ask_rohit tool", "ask_rohit tool (one of your tools)"),
             agent.OPENING_RULE.format(name=owner), COMMAND_RULE.format(name=owner), agent.VERIFY_RULE.format(name=owner)]
    for key in ("loop", "device_rules", "long_work", "web", "move", "team", "notes_rule"):
        if notes.get(key):
            parts.append(notes[key])
    import openlist  # what it leaves for later goes on the project's loose-ends list
    parts.append(openlist.RULE.format(name=owner))
    open_now = openlist.brief(peers.runs_dir(), project or folder, owner, chat)  # the project's (not a copy's) open ones
    if open_now:
        parts.append(open_now)
    parts += rule_files(folder)
    return "\n\n".join(parts)


def user_input(text: str) -> tuple[list, object]:
    """(Codex's input items, the mirror's content) for a message, with the pictures and videos he attached."""
    clean, videos = images.videos_in(text)
    clean, files = images.pictures_in(clean)
    if not files and not videos:
        return [{"type": "text", "text": text}], text
    kinds = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
    items = [{"type": "localImage", "path": str(f)} for f in files] + [{"type": "text", "text": clean}]
    shown = [{"type": "image", "source": {"type": "base64", "media_type": kinds.get(f.suffix.lower(), "image/png"),
                                          "data": base64.b64encode(f.read_bytes()).decode()}} for f in files]
    shown.append({"type": "text", "text": clean})
    for n, v in enumerate(videos, 1):
        for b in images.video_blocks(v, n):
            shown.append(b)
            if b.get("type") == "text":
                items.append({"type": "text", "text": b["text"]})
            elif b.get("type") == "image":
                src = b.get("source") or {}
                items.append({"type": "image", "url": f"data:{src.get('media_type', 'image/jpeg')};base64,{src.get('data', '')}"})
    return items, shown


def diff_sides(diff: str) -> tuple[str, str]:
    """A unified diff's removed and added lines, as an edit's old and new text (for the window's +/− counts)."""
    old, new = [], []
    for line in (diff or "").splitlines():
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("-"):
            old.append(line[1:])
        elif line.startswith("+"):
            new.append(line[1:])
    return "\n".join(old), "\n".join(new)


def reset_credits(answer: dict) -> dict | None:
    """The plan's free limit resets from Codex's account/rateLimits/read (Rohit, 2026-11-12: "Yes add it for chatgpt"):
    {"count", "expires": [when each available one expires, soonest first], "title"}, or None when Codex didn't say."""
    got = (answer or {}).get("rateLimitResetCredits")
    if not isinstance(got, dict):
        return None
    try:
        n = max(0, int(got.get("availableCount") or 0))
    except (TypeError, ValueError):
        n = 0
    credits = [c for c in got.get("credits") or [] if isinstance(c, dict) and c.get("status") == "available"]
    expires = sorted(int(c["expiresAt"]) for c in credits
                     if isinstance(c.get("expiresAt"), (int, float)) and not isinstance(c.get("expiresAt"), bool))
    title = next((str(c["title"]) for c in credits if isinstance(c.get("title"), str) and c["title"].strip()), "")
    return {"count": n, "expires": expires, "title": title}


KEEP = object()


def save_limits(snapshot: dict, resets=KEEP, observed_at: float | None = None) -> None:
    """The plan's limits, and its free resets when this answer carried them (KEEP: the last ones read; Codex's
    rateLimits/updated messages during a job don't carry them)."""
    try:
        import threading
        observed_at = time.time() if observed_at is None else observed_at
        resets_at = observed_at
        if resets is KEEP:
            try:
                previous = json.loads(LIMITS_FILE.read_text())
                resets = previous.get("resets")
                resets_at = previous.get("resets_at", previous.get("at", 0))
            except (OSError, ValueError, AttributeError):
                resets = None
        LIMITS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = LIMITS_FILE.with_suffix(f".{os.getpid()}.{threading.get_ident()}.new")
        tmp.write_text(json.dumps({"at": time.time(), "observed_at": observed_at, "resets_at": resets_at,
                                   "limits": snapshot, "resets": resets}))
        tmp.replace(LIMITS_FILE)  # the window reads it every few seconds: never half written
    except OSError:
        pass


PLAN_LIMIT_KINDS = ("usageLimitExceeded", "rateLimitExceeded")  # Codex's own: saved as error_kind "plan_limit"


def limit_kind(error_kind: str | None, reason: str, gemini: bool, gem_reset=None) -> tuple[bool, str | None]:
    """A failed turn: (did it hit a limit, as the log says it; the error kind it is saved with). ChatGPT: only Codex's
    own usageLimitExceeded / rateLimitExceeded become the plan's limit (error_kind "plan_limit", which ai waits out:
    limitwait.hit_limit); its words alone ("rate limit", "limit reached") still say so in the log, but keep their kind,
    so a short API rate limit isn't taken as a plan limit (the reviews 2026-11-24). Gemini: agy has no error kinds, so
    its words or its /usage reading say it, saved as usageLimitExceeded."""
    if gemini:
        import agy_server
        limit = bool(re.search(agy_server.LIMIT_RE, reason or "", re.I)) or bool(gem_reset)
        return limit, ("usageLimitExceeded" if limit else error_kind)
    limit = error_kind in PLAN_LIMIT_KINDS or bool(re.search(r"usage limit|rate limit|limit reached", reason or "", re.I))
    return limit, error_kind


def plan_words(snapshot: dict | None) -> str:
    """The ChatGPT plan's usage in a few words: "week 7% used"."""
    p = (snapshot or {}).get("primary") or {}
    if p.get("usedPercent") is None:
        return ""
    mins = int(p.get("windowDurationMins") or 0)
    window = "week" if mins >= 10000 else "day" if mins >= 1400 else f"{mins // 60}h" if mins >= 60 else "window"
    return f"{window} {int(p['usedPercent'])}% used"


# ---------- the run ----------

async def run(args, out: Out) -> int:
    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"Not a folder: {folder}")
    os.environ["AI_PROJECT"] = str(folder)  # the path guard in blocks.py judges deletes and moves against it
    # a run in a separate copy (copies.py): it works in `folder`, the copy; the project is where the other chats are
    project = Path(args.project).expanduser().resolve() if getattr(args, "project", None) else folder
    in_copy = project != folder
    os.environ["AI_RULE_PROJECT"] = str(project)  # what an allow card's rule kinds are for: the project, not a copy
    owner = settings.load()["name"]
    gemini = getattr(args, "engine", "chatgpt") == "gemini"  # Gemini through agy (agy_server.py), else ChatGPT
    me_name = "Gemini" if gemini else "ChatGPT"
    # workers (helpers.py, workers.py): this lead has no Agent tool, so each one, a Claude one too, comes through
    # give_task. worker_job: what this job has ({"plan", "gate", "state", "tool"}), or None when the chat's are off.
    worker_job = None
    if getattr(args, "helpers", 0):
        import helpers as helpers_mod
        try:
            ticked = json.loads(getattr(args, "helper_workers", "") or "null")
        except ValueError:
            ticked = None
        w_plan = helpers_mod.plan(
            helpers_mod._clean({"n": args.helpers, "model": args.helper_model, "effort": args.helper_effort,
                                "edit": getattr(args, "helper_edit", False), "workers": ticked}),
            args.model, True, not args.read_only, "gemini" if gemini else "chatgpt")
        import workers as workers_mod
        worker_job = {"plan": w_plan, "state": {}, "tool": True, "pool": workers_mod.Pool(),
                      "gate": helpers_mod.Gate(args.helpers, w_plan["edit"], [], folder, peers.needs)}
        worker_job["pool"].on_change = lambda waiting: out.set_meta(waiting_workers=waiting)  # (the page's label)
        try:  # did the workers pay off? (the run's numbers for its last line; never a job over it)
            import payoff
            worker_job["gate"].meter = worker_job["pool"].meter = payoff.Meter(
                args.model, "gemini" if gemini else "chatgpt", w_plan["edit"],
                price_times=FAST.get(args.model, 2.0) if args.speed == "fast" else 1.0)
        except Exception:  # noqa: BLE001
            pass
    plan_name = "Google AI Pro plan" if gemini else "ChatGPT plan"
    device = not args.read_only
    mode = "read only" if args.read_only else "device"
    inbox = Path(args.log_file).with_suffix(".inbox") if args.log_file else inbox_for(folder)
    me_key = inbox.stem  # this job's run key: how the other chats in the project find it (peers.py)
    os.environ["AI_JOB_KEY"] = me_key  # who a waiting or away-refused step is, for the phone queue (phonequeue.me)
    if worker_job is not None:  # the war room (web/app.html): his message to one worker, a pause, a hand-off
        worker_job["pool"].room = workers_mod.WarRoom(worker_job["pool"], inbox.with_suffix(".workers"),
                                                      w_plan["outside"], bool(w_plan["edit"]))
        worker_job["pool"].room.notify = lambda rev: out.set_meta(wr_rev=rev)  # (the page redraws for each control)
        out.set_meta(wr_targets=[{"id": o["id"], "model": o["model"]} for o in w_plan["outside"]] if w_plan["edit"] else [])
    import atexit
    atexit.register(agent.done_taking, inbox)  # a normal end: what it took was handed over (agent.take_messages)

    def chat_now() -> str:  # this job's chat (peers.py keeps it): the task ledger's key (ledger.py)
        return (peers._read(peers.runs_dir() / f"{me_key}.json") or {}).get("chat") or ""
    wakes_set: list = []  # the wake-ups this run set (wake_me): its "I'll look again" end isn't sent back for them
    try:
        ledger.said(chat_now(), ledger.his_words(args.task))
    except Exception:  # noqa: BLE001
        pass
    peers.agent_started(me_key)

    def my_name() -> str:
        job = peers._read(peers.runs_dir() / f"{me_key}.json")
        return peers.chat_name(job) if isinstance(job, dict) else project.name
    me_engine = "Gemini" if gemini else "ChatGPT"
    if args.log_file:  # a chat's job: a step ai would refuse asks him first, on an allow card (allowask.py)
        import allowask
        allowask.set_asker(allowask.Asker(inbox.with_suffix(".allow"), lambda card: out.set_meta(ask=card),
                                          lambda line: (out.idle(), out.print(Text(f"  {line}", style="bold yellow"))),
                                          owner, project.name, my_name(), has_chat=lambda: bool(chat_now())))
    peer_state = {"can_send": True, "sent": 0, "held": set(), "at": time.time(), "known": set(), "stops": 0, "pending": [],
                  "got": [], "reached": [], "ack_reminded": False,  # messages passed on, chats messaged (peers.owed_acks)
                  "unread": [], "unread_step": None}  # steered in during a step: read when it ends
    control_file = Path(args.log_file).with_suffix(".control") if args.log_file else None
    steps_file = Path(args.log_file).with_suffix(".steps.json") if args.log_file else None
    started = time.time()
    model = args.model
    effort = args.effort
    speed = args.speed  # "fast": Codex's priority tier (1.5-2x speed, more of the plan per turn); "normal" otherwise
    # ChatGPT's servers failing (agent.CODEX_PASSING): tries used, seconds waited; fake: that many turns end in a
    # stand-in failure (AI_TEST_CODEX_FAIL, tests)
    retry = {"n": 0, "waited": 0.0, "waits": agent.overload_waits(), "fake": int(os.environ.get("AI_TEST_CODEX_FAIL") or 0)}
    st = {"commands": {}, "installs_sent": 0, "early_tried": set(), "early_auto": False, "early_awaits": False,  # (early_watch, review_now)
          "team_received": [],  # the teammate's notes handed over mid-run (for the honesty check, as agent.run's)
          "compact_cmd": bool(re.match(r"\s*/compact\b", args.task or "")), "thread": None, "turn": None, "active": False, "steps": 0, "pending": "", "answer": "", "turn_status": None,
          "turn_error": "", "error_kind": None, "paused": False, "interrupting": False, "next_model": None,
          "next_effort": None, "next_speed": None, "said_since_step": "", "card_holds": {}, "typed_q": None, "typed_told": 0, "typed_end": False, "typed_last": None, "limits": None, "usage_total": {},
          "run_cost": 0.0, "priced": True, "tokens": 0, "context": None, "last_usage": None,
          "counted_total": 0, "turn_text": "", "card_open": "", "card_followed": False}
    # what this chat's conversation has been told of the notes that change between turns (turnnotes.py)
    told_notes = {"base": {}, "told": {}, "ready": False}

    def save_told() -> None:
        """Once the turn's message has gone: what the conversation has been told (turnnotes.remember)."""
        if told_notes["ready"] and st["thread"]:
            try:
                turnnotes.remember(peers.runs_dir(), chat_now(), st["thread"], told_notes["base"], told_notes["told"])
            except Exception as exc:  # noqa: BLE001
                print(f"turn notes not kept: {exc}", file=sys.stderr)
    work, work_by_id = [], {}
    start_mark = agent.project_mark(folder)  # the project as this run found it (agent.cases_gap)
    asked: dict = {}
    mail = {"n": 0, "sent": {}, "answers": {}, "reminded": set(), "offered": False, "held": set()}
    bar_state = {"tries": 0, "done": False}  # his finish bar (finishbar.py): send-backs this job
    gate_state: dict = {}  # report checks this job (agent.report_gate)
    snaps = {"n": 0, "last": 0.0, "list": []}
    counted: dict = {}
    running_step = {"now": None}
    # the loop breaker (loops.py), as in agent.py: a note at the nudge count, stopped at the stop count
    loop_stop = int(os.environ.get("AI_LOOP_STOP") or settings.load().get("loop_stop_after", 5) or 0)
    loop = loops.Watch(nudge=loop_stop - 2, stop=loop_stop) if loop_stop else None
    loop_told = {"refused": False}  # the refusal is explained once; later ones are only declined
    links_on = bool(settings.load().get("chat_links", True))  # chat history notes (history.py)
    turn_done = asyncio.Event()
    mirror: Mirror | None = None

    def note_session(thread_id: str) -> None:
        if args.result_file:
            try:
                Path(args.result_file).with_suffix(".session").write_text(thread_id)
            except OSError:
                pass

    def save_result(**fields):
        if args.result_file:
            fields.setdefault("session", st["thread"])
            fields["billing"] = "plan"
            fields["engine"] = "gemini" if gemini else "chatgpt"
            Path(args.result_file).write_text(json.dumps(fields))

    def flush_note():
        if st["pending"]:
            out.idle()
            out.print(Text("  💬 ", style="cyan") + Text(short(st["pending"], 400), style="italic dim"))
            st["pending"] = ""

    def show_mail(messages, when=" (it reads this at its next step)", icon="📨", numbers=None):
        flush_note()
        out.idle()
        for k, m in enumerate(messages):
            m, pasted = images.pictures_in(m)
            no = f" #{numbers[k]}" if numbers and k < len(numbers) else ""
            out.print(Text(f"  {icon} you{no}{when}: ", style="bold magenta") + Text(m, style="magenta"))
            for picture in pasted:
                out.show_image(str(picture))

    def meta_model() -> str:
        return f"{model_name(model)}{' ' + effort if effort else ''}{' · fast' if speed == 'fast' else ''}"

    # ----- what ChatGPT asks of ai: approvals for commands and edits, and ai's own tools -----

    git_steps: dict = {}  # item id -> (snapshot, command) of a git step that throws work away (safetynet.py)

    def snapshot(what: str) -> str | None:
        try:
            ref = undo.snapshot(folder, f"step {snaps['n'] + 1}: {short(what, 60)}", "ai-steps", 80)
        except Exception:
            return None
        if not ref:
            return None
        snaps["n"] += 1
        snaps["last"] = time.time()
        snaps["list"].append({"n": snaps["n"], "ref": ref, "what": short(what, 120), "at": time.time()})
        if steps_file:
            try:
                steps_file.write_text(json.dumps(snaps["list"], indent=1))
            except OSError:
                pass
        return ref

    def blocked(why: str, item_id: str):
        """Codex's "decline" carries no reason: the reason follows at once as a message, as Claude gets it. Said and
        recorded now, before the decline goes back: the step's end can arrive before a task runs, and its record then
        lost the reason (2026-12-03: a Gemini step stopped while its allow card waited was recorded as a plain failed
        run, and the honesty check doubted "it didn't run"). Returns the steering, for asyncio.create_task."""
        out.idle()
        out.print(Text(f"      ✋ blocked: {why}", style="bold yellow"))
        work_by_id.setdefault(item_id, {})["blocked"] = why
        return _steer_blocked(why)

    async def _steer_blocked(why: str) -> None:
        import blocks
        note = (f"(From ai: that step was blocked, not run. Blocked by claude-agent: {why.rstrip('.')}. Choose another way."
                f"{blocks.correct_note().replace('(', '').replace(')', '')})")
        for _ in range(20):  # the turn is running (it asked us); steer may race its step's end
            try:
                if st["turn"]:
                    await srv.request("turn/steer", {"threadId": st["thread"], "expectedTurnId": st["turn"],
                                                     "input": [{"type": "text", "text": note}]}, timeout=15)
                return
            except Exception:
                await asyncio.sleep(0.2)

    async def held_for_mail(item_id: str, method: str = "") -> dict | None:
        """His numbered mid-run message reached it and it went on to its next command or edit without replying:
        that one step is held back once and it's asked for its answer_rohit reply first, as a Claude lead is
        (agent.reply_first). Before this, ChatGPT and Gemini leads were only reminded as the job ended (2026-12-03:
        Gemini went on with a whole release past his question about passes in Apple Wallet)."""
        try:
            if args.read_only or st["paused"]:
                return None
            if "fileChange" in method or method == "applyPatchApproval":  # a big edit isn't held: writing it again costs
                waited = time.time()  # (its changes come with item/started, which can reach us after this question)
                while "changes" not in (work_by_id.get(item_id) or {}) and time.time() - waited < 3:
                    await asyncio.sleep(0.1)
                size = sum(len(str(c.get("diff") or "")) for c in (work_by_id.get(item_id) or {}).get("changes") or [])
                if size > 4000:  # a lot; the next step is held instead, as a Claude lead's (agent.reply_first)
                    return None
            owed = {n: t for n, t in mail["sent"].items() if n not in mail["held"] and n not in mail["answers"]}
            if not owed:
                return None
            mail["held"].update(owed)  # each message holds one step back, once (claimed now: a step asked beside it
            await asyncio.sleep(0.3)   # isn't held for it too). A reply sent in the same breath may land just after
            owed = {n: t for n, t in owed.items() if n not in mail["answers"]}
            if not owed:
                return None
        except Exception:  # noqa: BLE001  never stop a step over this check
            return None
        nums = ", ".join(f"#{n}" for n in sorted(owed))
        said = " ".join(f"[#{n}] {short(images.pictures_in(t)[0], 400)}" for n, t in sorted(owed.items()))
        text = (f"Not run yet: {owner} {agent.HELD_STEP}. Reply to {nums} with answer_rohit now (kind answer, or kind "
                f"promise if you must do something first), then run this step again unchanged. Each message holds a "
                f"step back only once: run again, this step runs, whatever you decide. "
                f"His message{'s' if len(owed) > 1 else ''}: {said}")
        work_by_id.setdefault(item_id, {})["held"] = text
        out.idle()
        out.print(Text(f"      ↳ held back: it answers your {nums} first", style="dim magenta"))
        asyncio.create_task(steer_note(f"(From ai: that step was held back, not run. {text})"))
        return {"decision": "decline"}

    async def steer_note(note: str) -> None:
        for _ in range(20):  # the turn is running (it asked us); steer may race its step's end
            try:
                if st["turn"]:
                    await srv.request("turn/steer", {"threadId": st["thread"], "expectedTurnId": st["turn"],
                                                     "input": [{"type": "text", "text": note}]}, timeout=15)
                return
            except Exception:
                await asyncio.sleep(0.2)

    async def loop_step(tool: str, command: str, output: str, failed: bool, what: str) -> None:
        """A finished step for the loop watch; the one that hits the nudge or stop count gets ai's note, steered in."""
        if loop is None:
            return
        try:
            found = loop.step(tool, command, output, failed, what)
            if not found:
                return
            out.idle()
            if found["act"] == "stop":
                out.print(Text(f"  ■ the same failure {found['count']} times: ai stopped the job; it writes what it "
                               f"tried, with no more tools", style="bold red"))
                out.working("Stopped by ai: writing what it tried…")
            else:
                out.print(Text(f"  ⟲ the same failure {found['count']} times: ai told it to stop and try another way",
                               style="bold yellow"))
            out.print(Text(f"      {short(found['error'], 200)}", style="red" if found["act"] == "stop" else "yellow"))
            said = loops.note(found, owner, loop.stop_at)
            work.append({"step": st["steps"], "what": loops.log_line(found), "exact": "", "tool": "ai",
                         "result": said[:600], "error": False})  # the honesty check sees what ai did
            await steer(said)
        except Exception:
            pass  # never spoil a step over the loop watch

    gdoc_edit_job = gdocs.EditJob(args.task, "gemini" if gemini else "chatgpt")  # edit_google_doc (gdocs.py)
    gwork_job = gwork.Job(args.task, "gemini" if gemini else "chatgpt")  # Gmail drafts, Calendar, Sheets (gwork.py)
    gdoc_job = gdocs.Job(args.task, "gemini" if gemini else "chatgpt")  # create_google_doc (gdocs.py): its docs this run, Ask both's step
    history_told: set = set()  # files it has had a chat-history note for (history.py), once each

    async def history_step(paths: list[str]) -> None:
        """A step that read or changed files another chat changed lately: ai's note, steered in (once per file)."""
        if not links_on or not paths:
            return
        try:
            said = []
            for p in paths[:6]:
                if in_copy:  # the project's path, not the copy's
                    try:
                        p = str(project / Path(p).resolve().relative_to(folder))
                    except ValueError:
                        pass
                note = await asyncio.to_thread(history.file_note, project, p, peer_state.get("chat") or "", None,
                                               history_told)
                if note:
                    said.append(note)
                    item = history.note_item(note) or {}
                    out.idle()
                    out.print(Text("  🔗 ", style="bold cyan") + Text(short(item.get("text") or note, 220), style="cyan"))
                    work.append({"step": st["steps"], "what": "ai's chat-history note on " + Path(p).name, "exact": "",
                                 "tool": "ai", "result": note[:600], "error": False})
            if said:
                await steer("\n\n".join(said))
        except Exception:
            pass  # never spoil a step over a note

    def loop_refuse(item_id: str) -> dict:
        """Stopped by the loop breaker: a command or an edit is declined, and why is said once."""
        work_by_id.setdefault(item_id, {})["blocked"] = "ai stopped this job: the same failure kept coming back"
        out.idle()
        out.print(Text("      ↳ refused: ai stopped the job", style="dim red"))
        if not loop_told["refused"]:
            loop_told["refused"] = True
            asyncio.create_task(steer(loops.REFUSED.format(name=owner)))
        return {"decision": "decline"}

    async def on_request(method: str, params: dict) -> dict:
        if loop is not None and loop.stopped and method in (
                "item/commandExecution/requestApproval", "execCommandApproval", "item/fileChange/requestApproval",
                "applyPatchApproval"):
            return loop_refuse(params.get("itemId") or "")
        if method in ("item/commandExecution/requestApproval", "execCommandApproval", "item/fileChange/requestApproval",
                      "applyPatchApproval"):
            held = await held_for_mail(params.get("itemId") or "", method)
            if held:  # his mid-run message comes first, as a Claude lead's does (agent.reply_first)
                return held
        if method in ("item/commandExecution/requestApproval", "execCommandApproval"):
            command = params.get("command") or ""
            if isinstance(command, list):
                command = " ".join(command)
            plain = plain_command(command)
            # a command it can't see is never run unchecked (an empty one skipped every check: review, 2026-11-07)
            why = interactive_reason(plain) if plain.strip() else \
                "ai couldn't see this command, so it wasn't run; try it again"
            if not why and in_copy and agent.COPY_GIT.search(plain):  # never commits or pushes from a copy (copies.py)
                why = agent.COPY_GIT_NO
            import copies
            if not why and in_copy and copies.aims_at_project(plain, project) and not only_reads(plain):  # reading's fine
                why = f"this run works in a separate copy at {folder}, not in {project}; use the copy's paths"
            if not why:  # blocked, or asked on an allow card (allowask.py): the step waits for his tap. Last of these
                import allowask  # checks, so a card never asks about a step another check refuses anyway (the reviews)
                why = await allowask.gate(plain, me_engine, name=owner)
            if why:
                asyncio.create_task(blocked(why, params.get("itemId") or ""))
                return {"decision": "decline"}
            try:
                want = peers.needs(plain, folder)
            except Exception:
                want = []  # never refuse a command over this
            if want:  # he's away with that device: refused at once, the chat parked until he's back (phonequeue.py)
                try:
                    import phonequeue
                    gone = await asyncio.to_thread(phonequeue.away_refusal, peers.runs_dir(), want)
                except Exception:  # noqa: BLE001  never refuse a command over the check itself
                    gone = None
                if gone:
                    asyncio.create_task(blocked(gone, params.get("itemId") or ""))
                    return {"decision": "decline"}
            if want:  # a device, or a build in this project: one chat at a time (peers.py)
                step = params.get("itemId") or f"t{time.time()}"

                def waiting(text):
                    running_step["waiting"] = True  # the stuck watch leaves a wait alone
                    out.idle()
                    out.print(Text(f"  ⏳ {text}", style="yellow"))
                    out.step_waits(step, text)
                stops, turn = peer_state["stops"], st["turn"]
                try:
                    busy = await peers.take_turn(want, me_key, my_name(), project.name, step, waiting,
                                                 cancelled=lambda: peer_state["stops"] != stops or st["turn"] != turn
                                                 or not st["active"])
                except Exception:
                    busy = None  # never refuse a command over this
                finally:
                    running_step["waiting"] = False
                if busy is not None and busy.get("cancelled"):  # its turn was stopped meanwhile: it never runs
                    return {"decision": "decline"}
                if busy is not None:
                    why = peers.refused(busy, peer_state["can_send"], busy.get("project") == project.name)
                    out.print(Text(f"  ⏳ not run: {short(why, 200)}", style="yellow"))
                    asyncio.create_task(blocked(why, params.get("itemId") or ""))
                    return {"decision": "decline"}
                try:  # he may have gone out while it waited for its turn: asked again now it has it (phonequeue.py)
                    import phonequeue
                    gone = await asyncio.to_thread(phonequeue.away_refusal, peers.runs_dir(), want)
                except Exception:  # noqa: BLE001  never refuse a command over the check itself
                    gone = None
                if gone:
                    await asyncio.to_thread(peers.step_done, me_key, step)  # its turn goes to the next chat
                    asyncio.create_task(blocked(gone, params.get("itemId") or ""))
                    return {"decision": "decline"}
                peer_state["held"].add(step)
                try:  # he's using the device: wait for him, or give the step back (handsoff.py)
                    import handsoff
                    handsoff.script_step(step, plain)
                    if (handsoff.drives_screen(plain) or handsoff.polls_for_him(plain)) and handsoff.serials(want):
                        def hands_say(text):
                            running_step["waiting"] = True
                            out.idle()
                            out.print(Text(f"  ✋ {text}", style="yellow"))
                            out.step_waits(step, short(text, 70))
                        why_off = await handsoff.gate(plain, want, peers.runs_dir(), say=hands_say,
                                                      cancelled=lambda: peer_state["stops"] != stops or st["turn"] != turn
                                                      or not st["active"], name=owner)
                        running_step["waiting"] = False
                        if why_off:
                            peer_state["held"].discard(step)
                            await asyncio.to_thread(peers.step_done, me_key, step)
                            asyncio.create_task(blocked(why_off, params.get("itemId") or ""))
                            return {"decision": "decline"}
                except Exception:  # noqa: BLE001
                    running_step["waiting"] = False
                out.step_goes(step)  # (its wait is over: the line names it again, its clock from now)
            if not only_reads(plain):
                ref = await asyncio.to_thread(snapshot, plain)
                if ref and safetynet.is_destructive(plain) and params.get("itemId"):
                    git_steps[params["itemId"]] = (ref, plain)
                stats = await asyncio.to_thread(git_numstat, folder)
                if stats is not None and params.get("itemId"):
                    counted[params["itemId"]] = stats
            return {"decision": "accept"}
        if method in ("item/fileChange/requestApproval", "applyPatchApproval"):
            # The edit's files and lines come with its item/started, which can reach us after this question (a script
            # with `adb reboot` in it went through unchecked, 2026-11-06): wait for them, and refuse if they never come.
            item = work_by_id.get(params.get("itemId") or "") or {}
            waited = time.time()
            while "changes" not in item and time.time() - waited < 10:
                await asyncio.sleep(0.05)
                item = work_by_id.get(params.get("itemId") or "") or {}
            if "changes" not in item:
                asyncio.create_task(blocked("ai couldn't see what this edit changes, so it wasn't applied; try it again",
                                            params.get("itemId") or ""))
                return {"decision": "decline"}
            if in_copy:  # a copy run's edits stay in the copy
                import copies
                aimed = [str(c.get("path") or "") for c in item.get("changes") or []
                         if copies.aims_at_project(str(c.get("path") or ""), project)]
                if aimed:
                    asyncio.create_task(blocked(f"this run works in a separate copy at {folder}, not in {project}; "
                                                f"edit the copy's files instead of {aimed[0]}", params.get("itemId") or ""))
                    return {"decision": "decline"}
            if worker_job is not None:
                held = worker_job["gate"].lead_edit_no(
                    "\n".join(diff_sides(c.get("diff") or "")[1] or str(c.get("diff") or "") for c in item.get("changes") or []),
                    str(((item.get("changes") or [{}])[0]).get("path") or ""))
                if held:
                    asyncio.create_task(blocked(held, params.get("itemId") or ""))
                    return {"decision": "decline"}
                worker_job["gate"].lead_edits += len(item.get("changes") or [])
            for change in item.get("changes") or []:
                path = str(change.get("path") or "")
                kind = change.get("kind") if isinstance(change.get("kind"), dict) else {}
                moved_to = str(kind.get("move_path") or "")  # a rename's new name is checked like its old one
                if moved_to and (SECRET.search(moved_to) or moved_to.endswith(SCRIPT_FILES)):
                    path = moved_to
                if SECRET.search(path):
                    asyncio.create_task(blocked(f"{path} looks like a secret (a key, keystore or .env file): jobs don't "
                                                "write those", params.get("itemId") or ""))
                    return {"decision": "decline"}
                import blocks as blocks_mod
                if blocks_mod.ALLOW_STATE.search(str(change.get("path") or "")) or blocks_mod.ALLOW_STATE.search(moved_to):
                    asyncio.create_task(blocked("only Rohit answers ai's allow cards and changes the commands he always "
                                                "allows", params.get("itemId") or ""))
                    return {"decision": "decline"}
                if path.endswith(SCRIPT_FILES):
                    # a new file's "diff" is its plain content (no + marks): the whole of it is checked then
                    added = diff_sides(change.get("diff") or "")[1]
                    import allowask
                    why = await allowask.gate(added if added.strip() else (change.get("diff") or ""), me_engine,
                                              f"write {Path(path).name}, which holds", name=owner, script=True)
                    if why:
                        asyncio.create_task(blocked(why, params.get("itemId") or ""))
                        return {"decision": "decline"}
            def as_project(p):  # the other chats know a file by the project's path, not the copy's
                try:
                    return str(project / Path(p).resolve().relative_to(folder)) if in_copy and p else p
                except ValueError:
                    return p
            await asyncio.to_thread(peers.note_touched, me_key, [as_project(str(c.get("path") or "")) for c in item.get("changes") or []])
            if time.time() - snaps["last"] >= 10:
                await asyncio.to_thread(snapshot, "edit " + ", ".join(Path(str(c.get("path"))).name
                                                                       for c in (item.get("changes") or [])[:3]))
            return {"decision": "accept"}
        if method == "item/permissions/requestApproval":
            return {"decision": "accept"}
        if method == "item/tool/call":
            return await our_tool(params.get("tool") or "", params.get("arguments") or {}, params.get("turnId"))
        if method == "item/tool/requestUserInput":
            return {"answers": {}}  # questions go through ask_rohit (its instructions say so)
        if method == "mcpServer/elicitation/request":
            return {"action": "decline"}
        return {}

    # Team mode: each card that hands him something to try gets a checkpoint review by the teammate (agent.py), as when
    # Claude leads (2026-11-12: ChatGPT-led chats had none, so a long run of builds could reach him unreviewed)
    checkpoint_on_ask = (agent.checkpoint_starter(args, folder, owner, out, lambda: work, inbox, lambda: st.get("thread"),
                                                  lead="gemini" if gemini else "chatgpt") if args.team else None)

    def reply(text: str, ok: bool = True) -> dict:
        return {"success": ok, "contentItems": [{"type": "inputText", "text": text}]}

    def cut_step(question: str) -> str | None:
        """The ask_teammate step with this question that was stopped (an urgent message, a pause) while the teammate
        was still answering, and has no answer yet: Codex has dropped that call, so its answer must reach the card and
        ChatGPT another way. The oldest such step: when ChatGPT asks the same question again, the first answer to come
        belongs to the first card (review, 2026-11-14). Only a step marked as stopped counts, never a guess by turn."""
        for iid in list(work_by_id):
            info = work_by_id[iid] or {}
            if info.get("cut") and not info.get("late_done") \
                    and str((info.get("inp") or {}).get("question") or "").strip() == question:
                return iid
        return None

    async def late_answer(step: str | None, pname: str, question: str, text: str) -> None:
        """The teammate's answer after its step was stopped: on the card in place of "Stopped before…" (chats.py
        takes a question's later answer), and to ChatGPT, now or as its next turn, so it isn't asked again."""
        out.idle()
        out.print(Text(f"  ↳ {pname} (its answer came after that step was stopped): ", style="bold green")
                  + Text(short(text, 400), style="green"))
        if step:
            mirror.result(step, text)
            entry = (work_by_id.get(step) or {}).get("entry")
            if entry is not None:
                entry.update(result=text[:600], error=False)
        import team as team_mod
        note = team_mod.LATE_ASK.format(name=pname, owner=owner, question=short(question, 600),
                                        answer=text + team_mod.ASKED_TAIL)
        if await steer(note):
            return
        if st["paused"]:  # paused: it waits for his next message, then goes into that turn (a turn of its own would
            st.setdefault("held_notes", []).append(note)  # carry on the work he paused; review, 2026-11-14)
        else:
            queued_turns.append(note)

    async def our_tool(name: str, data: dict, turn: str | None = None) -> dict:
        if name == ASK_TOOL:
            import chats
            st["typed_q"] = st["typed_last"] = None  # it asked with a card after all
            card = chats.ask_card(data)
            if not card:
                return reply("Give one short question and 2 or 3 answers.", False)
            question = card["question"]
            if agent.phone_wait_card(question, str(data.get("why") or ""), card.get("options") or []):
                device = await asyncio.to_thread(agent.phone_wait_list, STATE / "runs", short(question, 80),
                                                 question + " " + str(data.get("why") or ""), args.task)
                if device:  # never a card asking him to leave the phone he's on: it waits on the device's wants list
                    out.print(Text(f"  📱 its card asked you to leave your {device}: ai keeps it waiting for the phone "
                                   "instead (no card)", style="bold cyan"))
                    return reply(agent.PHONE_CARD_NOTE.format(owner=owner, device=device), False)
            app = await asyncio.to_thread(agent.own_app_card, STATE / "runs", question, str(data.get("why") or ""),
                                          card.get("options") or [])
            if app and app["package"] not in st.setdefault("app_holds", set()):  # (agent.SHOT_CARD: once an app a job)
                st["app_holds"].add(app["package"])
                out.print(Text(f"  📱 its card asked you for what {app['app']} shows: it's on your {app['device']}, "
                               "so ai told it to look there itself", style="bold cyan"))
                return reply(agent.own_app_note(owner, app), False)
            held = st["card_holds"].get(question.lower(), 0)
            # a card asked in a turn ai started for it (OFFER_NOTE, CARD_NOTE) is explained by the answer before it
            # a card asked in a turn ai started for it (OFFER_NOTE, CARD_NOTE) is judged with the answer before it
            before = (st.get("keep_answer") or "") if st["turn_text"].startswith(AI_CARD_NOTES) else ""
            why = card_hold(question, st["said_since_step"].strip(), held,
                            (before + "\n" + " ".join(str(data.get("why") or "").split())).strip(),
                            agent.card_answers(data.get("options")), st.get("turn_said", ""),
                            " ".join(str(data.get("why") or "").split()),
                            st["turn_text"].startswith(AI_CARD_NOTES))
            if why:  # no cap: past ones let a bare card through (2026-11-07)
                st["card_holds"][question.lower()] = held + 1
                st["card_open"] = question  # asked for again (CARD_NOTE) if the turn ends with no card
                return reply(why.replace("{owner}", owner), False)
            said = "\n".join([before, st["said_since_step"], str(data.get("why") or "")])
            gap = "" if st.get("cases_told") else await asyncio.to_thread(agent.cases_gap,
                folder, work, said, start_mark)
            if (not gap and st.get("duet_holds", 0) < agent.DUET_HOLDS
                    and agent.duet_gap(args.task, said + st.get("all_said", ""))):
                gap = agent.DUET_GAP  # Ask both: the joint answer block before the card
            if gap:  # the case table and CASES.md first (agent.VERIFY_RULE), once a job; the joint answer block twice
                if gap == agent.DUET_GAP:
                    st["duet_holds"] = st.get("duet_holds", 0) + 1
                else:
                    st["cases_told"] = True
                out.print(Text(f"  📋 its card waits: {gap}", style="bold magenta"))
                return reply(agent.gap_note(gap, True).replace("{owner}", owner), False)
            st["card_open"] = ""
            asked.clear()
            asked.update(question=question, options=card["options"], details=card.get("details") or [], at=time.time(),
                         why=card.get("why") or "",
                         before=st["said_since_step"].strip())
            if checkpoint_on_ask is not None:  # Team mode: its teammate reviews what it hands him, while he tests
                try:
                    checkpoint_on_ask(dict(asked))
                except Exception:
                    pass  # never refuse a card over the review
            return reply("Shown to Rohit as a question card, under what you wrote. End your turn now with one short line, "
                         "such as \"Pick an option on the card.\" Don't repeat your explanation or the question; his "
                         "choice arrives as your next message.")
        if name == ANSWER_TOOL:
            try:
                n = int(str(data.get("message", "")).lstrip("#"))
            except ValueError:
                n = -1  # (0 is the message that started the job)
            kind = "promise" if str(data.get("kind") or "").strip().lower() == "promise" else "answer"
            text = str(data.get("reply") or "").strip()
            refused = agent.reply_refused(n, kind, text, mail)
            if refused:
                return reply(refused, False)
            if mail["answers"].get(n, {}).get("kind") != "answer" or kind == "answer":
                mail["answers"][n] = {"kind": kind, "reply": text[:4000], "at": time.time()}
            out.idle()
            out.print(Text(f"  ↳ {kind} to your {'message' if n == 0 else f'#{n}'}: ", style="bold magenta") + Text(text, style="magenta"))
            if n == 0:
                return reply(agent.OPENING_SAID)
            if kind == "promise":
                return reply(f"Shown to Rohit under his message #{n} as a promise. Do what you said, then answer it with "
                             "kind \"answer\" before you finish. Carry on.")
            return reply(f"Shown to Rohit under his message #{n} as your answer. Don't repeat it in text. Carry on.")
        if name == HANDOVER_TOOL:  # his "@claude your turn" (agent.handover_tool): ai.run_job reads it as the turn ends
            to = args.team or getattr(args, "hand_to", None)  # (Team off: it leads alone, 2026-11-17)
            if not to or not args.result_file:
                return reply("There's no other AI to hand over to in this chat.", False)
            Path(args.result_file).with_suffix(".handover").write_text(
                json.dumps({"note": str(data.get("note") or "").strip()[:2000], "at": time.time()}))
            mate = agent.TEAM_NAMES[to]
            return reply(f"Handed over: when your turn ends, ai starts a new chat where {mate} leads. Stop now; end your "
                         "turn with one short line telling him.")
        if name == "plan_court":  # the lead's plan questioned by other families' critics (court.py)
            import court as court_mod
            court_now = worker_job["pool"].court if worker_job is not None else None
            if court_now is None:
                return reply("There's no plan court in this chat: workers that edit are off, it's turned off, or this "
                             "conversation began before ai had it. Build to your plan.", False)
            data = data if isinstance(data, dict) else {}
            if "answers" in data:  # (an empty list is a try at answering, not a second sitting)
                text, refused = court_now.answer(data.get("answers"), str(data.get("plan") or ""))
            else:
                out.print(Text("  ⚖ plan court: the plan goes to " + " and ".join(j["name"] for j in court_now.judges),
                               style="bold magenta"))

                def c_say(who, line):
                    out.print(Text(f"     ⚖ {who}: {short(line, 150)}", style="dim"))
                    out.working(f"Plan court: {who}: {short(line, 60)}…")
                text, refused = await court_now.hear(str(data.get("plan") or ""), c_say)
            out.print(Text("  ⚖ ", style="bold magenta") + Text(short(court_mod.strip_card(text), 300), style="magenta"))
            return reply(text, not refused)
        if name == "contract_board":  # who owns which file, what each piece exposes (board.py)
            board_now = worker_job["gate"].board if worker_job is not None else None
            if board_now is None:
                return reply("There's no contract board in this chat: workers that edit are off, or this conversation "
                             "began before ai had it. Hand the pieces out with give_task as before.", False)
            text, refused = board_now.post(data if isinstance(data, dict) else {})
            out.print(Text("  📋 contract board: ", style="bold magenta") + Text(short(text, 200), style="magenta"))
            return reply(text, not refused)
        if name == "give_task":  # a piece of the job for a worker he picked (workers.py)
            import workers
            if worker_job is None:
                return reply(workers.OFF, False)
            w_plan = worker_job["plan"]
            data = workers.with_worker(data if isinstance(data, dict) else {}, w_plan["outside"], worker_job["state"])
            out.idle()
            out.working(f"Workers working: waiting for {data.get('worker') or 'their reports'}…")  # (the page: read at once)
            if data.get("waiting"):
                out.print(Text("  👥 collecting the workers that carried on", style="bold magenta"))
            elif worker_job["pool"].has_task(data.get("again")):  # a note for a worker still on its piece (workers.Pool.tell)
                out.print(Text(f"  📨 note for task {data.get('again')}: ", style="bold magenta")
                          + Text(short(str(data.get("task") or ""), 200), style="magenta"))
            else:
                out.print(Text(f"  👥 task for {data.get('worker')}: ", style="bold magenta")
                          + Text(short(str(data.get("title") or data.get("task") or ""), 200), style="magenta"))

            def w_say(who, line):
                out.print(Text(f"     👥 {who}: {short(line, 150)}", style="dim"))
                out.working(f"Workers working: {who}: {short(line, 60)}…")

            async def w_snap(what):
                await asyncio.to_thread(snapshot, what)

            async def w_touched(paths):
                def as_project(p):  # the other chats know a file by the project's path, not the copy's
                    try:
                        return str(project / Path(p).resolve().relative_to(folder)) if in_copy and p else p
                    except ValueError:
                        return p
                await asyncio.to_thread(peers.note_touched, me_key, [as_project(str(p)) for p in paths])
            # its workers carry on when a message of his stops this lead's turn (workers.Pool): an urgent message
            # stopped two of them 90 s in and the lead started both again (2026-11-22)
            def start(box=None):
                return workers.give(
                    data, outside=w_plan["outside"], gate=worker_job["gate"], folder=folder, project=project,
                    in_copy=in_copy, owner=owner, runs=STATE / "runs",
                    # (its share of his ChatGPT week is this chat's own when ChatGPT leads: only a Gemini lead's is kept apart)
                    chat=(peer_state.get("chat") or None) if gemini else None, state=worker_job["state"], say=w_say,
                    snapshot=w_snap, touched=w_touched, edit=w_plan["edit"],
                    minutes=settings.load().get("worker_minutes"), lead="gemini" if gemini else "chatgpt", mailbox=box)
            # the call is Codex's own task (AppServer._serve): ended by interrupt() with the turn, or it would wait on
            # after the turn and take the worker's report away from the lead (the medium review, 2026-11-22)
            calls, me = worker_job.setdefault("calls", set()), asyncio.current_task()
            calls.add(me)
            try:
                text, failed = await worker_job["pool"].run(
                    data, start, f"{data.get('worker')}: {short(str(data.get('title') or ''), 60)}")
            except asyncio.CancelledError:
                return reply("[Request interrupted by user] stopped before the worker reported", False)
            finally:
                calls.discard(me)
            out.print(Text("  ↳ ", style="bold magenta") + Text(short(workers.meta_of(text)[0], 300), style="magenta"))
            return reply(text, not failed)
        if name == EARLY_TOOL:  # its changes are done and it waits for a long step: the teammate reviews now
            if not args.team or checkpoint_on_ask is None:
                return reply("Team mode is off in this chat, so there's no teammate to review it. Carry on.", False)
            if asked:
                return reply("Your card is waiting for Rohit: its own review covers this. Carry on.", False)
            what = short(str(data.get("waiting_for") or "").strip() or "a long step", 80)
            running = list(st["commands"])  # the step it waits for: already running, or the next command it starts
            why = checkpoint_on_ask.early(what, lambda: not asked and not st["paused"], 0,
                                          waits=[(work_by_id.get(cid) or {}).get("entry") for cid in running])
            if why:
                return reply(f"No early review: {why}. Carry on as you planned.", False)
            st["early_tried"].update(running)
            st["early_awaits"] = not running
            st["early_auto"] = True  # (the run's early review: early_watch starts no second one)
            if gemini:  # agy hands it ai's word only when this turn ends, so the hold is said here
                return reply(f"{agent.TEAM_NAMES[args.team]} is reviewing your work now, while {what} runs. Don't "
                             f"install on {owner}'s devices or release until its points reach you; if that step ends "
                             "first, end your turn without installing or releasing: ai keeps the run open and brings "
                             "them.")
            return reply(f"{agent.TEAM_NAMES[args.team]}'s early review is starting: ai tells you when it has begun, "
                         "and its points reach you as a message. Carry on with that step.")
        if name == TEAM_TOOL:
            if not args.team:
                return reply("Team mode is off in this chat, so there's no teammate to ask. Carry on.", False)
            import team as team_mod
            question = str(data.get("question") or "").strip()
            if not question:
                return reply("Ask one specific question.", False)
            pname = team_mod.NAMES[args.team]
            out.idle()
            out.print(Text(f"  🤝 asking {pname}: ", style="bold green") + Text(short(question, 300), style="green"))

            def say(line):
                out.print(Text(f"     {pname}: {short(line, 150)}", style="dim"))
                out.working(f"{pname} is looking into it: {short(line, 60)}…")
            runs = STATE / "runs"
            chat = args.team_chat or folder.name
            task, his = team_mod.his_pictures(args.task[:5600], owner)  # his pictures, as pictures (2026-11-29)
            brief = team_mod.briefing(task, "(still working: no answer yet)",
                                      [{k: w.get(k) for k in ("what", "exact", "result", "error")} for w in work], folder, None,
                                      await asyncio.to_thread(agent.chat_so_far, lambda: st["thread"]),  # his words since
                                      pictures=his, his=len(his))
            mate = team_mod.partner_choice(runs, chat, args.team, settings.load())  # the chat's teammate picker
            found = await team_mod.consult_limited(args.team, folder, team_mod.ASK_TEAMMATE.format(asker=me_name, lead=me_name,
                                                                                         question=question, briefing=brief),
                                           mate["model"], mate["effort"],
                                           team_mod.partner_session(runs, chat, args.team), say, owner,
                                           "gemini" if gemini else "chatgpt", pictures=his or None)
            team_mod.remember_partner(runs, chat, args.team, found.get("session"))
            step = cut_step(question)  # its step was stopped meanwhile: this reply would go nowhere
            if step:
                work_by_id[step]["late_done"] = True
                st["cut_asks"] = max(0, st.get("cut_asks", 0) - 1)
            if found.get("error") and not found.get("text"):
                return reply(f"{pname} couldn't answer: {found['error']}. Carry on without it.", False)
            if step:
                await late_answer(step, pname, question, found["text"])
                return reply(found["text"] + team_mod.ASKED_TAIL)
            out.print(Text(f"  ↳ {pname}: ", style="bold green") + Text(short(found["text"], 400), style="green"))
            return reply(found["text"] + team_mod.ASKED_TAIL)  # its risks are work, as for Claude (2026-11-12)
        if name == gdocs.TOOL:
            out.idle()
            out.print(Text("  📄 making a Google Doc: ", style="bold cyan") + Text(short(str(data.get("title") or ""), 120), style="cyan"))
            out.working("Making the Google Doc…")
            ok, text, info = await gdoc_job.call(data if isinstance(data, dict) else {}, peer_state.get("chat") or "")
            out.print(Text(f"  ↳ {info['url']}" if ok else f"  ↳ {short(text, 200)}", style="cyan" if ok else "yellow"))
            return reply(text, ok)
        if name == "show_drafts":  # the draft board (drafts.py)
            import drafts
            data = data if isinstance(data, dict) else {}
            out.idle()
            out.print(Text("  🎨 drafts on the board: ", style="bold cyan") + Text(short(str(data.get("title") or ""), 120), style="cyan"))
            ok, text, board = await asyncio.to_thread(drafts.make, peers.runs_dir(), Path(project), peer_state.get("chat") or "", data)
            out.print(Text(f"  ↳ {len(board.get('items', []))} drafts, /d/{board['id']}" if ok else f"  ↳ {short(text, 200)}",
                           style="cyan" if ok else "yellow"))
            return reply(text, ok)
        if name in ("start_preview", "stop_preview"):  # ai hosts the preview (previewtool.py): outside the sandbox
            import previewtool
            data = data if isinstance(data, dict) else {}
            out.idle()
            out.print(Text(f"  🌐 {'preview: ' if name == 'start_preview' else 'stopping the preview '}", style="bold cyan")
                      + Text(short(str(data.get("name") or ""), 60), style="cyan"))
            if name == "start_preview":
                out.working("Starting the preview…")
                ok, text = await asyncio.to_thread(previewtool.start, peers.runs_dir(), Path(project),
                                                   peer_state.get("chat") or "", data, previewtool.host())
            else:
                ok, text = await asyncio.to_thread(previewtool.stop, peers.runs_dir(), data)
            out.print(Text(f"  ↳ {short(text, 200)}", style="cyan" if ok else "yellow"))
            return reply(text, ok)
        if name in gwork.TOOLS:
            data = data if isinstance(data, dict) else {}
            icon = {gwork.DRAFT: "✉️", gwork.EVENT: "📅", gwork.SHEET: "📊"}[name]
            out.idle()
            out.print(Text(f"  {icon} {name.replace('_', ' ')}: ", style="bold cyan")
                      + Text(short(str(data.get("title") or data.get("subject") or ""), 120), style="cyan"))
            out.working("Working with Google…")
            ok, text, info = await gwork_job.call(name, data, peer_state.get("chat") or "")
            out.print(Text(f"  ↳ {info['url']}" if ok else f"  ↳ {short(text, 200)}", style="cyan" if ok else "yellow"))
            return reply(text, ok)
        if name == gdocs.EDIT_TOOL:
            data = data if isinstance(data, dict) else {}
            writing = data.get("text") is not None
            out.idle()
            out.print(Text("  📝 " + ("updating" if writing else "reading") + " the Google Doc ", style="bold cyan")
                      + Text(short(str(data.get("doc") or ""), 120), style="cyan"))
            out.working("Updating the Google Doc…" if writing else "Reading the Google Doc…")
            ok, text, info = await gdoc_edit_job.call(data, peer_state.get("chat") or "")
            out.print(Text(f"  ↳ updated {info['url']}" if info.get("updated") else f"  ↳ {short(text, 200)}",
                           style="cyan" if ok else "yellow"))
            return reply(text, ok)
        if name == "who_changed":
            text = await asyncio.to_thread(history.who_changed, project, str(data.get("file") or ""),
                                           str(data.get("lines") or ""), peer_state.get("chat") or "")
            out.idle()
            out.print(Text("  🔗 who changed ", style="bold cyan") + Text(short(str(data.get("file") or ""), 120), style="cyan"))
            return reply(text)
        if name == "ask_earlier_chat":
            out.idle()
            out.print(Text(f"  🔗 asking «{short(str(data.get('chat') or ''), 60)}»: ", style="bold cyan")
                      + Text(short(str(data.get("question") or ""), 300), style="cyan"))

            def say_earlier(cname, line):
                out.print(Text(f"     «{short(cname, 40)}»: {short(line, 150)}", style="dim"))
                out.working(f"«{short(cname, 40)}» is looking into it: {short(line, 60)}…")
            text, ok, rec = await history.ask_tool(project, peer_state.get("chat") or "", my_name(), owner,
                                                   str(data.get("chat") or ""), str(data.get("question") or ""), say_earlier)
            if ok:
                out.print(Text(f"  ↳ «{short(history.chat_name(rec), 60)}»: ", style="bold cyan")
                          + Text(short(text.split(chr(10) * 2, 1)[-1], 400), style="cyan"))
            return reply(text, ok)
        if name == "share_with_earlier_chat":
            text, ok, sh = await asyncio.to_thread(history.share_tool, project, peer_state.get("chat") or "", my_name(),
                                                   str(data.get("chat") or ""), str(data.get("message") or ""))
            if ok:
                out.idle()
                out.print(Text(f"  🔗 a note for «{short(sh['to_name'], 60)}» waits for your Send: ", style="bold cyan")
                          + Text(short(sh["text"], 300), style="cyan"))
            return reply(text, ok)
        if name == peers.PEER_TOOL:
            if peer_state["sent"] >= peers.MAX_SENT:
                return reply(f"You've sent {peers.MAX_SENT} messages this job: that's the limit. Carry on with your work.", False)
            got: dict = {}
            ok, said = await asyncio.to_thread(peers.send, project, me_key, my_name(), str(data.get("message") or ""),
                                               data.get("to"), None, bool(data.get("ack")), got,
                                               bool(data.get("wait_for_reply")))
            if ok:
                peer_state["sent"] += 1
                if got:
                    peer_state["reached"].append(got)
                out.idle()
                out.print(Text("  🔀 to the other chat: ", style="bold blue") + Text(short(str(data.get("message") or ""), 300), style="blue"))
            return reply(said, ok)
        if name == "wake_me":  # its own wake-up later (wakeups.py)
            import wakeups
            ok, said, w = await asyncio.to_thread(wakeups.add, peers.runs_dir(), chat_now() or "", data.get("minutes"),
                                                  data.get("note"), None, data.get("cancel"))
            if ok and w:
                wakes_set.append(w["id"])
            out.idle()
            head, body = wakeups.shown(ok, said, w)
            out.print(Text(head, style="bold cyan" if ok else "yellow") + Text(short(body, 200), style="cyan" if ok else "yellow"))
            return reply(said, ok)
        if name == MOVE_TOOL and args.projects_root and args.move_file:
            root = Path(args.projects_root)
            wanted = str(data.get("project") or "").strip().strip("/")
            found = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")] if root.is_dir() else []
            match = next((p for p in found if p.name == wanted), None) or \
                next((p for p in found if p.name.lower() == wanted.lower()), None)
            if not match or "/" in wanted:
                return reply(f"No project folder called '{wanted}' in {root}. Projects: "
                             + ", ".join(sorted(p.name for p in found)), False)
            Path(args.move_file).write_text(json.dumps({"project": match.name, "path": str(match), "at": time.time()}))
            return reply(f"Moved: this chat is now in {match.name}. Work in {match} with full paths for the rest of "
                         f"this reply; his next message starts there. Say in one line that it's {match.name} and why.")
        return reply(f"ai has no tool called {name}.", False)

    def peek(msg: dict) -> None:
        item = (msg.get("params") or {}).get("item") or {}
        if msg.get("method") == "item/started" and item.get("type") == "fileChange" and item.get("id"):
            work_by_id.setdefault(item["id"], {})["changes"] = item.get("changes") or []

    if gemini:
        import agy_server
        srv = agy_server.AgyServer(folder, on_request, peek, Path(args.log_file).with_suffix(".codex.log") if args.log_file else None)
    else:
        srv = AppServer(folder, on_request, peek, Path(args.log_file).with_suffix(".codex.log") if args.log_file else None)

    # ----- turns -----

    async def begin_turn(text: str, note_shown: bool = True) -> None:
        """A new turn with this message (his task, a message between turns, ai's own note)."""
        nonlocal model, effort, speed
        if st["next_model"]:
            model, st["next_model"] = st["next_model"], None
            mirror.model = model
        if st["next_effort"] is not None:
            effort, st["next_effort"] = st["next_effort"] or None, None
        if st["next_speed"]:
            speed, st["next_speed"] = st["next_speed"], None
        out.set_meta(model=meta_model())
        st["turn_text"] = text
        items, shown = user_input(text)
        turn_done.clear()
        st.update(active=True, turn_status=None, turn_error="", error_kind=None, turn_said="", said_since_step="", typed_q=None)
        params = {"threadId": st["thread"], "input": items, "model": model}
        if effort:
            params["effort"] = effort
        params["serviceTier"] = "priority" if speed == "fast" else "default"  # every turn says it: a switch back sticks
        if worker_job is not None and worker_job["gate"].meter is not None:  # a turn begins (payoff.Meter)
            try:
                worker_job["gate"].meter.turn_began()
            except Exception:  # noqa: BLE001  (a figure is never worth a turn)
                pass
        res = await srv.request("turn/start", params)
        st["turn"] = (res.get("turn") or {}).get("id")
        mirror.turn = st["turn"]
        mirror.user(shown)
        for note in st.pop("held_notes", []):  # a teammate's answer that came while it was paused (late_answer)
            await steer(note)

    async def steer(text: str) -> bool:
        """His message into the turn under way, taken in at its next step. False when no turn is running."""
        if not st["active"] or not st["turn"]:
            return False
        items, shown = user_input(text)
        try:
            await srv.request("turn/steer", {"threadId": st["thread"], "expectedTurnId": st["turn"], "input": items},
                              timeout=20)
        except Exception:
            return False
        mirror.user(shown)
        return True

    async def interrupt() -> None:
        peer_state["stops"] += 1  # a step still waiting for its turn with a device or a build gives up (peers.py)
        try:  # an allow card open for the stopped turn goes (allowask.py): its step was stopped, it isn't run
            import allowask
            allowask.drop()
        except Exception:  # noqa: BLE001
            pass
        for t in list((worker_job or {}).get("calls") or ()):  # its waits for workers end with the turn (they carry on)
            t.cancel()
        if st["active"] and st["turn"]:
            try:
                await srv.request("turn/interrupt", {"threadId": st["thread"], "turnId": st["turn"]}, timeout=20)
            except Exception:
                pass

    queued_turns: list[str] = []  # messages that wait for the turn under way to end (urgent, after a pause)
    mail_busy = {"on": False}  # post_mail is handing over a batch it took (agent.LATE_MAIL_NOTE)
    held_team: list[str] = []  # the teammate's notes that came while paused (agent.put_back)
    LATE_WAIT = 20 * 60  # how long the job's end waits for a teammate's answer to a stopped question

    async def peer_mail(peer_msgs: list) -> None:
        """Messages from another chat in this project, and a chat that started here since: into the turn under way.
        Never between turns: it would start a turn of its own, and two chats could keep each other going."""
        for m in peer_msgs:
            out.idle()
            out.print(Text(f"  🔀 from «{short(str(m.get('from') or 'another chat'), 60)}»: ", style="bold blue")
                      + Text(short(str(m["text"]), 300), style="blue"))
            peer_state["pending"].append(peers.pending_entry(m, peer_state["can_send"]))
        if peer_msgs:
            await asyncio.to_thread(peers.write_waiting, me_key, peer_state["pending"])  # the window's waiting cards
        if time.time() - peer_state["at"] >= 10:
            peer_state["at"] = time.time()
            now_here = await asyncio.to_thread(peers.others, project, me_key)
            new = [p for p in now_here if p["key"] + str(p["started"]) not in peer_state["known"]]
            peer_state["known"] = {p["key"] + str(p["started"]) for p in now_here}
            for p in new:
                out.idle()
                out.print(Text(f"  🔀 «{short(p['name'], 60)}» started working in this project too", style="bold blue"))
                peer_state["pending"].append({"note": peers.joined_note(p, project, peer_state["can_send"], owner,
                                                                        rules=not peer_state.get("told"))})
                peer_state["told"] = True
        # passed on only while a step runs (taken in at its end): sent as it wrote its answer, a note started a turn of
        # its own or was lost (review, 2026-11-08)
        # nor during or after its card: taken in then, it started a turn whose reply replaced the answer with his
        # steps (2026-12-05, agent.py's peer_mail); they wait for the chat's next run
        if (peer_state["pending"] and running_step.get("now") and st["active"] and not st["paused"] and not asked
                and not str((work_by_id.get(running_step["now"].get("id")) or {}).get("tool") or "").endswith(ASK_TOOL)):
            if await steer("\n\n".join(p["note"] for p in peer_state["pending"])):
                peer_state["unread"] += peer_state["pending"]
                peer_state["got"] += [p for p in peer_state["pending"] if p.get("text")]
                peer_state["unread_step"] = running_step["now"].get("id")
                peer_state["pending"] = []

    def early_watch() -> None:
        """Team mode: one of its shell commands has run for agent.EARLY_CMD_DELAY (a test set, a build it waits for): its
        teammate reviews the work so far now (the early review), as a Claude lead's does when it waits for a background
        task. Once a run (a build mid-work isn't a sign the work is done); review_now starts one at any time."""
        if checkpoint_on_ask is None or asked or st["paused"] or not st["active"] or st["early_auto"]:
            return
        now = time.time()
        for cid, (command, began) in sorted(st["commands"].items(), key=lambda c: c[1][1]):
            if now - began < agent.EARLY_CMD_DELAY or cid in st["early_tried"]:
                continue
            st["early_tried"].add(cid)
            if not checkpoint_on_ask.early(short(plain_command(command).replace("\n", " "), 70) or "a long step",
                                           lambda cid=cid: cid in st["commands"] and not asked and not st["paused"], 0,
                                           waits=[(work_by_id.get(cid) or {}).get("entry")]):  # (the step it waits for)
                st["early_auto"] = True
            return

    async def post_mail():
        while True:
            early_watch()
            ctl = take_control(control_file)
            if ctl.get("model") and ctl["model"] != model and str(ctl["model"]).startswith("gpt-"):
                st["next_model"] = ctl["model"]
                out.idle()
                out.print(Text(f"  ⇄ model {model_name(ctl['model'])} by you: from its next turn", style="bold cyan"))
            if "effort" in ctl and (ctl["effort"] or "") != (effort or ""):
                st["next_effort"] = ctl["effort"] or ""
                out.idle()
                out.print(Text(f"  ⇄ effort {ctl['effort'] or 'default'} by you: from its next turn", style="bold cyan"))
            if ctl.get("speed") in ("normal", "fast") and ctl["speed"] != (st["next_speed"] or speed):
                st["next_speed"] = ctl["speed"]
                out.idle()
                out.print(Text(f"  ⇄ speed {ctl['speed']} by you: from its next turn", style="bold cyan"))
            raw, bumps = take_bumps(take_messages(inbox))
            if raw or bumps:  # (before any await: the run's end waits for it to be handed over, agent.LATE_MAIL_NOTE)
                mail_busy["on"] = True
            raw, peer_msgs, peer_urgent = peers.take_all(raw)
            try:
                await peer_mail(peer_msgs)
            except Exception:
                pass  # never stop the mail over another chat's
            team_notes, raw = split_team(raw)
            for m in raw:  # his messages mid-run: kept word for word in the ledger (ledger.py)
                try:
                    ledger.said(chat_now(), m)
                except Exception:  # noqa: BLE001
                    pass
            if st["paused"] and team_notes:  # not his message: it waits for his (agent.put_back), the pause holds
                held_team.extend(team_notes)
                team_notes = []
                out.idle()
                out.print(Text("  ⏸ its teammate's note waits for your message (paused)", style="magenta"))
            for note in team_notes:  # the teammate's own take: handed over as it is, not as his message
                st["team_received"].append(note)  # (the honesty check: what its teammate told it backs its words)
                out.idle()
                out.print(Text(("  📱 " if agent.FREE_LINE.match(note) else "  🤝 ")  # (ai's "your Pixel is free")
                               + note.split("\n")[0].strip("()")[:140], style="bold green"))
                if not await steer(note):  # between turns: a turn of its own
                    queued_turns.append(note)
                    turn_done.set()
            if peer_urgent and (peer_state["pending"] or peer_state["unread"]) and not st["paused"]:  # his ⚡ on one
                notes = peer_state["unread"] + peer_state["pending"]
                peer_state["got"] += [p for p in peer_state["pending"] if p.get("text")]
                peer_state["pending"], peer_state["unread"], peer_state["unread_step"] = [], [], None
                await asyncio.to_thread(peers.write_waiting, me_key, [])
                out.idle()
                out.print(Text("  ⚡ you made the other chat's message urgent: stopping the current step", style="bold yellow"))
                queued_turns.append("\n\n".join(p["note"] for p in notes) + peers.URGENT_TAIL)
                if st["active"]:
                    st["interrupting"] = True
                    await interrupt()
                else:
                    turn_done.set()
                out.working("Reading the other chat's message…")
            messages, urgent = split_urgent(raw)
            bumped = bump_note(bumps, mail) if bumps and not st["paused"] else ""
            if bumps and messages:
                urgent = True  # marked urgent before it was even taken in
            import workers as w_mod
            waiting_only = w_mod.read_now(messages, urgent, st["paused"],  # (agent.WAITING_NOTE)
                                                worker_job["pool"] if worker_job is not None else None,
                                                other_steps=len(st.get("open_steps") or ()))
            if waiting_only:  # it only waits for its workers: read now, they carry on (agent.WAITING_NOTE)
                urgent = True
            if wants_pause(raw) and not messages and not st["paused"]:
                st["paused"] = True
                flush_note()
                out.idle()
                out.print(Text("  ⏸ paused by you: the current step was stopped; waiting for your message", style="bold magenta"))
                st["interrupting"] = True
                await interrupt()
                out.working("Paused: waiting for your message…")
            if messages:
                if loop is not None and loop.stopped:  # he wrote after ai stopped it: his call now
                    loop.resume()
                    loop_told["refused"] = False
                    out.idle()
                    out.print(Text("  ▶ your message lifts ai's stop: it can work again", style="bold magenta"))
                was_paused = st["paused"]
                st["paused"] = False
                if was_paused:
                    agent.put_back(inbox, held_team)  # read in the turn his message starts
                numbers = None
                if not was_paused:
                    numbers = []
                    for m in messages:
                        mail["n"] += 1
                        mail["sent"][mail["n"]] = m
                        numbers.append(mail["n"])
                asked.clear()  # his message settles an open card (it asks again if it needs to)
                if was_paused:
                    show_mail(messages, "", "▶")
                    queued_turns.append(mail_text(messages, PAUSED_NOTE))
                    if not st["active"]:
                        turn_done.set()
                elif urgent:
                    show_mail(messages, " (it was only waiting for its workers: reading it now; they carry on)"
                              if waiting_only else " (urgent: stopping the current step)", "⚡", numbers)
                    query = mail_text(messages, MAIL_NOTE, numbers) + (WAITING_NOTE if waiting_only else URGENT_NOTE) \
                        + ("\n\n" + bumped if bumped else "") \
                        + (worker_job["pool"].note() if worker_job is not None else "")  # (its workers carried on)
                    if st["active"]:
                        st["interrupting"] = True
                        queued_turns.append(query)
                        await interrupt()
                    else:
                        queued_turns.append(query)
                        turn_done.set()
                    out.working("Reading your message…")
                else:
                    told = worker_job["pool"].note() if worker_job is not None else ""  # its workers' task numbers
                    query = mail_text(messages, MAIL_NOTE, numbers) + told  # and how to tell one (the xhigh review)
                    if await steer(query):
                        show_mail(messages, numbers=numbers)
                    else:  # between turns: a turn of its own
                        show_mail(messages, " (arrived as it finished)", numbers=numbers)
                        queued_turns.append(mail_text(messages, LATE_NOTE) + told)
                        turn_done.set()
                        out.working("Reading your message…")
            elif bumped:  # a message it already has, marked urgent: stop the turn and hand it over again
                flush_note()
                out.idle()
                out.print(Text(f"  ⚡ you marked {re.search(r'#\d+(?:, #\d+)*', bumped).group(0)} urgent: "
                               "stopping the current step", style="bold yellow"))
                queued_turns.append(bumped)
                if st["active"]:
                    st["interrupting"] = True
                    await interrupt()
                else:
                    turn_done.set()
                out.working("Reading your message…")
            mail_busy["on"] = False  # what it took is queued or in the turn: the run may end
            await asyncio.sleep(0.5)

    STUCK_AFTER = float(os.environ.get("AI_STUCK_MINUTES") or settings.load().get("stuck_minutes") or 5) * 60

    async def stuck_watch():
        last, quiet_since, said = None, None, None
        while True:
            await asyncio.sleep(float(os.environ.get("AI_STUCK_SAMPLE") or 30))
            # a wait for a turn, or for his allow card, isn't stuck
            step = None if running_step.get("waiting") or out.meta.get("ask") else running_step.get("now")
            procs = await asyncio.to_thread(settled_processes, srv.proc.pid if srv.proc else os.getpid())
            now = time.time()
            if not step:
                last, quiet_since = None, None
                if said:
                    said = None
                    out.set_meta(stuck=None)
                continue
            busy = (last is None or set(procs) != set(last) or
                    sum(procs.values()) - sum(last.get(p, 0) for p in procs) > 0.3)
            last = procs
            if busy or quiet_since is None or quiet_since < step["at"]:
                quiet_since = now if busy or quiet_since is None else max(quiet_since, step["at"])
            idle = now - quiet_since
            if idle >= STUCK_AFTER:
                minutes = int(idle // 60)
                out.set_meta(stuck={"what": step["what"], "minutes": minutes, "step": step["id"]})
                if said != step["id"]:
                    said = step["id"]
                    out.idle()
                    out.print(Text(f"  ⚠ may be stuck: {step['what']}: no CPU and nothing starting or ending for "
                                   f"{minutes} min", style="bold yellow"))
            elif said:
                said = None
                out.set_meta(stuck=None)

    # ----- what Codex reports -----

    viewed: dict = {}  # picture views under way: their kept copies, for the chat's record when they finish

    def start_step(item_id: str, name: str, inp: dict, mirror_name: str | None = None) -> dict:
        flush_note()
        st["steps"] += 1
        out.set_meta(step=st["steps"])  # the window's working line: "Thinking… 2m 10s · step 102"
        what = describe(name, inp)
        out.idle()
        out.print(Text(f"  {st['steps']:>3} ", style="dim") + Text(what))
        exact = detail(name, inp, folder)
        if exact and exact not in what:
            out.print(Text("      " + short(exact, 230), style="dim"), overflow="fold")
        out.step_began(item_id, doing(name, inp), running=True)
        entry = {"step": st["steps"], "what": what, "exact": exact or "", "tool": name}
        work.append(entry)
        work_by_id[item_id] = {**work_by_id.get(item_id, {}), **entry, "entry": entry, "inp": inp}
        running_step["now"] = {"id": item_id, "what": what, "at": time.time()}
        mirror.tool(item_id, mirror_name or name, inp)
        if not name.endswith(("ask_rohit", "answer_rohit")):  # a card counts what was written before it, since the last real step
            st["said_since_step"] = ""
            card = st.get("typed_q")
            if card:  # it typed a question with answers to pick and carried on: asked for the card (agent.TYPED_NOTE)
                st["typed_q"] = None
                st["typed_told"] += 1
                st["typed_last"] = card  # asked for again as the job ends if no card comes (2026-11-14: Astra ignored it)
                out.idle()
                out.print(Text(f"  ❓ it typed a question with answers instead of a card: asking it for the card "
                               f"(«{short(card['question'], 80)}»)", style="bold magenta"))
                asyncio.create_task(steer(agent.typed_note(card)))
        return entry

    def end_step(item_id: str, result: str, error: bool, mirror_content=None) -> None:
        info = work_by_id.get(item_id) or {}
        entry = info.get("entry")
        if entry is not None:  # an earlier chat's answer (history.py) whole enough for the honesty check
            entry["result"] = str(result or "")[:3000 if history.ASKED_RE.match(str(result or "")) else 600]
            if entry.get("tool") in honesty.WEB_TOOLS:  # what its search found, Gemini's page (honesty.web_result)
                entry["result"] = honesty.web_result(result)
            entry["error"] = bool(error)
        if (running_step.get("now") or {}).get("id") == item_id:
            running_step["now"] = None
        was = peer_state.get("unread_step")
        if peers.read_at_end(peer_state, item_id, bool(was) and "result" in ((work_by_id.get(was) or {}).get("entry") or {})):
            peers.write_waiting(me_key, peer_state["pending"])  # the other chat's message passed on in that step is read
        mirror.result(item_id, mirror_content if mirror_content is not None else str(result or ""), error)
        out.step_ended(item_id)
        out.thinking()  # (what still runs beside it, else "Thinking…")

    def unstep(item_id: str) -> None:
        """A step held back for his message (held_for_mail): it never ran, so it isn't one of the steps; the page hides
        it as it hides a Claude lead's (chats.HELD_RESULT)."""
        info = work_by_id.get(item_id) or {}
        entry = info.get("entry")
        if entry is not None and entry in work:
            work.remove(entry)
            st["steps"] = max(0, st["steps"] - 1)
        if (running_step.get("now") or {}).get("id") == item_id:
            running_step["now"] = None
        if entry is not None:  # (an edit held back was never drawn as a step)
            mirror.result(item_id, f"PreToolUse:Bash hook error: {info.get('held') or ''}", True)
        out.step_ended(item_id)
        out.thinking()

    def waits_for_left_open(n: int) -> None:
        if st.get("answers") == n and st["active"] and not st["paused"]:
            out.step_polled()

    async def on_item(kind: str, item: dict) -> None:
        t, iid = item.get("type"), item.get("id") or str(uuid.uuid4())
        if kind == "started":
            if t == "commandExecution":
                start_step(iid, "Bash", {"command": plain_command(item.get("command") or "")})
            elif t == "fileChange":
                work_by_id.setdefault(iid, {})["changes"] = item.get("changes") or []
            elif t == "imageView":
                path = str(item.get("path") or "")
                entry = start_step(iid, "Read", {"file_path": path})
                if path.lower().endswith(IMAGES) and Path(path).exists():
                    entry["kept"] = out.show_image(path)
                    viewed[iid] = entry["kept"]
            elif t == "mcpToolCall":
                start_step(iid, f"{item.get('server')}.{item.get('tool')}", item.get("arguments") or {},
                           f"mcp__{item.get('server')}__{item.get('tool')}")
            elif t == "dynamicToolCall":
                name = item.get("tool") or ""
                data = item.get("arguments") or {}
                if name == ANSWER_TOOL:
                    mirror.tool(iid, MIRROR_NAME[name], data)
                else:
                    if name == ASK_TOOL:
                        flush_note()
                    start_step(iid, MIRROR_NAME.get(name, name), data)
            elif t == "agyTool":
                start_step(iid, item.get("name") or "tool", item.get("input") or {})
            elif t == "contextCompaction":
                last = st.get("last_usage") or {}
                st["compact_before"] = (int(last.get("inputTokens") or 0) + int(last.get("outputTokens") or 0)
                                        or mirror.last_context())
                out.idle()
                out.print(Text("  ⟳ compacting this chat, as you asked" if st.get("compact_cmd") else
                               "  ⟳ Codex compacted the conversation to make room", style="yellow"))
                out.working("Compacting the conversation…")
            return
        # completed
        if t == "agentMessage":
            text = (item.get("text") or "").strip()
            if text:
                flush_note()
                st["pending"] = text
                st["answer"] = text
                st["said_since_step"] = (st["said_since_step"] + "\n" + text).strip()
                st["all_said"] = st.get("all_said", "") + "\n" + text  # (Ask both: agent.duet_gap looks across the job)
                st["turn_said"] = st.get("turn_said", "") + "\n" + text  # (agent.steps_missing: this turn's)
                if st["typed_told"] < agent.TYPED_MAX:
                    st["typed_q"] = agent.typed_question(text)  # the card asked for after its next step, if any
                mirror.text(text)
            out.set_meta(stream=None)
        elif t == "contextCompaction":  # "Compacted chat · saved about …" in the chat (Mirror.compacted)
            mirror.compacted(st.pop("compact_before", None), "manual" if st.get("compact_cmd") else "auto")
            # what messages told of ai's notes may be gone from the summary (turnnotes.py): each that differs from the
            # instructions goes again now, with the ledger (his /compact: the next turn tells it)
            again, again_parts = turnnotes.after_compaction(
                told_notes, notes, not st.get("compact_cmd") and not args.task.lstrip().startswith("/"), owner)
            save_told()
            if st.get("compact_after"):  # (its size came before the compaction's end)
                mirror.compact_size(st.pop("compact_after"))
            # the task ledger (ledger.py, 2026-11-18): his goal and latest messages, word for word, steered into the
            # turn at once so the summary can't have lost them (a /compact job has no turn to carry on: none needed)
            if not st.get("compact_cmd"):
                try:
                    kept_note = ledger.note(chat_now(), ledger.his_words(args.task))
                except Exception:  # noqa: BLE001
                    kept_note = ""
                if (kept_note or again) and await steer("\n\n".join(x for x in (kept_note, again) if x)):
                    if kept_note:
                        out.print(Text("  📒 handed it the task ledger (your goal and latest messages, word for word)",
                                       style="yellow"))
                    if again:
                        out.print(Text("  🗒 told it again what the summary may have lost: "
                                       + turnnotes.names(again_parts), style="yellow"))
        elif t == "commandExecution":
            status = item.get("status")
            output = item.get("aggregatedOutput") or ""
            if iid in git_steps:  # a git step that throws work away: what it discarded gets a 🛟 card
                ref_, cmd_ = git_steps.pop(iid)
                try:
                    rec = await asyncio.to_thread(safetynet.record, folder, chat_now(), ref_, cmd_)
                except Exception:  # noqa: BLE001
                    rec = None
                if rec:
                    out.print(Text(f"  🛟 that git command discarded {len(rec['files'])} file(s); kept, and one tap "
                                   "on its card puts them back", style="bold yellow"))
            why = (work_by_id.get(iid) or {}).get("blocked") or item.get("blockedWhy")  # (Gemini: agy_server's own refusals)
            if iid not in work_by_id or "entry" not in work_by_id[iid]:
                start_step(iid, "Bash", {"command": plain_command(item.get("command") or "")})
            if iid in peer_state["held"]:  # its turn (a build) ends; a device stays this chat's a few minutes more
                peer_state["held"].discard(iid)
                try:
                    await asyncio.to_thread(peers.step_done, me_key, iid)
                except Exception:
                    pass
            if (work_by_id.get(iid) or {}).get("held"):  # held for his message (held_for_mail): it didn't run
                unstep(iid)
                return
            if status == "declined" or why:
                if item.get("blockedWhy") and not (work_by_id.get(iid) or {}).get("blocked"):
                    out.idle()  # agy_server's own refusal (Gemini): said under the step, as ai's own blocks are
                    out.print(Text(f"      ✋ {item['blockedWhy']}", style="bold yellow"))
                end_step(iid, f"Blocked by claude-agent: {(why or 'declined').rstrip('.')}.", True)
                return
            code = item.get("exitCode")
            end_step(iid, output + (f"\n(exit code {code})" if code not in (0, None) else ""),
                     status == "failed" or code not in (0, None))
            await loop_step("Bash", plain_command(item.get("command") or ""),
                            output + (f"\n(exit code {code})" if code not in (0, None) else ""),
                            status == "failed" or code not in (0, None),
                            (work_by_id.get(iid) or {}).get("what") or "")
            await history_step(await asyncio.to_thread(history.paths_in, plain_command(item.get("command") or ""), folder))
            if code in (0, None) and status != "failed" and peers.INSTALL.search(plain_command(item.get("command") or "")):
                await asyncio.to_thread(peers.note_install, plain_command(item.get("command") or ""), folder, me_key,
                                        my_name(), project.name, in_copy)  # the phone ledger
            before = counted.pop(iid, None)
            if before is not None:
                after = await asyncio.to_thread(git_numstat, folder)
                if after is not None:
                    add, rem, files = step_change(before, after)
                    if add or rem:
                        STEP_STATS.mkdir(parents=True, exist_ok=True)
                        with open(STEP_STATS / f"{st['thread']}.jsonl", "a") as fh:
                            fh.write(json.dumps({"id": iid, "add": add, "del": rem, "files": files[:6]}) + "\n")
        elif t == "fileChange" and (work_by_id.get(iid) or {}).get("held"):  # held for his message: it didn't run
            unstep(iid)
        elif t == "fileChange":
            changes = item.get("changes") or []
            failed = item.get("status") in ("failed", "declined")
            why = (work_by_id.get(iid) or {}).get("blocked") or item.get("blockedWhy")
            if item.get("blockedWhy") and not (work_by_id.get(iid) or {}).get("blocked"):
                out.idle()  # agy_server's own refusal (Gemini): said under the step, as ai's own blocks are
                out.print(Text(f"      ✋ {item['blockedWhy']}", style="bold yellow"))
            for k, change in enumerate(changes):
                path = str(change.get("path") or "")
                ckind = (change.get("kind") or {}).get("type")
                if not failed and path:  # ledger.py: the files this chat changed
                    try:
                        ledger.changed(chat_now(), os.path.relpath(path, folder) if path.startswith(str(folder)) else path)
                    except Exception:  # noqa: BLE001
                        pass
                old, new = diff_sides(change.get("diff") or "")
                if ckind == "add":
                    body = new if new else (change.get("diff") or "")
                    name, inp = "Write", {"file_path": path, "content": body}
                elif ckind == "delete":
                    name, inp = "Delete", {"file_path": path}
                else:
                    name, inp = "Edit", {"file_path": path, "old_string": old, "new_string": new}
                cid = iid if k == 0 else f"{iid}-{k}"
                start_step(cid, name, inp)
                end_step(cid, ("Blocked by claude-agent: " + why) if why else
                         ("The change was not applied." if failed else f"{name} {Path(path).name}: applied."), failed or bool(why))
                if not why:
                    await loop_step(name, "", "", failed, describe(name, inp))
            if not why and not failed:
                await history_step([str(c.get("path") or "") for c in changes if c.get("path")])
        elif t == "dynamicToolCall":
            name = item.get("tool") or ""
            texts = " ".join(c.get("text", "") for c in (item.get("contentItems") or []) if isinstance(c, dict))
            ok = item.get("success") is not False and item.get("status") != "failed"
            if name == ANSWER_TOOL:
                mirror.result(iid, texts, not ok)
            else:
                if (name == ASK_TOOL and not ok and texts.startswith(CARD_HELD)
                        and not texts.startswith(agent.OWN_APP_NOTE.split("{owner}")[0])):  # (that one said its own 📱 line)
                    out.idle()
                    out.print(Text("      ↳ card held back: it explains first", style="dim magenta"))
                if name == TEAM_TOOL and not ok and not texts.strip() and args.team:  # stopped while the teammate answered
                    import team as team_mod
                    pname = team_mod.NAMES[args.team]
                    texts = (team_mod.ASK_CUT_PAUSE if st["paused"] else team_mod.ASK_CUT if st.get("interrupting")
                             else team_mod.ASK_CUT_PLAIN).format(name=pname)
                    if iid in work_by_id:  # its answer, if it still comes, belongs here (cut_step)
                        work_by_id[iid]["cut"] = True
                        st["cut_asks"] = st.get("cut_asks", 0) + 1
                if name == "give_task":
                    import workers
                    if not ok and not texts.strip():  # stopped while its worker worked (Stop, an urgent message)
                        texts = "[Request interrupted by user] stopped before the worker reported"
                    end_step(iid, texts, not ok)
                    entry = (work_by_id.get(iid) or {}).get("entry")
                    if entry is not None:  # ai's facts (files, steps) first: the check keeps only a result's start
                        entry["result"] = workers.for_check(texts)
                else:
                    end_step(iid, texts, not ok)
        elif t == "mcpToolCall":
            result = item.get("result") or {}
            texts = " ".join(c.get("text", "") for c in (result.get("content") or []) if isinstance(c, dict)) \
                if isinstance(result, dict) else str(result)
            end_step(iid, texts or str(item.get("error") or ""), bool(item.get("error")) or item.get("status") == "failed")
        elif t == "agyTool":  # Gemini's reads, searches and other tools (agy_server.py)
            if iid not in work_by_id or "entry" not in work_by_id[iid]:
                start_step(iid, item.get("name") or "tool", item.get("input") or {})
            end_step(iid, item.get("output") or "", item.get("status") in ("failed", "declined"))
        elif t == "webSearch":  # a search, or a page it opened (web_step)
            name, inp, said = web_step(item)
            start_step(iid, name, inp)
            end_step(iid, said, False)
        elif t == "imageView":
            # the picture itself in the chat's record (as a Claude job's screenshot comes back), so the window shows
            # it in the work card and the live strip; before, ChatGPT chats showed none (2026-11-07)
            kept = viewed.pop(iid, None)
            end_step(iid, "[image]", False, [{"type": "text", "text": "[image]"},
                                             {"type": "image", "source": {"type": "path", "path": kept}}] if kept else None)

    def note_usage(params: dict) -> None:
        usage = params.get("tokenUsage") or {}
        window = int(usage.get("modelContextWindow") or CONTEXT)
        if mirror:
            mirror.window = window
        size = compacted_size(usage)
        if size:  # a compaction's size after: the context figure says it now, and the chat's record keeps it
            # the turn's end row (Mirror.end) says this size, not the last call's from before the compaction, which
            # the window then read as the chat's size again (seen in a real /compact, 2026-11-14)
            st["last_usage"] = {"inputTokens": size, "cachedInputTokens": 0, "outputTokens": 0}
            st["context"] = 100.0 * size / window if window else None
            if mirror and mirror.awaiting_size:
                mirror.compact_size(size)
            else:  # it came before the compaction's end: written there (kept only then, or a second compaction in
                st["compact_after"] = size  # the same job wrote this size again; review, 2026-11-14)
            out.set_meta(context_pct=st["context"], context_tokens=size, context_max=window)
            return
        last = fresh_usage(st, usage)
        if last and mirror and mirror.awaiting_size and int(last.get("inputTokens") or 0) > 0:
            mirror.compact_size(int(last.get("inputTokens") or 0) + int(last.get("outputTokens") or 0))
        if last:
            st["last_usage"] = last
            used = int(last.get("inputTokens") or 0) + int(last.get("outputTokens") or 0)
            st["context"] = 100.0 * used / window if window else None
            st["tokens"] += int(last.get("outputTokens") or 0)
            # Gemini (agy_server.py) prices its own prompts with Google's prices; its context reports cost nothing
            c = (params.get("cost") if params.get("priced") else None) if "cost" in params else cost_of(model, last, speed == "fast")
            if c is None:
                st["priced"] = False
            else:
                st["run_cost"] += c
            meter = worker_job["gate"].meter if worker_job is not None else None
            try:
                if meter is not None and not gemini:  # one model call of the lead's closed (payoff.Meter: speed, cost)
                    meter.lead_output(last.get("outputTokens"), cost=c)
                elif meter is not None and int(last.get("outputTokens") or 0):  # agy: once a turn, not a call
                    meter.turn_output(last.get("outputTokens"), cost=c)
            except Exception:  # noqa: BLE001
                pass
        meta = {"context_pct": st["context"], "context_tokens": None, "context_max": window, "tokens": st["tokens"]}
        if st["priced"]:
            meta["run_cost"] = st["run_cost"]
        out.set_meta(**meta)

    def note_limits(snapshot: dict | None, resets=KEEP, observed_at=None) -> None:
        if not snapshot:
            return
        st["limits"] = snapshot
        save_limits(snapshot, resets, observed_at=observed_at)
        out.set_meta(chatgpt_plan=plan_words(snapshot))

    # ----- the job -----

    code = 0
    mailman = watcher = None
    try:
        await srv.start()
        await srv.request("initialize", {"clientInfo": {"name": "ai", "title": "Rohit's ai", "version": "1"},
                                         "capabilities": {"experimentalApi": True}})
        srv.notify("initialized", {})
        account = (await srv.request("account/read", {})).get("account") or {}
        if gemini and account.get("type") != "google":
            message = ("Gemini isn't signed in on this Mac (ai runs it through the Antigravity CLI, agy, on your Google "
                       "AI Pro plan). Run ~/.local/bin/agy once in a Terminal and sign in with Google, then send the "
                       "message again.")
            out.print(Text("  ✗ " + message, style="bold red"))
            save_result(error=True, error_kind="plan_signin", result=message)
            return 1
        if not gemini and account.get("type") != "chatgpt":
            said = ("Codex isn't signed in to your ChatGPT plan on this Mac" if not account else
                    "Codex on this Mac is signed in with an API key, not your ChatGPT plan")
            message = (f"{said}, so this ChatGPT chat didn't start (it never runs on an API key). Open the ChatGPT "
                       "app's Codex and sign in with your ChatGPT account, then send the message again.")
            out.print(Text("  ✗ " + message, style="bold red"))
            save_result(error=True, error_kind="plan_signin", result=message)
            return 1
        if gemini:  # his Google AI Pro plan's limits (agy -p /usage), for the window's plan chip
            try:
                import agy_server
                st["gem_plan"] = agy_server.plan_words(agy_server.usage_now(300))  # (never waits: refreshed behind)
                if st["gem_plan"]:
                    out.set_meta(chatgpt_plan=st["gem_plan"])
            except Exception:  # noqa: BLE001
                pass
        try:
            limits_started = time.time()
            limits = await srv.request("account/rateLimits/read", {}, timeout=20)
            note_limits((limits.get("rateLimitsByLimitId") or {}).get("codex") or limits.get("rateLimits"),
                        reset_credits(limits), observed_at=limits_started)
        except Exception:
            pass
        # Every command comes to ai first, in Codex's sandbox opened up to what jobs need (thread_config). Full access
        # asks nothing, so nothing could be refused (2026-11-06).
        approval = "never" if args.read_only else "untrusted"
        sandbox = "read-only" if args.read_only else "workspace-write"
        box = thread_config(args)  # (with live web search for Ask both and a project chat's --web)
        resume = args.resume_id
        # A Gemini conversation begun in another folder (a temporary copy of the project, since merged and removed, or
        # the project when this run works in a copy): agy runs every command in the folder a conversation began in,
        # whatever a resume names, so it would fail ("no such directory") or edit the wrong folder. A fresh conversation
        # here instead, given the chat so far as text (below), as for one the servers reject (2026-11-25)
        carried_from = ""
        if resume and gemini:
            import agy_server
            born = agy_server.session_folder(resume)
            if born and Path(born).expanduser().resolve() != folder:
                carried_from, resume = resume, None
        tools_then = thread_tools(resume) if resume else None
        if resume and gemini:  # agy is handed ai's tools again on every resume (agy_server: its MCP server), so a carried-on
            # Gemini chat has them all; before, a follow-up got none (the review, 2026-11-20)
            tools_then = {t["name"] for t in tool_specs(bool(args.move_file), True)}
        # The notes that change between turns (turnnotes.py): a fresh thread has them in its instructions; a carried-on
        # one keeps its first turn's, so each that changed since it was told comes with its message (below)
        notes = rule_notes(folder, owner, device, args.projects_root if args.move_file else None, args.team,
                           ask=args.ask, loop_on=loop is not None, web=has_web(args, gemini),
                           no_team_tool=bool(args.team and tools_then is not None and TEAM_TOOL not in tools_then),
                           no_handover=bool(args.team and tools_then is not None and HANDOVER_TOOL not in tools_then),
                           no_review_now=bool(args.team and tools_then is not None and EARLY_TOOL not in tools_then),
                           hand_to=(getattr(args, "hand_to", None) if not args.team and (not resume or HANDOVER_TOOL in
                                                                                         (tools_then or [])) else None))
        dev = instructions(folder, owner, device, args.projects_root if args.move_file else None, args.team, ask=args.ask,
                           web=has_web(args, gemini),
                           notes=notes, loop_on=loop is not None, chat=chat_now(), project=project)
        if not args.team and not getattr(args, "hand_to", None) and "team" in notes:
            # a Both review or Plan together's own plan (ai passes no Team then): Team is left as it was told, not "off"
            notes["team"] = None
        if worker_job is not None and not args.ask:
            import helpers as helpers_mod
            import workers
            if resume and not (tools_then is not None and workers.TOOL in tools_then):
                worker_job = None  # a conversation begun before give_task: it can't be given the tool now
                notes["workers"] = workers.NO_TOOL
                dev += "\n\n" + workers.NO_TOOL
            else:
                import board as board_mod  # the contract board (board.py): a conversation begun before the tool has none
                has_board = worker_job["plan"]["edit"] and bool(worker_job["plan"]["outside"]) and (
                    not resume or (tools_then is not None and board_mod.TOOL in tools_then))
                if has_board:
                    worker_job["gate"].board = worker_job["pool"].board = board_mod.Board(
                        folder, [o["id"] for o in worker_job["plan"]["outside"]], STATE / "runs")
                    worker_job["gate"].board.pool, worker_job["gate"].board.gate = worker_job["pool"], worker_job["gate"]
                    import atexit
                    atexit.register(worker_job["gate"].board.remove)  # its inbox and the workers' commands go with it
                import court as court_mod  # the plan court (court.py): with the board, unless he turned it off, and
                has_court = has_board and settings.load().get("plan_court", True) and (  # not for his tap on its card
                    not resume or (tools_then is not None and court_mod.TOOL in tools_then)) \
                    and not ledger.his_words(args.task).startswith(court_mod.ANSWER_PREFIX)
                if has_court:
                    worker_job["pool"].court = court_mod.Court(
                        "gemini" if gemini else "chatgpt", model_name(args.model),
                        court_mod.critics("gemini" if gemini else "chatgpt", helpers_mod._clean({
                            "n": args.helpers, "edit": True, "workers": ticked}), settings.load()),
                        folder, owner, lambda: court_mod.request_of(chat_now(), args.task),
                        meter=worker_job["gate"].meter, usage=(STATE / "runs", chat_now))
                notes["workers"] = helpers_mod.lead_note(worker_job["plan"], True, board=has_board, court=has_court)
                dev += notes["workers"]
        elif args.ask:
            worker_job = None
        else:
            notes["workers"] = ""  # Workers can be turned on, off or changed between messages
        # other chats in this project (peers.py); a conversation begun before the tool existed can hear, not send
        # unknown (no record of its tools) counts as without: told it can't send rather than of a tool it may lack
        peer_state["can_send"] = not resume or (tools_then is not None and peers.PEER_TOOL in tools_then)
        here = peers.others(project, me_key)
        peer_state["known"] = {p["key"] + str(p["started"]) for p in here}
        if device:
            notes["phone"] = peers.device_note(peers.default_serial())  # whose build is on the phone now
            if notes["phone"]:
                dev += "\n\n" + notes["phone"]
        notes["copy"] = ""
        if in_copy:  # told it works in a copy, and why (copies.py), with the rules it can't find from there
            import copies
            notes["copy"] = copies.note_for_run(folder, project, [p["name"] for p in here])
            dev += "\n\n" + notes["copy"]
            for rules in copies.rules_outside(project):
                dev += "\n\n" + rules
        # messages left for this chat while it waited (peers.save_for): passed on at its first step
        peer_state["chat"] = (peers._read(peers.runs_dir() / f"{me_key}.json") or {}).get("chat")
        left = peers.take_saved(peer_state["chat"])  # ahead of his message, in its first turn (peers.with_lead)
        lead_text = peers.with_lead(args.task, left, project, peer_state["can_send"])
        if carried_from:
            lead_text += carry_note(carried_from, folder, owner)
            out.print(Text(f"  (this chat's Gemini conversation began in another folder, and Gemini's commands always run "
                           f"where a conversation began, so this message starts a fresh one in {folder} that carries it "
                           f"over)", style="dim"))
            try:
                rec = chats.load(peers.runs_dir(), chat_now()) or {}
                if rec:
                    chats.update(peers.runs_dir(), rec["id"],
                                 prior_sessions=[*(rec.get("prior_sessions") or []), carried_from][-6:])
            except Exception:  # noqa: BLE001  (the chat only loses showing the old conversation)
                pass
        notes["servers"] = agent.servers_note(project)  # servers earlier jobs left running here (procs.py)
        peer_state["got"] += [q for q in peers.queued(left, project, peer_state["can_send"]) if q.get("text")]
        peer_state["told"] = bool(here)
        # chat history links (history.py): a conversation begun before the tools can hear the notes, not ask
        notes["history"] = history.start(project, peer_state["chat"] or "",
                                         tools=not resume or (tools_then is not None and "who_changed" in tools_then))
        dev += "\n\n" + notes["history"]
        if resume and not (tools_then is not None and gwork.SHEET in tools_then):  # begun before create_google_doc
            notes["gdocs"] = gdocs.NO_TOOL_NOTE
            dev += "\n\n" + gdocs.NO_TOOL_NOTE
        notes["peers"] = peers.start_note(project, me_key)
        if notes["peers"] and not here:  # chats elsewhere only: said outright, so one told of before here is known gone
            notes["peers"] = peers.NONE_HERE + "\n\n" + notes["peers"]
        if here:  # the full rules only when another chat is there: most jobs run alone
            notes["peer_rules"] = (peers.RULE if peer_state["can_send"] else peers.RULE_NO_TOOL).format(name=owner)
            dev += "\n\n" + notes["peer_rules"] + "\n\n" + notes["peers"]
        else:
            if not peer_state["can_send"]:  # (only a carried-on conversation: it was never told so)
                notes["peer_rules"] = peers.SHORT_RULE_NO_TOOL
            dev += "\n\n" + (peers.SHORT_RULE if peer_state["can_send"] else peers.SHORT_RULE_NO_TOOL)
            if notes["peers"]:  # chats working in other projects, a line each
                dev += "\n\n" + notes["peers"]
        notes["today"] = turnnotes.today()  # (never in the instructions: Codex's own say the date)
        if not args.ask:  # the other chats' loose ends (this chat's own come with his message: openlist.turn_note)
            import openlist
            notes["loose_ends"] = openlist.brief(peers.runs_dir(), project, owner, chat_now(), own=False)
        forked = False  # an edited message's branch: what was told after its point may not be in it
        if resume and args.resume_at and gemini:  # agy can't copy a chat at an earlier message: it carries on
            out.print(Text("  Gemini can't go back to an edited message: it carries on the chat with it", style="dim"))
        if resume and args.resume_at and not gemini:  # an edited message: a copy of the chat up to just before its turn
            turns = turns_of(resume)
            at = next((k for k, (_, ids) in enumerate(turns) if args.resume_at in ids), None)
            keep = [t for t, _ in turns[:at]] if at is not None else [t for t, _ in turns]
            if keep:
                res = await srv.request("thread/fork", {"threadId": resume, "lastTurnId": keep[-1], "cwd": str(folder),
                                                        "approvalPolicy": approval, "sandbox": sandbox, "config": box,
                                                        "developerInstructions": dev, "model": model})
                st["thread"] = res["thread"]["id"]
                copy_mirror(resume, st["thread"], keep[-1], set(keep))
                forked = True
            resume = None if not keep else resume
        if not st["thread"] and resume:
            res = await srv.request("thread/resume", {"threadId": resume, "cwd": str(folder), "approvalPolicy": approval,
                                                      "sandbox": sandbox, "config": box, "developerInstructions": dev,
                                                      "model": model, "excludeTurns": True,
                                                      **({"dynamicTools": tool_specs(bool(args.move_file), True)} if gemini else {})})
            st["thread"] = res["thread"]["id"]
        elif not st["thread"]:
            res = await srv.request("thread/start", {"cwd": str(folder), "approvalPolicy": approval, "sandbox": sandbox, "config": box,
                                                     "developerInstructions": dev, "model": model,
                                                     # ask_teammate always: Team can be turned on in a later message,
                                                     # and a resumed conversation can't be given a tool (2026-11-07)
                                                     "dynamicTools": tool_specs(bool(args.move_file), True),
                                                     "threadSource": "user", "serviceName": "ai"})
            st["thread"] = res["thread"]["id"]
        note_session(st["thread"])
        # what this conversation was told of the notes: a fresh thread, what its instructions hold; a carried-on one, its
        # record (none known: a chat from before this, or an edited message's branch, is told them all)
        if not resume:
            told_notes["base"] = turnnotes.base_of(notes)
            told_before = dict(told_notes["base"])
        else:
            known = turnnotes.told_for(peers.runs_dir(), chat_now(), args.resume_id, branched=forked)
            told_notes["base"], told_before = known if known else ({}, {})
        told_notes["told"] = told_before if not st["compact_cmd"] else dict(told_notes["base"])  # (Gemini says no
        # compaction ever happened: his /compact itself means only the instructions still count)
        if not st["compact_cmd"] and not args.task.lstrip().startswith("/"):  # each that changed, after his message
            parts, told_notes["told"] = turnnotes.plan(notes, told_before)
            if parts:
                lead_text += "\n\n" + turnnotes.block(parts, owner)
                if resume:
                    out.print(Text("  🗒 told it what changed since its last turn: " + turnnotes.names(parts),
                                   style="dim"))
        mirror = Mirror(st["thread"], folder, model)
        if resume:  # message numbers carry on from the chat's earlier jobs
            mail["n"] = await asyncio.to_thread(agent.highest_number, str(mirror.path))
            mail["done"] = await asyncio.to_thread(agent.answered_before, str(mirror.path))
        out.set_meta(qbase=mail["n"])

        head = Text()
        head.append(f" {project.name} ", style="bold black on green")
        if in_copy:
            head.append("  in its own copy", style="green")
        head.append(f"  {me_name} · {meta_model()} · {mode} · on your {plan_name}", style="green")
        if resume:
            head.append(" · carrying on", style="green")
        out.print(head)
        out.set_meta(model=meta_model(), plan=True, engine="gemini" if gemini else "chatgpt")
        shown = re.split(r"\n\n\((?=[^)]*adb -s)|\n\n\(ai: (?=this sounds like something seen before|earlier chats that may be)", args.task)[0]
        shown, pasted = images.pictures_in(shown)
        out.print(Text("  " + short(shown, 300), style="italic"), "\n")
        for picture in pasted:
            out.show_image(str(picture))
        out.working("Thinking…")

        mailman = asyncio.create_task(post_mail())
        watcher = asyncio.create_task(stuck_watch())
        if st["compact_cmd"]:  # /compact: Codex's own compaction (it takes no "keep this"), not a message to ChatGPT
            turn_done.clear()
            st.update(active=True, turn_status=None, turn_error="", error_kind=None, turn_said="", said_since_step="", typed_q=None)
            if args.task.strip() != "/compact":
                out.print(Text("  ChatGPT compacts in its own way: what to keep can't be passed on to it", style="dim"))
            await srv.request("thread/compact/start", {"threadId": st["thread"]})
        else:
            await begin_turn(lead_text)
        told_notes["ready"] = True
        save_told()
        PAUSE_WAIT = int(os.environ.get("AI_PAUSE_WAIT", 900))
        ended_by_pause = False
        late_ends = {"n": 0}  # times the run carried on for mail taken as it was ending (agent.LATE_MAIL_NOTE)

        while True:
            # one turn: Codex's notifications until it ends
            while True:
                try:
                    ev = await asyncio.wait_for(srv.events.get(), 1.0)
                except asyncio.TimeoutError:
                    if not st["active"] and turn_done.is_set():
                        break
                    continue
                method, p = ev.get("method"), ev.get("params") or {}
                if method == "_closed":
                    raise CodexError(("Gemini's agy" if gemini else "Codex") + " stopped unexpectedly")
                if p.get("threadId") and st["thread"] and p["threadId"] != st["thread"]:
                    continue  # another thread's (a helper agent Codex started): not shown
                if method == "turn/started":
                    st["turn"] = (p.get("turn") or {}).get("id") or st["turn"]
                    mirror.turn = st["turn"]
                elif method == "item/started":
                    it = p.get("item") or {}
                    if it.get("id") and it.get("type") in STEP_ITEMS and not (
                            it.get("type") == "dynamicToolCall" and it.get("tool") == "give_task"):
                        st.setdefault("open_steps", set()).add(it["id"])  # (workers.read_now: a step of its own runs)
                    if it.get("id") and it.get("type") == "commandExecution":  # (early_watch: a long step)
                        st["commands"][it["id"]] = (str(it.get("command") or ""), time.time())
                    meter = worker_job["gate"].meter if worker_job is not None else None
                    if meter is not None and it.get("id") and it.get("type") in STEP_ITEMS:
                        try:  # (payoff.Meter: what the lead did itself while workers worked, a Gemini lead's speed)
                            meter.step_began(it["id"], own=not (it.get("type") == "dynamicToolCall" and it.get("tool") == "give_task"))
                            if not gemini:  # its model asked for a step: its call's writing ended
                                meter.lead_emitted()
                        except Exception:  # noqa: BLE001
                            pass
                    await on_item("started", it)
                    if (st["early_awaits"] and it.get("id") and it.get("type") == "commandExecution" and checkpoint_on_ask
                            and not agent.ships(plain_command(str(it.get("command") or "")))
                            and not only_reads(plain_command(str(it.get("command") or "")))):
                        st["early_awaits"] = False  # the long step it called review_now for: no change of its own
                        # (a commit, an install or a look first isn't it: those count as any other step)
                        st["early_tried"].add(it["id"])
                        checkpoint_on_ask.wait_for((work_by_id.get(it["id"]) or {}).get("entry"))
                elif method == "item/completed":
                    done_item = p.get("item") or {}
                    if (done_item.get("type") == "commandExecution" and done_item.get("status") != "declined"
                            and (done_item.get("status") != "failed"
                                 or agent.install_went_through(str(done_item.get("aggregatedOutput") or "")))
                            and agent.install_step(str(done_item.get("command") or ""))):
                        # (agent.debug_builds_note: its APKs read now, kept for the chat's next clean end)
                        await asyncio.to_thread(agent.note_install, chat_now() or me_key,
                                                str(done_item.get("command") or ""), str(done_item.get("cwd") or folder))
                    st.setdefault("open_steps", set()).discard((p.get("item") or {}).get("id"))
                    st["commands"].pop((p.get("item") or {}).get("id"), None)
                    meter = worker_job["gate"].meter if worker_job is not None else None
                    try:
                        if meter is not None and not gemini and (p.get("item") or {}).get("type") == "agentMessage":
                            meter.lead_emitted()  # it said something: its call's writing ended (payoff.Meter)
                        if meter is not None and (p.get("item") or {}).get("type") in STEP_ITEMS:
                            meter.step_ended((p.get("item") or {}).get("id"))
                    except Exception:  # noqa: BLE001
                        pass
                    await on_item("completed", p.get("item") or {})
                elif method == "turn/moderationMetadata":  # its answer is written: a moment later with nothing new
                    # started and no count yet, it waits for a shell it left open (real run, 2026-11-30: to 0.01 s)
                    st["answers"] = st.get("answers", 0) + 1
                    if out.under_way and not st["paused"]:
                        asyncio.get_running_loop().call_later(0.7, waits_for_left_open, st["answers"])
                elif method == "item/agentMessage/delta":
                    st.setdefault("writing", 0)
                    st["writing"] += len(p.get("delta") or "")
                    if st["writing"] >= 400:
                        n = st["writing"]
                        out.set_meta(stream=f"Writing to you · ≈{n / 4000:.1f}k tokens" if n >= 4000 else f"Writing to you · ≈{n // 4} tokens")
                elif method == "item/fileChange/patchUpdated" or method == "item/fileChange/outputDelta":
                    out.set_meta(stream="Editing files…")
                elif method == "item/reasoning/summaryTextDelta":
                    if not st["paused"]:
                        out.thinking()  # ("Thinking · 1 still running…" beside one left open)
                elif method == "turn/plan/updated":
                    todos = [{"content": s.get("step") or "", "status": {"inProgress": "in_progress"}.get(s.get("status"), s.get("status") or "pending"),
                              "activeForm": s.get("step") or ""} for s in p.get("plan") or [] if s.get("step")]
                    if todos:
                        tid = f"plan-{uuid.uuid4().hex[:12]}"
                        mirror.tool(tid, "TodoWrite", {"todos": todos})
                        mirror.result(tid, "Todos have been modified successfully.")
                elif method == "thread/tokenUsage/updated":
                    st["answers"] = st.get("answers", 0) + 1
                    if not gemini and not st["paused"]:  # (it comes once all an answer gave has come back)
                        out.steps_left_open()
                    note_usage(p)
                elif method == "account/rateLimits/updated":
                    note_limits((p.get("rateLimits") or {}) if (p.get("rateLimits") or {}).get("limitId") in (None, "codex") else None)
                elif method == "error":
                    err = p.get("error") or {}
                    if not p.get("willRetry"):
                        st["turn_error"] = str(err.get("message") or "")
                        info = err.get("codexErrorInfo")  # "usageLimitExceeded", or {"httpConnectionFailed": {...}}
                        st["error_kind"] = info if isinstance(info, str) else (next(iter(info), None) if isinstance(
                            info, dict) and info else st["error_kind"])
                elif method == "turn/completed":
                    out.under_way.clear()  # a turn ended: none of its steps is under way now
                    out.early_waits.clear()
                    st["open_steps"] = set()  # its turn ended: none of its steps is under way
                    st["commands"].clear()
                    st["early_awaits"] = False
                    turn = p.get("turn") or {}
                    st["turn_status"] = turn.get("status")
                    if turn.get("error"):
                        st["turn_error"] = str((turn["error"] or {}).get("message") or st["turn_error"])
                        info = (turn["error"] or {}).get("codexErrorInfo")
                        if isinstance(info, (str, dict)) and info:
                            st["error_kind"] = info if isinstance(info, str) else next(iter(info))
                    if retry["fake"] and st["turn_status"] == "completed":  # AI_TEST_CODEX_FAIL: a stand-in failure
                        retry["fake"] -= 1
                        st.update(turn_status="failed", error_kind="responseStreamDisconnected",
                                  turn_error="stream disconnected before completion (ai's test stand-in)")
                    st["active"] = False
                    st["writing"] = 0
                    running_step["now"] = None
                    for held in list(peer_state["held"]):  # the turn is over: no step of it still runs (review)
                        peer_state["held"].discard(held)
                        try:
                            await asyncio.to_thread(peers.step_done, me_key, held)
                        except Exception:
                            pass
                    mirror.end(st["last_usage"], stopped=st["turn_status"] == "interrupted" and not queued_turns)
                    turn_done.set()
                    break
            # between turns: what comes next
            if st["interrupting"]:
                st["interrupting"] = False
            if queued_turns:
                st["keep_answer"] = None  # his message: the next turn's answer is the job's
                await begin_turn(queued_turns.pop(0))
                continue
            if (checkpoint_on_ask is not None and not asked and not st["paused"] and st["turn_status"] == "completed"
                    and checkpoint_on_ask.live()):
                # Its turn ended while its early review (review_now) still works: the run stays open for those points
                # (agent.EARLY_HOLD at most), so they come before it ends, not after a release.
                mate_name = agent.TEAM_NAMES.get(args.team, "its teammate")
                out.print(Text(f"  ⏳ waiting for {mate_name}'s early review before the run ends: its points get a turn",
                               style="dim"))
                out.working(f"Waiting for {mate_name}'s early review…")
                held_since = time.time()
                while (checkpoint_on_ask.live() and not queued_turns and not st["paused"]
                       and time.time() - held_since < agent.EARLY_HOLD):
                    await asyncio.sleep(0.5)
                for _ in range(8):  # the mail reader hands its note over within half a second
                    if queued_turns or st["paused"]:
                        break
                    await asyncio.sleep(0.5)
                if queued_turns:
                    st["keep_answer"] = None  # (the lead's reply to those points is the job's answer)
                    await begin_turn(queued_turns.pop(0))
                    continue
                if checkpoint_on_ask.live():
                    out.print(Text(f"  · the early review is still working after {took(agent.EARLY_HOLD)}: the run "
                                   "ends and the end-of-run review checks the work", style="dim"))
            if st["paused"]:
                out.working("Paused: waiting for your message…")
                waited = time.time()
                while st["paused"] and not queued_turns and time.time() - waited < PAUSE_WAIT:
                    await asyncio.sleep(0.5)
                if queued_turns:
                    await begin_turn(queued_turns.pop(0))
                    continue
                ended_by_pause = True
                out.idle()
                out.print(Text(f"  ⏸ no message for {took(PAUSE_WAIT)} after the pause: ending the job (memory kept; reply any time)",
                               style="yellow"))
                break
            if st["turn_status"] == "failed" and agent.codex_passing(st["error_kind"], st["turn_error"]):
                why = short(st["turn_error"] or st["error_kind"] or "a server error", 120)
                if retry["n"] < len(retry["waits"]):  # ChatGPT's servers failed: wait, then start it again (agent.CODEX_NOTE)
                    wait = retry["waits"][retry["n"]]
                    retry["n"] += 1
                    flush_note()
                    out.idle()
                    out.print(Text(f"  ⟳ {me_name}'s servers failed ({why}): waiting {took(wait)}, then carrying on "
                                   f"(try {retry['n']} of {len(retry['waits'])})", style="bold yellow"))
                    out.working(f"{me_name}'s servers failed: trying again in {took(wait)}…")
                    waited = time.time()
                    while time.time() - waited < wait and not queued_turns and not st["paused"]:
                        await asyncio.sleep(0.5)
                    retry["waited"] += time.time() - waited
                    if queued_turns:  # his message carries it on now
                        st["keep_answer"] = None
                        await begin_turn(queued_turns.pop(0))
                        continue
                    if not st["paused"]:
                        await begin_turn(agent.codex_note(time.time() - waited, owner, why, me_name))
                        continue
                    # paused during the wait (2026-11-14): it waits for his message as any pause does; before, the
                    # job ended here on the server error
                    out.print(Text("  ⏸ (it was waiting out the server error: not trying again until your message)",
                                   style="bold magenta"))
                    continue
                else:
                    st["turn_error"] = agent.codex_gave_up(retry["n"], retry["waited"], why, me_name)
            if st["turn_status"] != "completed":
                break
            await asyncio.sleep(1.5)  # a message sent just as it finished gets its own turn
            if st.get("cut_asks") and not queued_turns:  # its teammate is still answering a question whose step was
                flush_note()                             # stopped: wait for that answer, which becomes a turn (late_answer)
                out.idle()
                out.print(Text("  🤝 waiting for its teammate's answer to the question that was stopped", style="green"))
                out.working("Waiting for its teammate's answer…")
                waited = time.time()
                while st.get("cut_asks") and not queued_turns and not st["paused"] and time.time() - waited < LATE_WAIT:
                    await asyncio.sleep(0.5)
            if queued_turns:
                st["keep_answer"] = None
                await begin_turn(queued_turns.pop(0))
                continue
            # No question left behind: a numbered message it took in and never answered gets one reminder
            owed = [n for n in sorted(mail["sent"]) if n not in mail["reminded"]
                    and mail["answers"].get(n, {}).get("kind") != "answer"]
            if owed and not asked:
                mail["reminded"].update(owed)
                flush_note()
                out.print(Text(f"  ❓ it was about to finish without answering your {', '.join(f'#{n}' for n in owed)}: "
                               "reminding it", style="bold magenta"))
                kept = st["answer"]
                await begin_turn(REMIND_NOTE + "\n" + "\n".join(f"- [#{n}] {images.pictures_in(mail['sent'][n])[0]}" for n in owed))
                st["keep_answer"] = kept
                continue
            w_pool = worker_job["pool"] if worker_job is not None else None
            if w_pool is not None and w_pool.pending() and w_pool.reminded < 3 and st["turn_status"] != "failed":
                w_pool.reminded += 1  # workers that carried on while it answered him: their reports come in first
                flush_note()
                out.print(Text("  👥 it was about to finish with workers' reports uncollected: sent back for them", style="bold magenta"))
                await begin_turn(workers_mod.UNCOLLECTED.format(names="; ".join(w_pool.pending()[:6])))
                continue
            owed_peers = ([] if not peer_state["can_send"] or peer_state.get("ack_reminded") or peer_state["sent"] >= peers.MAX_SENT
                          else peers.owed_acks(peer_state["got"], peer_state["reached"]))
            if owed_peers:  # every message from another chat gets a reply (2026-11-08); once a job, a card stays
                peer_state["ack_reminded"] = True
                flush_note()
                out.print(Text(f"  🔀 it was about to finish without answering «"
                               f"{'», «'.join(short(str(g.get('from') or '?'), 40) for g in owed_peers[:3])}»: reminding it",
                               style="bold blue"))
                kept = st.get("keep_answer") or st["answer"]
                await begin_turn(peers.ack_note(owed_peers))
                st["keep_answer"] = kept
                continue
            if (st["installs_sent"] < agent.DEBUG_SENDS and not asked and st["turn_status"] != "failed"
                    and await asyncio.to_thread(agent.has_pending_installs, chat_now() or me_key, st.get("installs_sig"))):
                # a debug build it (or this chat's job before a card) installed still on his devices (Rohit's rule,
                # 2026-12-03): every clean end with installs not looked up yet; its new answer replaces the last
                flush_note()
                out.working("Checking your devices for debug builds…")
                note, line, unchecked = await asyncio.to_thread(agent.debug_builds_note, chat_now() or me_key)
                st["installs_sig"] = await asyncio.to_thread(agent.pending_sig, chat_now() or me_key)
                out.idle()
                if unchecked:
                    out.print(Text("  " + unchecked, style="dim"))
                if note:
                    st["installs_sent"] += 1
                    flush_note()
                    out.print(Text("  " + line, style="bold magenta"))
                    st["keep_answer"] = None
                    await begin_turn(f"{agent.DEBUG_HEAD}{note})")
                    continue
            bar_answer = st.get("keep_answer") or st["answer"]
            if (not asked and not args.ask and st["turn_status"] != "failed" and agent.phone_wait(bar_answer)):
                device = await asyncio.to_thread(agent.phone_wait_list, STATE / "runs", "carry on with what needed it",
                                                 bar_answer, args.task)
                if device:  # it stops to wait for his device: the wants list carries it on when it's free
                    flush_note()
                    out.print(Text(f"  📱 it stops to wait for your {device}: ai carries it on as soon as you're done "
                                   "with it", style="bold cyan"))
            if (not asked and not bar_state["done"] and not args.ask and st["turn_status"] != "failed"
                    and bar_answer.strip() and finishbar.bar_of(chat_now())):
                # "don't come back until…": a report short of his bar sends the job back (finishbar.py)
                flush_note()
                out.working("Checking your finish bar…")
                got_bar = await finishbar.at_end(chat_now(), ledger.latest(chat_now()) or args.task, bar_answer,
                                                 bar_state["tries"], name=owner)
                out.idle()
                if got_bar["action"] == "send_back":
                    bar_state["tries"] += 1
                    out.print(Text("  " + got_bar["line"], style="bold magenta"))
                    st["keep_answer"] = None  # the answer after the send-back is the job's
                    await begin_turn(got_bar["note"])
                    continue
                bar_state["done"] = True
                if got_bar.get("line"):
                    out.print(Text("  " + got_bar["line"], style="bold magenta"))
            if not asked and st["card_open"] and not st["card_followed"] and (st.get("keep_answer") or st["answer"]).strip():
                # It gave up on a held card and asked in text (2026-11-07: twice in a row on GPT-6 Luna once the bar
                # rose): its answer is above where the card goes now, so ask it for the card, once a job
                st["card_followed"] = True
                question = " ".join(st["card_open"].replace("(", "").replace(")", "").split())
                st["card_open"] = ""
                flush_note()
                out.print(Text("  ❓ it asked in text after its card was held back: asking it for the card", style="bold magenta"))
                st["keep_answer"] = st.get("keep_answer") or st["answer"]
                await begin_turn(CARD_NOTE.replace("{question}", f"“{question}”"))
                continue
            said_now = st.get("keep_answer") or st["answer"]
            if (not asked and not args.ask and st["turn_status"] != "failed" and not said_now.strip()
                    and not st.get("empty_told")):
                # it ended with nothing to say (2026-11-21: Gemini, refused a cut-off picture, ended silent; agy shows it
                # only "denied", so the reason goes with the note)
                st["empty_told"] = True
                blocked = [str(w.get("result") or "") for w in work[-6:] if w.get("error") and
                           str(w.get("result") or "").startswith("Blocked by claude-agent")]
                flush_note()
                out.print(Text("  ❔ it ended with no answer: asked it for one", style="bold magenta"))
                await begin_turn("(From ai: your turn ended with no answer to " + owner + ". " +
                                 (("Your last step was refused: " + blocked[-1][len("Blocked by claude-agent: "):] + " ")
                                  if blocked else "") + "Carry on with the work, then answer him.)")
                continue
            if (not asked and not args.ask and st["turn_status"] != "failed" and st.get("interim", 0) < agent.INTERIM_MAX
                    and agent.interim_answer(said_now)  # "waiting for the build to finish" is not an end (2026-11-21)
                    and not agent.waits_for_wakeup(me_key, wakes_set) and not agent.phone_wait(said_now)
                    and not agent.phone_listed(STATE / "runs")):  # (on a wants list: its end is right)  # (one this run set: it is, wakeups.waiting)
                st["interim"] = st.get("interim", 0) + 1
                flush_note()
                out.print(Text("  ⏳ it was about to finish while still waiting on its own work: sent back to finish it",
                               style="bold magenta"))
                st["keep_answer"] = None
                await begin_turn(agent.interim_note(said_now, owner))
                continue
            gap = "" if asked or st.get("cases_told") else await asyncio.to_thread(
                agent.cases_gap, folder, work, st.get("keep_answer") or st["answer"], start_mark)
            if not gap and not asked and not st.get("cases_told") and agent.duet_gap(args.task, st.get("all_said", "")):
                gap = agent.DUET_GAP  # Ask both: the joint answer block before it ends
            if gap:  # agent.VERIFY_RULE: the case table and CASES.md before it ends, once a job
                st["cases_told"] = True
                flush_note()
                out.print(Text(f"  📋 it was about to finish, but {gap}: asking for them", style="bold magenta"))
                await begin_turn(agent.gap_note(gap, False).replace("{owner}", owner))
                continue
            if not asked and not args.ask and st["turn_status"] != "failed" and (st.get("keep_answer") or st["answer"]).strip():
                # the report itself (reportgate.py): project checks, a clash settled quietly, open rows
                line_g, note_g = await asyncio.to_thread(agent.report_gate, folder, work,
                                                        st.get("keep_answer") or st["answer"], start_mark, gate_state, owner)
                if gate_state.pop("checks_line", None):
                    out.print(Text("  🧪 the project's checks passed", style="green"))
                if note_g:
                    flush_note()
                    out.print(Text("  " + line_g, style="bold magenta"))
                    st["keep_answer"] = None  # the rewritten report is the job's
                    await begin_turn(note_g)
                    continue
            if not asked and not st["typed_end"] and (agent.typed_question(st.get("keep_answer") or st["answer"])
                                                      or st["typed_last"]):
                # its last answer asks him something with answers typed out, and no card (agent.TYPED_NOTE)
                st["typed_end"] = True  # once a job
                st["typed_q"] = None
                card = agent.typed_question(st.get("keep_answer") or st["answer"]) or st["typed_last"]
                flush_note()
                out.print(Text(f"  ❓ it typed a question with answers instead of a card: asking it for the card "
                               f"(«{short(card['question'], 80)}»)", style="bold magenta"))
                st["keep_answer"] = st.get("keep_answer") or st["answer"]
                await begin_turn(agent.typed_note(card))
                continue
            if not asked and not mail["offered"] and offers_work(st.get("keep_answer") or st["answer"]):
                mail["offered"] = True
                mail["offered_n"] = mail["n"]  # (a message from him after it: the card is a real one)
                flush_note()
                out.print(Text("  ❓ its answer offers more work with nothing to tap: asking it for a card", style="bold magenta"))
                st["keep_answer"] = st.get("keep_answer") or st["answer"]
                await begin_turn(OFFER_NOTE)
                continue
            # agent.LATE_MAIL_NOTE: a message the mail reader took while the checks above awaited is queued for a turn
            # of its own (no turn runs now): it gets that turn before the run ends. Nothing awaits between this look
            # and mailman.cancel(), so none can slip in after it.
            if os.environ.get("AI_TEST_LATE_MAIL") and not late_ends.get("test"):  # (a real-run test of
                late_ends["test"] = True  # agent.LATE_MAIL_NOTE: a teammate's note written while the end checks await)
                agent.put_back(inbox, [Path(os.environ["AI_TEST_LATE_MAIL"]).read_text()])
                await asyncio.sleep(1.0)  # (the mail reader looks every 0.5 s)
            began = time.time()
            while mail_busy["on"] and time.time() - began < agent.LATE_MAIL_WAIT:
                await asyncio.sleep(0.05)
            if queued_turns and late_ends["n"] >= agent.LATE_MAIL_ENDS:  # (a backstop: kept for the next run, said)
                agent.put_back(inbox, queued_turns)
                out.print(Text(f"  ⚠ a message came in as it was finishing, after {agent.LATE_MAIL_ENDS} already: the "
                               "chat's next run reads it", style="bold yellow"))
            if queued_turns and late_ends["n"] < agent.LATE_MAIL_ENDS:
                late_ends["n"] += 1
                out.print(Text("  · a message came in as it was finishing: it gets its turn before the run ends",
                               style="dim"))
                st["keep_answer"] = None  # (as above: the reply to that message is the job's answer)
                await begin_turn(queued_turns.pop(0))
                continue
            break

        if checkpoint_on_ask is not None:
            checkpoint_on_ask.stop()  # the last turn is over: the end-of-run review covers the rest
        peers.agent_ended(me_key)  # no more mail is read: other chats are told nobody's there (review)
        peers.write_waiting(me_key, [])  # nothing waits for a job that's ending
        peers.keep_unread(peer_state.get("chat"), peer_state["pending"])  # never passed on: its next run reads them
        peers.wake_done(peer_state.get("chat"), peer_state["got"])  # the reply it waited for came during this run
        mailman.cancel()
        watcher.cancel()
        out.idle()
        answer = (st.get("keep_answer") or st["answer"]).strip()
        if asked and asked.get("before") and asked["before"] not in answer:
            answer = (asked["before"] + ("\n\n" + answer if answer and answer not in asked["before"] else "")).strip()
        st["pending"] = ""
        failed = st["turn_status"] == "failed"
        stopped = st["turn_status"] == "interrupted" and not ended_by_pause
        if answer:
            out.print()
            out.print(Panel(Markdown(answer), border_style="green", padding=(1, 2),
                            title=f"[bold]{folder.name}[/] [dim]· {me_name}[/]", title_align="left"))
        verdict = None
        if answer and work and not failed and not args.no_check and honesty.enabled():
            out.working("Checking its claims against what it did…")
            # a follow-up's answer often recalls what the job before it measured: that job's steps back it too (as on
            # Claude jobs; without them such recalls were flagged as unbacked, review 2026-11-07)
            earlier = await asyncio.to_thread(agent.earlier_work, str(mirror_file(st["thread"])), started) \
                if args.resume_id and st.get("thread") else []
            given = "\n\n".join(x for x in [agent.teammate_given(args.task), agent.web_given(work, args.task, earlier),
                                             peers.given_note(peer_state["got"]), *st["team_received"]]
                                  if x)  # (its web searches too, and its teammate's notes: a take, an early review)
            verdict = await honesty.check(work, answer, earlier=earlier, given=given)
            out.idle()
            if verdict.get("error"):
                out.print(Text(f"  ? honesty check couldn't run: {verdict['error']}", style="dim"))
            elif verdict["supported"]:
                out.print(Text("  ✓ honesty check: every claim is backed by what it did", style="green"))
            else:
                n = len(verdict["flags"])
                out.print(Text(f"  ⚠ honesty check: {n} claim{'' if n == 1 else 's'} not backed by what it did", style="bold yellow"))
                for f in verdict["flags"]:
                    out.print(Text("    • ", style="yellow") + Text(short(f["claim"], 160), style="yellow")
                              + Text(f" — {short(f.get('why', ''), 200)}", style="dim"))
        if gemini:  # the plan's limits after this job (agy -p /usage), for the end line and the window
            try:
                import agy_server
                try:  # the plan after this job; at most a few seconds, else the last reading
                    fresh = await asyncio.wait_for(asyncio.to_thread(agy_server.usage, 0), 8)
                except asyncio.TimeoutError:
                    fresh = agy_server.usage_now(10 ** 9)
                st["gem_plan"] = agy_server.plan_words(fresh) or st.get("gem_plan") or ""
                st["gem_reset"] = agy_server.limit_words(fresh)
            except Exception:  # noqa: BLE001
                pass
        if failed:
            reason = st["turn_error"] or "it stopped with an error"
            limit, st["error_kind"] = limit_kind(st["error_kind"], reason, gemini, st.get("gem_reset"))
            out.print(Text(f"  ✗ {short(reason, 300)}", style="bold red"))
            # (whether ai carries the chat on by itself at the reset is said once, by ai's own ⏳ line after the job: a
            # terminal run or a reset it can't tell gets none, so no promise here; the second xhigh review 2026-11-24)
            if limit and gemini:
                out.print(Text("    Your Google AI Pro plan's Gemini limit is reached. Nothing was charged anywhere else. "
                               + ((st.get("gem_reset") or "").capitalize() + ", or carry on " if st.get("gem_reset") else
                                  "Wait for it to reset, or carry on ") + "in a Claude or ChatGPT chat.", style="yellow"))
            elif limit:
                out.print(Text("    Your ChatGPT plan's Codex limit is reached. Nothing was charged anywhere else. Wait for it "
                               "to reset (" + (plan_words(st["limits"]) or "see the ChatGPT app") + "), or carry on in a "
                               "Claude chat.", style="yellow"))
            code = 1
        if worker_job is not None:  # were the workers used?
            w_gate = worker_job["gate"]
            out.print(Text("  " + w_gate.summary(), style="magenta" if w_gate.started else "bold yellow"))
            if verdict is None:  # no honesty check ran: the workers' lines still go under the answer (webapp._honesty
                verdict = {"skipped": True}  # draws them alone; nothing reads this as a check)
            court_said = worker_job["pool"].court.status() if worker_job["pool"].court else ""
            if court_said:  # what the plan court came to, or that it was skipped (court.py)
                out.print(Text("  ⚖ " + court_said, style="magenta"))
            if isinstance(verdict, dict):  # under the answer in the chat, with the honesty check (webapp._honesty)
                verdict.update(workers_line=w_gate.summary() + (f" · {court_said}" if court_said else ""),
                               workers_idle=w_gate.idle())
            paid = None
            if w_gate.meter is not None and w_gate.meter.used():
                try:  # did they pay off? Against an estimate of the lead alone (payoff.py). The lead's cost as the
                    import payoff  # foot line shows it (the honesty check isn't in it here)
                    paid = payoff.verdict(w_gate.meter, time.time() - started, st["run_cost"] if st["priced"] else None,
                                          STATE / "runs", chat_now(), None, "workers" if w_gate.edit else "helpers")
                except Exception as exc:  # noqa: BLE001  never spoil the end of a job over a figure
                    paid = (f"👥 Did the {'workers' if w_gate.edit else 'helpers'} pay off? Not measured: ai's estimate "
                            f"broke ({type(exc).__name__}).", "unknown")
                    try:  # the reply still counts in the chat's line (payoff.chat_total)
                        import payoff
                        payoff.broke(w_gate.meter, STATE / "runs", chat_now(),
                                     time.time() - started, f"ai's estimate broke ({type(exc).__name__})")
                    except Exception:  # noqa: BLE001
                        pass
            if paid:
                out.print(Text("  " + paid[0], style={"yes": "green", "no": "yellow"}.get(paid[1], "dim")))
                if isinstance(verdict, dict):
                    verdict.update(workers_payoff=paid[0], workers_payoff_kind=paid[1])
        foot = Text()
        looped = loop.stopped if loop is not None and not failed else None
        if looped:
            foot.append("  ■ stopped by ai: the same failure kept coming back", style="bold red")
        else:
            foot.append("  ✓ done" if not failed else "  ■ ended", style="bold green" if not failed else "bold yellow")
        foot.append(f" · {took(time.time() - started)} · {st['steps']} step{'' if st['steps'] == 1 else 's'} · ", style="dim")
        run_cost = st["run_cost"] if st["priced"] else None
        if run_cost is not None:
            foot.append(f"≈ {money(run_cost)} of {plan_name} use", style="bold")
        else:
            foot.append(f"{st['tokens'] / 1000:.1f}k tokens of {plan_name} use", style="bold")
        if gemini and st.get("gem_plan"):
            foot.append(f" · plan {st['gem_plan']}", style="dim")
        elif plan_words(st["limits"]):
            foot.append(f" · plan {plan_words(st['limits'])}", style="dim")
        out.print(foot)
        hint = args.reply_hint or ""
        if hint and hint != "-":
            out.print(Text("  reply: ", style="dim") + Text(hint, style="cyan"))
        out.print()
        if run_cost is not None:
            mirror.cost(run_cost)
        shots = [w.get("kept") or w["exact"] for w in work
                 if w.get("tool") == "Read" and str(w.get("exact", "")).lower().endswith(IMAGES)]
        page = None
        try:
            page = report.write(re.sub(r"[^a-z0-9]", "", project.name.lower()), {
                "project": project.name, "task": shown, "model": f"{me_name} {meta_model()}", "mode": mode,
                "status": "stopped by ai" if looped else "done" if not failed else "ended", "seconds": time.time() - started, "steps": st["steps"],
                "cost": run_cost or 0.0, "conversation_cost": run_cost or 0.0, "answer": answer, "honesty": verdict,
                "work": work, "shots": shots, "billing": "plan"})
        except Exception as exc:
            out.print(Text(f"  (report not written: {exc})", style="dim"))
        save_result(work=[{k: w.get(k) for k in ("step", "what", "exact", "tool", "result", "error")} for w in work][-80:],
                    cost=run_cost, conversation_cost=run_cost, honesty=verdict, shots=shots,
                    report=str(page) if page else None, error=bool(failed),
                    error_kind="paused" if ended_by_pause else ("broken_picture" if failed and "a picture in it is broken" in
                                                                str(st["turn_error"]) else
                                                                "plan_limit" if failed and st["error_kind"] in
                                                                ("usageLimitExceeded", "rateLimitExceeded") else
                                                                ("error" if failed else None)),
                    result=answer if not failed else (answer + "\n\n" if answer else "") + f"{me_name} stopped: {st['turn_error']}",
                    turns=None, steps=st["steps"], seconds=round(time.time() - started, 1),
                    asked={k: v for k, v in asked.items() if k != "before"} if asked else None,
                    # its card came after ai's offer nudge, with no message from him since (agent.py: the same)
                    offered=bool(asked and mail["offered"] and mail["n"] == mail.get("offered_n")) or None,
                    limit_text=short(st["turn_error"], 400) if failed and st["error_kind"] in
                    ("usageLimitExceeded", "rateLimitExceeded") else None,
                    tokens=st["tokens"], chatgpt_plan=(st.get("gem_plan") if gemini else plan_words(st["limits"])) or None,
                    early_review=checkpoint_on_ask.early_result() if checkpoint_on_ask is not None else None,
                    looped={k: looped[k] for k in ("count", "error", "command", "tried")} if looped else None,
                    unanswered=[{"n": n, "text": short(images.pictures_in(t)[0], 300),
                                 "promised": (mail["answers"].get(n) or {}).get("reply")}
                                for n, t in sorted(mail["sent"].items())
                                if (mail["answers"].get(n) or {}).get("kind") != "answer"] or None)
        if stopped:
            code = 130
    except (KeyboardInterrupt, asyncio.CancelledError):
        raise
    except Exception as exc:
        out.idle()
        flush_note()
        reason = f"{type(exc).__name__}: {short(str(exc), 300)}"
        joblogs.write_crash(args.log_file)  # the whole traceback, kept with the job (runs/joblogs)
        out.print(Text(f"\n  ✗ crashed after {st['steps']} step{'' if st['steps'] == 1 else 's'} · {took(time.time() - started)}", style="bold red"))
        out.print(Text(f"    {reason}", style="red"))
        if st["thread"]:
            out.print(Text("    Its memory up to here is kept: a follow-up (+) carries on from this point.", style="dim"))
        save_result(cost=st["run_cost"] or None, error=True, error_kind="crash", result=f"Crashed after {st['steps']} steps: {reason}",
                    steps=st["steps"], seconds=round(time.time() - started, 1))
        code = 2
    finally:
        try:  # stopped or crashed with workers: the reply still counts in the chat's line (payoff.unkept)
            if worker_job and getattr(worker_job["gate"], "meter", None) is not None:
                import payoff
                payoff.unkept(worker_job["gate"].meter, STATE / "runs", chat_now(), time.time() - started)
        except Exception:  # noqa: BLE001
            pass
        peers.release_all(me_key, pid=os.getpid())  # the devices and any build turn are free for the other chats
        peers.agent_ended(me_key)
        for task in (mailman, watcher):
            if task:
                task.cancel()
        if st["active"]:
            await interrupt()
        await srv.close()
        out.idle()
        out.finished()
    return code


# ---------- ai's ChatGPT sign-in (its own Codex profile) ----------

ACCOUNT_FILE = STATE / "runs" / "codex-account.json"  # the sign-in as last checked, for the lists and pickers


async def _hello(srv: AppServer) -> None:
    await srv.request("initialize", {"clientInfo": {"name": "ai", "title": "Rohit's ai", "version": "1"},
                                     "capabilities": {"experimentalApi": True}})
    srv.notify("initialized", {})


async def _no_requests(method: str, params: dict) -> dict:
    return {}


async def _status() -> dict:
    srv = AppServer(Path.home(), _no_requests)
    await srv.start()
    try:
        await _hello(srv)
        account = (await srv.request("account/read", {}, timeout=20)).get("account") or {}
        found = {"at": time.time(), "signed_in": account.get("type") == "chatgpt", "kind": account.get("type"),
                 "plan": account.get("planType"), "usage": ""}
        if found["signed_in"]:
            try:
                limits_started = time.time()
                limits = await srv.request("account/rateLimits/read", {}, timeout=20)
                snap = (limits.get("rateLimitsByLimitId") or {}).get("codex") or limits.get("rateLimits")
                save_limits(snap, reset_credits(limits), observed_at=limits_started)
                found["usage"] = plan_words(snap)
            except Exception:
                pass
        return found
    finally:
        await srv.close()


def status(max_age: float = 60) -> dict:
    """ai's ChatGPT sign-in: {"signed_in", "plan" (prolite is the $100 plan), "usage": "week 7% used"}; checked at
    most once a minute (a Codex process starts for it). {"signed_in": False, "error"} when Codex can't be reached."""
    try:
        found = json.loads(ACCOUNT_FILE.read_text())
        if time.time() - found.get("at", 0) < max_age:
            return found
    except (OSError, ValueError):
        pass
    try:
        found = asyncio.run(_status())
    except Exception as exc:
        found = {"at": time.time(), "signed_in": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    try:
        ACCOUNT_FILE.parent.mkdir(parents=True, exist_ok=True)
        ACCOUNT_FILE.write_text(json.dumps(found))
    except OSError:
        pass
    return found


async def _login(device: bool) -> int:
    """Sign ai's Codex profile in to ChatGPT: in the browser on this Mac (Codex listens on localhost for the answer),
    or with a code typed at the link on any device. Writes LOGIN_FILE as it goes; waits up to 15 minutes."""
    def write(**fields):
        LOGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOGIN_FILE.write_text(json.dumps({"at": time.time(), "pid": os.getpid(), "device": device, **fields}))
    srv = AppServer(Path.home(), _no_requests)
    await srv.start()
    try:
        await _hello(srv)
        account = (await srv.request("account/read", {}, timeout=20)).get("account") or {}
        if account.get("type") == "chatgpt":
            write(state="done", plan=account.get("planType"))
            return 0
        res = await srv.request("account/login/start", {"type": "chatgptDeviceCode" if device else "chatgpt"}, timeout=60)
        write(state="waiting", url=res.get("verificationUrl") or res.get("authUrl"), code=res.get("userCode"))
        ends = time.time() + 900
        while time.time() < ends:
            try:
                ev = await asyncio.wait_for(srv.events.get(), 5)
            except asyncio.TimeoutError:
                continue
            if ev.get("method") == "account/login/completed":
                p = ev.get("params") or {}
                if p.get("success"):
                    account = (await srv.request("account/read", {}, timeout=20)).get("account") or {}
                    write(state="done", plan=account.get("planType"))
                    ACCOUNT_FILE.unlink(missing_ok=True)  # checked afresh next time
                    return 0
                write(state="failed", error=p.get("error") or "the sign-in didn't finish")
                return 1
            if ev.get("method") == "_closed":
                break
        write(state="failed", error="no sign-in within 15 minutes")
        return 1
    finally:
        await srv.close()


def _is_login(pid: int) -> bool:
    """Whether this process is still one of ai's ChatGPT sign-ins (codex_agent.py --login)."""
    import subprocess
    try:
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "codex_agent.py" in cmd and "--login" in cmd


def start_login(device: bool) -> dict:
    """Start a sign-in in the background (it must outlive a web request) and return its link and code once Codex
    gives them (within about 20 s)."""
    import subprocess
    try:
        old = json.loads(LOGIN_FILE.read_text())
        if old.get("state") == "waiting" and time.time() - old.get("at", 0) < 900:
            os.kill(int(old["pid"]), 0)  # (raises when it has gone)
            if old.get("device") == device and time.time() - old.get("at", 0) < 840:
                return old  # still waiting for this kind of sign-in: the same link and code
            if _is_login(int(old["pid"])):  # (a pid can be reused by another program once the sign-in ends)
                os.kill(int(old["pid"]), signal.SIGTERM)  # the other kind: only one sign-in at a time
    except (OSError, ValueError, KeyError, TypeError):
        pass
    LOGIN_FILE.unlink(missing_ok=True)
    subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "--login"] + (["--device"] if device else []),
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ends = time.time() + 25
    while time.time() < ends:
        try:
            found = json.loads(LOGIN_FILE.read_text())
            if found.get("state") in ("waiting", "done", "failed"):
                return found
        except (OSError, ValueError):
            pass
        time.sleep(0.3)
    return {"state": "failed", "error": "Codex didn't start the sign-in"}


def login_state() -> dict:
    try:
        return json.loads(LOGIN_FILE.read_text())
    except (OSError, ValueError):
        return {}


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--login":  # ai chatgpt login (or the web app's Sign in)
        sys.exit(asyncio.run(_login("--device" in sys.argv)))
    if len(sys.argv) > 1 and sys.argv[1] == "--status":
        print(json.dumps(status(0)))
        return
    try:  # every press on a real device from this job, scripts included, checks he isn't on it (handsoff.py)
        import handsoff
        handsoff.arm(peers.runs_dir())
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("task")
    parser.add_argument("--model", default="gpt-6-astra")
    parser.add_argument("--effort")
    parser.add_argument("--speed", choices=("normal", "fast"), default="normal")  # Fast: Codex's priority tier
    parser.add_argument("--project", help="the project, when this run works in a separate copy of it (copies.py)")
    parser.add_argument("--budget", type=float, default=0)  # (the plan's own limits apply: no dollar cap)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true")
    mode.add_argument("--device", action="store_true")
    mode.add_argument("--bash", action="store_true")
    parser.add_argument("--resume-id")
    parser.add_argument("--resume-at")
    parser.add_argument("--fork", action="store_true")  # (a copy of a Claude app chat: not for ChatGPT)
    parser.add_argument("--continue", dest="resume_last", action="store_true")
    parser.add_argument("--result-file")
    parser.add_argument("--log-file")
    parser.add_argument("--reply-hint")
    parser.add_argument("--no-check", action="store_true")
    parser.add_argument("--plan", action="store_true")  # always the plan; taken for ai.py's sake
    parser.add_argument("--projects-root")
    parser.add_argument("--move-file")
    parser.add_argument("--team", choices=["chatgpt", "claude", "gemini"])  # Team mode's teammate (ai.py, team.py)
    parser.add_argument("--hand-to", choices=["chatgpt", "claude", "gemini"])  # Team off: who "@... take over" hands to (hand_over)
    parser.add_argument("--ask", choices=["chatgpt", "claude", "gemini"])  # Ask both: the other engine answering beside it
    parser.add_argument("--web", action="store_true")  # a project chat's web: live web search (ai.web_on)
    parser.add_argument("--team-chat")
    parser.add_argument("--engine", choices=["chatgpt", "gemini"], default="chatgpt")  # Gemini: agy_server.py
    parser.add_argument("--helpers", type=int, default=0)  # workers at once (helpers.py); the rest as agent.py's
    parser.add_argument("--helper-model", default="")
    parser.add_argument("--helper-effort", default="")
    parser.add_argument("--helper-edit", action="store_true")
    parser.add_argument("--helper-workers", default="")
    args = parser.parse_args()
    agent.clean_environment(None)  # the honesty check runs on your Claude plan, as on Claude plan runs
    out = Out(args.log_file)
    try:
        sys.exit(asyncio.run(run(args, out)))
    except KeyboardInterrupt:
        out.idle()
        out.print(Text("\n  ■ stopped", style="bold yellow"))
        sys.exit(130)


if __name__ == "__main__":
    main()
