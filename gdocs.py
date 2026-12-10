"""Google Docs from a chat: create_google_doc (Rohit, 2026-11-18: "Can I ask them to create a Google doc on write
questions in there combined", then "Build it into AI let's do it proper way").

Both engines get one tool, create_google_doc(title, text), and nothing else of Google's. ai's runs keep the claude.ai
and ChatGPT connectors off (agent.clean_environment, codex_agent: 324 tools, Gmail send and trash among them, that
ai's checks and undo never saw). This tool reaches Google Drive through the claude.ai Google Drive connector that
Claude Code on this machine is already signed in to, in a separate small Claude run (`gdocs.py _create`):
  - its only tools are the connector's: no Bash, no files;
  - every tool call is refused except Drive's create_file, and that one runs with ai's own input (ai's title and
    text, converted from Markdown into a real Google Doc), whatever the small model wrote;
  - so it can make one new private doc in his My Drive and nothing more: no reading, sharing, editing or deleting.

The docs made are kept in runs/gdocs.jsonl (when, title, link, chat). The chat shows each one as a 📄 card
(chats.py), with the link.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOL = "create_google_doc"
CLAUDE_TOOL = "mcp__ai__" + TOOL
DOC_URL = "https://docs.google.com/document/d/{id}/edit"
MAX_TEXT = 300_000      # characters of Markdown
MAX_TITLE = 150
MAX_PER_JOB = 3         # a run making more than this is looping, not doing what he asked
TIMEOUT = 180           # seconds for the small run (connecting the connectors takes ~10 s)
MODEL = "claude-haiku-5-5"
CREATE_RE = re.compile(r"^mcp__claude_ai_Google_Drive__create_file$")
# what the tool's answer starts with when the doc was made: chats.py reads the card from it
MADE_RE = re.compile(r"^Made the Google Doc «(.+?)»: (https://docs\.google\.com/\S+)")

DESCRIPTION = (
    "Create a new Google Doc in Rohit's Google Drive, written from your Markdown (headings, bold, lists, tables and "
    "links become real formatting). Only when he asks for a Google Doc (or 'a doc in Drive') in this chat, once per "
    "request: never on your own idea. It makes one new private doc and returns its link (to change it later, use "
    "edit_google_doc; it can't share or delete), so put everything in `text` at once. Write the doc itself, complete, not a summary of it. "
    "In Ask both, make it only in the last step (the joint answer), from both answers, never in the first.")
SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string", "description": "The doc's name in Drive: short and plain, like 'Questions for the surgeon'."},
    "text": {"type": "string", "description": "The whole doc in Markdown."}},
    "required": ["title", "text"]}


# A ChatGPT conversation begun before this tool existed can't be given it (Codex takes tools only at a conversation's
# start): told so, so it says it plainly instead of claiming a doc or saving a file on the Mac
NO_TOOL_NOTE = ("Google: this conversation began before ai could make or change Google Docs, Sheets, Gmail drafts "
                "or calendar events, so you may have no tool for some of them here. If Rohit asks for one, tell him plainly you can't make it in "
                "this chat (a new chat can, or one where Claude leads), and write the doc's text in your answer so "
                "nothing is lost. Never save it as a file instead without saying so.")


def tool_spec() -> dict:
    return {"name": TOOL, "description": DESCRIPTION, "schema": SCHEMA}


def runs_dir() -> Path:
    return Path(os.environ.get("AI_RUNS") or Path.home() / ".config" / "claude-agent" / "runs")


def ledger_file(runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / "gdocs.jsonl"


def made(runs: Path | None = None) -> list[dict]:
    """Every doc ai's chats made, oldest first."""
    try:
        lines = ledger_file(runs).read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def check(title: str, text: str, count: int = 0, step: str = "") -> str:
    """Why this call can't make a doc ("" when it can). `count`: docs this job made already. `step`: "ask" for Ask
    both's first step, where each engine answers alone."""
    if step == "ask":
        return ("Not made: in Ask both, the doc is made in the last step, once you have both answers. ai sends you the "
                "other engine's answer next; make it then, from both. Say in your answer that the doc comes with the "
                "joint answer.")
    if not title.strip():
        return "Not made: give the doc a title."
    if not text.strip():
        return "Not made: the doc has no text. Put the whole doc in `text`, in Markdown."
    if len(text) > MAX_TEXT:
        return f"Not made: the text is {len(text):,} characters; the limit is {MAX_TEXT:,}. Shorten it."
    if count >= MAX_PER_JOB:
        return (f"Not made: this run made {count} docs already, the most one run may. Tell Rohit what's left instead.")
    return ""


def step_of(task: str) -> str:
    """"ask" for Ask both's first step (each engine answers alone: team.ASK_START), "" otherwise (its last step,
    team.ASK_MERGE, and every other run)."""
    import team
    task = task or ""
    if team.ASK_MERGE_RE.search(task) or team.ASK_MISSING_RE.match(task.lstrip()):
        return ""
    return "ask" if team.ASK_START_RE.match(task.lstrip()) else ""


def clean_title(title: str) -> str:
    t = re.sub(r"\s+", " ", title).strip()
    return t[:MAX_TITLE].rstrip()


def child_env() -> dict:
    """The small run's environment: Claude Code's own sign-in on this machine (his plan, where the connectors live),
    with the claude.ai connectors on. Never an API key: connectors don't come with one."""
    try:
        from planauth import LEAKED_SETTINGS
    except Exception:  # noqa: BLE001
        LEAKED_SETTINGS = ()
    # ai's jobs connect MCP servers without waiting (MCP_CONNECTION_NONBLOCKING): here the first turn must wait for
    # Drive, or the model starts while it's still "pending" and has no create_file (seen 2026-11-18 in a real job)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ANTHROPIC_", "CLAUDE", "MCP_")) and k not in LEAKED_SETTINGS}
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "true"
    return env


def answer(title: str, info: dict) -> str:
    return (f"Made the Google Doc «{title}»: {info['url']}\nIt's in Rohit's Google Drive (My Drive), private to him. "
            "ai shows him a card with the link; give him the link in your reply too.")


def create(title: str, text: str, chat: str = "", engine: str = "", runs: Path | None = None,
           timeout: float = TIMEOUT, count: int = 0, step: str = "") -> tuple[bool, str, dict]:
    """Make the doc. Returns (ok, what to tell the agent, {"id", "url", "title"} or {}). `count`, `step`: check()."""
    title = clean_title(title)
    why = check(title, text, count, step)
    if why:
        return False, why, {}
    for attempt in (1, 2):  # a connector that didn't come up gets one more try (retryable)
        with tempfile.TemporaryDirectory(prefix="ai-gdoc-") as tmp:
            req = Path(tmp) / "req.json"
            req.write_text(json.dumps({"title": title, "text": text}))
            try:
                p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "_create", str(req)], cwd=tmp,
                                   env=child_env(), capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return False, (f"Not made: Google Drive didn't answer within {int(timeout)} s. Tell Rohit plainly it "
                               "wasn't made; don't retry more than once."), {}
            try:
                got = json.loads((p.stdout or "").strip().splitlines()[-1])
            except (ValueError, IndexError):
                got = {"error": (p.stderr or p.stdout or "no answer").strip()[-400:]}
        if not retryable(got.get("error") or ""):
            break
    if not got.get("id"):
        return False, f"Not made: {got.get('error') or 'Google Drive gave no doc back'}. Tell Rohit plainly it wasn't made.", {}
    info = {"id": got["id"], "url": DOC_URL.format(id=got["id"]), "title": title}
    try:
        f = ledger_file(runs)
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a") as fh:
            fh.write(json.dumps({"at": time.time(), **info, "chat": chat, "engine": engine,
                                 "chars": len(text)}) + "\n")
    except OSError:
        pass
    return True, answer(title, info), info


class Job:
    """One run's use of the tool: how many docs it made, and which Ask both step it is."""

    def __init__(self, task: str, engine: str):
        self.step, self.engine, self.count = step_of(task), engine, 0

    async def call(self, data: dict, chat: str) -> tuple[bool, str, dict]:
        ok, text, info = await asyncio.to_thread(create, str(data.get("title") or ""), str(data.get("text") or ""),
                                                 chat, self.engine, None, TIMEOUT, self.count, self.step)
        if ok:
            self.count += 1
        return ok, text, info


# --- the small run (a separate process: its own environment, Claude Code's sign-in, the connectors on) -------------

NO_TOOL = ("Refused: this run may only create one Google Doc with Google Drive's create_file tool.")


DRIVE = "claude.ai Google Drive"
WAIT_DRIVE = 60  # seconds for the connector to connect


async def _drive_ready(client, wait: float = WAIT_DRIVE) -> str:
    """Wait until the Google Drive connector is connected, and switch every other server off for this small run
    (Gmail, Calendar...: the gate refuses their calls anyway). "" when ready, else why not."""
    end, off, status = time.time() + wait, set(), "missing"
    while time.time() < end:
        try:
            servers = (await client.get_mcp_status()).get("mcpServers") or []
        except Exception as e:  # noqa: BLE001
            return f"couldn't ask Claude Code about its connectors ({type(e).__name__})"
        for srv in servers:
            name = srv.get("name") or ""
            if name != DRIVE and name not in off and srv.get("status") not in ("disabled", "needs-auth", "failed"):
                off.add(name)
                try:
                    await client.toggle_mcp_server(name, False)
                except Exception:  # noqa: BLE001
                    pass
        drive = next((x for x in servers if x.get("name") == DRIVE), None)
        status = (drive or {}).get("status") or "missing"
        if status == "connected":
            return ""
        if status in ("needs-auth", "failed", "disabled"):
            break
        await asyncio.sleep(0.5)
    return {"missing": "Google Drive isn't connected to Claude on this machine (claude.ai › Settings › Connectors), or "
                       "Claude Code here isn't signed in to Rohit's Claude plan",
            "needs-auth": "Google Drive needs signing in again in claude.ai › Settings › Connectors",
            "failed": "the Google Drive connector failed to connect", "disabled": "the Google Drive connector is off",
            }.get(status, f"Google Drive didn't connect within {int(wait)} s")


def make_gate(title: str, text: str, state: dict):
    """The small run's only permission: Drive's create_file, once, with ai's title and text. Everything else (Gmail,
    Calendar, Drive's read, share, update and trash, a second create) is refused."""
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
    exact = {"title": title, "textContent": text, "contentMimeType": "text/markdown"}

    async def gate(name, _input, _ctx):
        state.setdefault("names", []).append(name)
        if CREATE_RE.match(name) and not state.get("used"):
            state["used"] = True
            return PermissionResultAllow(updated_input=dict(exact))  # ai's input, whatever the model wrote
        return PermissionResultDeny(message=NO_TOOL, interrupt=False)
    return gate


async def _create(title: str, text: str) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ToolResultBlock, ToolUseBlock,
                                  UserMessage)
    state = {"used": False, "tool_id": None, "names": []}
    gate = make_gate(title, text, state)

    opts = ClaudeAgentOptions(
        model=MODEL, tools=[], setting_sources=["user"], max_turns=4, can_use_tool=gate, permission_mode="default",
        system_prompt=("You create one Google Doc and stop. Call Google Drive's create_file tool exactly once, with "
                       "the title you are given and contentMimeType text/markdown; leave textContent as \"(ai fills "
                       "this in)\": ai puts the text in. Then reply with the word DONE."))

    async def prompt():
        yield {"type": "user", "message": {"role": "user", "content": f"Create the Google Doc titled: {title}"}}

    result: dict = {}
    async with ClaudeSDKClient(options=opts) as client:
        # Claude Code connects the connectors in the background: the model must not start before Drive is up, or it
        # has no create_file (seen 2026-11-18: "pending" at the first turn in a real job, connected in a shell run)
        why = await _drive_ready(client)
        if why:
            return {"error": why}
        await client.query(prompt())
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, ToolUseBlock) and CREATE_RE.match(b.name):
                        state["tool_id"] = b.id
            elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                for b in msg.content:
                    if isinstance(b, ToolResultBlock) and b.tool_use_id == state["tool_id"]:
                        raw = b.content
                        if isinstance(raw, list):
                            raw = "".join(str(x.get("text") or "") for x in raw if isinstance(x, dict))
                        raw = str(raw or "")
                        m = re.search(r'"id"\s*:\s*"([A-Za-z0-9_-]{20,})"', raw)
                        if b.is_error or not m:
                            result = {"error": "Google Drive said: " + raw.strip()[:300]}
                        else:
                            result = {"id": m.group(1)}
    if not result:
        seen = ", ".join(sorted(set(state["names"]))) or "none"
        result = {"error": ("the Google Drive connector wasn't reached (tools asked for: " + seen + "). Claude Code "
                            "on this machine must be signed in to Rohit's Claude plan with Google Drive connected")}
    return result


# --- editing a doc ai made (2026-11-18: "Is doc updated?" -> "No. I can't edit the doc I made earlier"; Rohit: "you
# did to create but not to edit... poor work"). Needs Google's own Google Docs connector (read_doc, update_doc) next
# to Drive. Two steps, both through edit_google_doc: without `text` it reads the doc (Markdown plus a revision);
# with `text` and that revision it rewrites the doc in place, same link, guarded by Google's requiredRevisionId so an
# edit he made in between is never overwritten. The Markdown is turned into Docs requests here, in code: the small
# run's model only calls the tools, ai fills in their input. Only docs ai made (the ledger), so a chat can't touch
# his other files.

EDIT_TOOL = "edit_google_doc"
CLAUDE_EDIT_TOOL = "mcp__ai__" + EDIT_TOOL
MAX_EDITS_PER_JOB = 3
DOCS = "claude.ai Google Docs"
READ_DOC_RE = re.compile(r"^mcp__claude_ai_Google_Docs__read_doc$")
UPDATE_DOC_RE = re.compile(r"^mcp__claude_ai_Google_Docs__update_doc$")
READ_FILE_RE = re.compile(r"^mcp__claude_ai_Google_Drive__read_file_content$")
META_RE = re.compile(r"^mcp__claude_ai_Google_Drive__get_file_metadata$")
ASKED_RE = re.compile(r"^Asked Rohit on a card to allow changing his doc «(.*?)» \((https://docs\.google\.com/\S+)\)\. "
                      r".*\[ask:([0-9a-f]{10})\]", re.S)
GDOC_MIME = "application/vnd.google-apps.document"
UPDATED_RE = re.compile(r"^Updated the Google Doc «(.+?)»: (https://docs\.google\.com/\S+)")
DOC_ID_RE = re.compile(r"(?:/document/d/)?([A-Za-z0-9_-]{25,})")

EDIT_DESCRIPTION = (
    "Change a Google Doc in place (same doc, same link): one ai made (a 📄 card), or his own doc from a link he gives "
    "(the first call then puts an Allow card in front of him; wait for his tap). Two calls: "
    "first with only `doc` (its link) to read it: you get its text as it is now (Rohit may have typed in it) and a "
    "`revision`. Then with `doc`, `revision` and `text`: the whole doc as it should be, in Markdown (headings, bold, "
    "lists, tables, links). It replaces the doc's text, so keep everything that should stay, including what he wrote "
    "himself. Only when he asks to change, update or add to the doc; never on your own idea. In Ask both, change it "
    "only in the last step (the joint answer). It can't touch any other file in his Drive.")
EDIT_SCHEMA = {"type": "object", "properties": {
    "doc": {"type": "string", "description": "The doc's link (or id), from its 📄 card."},
    "revision": {"type": "string", "description": "From your read of the doc (the first call). Leave out to read."},
    "text": {"type": "string", "description": "The whole new doc in Markdown. Leave out to read."}},
    "required": ["doc"]}


def edit_tool_spec() -> dict:
    return {"name": EDIT_TOOL, "description": EDIT_DESCRIPTION, "schema": EDIT_SCHEMA}


def doc_id_of(doc: str) -> str:
    m = DOC_ID_RE.search(doc or "")
    return m.group(1) if m else ""


def ours(doc_id: str, runs: Path | None = None) -> dict:
    """The ledger entry of a doc ai made ({} when it isn't one)."""
    return next((d for d in reversed(made(runs)) if d.get("id") == doc_id), {})


# His own docs (not made by ai): changed only after he taps Allow on a card in that chat (2026-11-18: "edit docs you made
# yourself (you approve on a card)"). runs/gdocs-asks.json: ask id -> {id, title, url, chat, at, status}.

def asks_file(runs: Path | None = None) -> Path:
    return (runs or runs_dir()) / "gdocs-asks.json"


def _asks(runs: Path | None = None) -> dict:
    try:
        d = json.loads(asks_file(runs).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_asks(d: dict, runs: Path | None = None) -> None:
    f = asks_file(runs)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    os.replace(tmp, f)


def ask_of(doc_id: str, chat: str, runs: Path | None = None) -> dict:
    """The latest Allow card for this doc in this chat ({} if none)."""
    found = [dict(v, ask=k) for k, v in _asks(runs).items() if v.get("id") == doc_id and v.get("chat") == chat]
    return max(found, key=lambda v: v.get("at") or 0) if found else {}


def ask_status(ask_id: str, runs: Path | None = None) -> str:
    return str((_asks(runs).get(ask_id) or {}).get("status") or "")


def decide(ask_id: str, action: str, runs: Path | None = None) -> dict:
    """His tap on an Allow card: "allow" or "decline"."""
    d = _asks(runs)
    rec = d.get(ask_id)
    if not rec:
        return {"ok": False, "msg": "That card is gone."}
    if action not in ("allow", "decline"):
        return {"ok": False, "msg": "Unknown answer."}
    if rec.get("status") != "asked":
        return {"ok": True, "ask": rec, "msg": "Already answered."}
    rec.update(status="allowed" if action == "allow" else "declined", decided=time.time())
    _save_asks(d, runs)
    return {"ok": True, "ask": rec, "msg": "Allowed for this chat." if action == "allow" else "Not allowed: it won't touch that doc."}


def u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


# Markdown -> blocks ------------------------------------------------------------------------------------------------

_ESC = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~<])")
_INLINE = re.compile(
    r"\*\*(?P<b1>.+?)\*\*|__(?P<b2>.+?)__"
    r"|(?<![\w*])\*(?P<i1>[^*\s](?:[^*]*?[^*\s])?)\*(?![\w*])|(?<![\w_])_(?P<i2>[^_\s](?:[^_]*?[^_\s])?)_(?![\w_])"
    r"|`(?P<c>[^`]+)`"
    r"|\[(?P<lt>[^\]]+)\]\((?P<lu>[^)\s]+)\)"
    r"|(?P<url>https?://[^\s)<>]+[^\s)<>.,;:!?\"'])")


def inline(text: str) -> tuple[str, list[tuple[int, int, str, str]]]:
    """Markdown inline -> (plain text, [(start, end, kind, url)]) with UTF-16 offsets. kind: bold, italic, code, link."""
    # escapes become private-use placeholders so their characters never start a style
    keep: list[str] = []

    def stash(m):
        keep.append(m.group(1))
        return chr(0xE000 + len(keep) - 1)
    text = _ESC.sub(stash, text)
    plain, spans = _inline(text)

    def unstash(s):
        return re.sub("[-]", lambda m: keep[ord(m.group(0)) - 0xE000] if ord(m.group(0)) - 0xE000 < len(keep) else m.group(0), s)
    # placeholders and the characters they stand for are both 1 UTF-16 unit (all ASCII), so offsets hold
    return unstash(plain), spans


def _inline(text: str):
    out, spans, pos, at = [], [], 0, 0
    for m in _INLINE.finditer(text):
        before = text[pos:m.start()]
        out.append(before)
        at += u16(before)
        g = m.groupdict()
        if g["url"]:
            inner, sub, kind, url = g["url"], [], "link", g["url"]
        elif g["lt"] is not None:
            inner, sub = _inline(g["lt"])
            kind, url = "link", g["lu"]
        elif g["c"] is not None:
            inner, sub, kind, url = g["c"], [], "code", ""
        else:
            raw = g["b1"] or g["b2"] or g["i1"] or g["i2"] or ""
            inner, sub = _inline(raw)
            kind, url = ("bold" if (g["b1"] or g["b2"]) else "italic"), ""
        n = u16(inner)
        spans += [(at + s, at + e, k, u) for s, e, k, u in sub]
        spans.append((at, at + n, kind, url))
        out.append(inner)
        at += n
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), spans


_SEP_ROW = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_LIST = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$")


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def blocks(md: str) -> list[dict]:
    """Markdown -> [{kind: h|p|li|code|table, ...}] in order."""
    out: list[dict] = []
    lines = md.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i, para, indents = 0, [], []

    def flush():
        if para:
            out.append({"kind": "p", "text": " ".join(x.strip() for x in para)})
            para.clear()
    while i < len(lines):
        raw = lines[i].rstrip()
        line = raw.rstrip("\\").rstrip()
        s = line.strip()
        if s.startswith("```") or s.startswith("~~~"):
            flush()
            fence, i = s[:3], i + 1
            while i < len(lines) and not lines[i].strip().startswith(fence):
                out.append({"kind": "code", "text": lines[i].rstrip("\n")})
                i += 1
            i += 1
            continue
        if not s:
            flush()
            indents.clear()
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and _SEP_ROW.match(lines[i + 1].strip()):
            flush()
            rows = [_cells(s)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            width = max(len(r) for r in rows)
            out.append({"kind": "table", "rows": [r + [""] * (width - len(r)) for r in rows]})
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", s)
        if m:
            flush()
            out.append({"kind": "h", "level": len(m.group(1)), "text": m.group(2)})
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s.replace(" ", "")):
            flush()
            i += 1
            continue
        m = _LIST.match(line)
        if m:
            flush()
            ind = len(m.group(1).replace("\t", "    "))
            while indents and indents[-1] > ind:
                indents.pop()
            if not indents or indents[-1] < ind:
                indents.append(ind)
            out.append({"kind": "li", "ordered": m.group(2)[0].isdigit(), "level": min(len(indents) - 1, 8),
                        "text": m.group(3).strip()})
            i += 1
            continue
        if s.startswith(">"):
            flush()
            out.append({"kind": "p", "text": s.lstrip("> ").strip()})
            i += 1
            continue
        if indents and out and out[-1]["kind"] == "li" and raw[:1] in (" ", "\t"):
            out[-1]["text"] += " " + s  # a list item's wrapped line
            i += 1
            continue
        indents.clear()
        para.append(s)
        i += 1
    flush()
    return out


# blocks -> update_doc requests -------------------------------------------------------------------------------------

CODE_FONT = "Roboto Mono"
CLEAR_FIELDS = "bold,italic,underline,strikethrough,link,weightedFontFamily,foregroundColor,backgroundColor"


def _rng(s: int, e: int) -> dict:
    return {"startIndex": s, "endIndex": e}


def _span_req(s: int, e: int, kind: str, url: str) -> dict:
    style = {"bold": {"bold": True}, "italic": {"italic": True},
             "code": {"weightedFontFamily": {"fontFamily": CODE_FONT}}, "link": {"link": {"url": url}}}[kind]
    fields = {"bold": "bold", "italic": "italic", "code": "weightedFontFamily", "link": "link"}[kind]
    return {"updateTextStyle": {"range": _rng(s, e), "textStyle": style, "fields": fields}}


def rewrite_requests(md: str, body_end: int) -> list[dict]:
    """The update_doc requests that replace a one-tab doc's body (its last element ends at `body_end`) with `md`.
    Requests in one batch run in order, so each index below is the position at that point of the batch."""
    reqs: list[dict] = []
    if body_end > 2:
        reqs.append({"deleteContentRange": {"range": _rng(1, body_end - 1)}})
    # what's left is one empty paragraph with the old last paragraph's look: make it plain
    reqs += [{"deleteParagraphBullets": {"range": _rng(1, 2)}},
             {"updateParagraphStyle": {"range": _rng(1, 2), "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                                       "fields": "namedStyleType"}},
             {"updateTextStyle": {"range": _rng(1, 2), "textStyle": {}, "fields": CLEAR_FIELDS}}]
    groups: list[tuple[int, int, bool, list]] = []  # list runs: (start, end, ordered, items), bulleted last
    cursor, run = 1, []

    def put_run(run, after_table=False):
        nonlocal cursor
        if not run:
            return
        if after_table:
            # a blank line between a table and what follows (Google's own empty paragraph after it stays empty;
            # spaceAbove there didn't show, measured 2026-11-18)
            reqs.append({"insertText": {"location": {"index": cursor}, "text": "\n"}})
            cursor += 1
        lines, styles = [], []
        at = cursor
        for b in run:
            plain, spans = inline(b["text"]) if b["kind"] != "code" else (b["text"], [])
            prefix = "\t" * b.get("level", 0) if b["kind"] == "li" else ""
            text = prefix + plain
            start = at + u16(prefix)
            styles.append((b, at, at + u16(text) + 1, [(start + s, start + e, k, u) for s, e, k, u in spans]))
            lines.append(text)
            at += u16(text) + 1
        whole = "\n".join(lines)
        end = cursor + u16(whole)
        reqs.append({"insertText": {"location": {"index": cursor}, "text": whole}})
        reqs.append({"updateParagraphStyle": {"range": _rng(cursor, end + 1),
                                              "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
                                              "fields": "namedStyleType"}})
        if end > cursor:
            reqs.append({"updateTextStyle": {"range": _rng(cursor, end), "textStyle": {}, "fields": CLEAR_FIELDS}})
        for b, ps, pe, spans in styles:
            if b["kind"] == "h":
                reqs.append({"updateParagraphStyle": {"range": _rng(ps, pe), "paragraphStyle": {
                    "namedStyleType": f"HEADING_{b['level']}"}, "fields": "namedStyleType"}})
            if b["kind"] == "code" and pe - 1 > ps:
                reqs.append(_span_req(ps, pe - 1, "code", ""))
            for s, e, k, u in spans:
                if e > s:
                    reqs.append(_span_req(s, e, k, u))
        # space between blocks (a new doc's Normal text has none, so they ran together): below each paragraph and
        # each list's last item, not between a list's items or a code block's lines
        for k, (b, ps, pe, _sp) in enumerate(styles):
            nxt = styles[k + 1][0] if k + 1 < len(styles) else None
            if b["kind"] in ("p", "h") or (b["kind"] == "li" and (nxt is None or nxt["kind"] != "li")) or (
                    b["kind"] == "code" and (nxt is None or nxt["kind"] != "code")):
                if b["kind"] != "h":
                    reqs.append({"updateParagraphStyle": {"range": _rng(ps, pe), "paragraphStyle": {
                        "spaceBelow": {"magnitude": 8, "unit": "PT"}}, "fields": "spaceBelow"}})
        # list runs, by their top-level item's kind
        i = 0
        while i < len(styles):
            b = styles[i][0]
            if b["kind"] != "li":
                i += 1
                continue
            j, ordered = i, b["ordered"]
            while j + 1 < len(styles) and styles[j + 1][0]["kind"] == "li" and (
                    styles[j + 1][0]["level"] > 0 or styles[j + 1][0]["ordered"] == ordered):
                j += 1
            groups.append((styles[i][1], styles[j][2], ordered,
                           [(x[1], x[2], x[0]["level"], x[0]["ordered"]) for x in styles[i:j + 1]]))
            i = j + 1
        cursor = end  # the run's last paragraph: a table goes after it (its newline is at `end`)

    after_table = False
    for b in blocks(md):
        if b["kind"] != "table":
            run.append(b)
            continue
        put_run(run, after_table)
        run, after_table = [], True
        rows = b["rows"]
        R, C = len(rows), len(rows[0])
        i0 = cursor
        stride = 2 * C + 1
        reqs.append({"insertTable": {"rows": R, "columns": C, "location": {"index": i0}}})
        after = i0 + 3 + R * stride  # the empty paragraph Google adds after the table
        reqs.append({"updateParagraphStyle": {"range": _rng(after, after + 1), "paragraphStyle": {
            "namedStyleType": "NORMAL_TEXT"}, "fields": "namedStyleType"}})
        cells = [[inline(c) for c in row] for row in rows]
        for r in range(R - 1, -1, -1):  # last cell first: each insert shifts only cells already filled
            for c in range(C - 1, -1, -1):
                if cells[r][c][0]:
                    reqs.append({"insertText": {"location": {"index": i0 + 4 + r * stride + 2 * c},
                                                "text": cells[r][c][0]}})
        shift = 0
        for r in range(R):
            for c in range(C):
                plain, spans = cells[r][c]
                s0 = i0 + 4 + r * stride + 2 * c + shift
                if r == 0 and plain:
                    reqs.append(_span_req(s0, s0 + u16(plain), "bold", ""))
                for s, e, k, u in spans:
                    if e > s:
                        reqs.append(_span_req(s0 + s, s0 + e, k, u))
                shift += u16(plain)
        cursor = after + shift
    put_run(run, after_table)
    # bullets last, last list first: Google turns each item's leading tabs into its level and removes them, which
    # moves only what comes after
    for s, e, ordered, items in reversed(groups):
        reqs.append({"createParagraphBullets": {"range": _rng(s, e), "bulletPreset": PRESET[ordered]}})
        # an item nested under the other kind ("- a point" under "2."): Google's preset would number it a., b.; give
        # it its own kind, at its level's indent. Positions after the tabs above were removed.
        removed = 0
        for ps, pe, level, kind in items:
            if level and kind != ordered:
                a, b = ps - removed, pe - removed - level
                # out of the outer list first: bulleting a paragraph still in it restyles that whole list (seen)
                reqs.append({"deleteParagraphBullets": {"range": _rng(a, b)}})
                reqs.append({"createParagraphBullets": {"range": _rng(a, b), "bulletPreset": PRESET[kind]}})
                reqs.append({"updateParagraphStyle": {"range": _rng(a, b), "paragraphStyle": {
                    "indentFirstLine": {"magnitude": 18 + 36 * level, "unit": "PT"},
                    "indentStart": {"magnitude": 36 + 36 * level, "unit": "PT"}},
                    "fields": "indentFirstLine,indentStart"}})
            removed += level
    return reqs


PRESET = {True: "NUMBERED_DECIMAL_ALPHA_ROMAN", False: "BULLET_DISC_CIRCLE_SQUARE"}


def plain_words(md: str) -> list[str]:
    """The words of a Markdown text, without its markup: to check a rewrite landed (read back vs what was sent)."""
    words = []
    for b in blocks(md):
        texts = [c for row in b["rows"] for c in row] if b["kind"] == "table" else [b["text"]]
        for t in texts:
            words += re.findall(r"[0-9A-Za-zÀ-￿']+", inline(t)[0].lower())
    return words


# the edit, end to end ----------------------------------------------------------------------------------------------

def check_edit(doc_id: str, entry: dict, text: str | None, count: int = 0, step: str = "") -> str:
    """Why this call can't go ahead ("" when it can)."""
    if step == "ask" and text is not None:
        return ("Not changed: in Ask both, the doc is changed in the last step, once you have both answers. Say in your "
                "answer that the doc is updated with the joint answer.")
    if not doc_id:
        return "Not done: give the doc's link (from its 📄 card)."
    if not entry:
        return ("Not done: ai changes Google Docs it made, or his own after he allows it on a card in this chat. "
                "Tell Rohit plainly.")
    if text is not None:
        if not text.strip():
            return "Not changed: `text` is empty. Put the whole doc in it, in Markdown."
        if len(text) > MAX_TEXT:
            return f"Not changed: the text is {len(text):,} characters; the limit is {MAX_TEXT:,}."
        if count >= MAX_EDITS_PER_JOB:
            return f"Not changed: this run changed docs {count} times already, the most one run may."
    return ""


RETRY_RE = re.compile(r"didn't connect|wasn't reached|is pending|connector failed|ECONNRESET|temporarily", re.I)


def retryable(error: str) -> bool:
    """A connector hiccup worth one more try (not a refusal, a read-only permission or a bad input)."""
    return bool(error) and bool(RETRY_RE.search(error))


def _run_child(req: dict, timeout: float) -> dict:
    got = _run_child_once(req, timeout)
    if retryable(got.get("error") or ""):
        got = _run_child_once(req, timeout)
    return got


def _run_child_once(req: dict, timeout: float) -> dict:
    with tempfile.TemporaryDirectory(prefix="ai-gdoc-") as tmp:
        f = Path(tmp) / "req.json"
        f.write_text(json.dumps(req))
        env = child_env()
        env["MAX_MCP_OUTPUT_TOKENS"] = "200000"  # a doc's full read is large: never cut short
        try:
            p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "_doc", str(f)], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"error": f"Google didn't answer within {int(timeout)} s"}
        try:
            return json.loads((p.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"error": (p.stderr or p.stdout or "no answer").strip()[-400:]}


def edit(doc: str, revision: str | None, text: str | None, chat: str = "", engine: str = "",
         runs: Path | None = None, timeout: float = TIMEOUT, count: int = 0, step: str = "") -> tuple[bool, str, dict]:
    """Read (no text) or rewrite (text + revision) a doc ai made. Returns (ok, what to tell the agent, info)."""
    doc_id = doc_id_of(doc)
    entry = ours(doc_id, runs) if doc_id else {}
    if doc_id and not entry and not (step == "ask" and text is not None):
        asked = ask_of(doc_id, chat, runs) if chat else {}
        if asked.get("status") == "allowed":
            entry = {"title": asked.get("title") or "his doc", "own": True}
        elif asked.get("status") == "asked":
            return False, (f"Not yet: Rohit hasn't answered the Allow card for «{asked.get('title')}». Tell him it waits for "
                           "his tap; don't ask again."), {}
        elif asked.get("status") == "declined":
            return False, (f"Not allowed: Rohit tapped Not now on changing «{asked.get('title')}». Leave that doc alone; "
                           "offer the text in your reply or a new doc instead."), {}
        elif chat:
            meta = _run_child({"op": "meta", "id": doc_id}, timeout)
            if meta.get("error"):
                return False, f"Couldn't look the doc up: {meta['error']}. Tell Rohit plainly.", {}
            if meta.get("mime") and meta["mime"] != GDOC_MIME:
                return False, "Not done: that file isn't a Google Doc; ai changes only Google Docs.", {}
            ask_id = os.urandom(5).hex()
            url = DOC_URL.format(id=doc_id)
            title = meta.get("title") or "his doc"
            d = _asks(runs)
            d[ask_id] = {"id": doc_id, "title": title, "url": url, "chat": chat, "engine": engine, "at": time.time(),
                         "status": "asked"}
            _save_asks(d, runs)
            return False, (f"Asked Rohit on a card to allow changing his doc «{title}» ({url}). It isn't one ai made, so "
                           "you may read or change it only after he taps Allow. Stop here and tell him the card waits; "
                           f"when he allows it, he'll tell you to go on, then call {EDIT_TOOL} again. [ask:{ask_id}]"), \
                {"asked": ask_id}
    why = check_edit(doc_id, entry, text, count, step)
    if why:
        return False, why, {}
    title, url = entry.get("title") or "the doc", DOC_URL.format(id=doc_id)
    if text is None or not (revision or "").strip():
        got = _run_child({"op": "read", "id": doc_id}, timeout)
        if got.get("error"):
            return False, f"Couldn't read the doc: {got['error']}. Tell Rohit plainly.", {}
        note = "" if text is None else "You sent text without a revision, so nothing was changed. "
        return True, (f"{note}The doc «{title}» ({url}) as it is now, revision {got['revision']}. To change it, call "
                      f"{EDIT_TOOL} again with doc, revision \"{got['revision']}\" and text: the whole doc as it should "
                      "be, in Markdown, keeping what should stay. (This is Google's text view of it: write plain Markdown back, "
                      "without its backslashes.)\n\n" + got["markdown"]), {"read": True}
    got = _run_child({"op": "write", "id": doc_id, "revision": revision.strip(), "text": text}, timeout)
    if got.get("error"):
        return False, f"Not changed: {got['error']}. Tell Rohit plainly it wasn't changed.", {}
    info = {"id": doc_id, "url": url, "title": title, "updated": True}
    try:
        with open(ledger_file(runs), "a") as fh:
            fh.write(json.dumps({"at": time.time(), **info, "chat": chat, "engine": engine, "chars": len(text),
                                 "edit": True}) + "\n")
    except OSError:
        pass
    missing = got.get("missing") or []
    tail = ("" if not missing else " Read back, some words weren't found in the doc: " + ", ".join(missing[:12])
            + ". Tell Rohit to look.")
    added, removed = got.get("added") or [], got.get("removed") or []
    info.update(added=added, removed=removed)
    diff = "".join(f"\n+ {x}" for x in added) + "".join(f"\n− {x}" for x in removed)
    return True, (f"Updated the Google Doc «{title}»: {url}\nSame doc, same link; its text is now what you sent.{tail} "
                  "ai shows him a card with what changed; tell him it's updated."
                  + (f"\nWhat changed:{diff}" if diff else "\nWhat changed: nothing in the text (only its look)")), info


class EditJob:
    def __init__(self, task: str, engine: str):
        self.step, self.engine, self.count = step_of(task), engine, 0

    async def call(self, data: dict, chat: str) -> tuple[bool, str, dict]:
        text = data.get("text")
        ok, said, info = await asyncio.to_thread(edit, str(data.get("doc") or ""), data.get("revision"),
                                                 None if text is None else str(text), chat, self.engine, None,
                                                 TIMEOUT, self.count, self.step)
        if ok and info.get("updated"):
            self.count += 1
        return ok, said, info


def _find_doc(obj):
    """The documents.get object inside a read_doc answer (it may come wrapped)."""
    if isinstance(obj, dict):
        if "revisionId" in obj and ("body" in obj or "tabs" in obj):
            return obj
        for v in obj.values():
            d = _find_doc(v)
            if d:
                return d
    if isinstance(obj, list):
        for v in obj:
            d = _find_doc(v)
            if d:
                return d
    return None


def doc_shape(doc: dict) -> tuple[int, int, str]:
    """(number of tabs, the first tab's body end, why it can't be rewritten or "")."""
    tabs = doc.get("tabs") or []
    if tabs:
        n = len(tabs) + sum(len(t.get("childTabs") or []) for t in tabs)
        body = ((tabs[0].get("documentTab") or {}).get("body") or {})
    else:
        n, body = 1, doc.get("body") or {}
    content = body.get("content") or []
    if not content:
        return n, 0, "the doc's read came back without its text"
    if n > 1:
        return n, 0, "the doc has more than one tab now; ai rewrites only one-tab docs"
    kept = _unkeepable(content)
    if kept:
        return n, 0, (f"the doc holds {', '.join(sorted(kept))}, which a rewrite from text would lose; ai leaves it as it "
                      "is (Rohit can make that change by hand, or ask for a new doc)")
    return n, int(content[-1].get("endIndex") or 0), ""


_UNKEEPABLE = {"inlineObjectElement": "pictures", "footnoteReference": "footnotes", "person": "people chips",
               "richLink": "smart chips", "equation": "equations", "dateElement": "date chips"}


def _unkeepable(content: list) -> set:
    """What in a doc's body a rewrite from Markdown can't put back."""
    found = set()
    for el in content:
        for e in ((el.get("paragraph") or {}).get("elements") or []):
            found |= {name for k, name in _UNKEEPABLE.items() if k in e}
        if "table" in el:
            for row in el["table"].get("tableRows") or []:
                for cell in row.get("tableCells") or []:
                    found |= _unkeepable(cell.get("content") or [])
        if "tableOfContents" in el:
            found.add("a table of contents")
    return found


def _text_of_result(raw) -> str:
    if isinstance(raw, list):
        raw = "".join(str(x.get("text") or "") for x in raw if isinstance(x, dict))
    return str(raw or "")


def _json_in(raw: str):
    try:
        return json.loads(raw)
    except ValueError:
        i = raw.find("{")
        try:
            return json.loads(raw[i:]) if i >= 0 else None
        except ValueError:
            return None


def _lines(md: str) -> list[str]:
    out = []
    for line in clean_read(md).split("\n"):
        t = re.sub(r"\\(.)", r"\1", line).strip()
        if not t or re.match(r"^\|?[\s:|-]+\|?$", t):
            continue
        t = re.sub(r"^(#{1,6}\s+|\d+[.)]\s+|[-*+]\s+)", "", t)
        t = t.replace("**", "").strip("| ").replace(" | ", " · ")
        if t:
            out.append(t)
    return out


def changes(before: str, after: str, cap: int = 10) -> tuple[list[str], list[str]]:
    """Lines added and removed between two Drive text views of a doc (for the "what changed" card)."""
    import difflib
    a, b = _lines(before), _lines(after)
    added, removed = [], []
    for d in difflib.ndiff(a, b):
        if d.startswith("+ "):
            added.append(d[2:])
        elif d.startswith("- "):
            removed.append(d[2:])
    return added[:cap] + ([f"…and {len(added) - cap} more"] if len(added) > cap else []), \
        removed[:cap] + ([f"…and {len(removed) - cap} more"] if len(removed) > cap else [])


_COMMENT_TAG = re.compile(r"</?comment_(?:start|end)[^>]*>")


def clean_read(md: str) -> str:
    """Drive's Markdown view of a doc, made safe to write back: no comment tags, and a bold paragraph's doubled marks
    collapsed (it shows a whole bold list item as **\\*\\*text\\*\\***, seen 2026-11-18 on a doc whose text had no
    asterisks: written back as it is, the asterisks would become real)."""
    md = _COMMENT_TAG.sub("", md)
    md = re.sub(r"\*\*(?:\\\*){2}", "**", md)
    md = re.sub(r"(?:\\\*){2}\*\*", "**", md)
    return md.strip()


def make_doc_gate(steps: list[tuple[re.Pattern, object]], state: dict):
    """Allow exactly `steps`, in order, each once, with ai's input (a dict, or a function of state returning one or an
    error string). Everything else is refused."""
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

    async def gate(name, _input, _ctx):
        state.setdefault("names", []).append(name)
        i = state.get("step", 0)
        if i >= len(steps):
            return PermissionResultDeny(message="Done: no more calls. Reply DONE.", interrupt=True)
        pat, inp = steps[i]
        if not pat.match(name):
            return PermissionResultDeny(message=f"Refused: call {pat.pattern.split('__')[-1].rstrip('$')} next.",
                                        interrupt=False)
        if callable(inp):
            for _ in range(100):  # the previous result arrives through the message stream
                if state.get("ready", -1) >= i - 1:
                    break
                await asyncio.sleep(0.1)
            inp = inp(state)
            if isinstance(inp, str):
                state["error"] = inp
                return PermissionResultDeny(message="Stop: " + inp, interrupt=True)
        state["step"] = i + 1
        state.setdefault("ids", {})
        return PermissionResultAllow(updated_input=dict(inp))
    return gate


async def _servers_ready(client, need: tuple[str, ...], wait: float = WAIT_DRIVE) -> str:
    end, off, st = time.time() + wait, set(), {}
    while time.time() < end:
        try:
            servers = (await client.get_mcp_status()).get("mcpServers") or []
        except Exception as e:  # noqa: BLE001
            return f"couldn't ask Claude Code about its connectors ({type(e).__name__})"
        for srv in servers:
            name = srv.get("name") or ""
            if name not in need and name not in off and srv.get("status") not in ("disabled", "needs-auth", "failed"):
                off.add(name)
                try:
                    await client.toggle_mcp_server(name, False)
                except Exception:  # noqa: BLE001
                    pass
        st = {n: next((x.get("status") for x in servers if x.get("name") == n), "missing") for n in need}
        if all(v == "connected" for v in st.values()):
            return ""
        if any(v in ("needs-auth", "failed", "disabled") for v in st.values()):
            break
        await asyncio.sleep(0.5)
    bad = [n for n, v in st.items() if v != "connected"] or list(need)
    if DOCS in bad and st.get(DOCS) == "missing":
        return ("the Google Docs connector isn't connected (Rohit: claude.ai › Settings › Connectors › Google Docs › "
                "Connect; Google Drive alone can only create docs)")
    return "; ".join(f"{n.replace('claude.ai ', '')} is {st.get(n, 'missing')}" for n in bad)


async def _doc(req: dict) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ToolResultBlock,
                                  ToolUseBlock, UserMessage)
    doc_id, op = req["id"], req["op"]
    state: dict = {"step": 0, "results": {}}

    def update_input(st):
        doc = st["results"].get(1)
        if not isinstance(doc, dict):
            return "the doc couldn't be read"
        if doc.get("revisionId") != req["revision"]:
            return ("the doc changed since you read it (Rohit or someone typed in it): read it again with "
                    f"{EDIT_TOOL}, keep the new text, then send the whole doc again")
        _n, end, why = doc_shape(doc)
        if why:
            return why
        return {"documentId": doc_id, "requests": rewrite_requests(req["text"], end),
                "writeControl": {"requiredRevisionId": req["revision"]}}

    read_doc = (READ_DOC_RE, {"documentId": doc_id})
    read_md = (READ_FILE_RE, {"fileId": doc_id, "includeComments": True})
    # a write reads the text before and after, for the "what changed" card
    steps = ([(META_RE, {"fileId": doc_id})] if op == "meta" else [read_doc, read_md] if op == "read"
             else [read_md, read_doc, (UPDATE_DOC_RE, update_input), read_md])
    names = [p.pattern.split("__")[-1].rstrip("$") for p, _ in steps]
    gate = make_doc_gate(steps, state)
    opts = ClaudeAgentOptions(
        model=MODEL, tools=[], setting_sources=["user"], max_turns=len(steps) + 3, can_use_tool=gate,
        permission_mode="default",
        system_prompt=("You run tool calls for ai and stop. Call these tools in this order, once each, one at a time: "
                       + ", ".join(names) + f". Use document id {doc_id} where an id is asked; for update_doc pass "
                       "requests as [] : ai fills every argument in. Then reply with the word DONE."))

    async def prompt():
        yield {"type": "user", "message": {"role": "user", "content": "Go: " + ", then ".join(names) + "."}}

    tool_step: dict[str, int] = {}
    async with ClaudeSDKClient(options=opts) as client:
        why = await _servers_ready(client, (DRIVE, DOCS))
        if why:
            return {"error": why}
        await client.query(prompt())
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, ToolUseBlock):
                        for k, (pat, _) in enumerate(steps):
                            if pat.match(b.name) and k not in tool_step.values():
                                tool_step[b.id] = k
                                break
            elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                for b in msg.content:
                    if isinstance(b, ToolResultBlock) and b.tool_use_id in tool_step:
                        k = tool_step[b.tool_use_id]
                        raw = _text_of_result(b.content)
                        if b.is_error:
                            state.setdefault("error", f"Google said: {raw.strip()[:300]}")
                            state["results"][k] = None
                        elif steps[k][0] is READ_DOC_RE:
                            state["results"][k] = _find_doc(_json_in(raw)) or None
                            if state["results"][k] is None:
                                state.setdefault("error", "the doc's read couldn't be understood: " + raw.strip()[:200])
                        elif steps[k][0] is READ_FILE_RE:
                            got = _json_in(raw)
                            text = ""
                            if isinstance(got, dict):
                                text = str(got.get("fileContent") or got.get("content") or got.get("text") or "")
                            state["results"][k] = clean_read(text or raw)
                        else:
                            state["results"][k] = raw
                        state["ready"] = k
    if state.get("error"):
        return {"error": state["error"]}
    res = state["results"]
    if len(res) < len(steps):
        seen = ", ".join(sorted(set(state.get("names") or []))) or "none"
        return {"error": f"the run stopped before it finished (tools asked for: {seen})"}
    if op == "meta":
        got = _json_in(res[0] or "") or {}
        return {"title": str(got.get("title") or got.get("name") or ""), "mime": str(got.get("mimeType") or "")}
    if op == "read":
        return {"revision": res[0].get("revisionId"), "markdown": res[1]}
    after = res[3] or ""
    have = set(re.findall(r"[0-9A-Za-zÀ-￿']+", re.sub(r"\\(.)", r"\1", after).lower()))
    missing = [w for w in dict.fromkeys(plain_words(req["text"])) if w not in have]
    added, removed = changes(res[0] or "", after)
    return {"ok": True, "missing": missing, "added": added, "removed": removed}


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "_create":
        req = json.loads(Path(argv[1]).read_text())
        try:
            out = asyncio.run(_create(req["title"], req["text"]))
        except Exception as e:  # noqa: BLE001
            out = {"error": f"{type(e).__name__}: {e}"[:400]}
        print(json.dumps(out))
        return 0
    if len(argv) == 2 and argv[0] == "_doc":
        req = json.loads(Path(argv[1]).read_text())
        try:
            out = asyncio.run(_doc(req))
        except Exception as e:  # noqa: BLE001
            out = {"error": f"{type(e).__name__}: {e}"[:400]}
        print(json.dumps(out))
        return 0
    if argv and argv[0] == "list":
        for d in made():
            print(time.strftime("%Y-%m-%d %H:%M", time.localtime(d.get("at") or 0)), d.get("title"), d.get("url"))
        return 0
    print("usage: gdocs.py list")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
