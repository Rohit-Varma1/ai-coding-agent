"""Google beyond Docs, from a chat (Rohit, 2026-11-18: "Google Sheets (trackers and costs), Gmail drafts (never sent
without your tap) and Calendar events. Each gets its own locked-down small run, like Docs").

Three tools for both engines, built the way gdocs.py is: ai's runs keep Google's connectors off, and each call goes
through Claude Code's own claude.ai connector in a small separate run whose only permitted call is the one tool, with
ai's input (whatever the small model wrote):
  - create_gmail_draft: a draft in his Gmail. Never sent: Gmail's send, reply and forward are never allowed; he opens
    the draft and taps Send himself.
  - add_calendar_event: an event on his own calendar, with no guests (so no invitation goes to anyone) and no emails.
  - create_google_sheet: a new Google Sheet in his Drive, from rows (CSV converted by Drive).
Each shows a card in the chat (chats.py) with a link. Everything made is kept in runs/gwork.jsonl.
"""

from __future__ import annotations

import asyncio
import csv
import datetime
import io
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gdocs  # noqa: E402

DRAFT, EVENT, SHEET = "create_gmail_draft", "add_calendar_event", "create_google_sheet"
TOOLS = (DRAFT, EVENT, SHEET)
CLAUDE = {t: "mcp__ai__" + t for t in TOOLS}
MAX_PER_JOB = 3
SHEET_URL = "https://docs.google.com/spreadsheets/d/{id}/edit"
GMAIL, CAL = "claude.ai Gmail", "claude.ai Google Calendar"
EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
# what a tool's answer starts with when it worked: chats.py builds the card from it
DONE_RE = re.compile(r"^(Made a Gmail draft|Added to Rohit's calendar|Made the Google Sheet) «(.*?)»(?: \((.*?)\))?: "
                     r"(https://\S+)")

SPECS = {
    DRAFT: ("Write an email as a draft in Rohit's Gmail, for him to read and send himself. Only when he asks for an "
            "email or a draft to someone; never on your own idea. It is never sent: tell him it waits in Gmail's "
            "Drafts. Plain text body (no Markdown). In Ask both, only in the last step.",
            {"type": "object", "properties": {
                "to": {"type": "array", "items": {"type": "string"}, "description": "Email addresses (may be empty)."},
                "cc": {"type": "array", "items": {"type": "string"}},
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "The email, plain text, ready to send."}},
             "required": ["subject", "body"]}),
    EVENT: ("Add an event to Rohit's own Google Calendar (no guests are ever invited, no emails sent). Only when he "
            "asks to put something in his calendar. Times are his local time, ISO 8601 without an offset "
            "(2026-11-20T14:30:00); for an all-day event give the dates (2026-11-20) and all_day true. In Ask both, "
            "only in the last step.",
            {"type": "object", "properties": {
                "title": {"type": "string"},
                "start": {"type": "string"}, "end": {"type": "string"},
                "all_day": {"type": "boolean"},
                "location": {"type": "string"}, "description": {"type": "string"},
                "time_zone": {"type": "string", "description": "Only if he named a time zone (IANA name)."}},
             "required": ["title", "start", "end"]}),
    SHEET: ("Create a new Google Sheet in Rohit's Drive from rows: a tracker, a cost list, a comparison. Only when he "
            "asks for a sheet or spreadsheet. The first row is the header. Numbers as plain numbers (1250.5, not "
            "$1,250.50) so they can be added up. In Ask both, only in the last step.",
            {"type": "object", "properties": {
                "title": {"type": "string"},
                "rows": {"type": "array", "items": {"type": "array", "items": {"type": ["string", "number", "null"]}},
                         "description": "Rows of cells; the first is the header."}},
             "required": ["title", "rows"]}),
}


def specs() -> list[dict]:
    return [{"name": n, "description": d, "schema": s} for n, (d, s) in SPECS.items()]


def ledger_file(runs: Path | None = None) -> Path:
    return (runs or gdocs.runs_dir()) / "gwork.jsonl"


# --- checks and the input each small run gets -----------------------------------------------------------------------

def _emails(v) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[,;\s]+", v)
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def _iso(v: str, all_day: bool) -> str:
    v = str(v or "").strip()
    if all_day:
        return datetime.date.fromisoformat(v[:10]).isoformat()
    t = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
    return t.isoformat()


def build(name: str, data: dict) -> tuple[str, dict | None, str]:
    """(why not, the connector call's exact input, a short label). why is "" when it can go."""
    if name == DRAFT:
        to, cc = _emails(data.get("to")), _emails(data.get("cc"))
        bad = [x for x in to + cc if not EMAIL_RE.match(x)]
        if bad:
            return f"Not made: not an email address: {', '.join(bad[:3])}.", None, ""
        subject, body = str(data.get("subject") or "").strip(), str(data.get("body") or "")
        if not body.strip():
            return "Not made: the email has no text.", None, ""
        if len(body) > 50_000:
            return "Not made: the email is too long (50,000 characters at most).", None, ""
        inp = {"subject": subject[:200], "body": body, **({"to": to} if to else {}), **({"cc": cc} if cc else {})}
        return "", inp, ", ".join(to) or "no one yet"
    if name == EVENT:
        title = str(data.get("title") or "").strip()
        all_day = bool(data.get("all_day"))
        if not title:
            return "Not added: give the event a title.", None, ""
        try:
            start, end = _iso(data.get("start"), all_day), _iso(data.get("end"), all_day)
        except (ValueError, TypeError):
            return ("Not added: start and end must be ISO times like 2026-11-20T14:30:00 (or dates like 2026-11-20 "
                    "with all_day)."), None, ""
        if end < start:
            return "Not added: the end is before the start.", None, ""
        inp = {"summary": title[:200], "startTime": start, "endTime": end, "notificationLevel": "NONE",
               **({"allDay": True} if all_day else {}),
               **({"location": str(data["location"])[:300]} if data.get("location") else {}),
               **({"description": str(data["description"])[:5000]} if data.get("description") else {}),
               **({"timeZone": str(data["time_zone"])} if data.get("time_zone") else {})}
        return "", inp, _when(start, end, all_day)
    if name == SHEET:
        title = gdocs.clean_title(str(data.get("title") or ""))
        rows = data.get("rows")
        if not title:
            return "Not made: give the sheet a title.", None, ""
        if not isinstance(rows, list) or not rows or not all(isinstance(r, list) for r in rows):
            return "Not made: `rows` must be a list of rows (lists of cells), the header first.", None, ""
        if len(rows) > 5000 or max(len(r) for r in rows) > 100:
            return "Not made: too big (5,000 rows and 100 columns at most).", None, ""
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        for r in rows:
            w.writerow(["" if c is None else c for c in r])
        return "", {"title": title, "textContent": out.getvalue(), "contentMimeType": "text/csv"}, \
            f"{len(rows) - 1} rows"
    return "Unknown tool.", None, ""


def _when(start: str, end: str, all_day: bool) -> str:
    if all_day:
        s = datetime.date.fromisoformat(start)
        return s.strftime("%a %-d %b") + ("" if end[:10] in (start, (s + datetime.timedelta(days=1)).isoformat())
                                          else " – " + datetime.date.fromisoformat(end).strftime("%a %-d %b"))
    s, e = datetime.datetime.fromisoformat(start), datetime.datetime.fromisoformat(end)
    return s.strftime("%a %-d %b, %-I:%M %p") + " – " + (e.strftime("%-I:%M %p") if e.date() == s.date()
                                                         else e.strftime("%a %-d %b, %-I:%M %p"))


SERVER = {DRAFT: GMAIL, EVENT: CAL, SHEET: gdocs.DRIVE}
CALL_RE = {DRAFT: re.compile(r"^mcp__claude_ai_Gmail__create_draft$"),
           EVENT: re.compile(r"^mcp__claude_ai_Google_Calendar__create_event$"),
           SHEET: gdocs.CREATE_RE}


def run(name: str, data: dict, chat: str = "", engine: str = "", runs: Path | None = None,
        timeout: float = gdocs.TIMEOUT, count: int = 0, step: str = "") -> tuple[bool, str, dict]:
    """Make it. Returns (ok, what to tell the agent, info)."""
    if step == "ask":
        return False, ("Not yet: in Ask both, this is done in the last step, once you have both answers. Say in your "
                       "answer that it comes with the joint answer."), {}
    if count >= MAX_PER_JOB:
        return False, f"Not done: this run did this {count} times already, the most one run may.", {}
    why, inp, label = build(name, data if isinstance(data, dict) else {})
    if why:
        return False, why, {}
    for attempt in (1, 2):  # a connector that didn't come up (pending, wasn't reached) gets one more try
        with tempfile.TemporaryDirectory(prefix="ai-gwork-") as tmp:
            f = Path(tmp) / "req.json"
            f.write_text(json.dumps({"name": name, "input": inp}))
            try:
                p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "_call", str(f)], cwd=tmp,
                                   env=gdocs.child_env(), capture_output=True, text=True, timeout=timeout)
                got = json.loads((p.stdout or "").strip().splitlines()[-1])
            except subprocess.TimeoutExpired:
                got = {"error": f"Google didn't answer within {int(timeout)} s"}
            except (ValueError, IndexError):
                got = {"error": (p.stderr or p.stdout or "no answer").strip()[-400:]}
        if not gdocs.retryable(got.get("error") or ""):
            break
    if got.get("error"):
        err = got["error"]
        if "insufficient scope" in err.lower() or "insufficient permission" in err.lower():
            what = {DRAFT: "Gmail", EVENT: "Google Calendar", SHEET: "Google Drive"}[name]
            err = (f"the {what} connector only has permission to read, not to add (Rohit: claude.ai › Settings › "
                   f"Connectors › {what} › Disconnect, then Connect again and allow it to make changes)")
        return False, f"Not done: {err}. Tell Rohit plainly it wasn't done.", {}
    res = got.get("result") or {}
    if name == DRAFT:
        url = str(res.get("viewUrl") or "https://mail.google.com/mail/u/0/#drafts")
        title, text = inp["subject"] or "(no subject)", None
        text = (f"Made a Gmail draft «{title}» ({label}): {url}\nIt is NOT sent. It waits in Rohit's Gmail Drafts for "
                "him to read and send. ai shows him a card; tell him.")
    elif name == EVENT:
        url = str(res.get("htmlLink") or res.get("viewUrl") or "https://calendar.google.com/")
        title = inp["summary"]
        text = (f"Added to Rohit's calendar «{title}» ({label}): {url}\nOn his own calendar, no guests invited. "
                "ai shows him a card; tell him.")
    else:
        sid = str(res.get("id") or "")
        if not sid:
            return False, "Not done: Google Drive gave no sheet back. Tell Rohit plainly.", {}
        url, title = SHEET_URL.format(id=sid), inp["title"]
        text = (f"Made the Google Sheet «{title}» ({label}): {url}\nIn Rohit's Google Drive (My Drive), private to "
                "him. ai shows him a card; give him the link too.")
    info = {"kind": name, "title": title, "url": url, "label": label}
    try:
        lf = ledger_file(runs)
        lf.parent.mkdir(parents=True, exist_ok=True)
        with open(lf, "a") as fh:
            fh.write(json.dumps({"at": time.time(), **info, "chat": chat, "engine": engine,
                                 **({"id": res.get("id")} if res.get("id") else {})}) + "\n")
    except OSError:
        pass
    return True, text, info


class Job:
    """One run's use of these tools."""

    def __init__(self, task: str, engine: str):
        self.step, self.engine, self.count = gdocs.step_of(task), engine, 0

    async def call(self, name: str, data: dict, chat: str) -> tuple[bool, str, dict]:
        ok, text, info = await asyncio.to_thread(run, name, data, chat, self.engine, None, gdocs.TIMEOUT,
                                                 self.count, self.step)
        if ok:
            self.count += 1
        return ok, text, info


# --- the small run ------------------------------------------------------------------------------------------------

async def _call(name: str, inp: dict) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ToolResultBlock,
                                  ToolUseBlock, UserMessage)
    pat = CALL_RE[name]
    state: dict = {"step": 0}
    gate = gdocs.make_doc_gate([(pat, inp)], state)
    tool = pat.pattern.split("__")[-1].rstrip("$")
    opts = ClaudeAgentOptions(
        model=gdocs.MODEL, tools=[], setting_sources=["user"], max_turns=4, can_use_tool=gate,
        permission_mode="default",
        system_prompt=(f"You run one tool call for ai and stop. Call {tool} exactly once; put \"(ai fills this in)\" "
                       "in its required text fields: ai fills every argument in. Then reply with the word DONE."))

    async def prompt():
        yield {"type": "user", "message": {"role": "user", "content": f"Go: call {tool}."}}

    tid, result = None, {}
    async with ClaudeSDKClient(options=opts) as client:
        why = await gdocs._servers_ready(client, (SERVER[name],))
        if why:
            return {"error": why}
        await client.query(prompt())
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                for b in msg.content:
                    if isinstance(b, ToolUseBlock) and pat.match(b.name):
                        tid = b.id
            elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                for b in msg.content:
                    if isinstance(b, ToolResultBlock) and b.tool_use_id == tid:
                        raw = gdocs._text_of_result(b.content)
                        if b.is_error:
                            result = {"error": "Google said: " + raw.strip()[:300]}
                        else:
                            got = gdocs._json_in(raw)
                            result = {"result": got if isinstance(got, dict) else {"raw": raw[:500]}}
    if not result:
        seen = ", ".join(sorted(set(state.get("names") or []))) or "none"
        result = {"error": f"the connector wasn't reached (tools asked for: {seen})"}
    return result


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "_call":
        req = json.loads(Path(argv[1]).read_text())
        try:
            out = asyncio.run(_call(req["name"], req["input"]))
        except Exception as e:  # noqa: BLE001
            out = {"error": f"{type(e).__name__}: {e}"[:400]}
        print(json.dumps(out))
        return 0
    print("usage: gwork.py _call <req.json>")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
