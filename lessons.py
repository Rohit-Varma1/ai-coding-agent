"""Rules from Rohit's repeated corrections: when he corrects how the agent works and it comes up again, ai drafts a
one-line rule for his AGENTS.md, and he adds it with a tap (or doesn't).

Every 20 minutes the server starts a scan in its own process (`ai.py _lessons`; `ai lessons scan` runs one now):
  1. His new messages in every chat changed since the last scan (ai's chats and the Claude app's), each with the reply
     it answered, go to Haiku, which picks the ones that correct the agent's way of working ("don't ask before
     installing", "never call it done untested") and writes each one's lesson in a line. Bug reports, design notes
     and new requests are not lessons. Each message is read once (runs/lessons/seen.json).
  2. When a new lesson came in, Sonnet reads the lessons of the last 90 days beside his rule files (the AGENTS.md
     above all projects and each project's own) and the rules already suggested, and drafts a rule for a point he
     has made at least twice (different chats, or at least half an hour apart) that no rule covers yet.
  3. Standing instructions (2026-11-18): a lasting requirement for a project he states once ("use all my
     complications", "never change the background image") is offered at once, no second time needed. The first
     scan after this change reads the last BACKFILL_DAYS again for these alone.
The window shows each one as a Suggested rule card at the top of the chats list, with his own words as evidence.
Add writes it to a rule file, with Undo; Not this puts it away for good. Nothing is written without his tap.
(The research list's "lessons proposals", 2026-11-08.)"""

import datetime
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

STATE = Path.home() / ".config" / "claude-agent"
DIR = STATE / "runs" / "lessons"
SEEN = DIR / "seen.json"
LESSONS = DIR / "lessons.jsonl"
RULES = DIR / "rules.json"
LOCK = DIR / "scan.pid"
LOG = DIR / "scan.log"
DAYS = 30  # how far back a scan reads (the first one: a month of chats)
KEEP_DAYS = 90  # lessons older than this don't count towards a rule
HEADING = "# Rules from {name}'s repeated corrections"
STANDING_HEADING = "# {name}'s standing instructions"
BACKFILL_DAYS = 3  # messages read before standing instructions were looked for: read again once, for those alone

FINDER = """You read messages {name} sent to his AI coding agent, each with the end of the agent's reply just before it.
Pick only the messages where he is unhappy with HOW THE AGENT WORKED: something it did that he didn't want, or \
something it should have done without being told, that would matter on future tasks too. Examples: it said done \
without testing; it asked permission he had already given; it made near-copies when he wanted new ideas; it hid a \
problem; it ignored or forgot something he asked earlier; it touched a device or setting it shouldn't; it wrote in a \
way he dislikes.
NOT corrections: bug reports about the app being built, design feedback on one feature, new requests or feature \
ideas (even "also add..."), questions, approvals, thanks, or changing his mind about a specific design. When unsure, \
leave it out.
For each correction, write its lesson as one general line about the agent's behaviour, in plain words, as advice to \
the agent ("Install a build that passed its checks without asking first").
ALSO pick STANDING INSTRUCTIONS: a lasting requirement or preference for that project's work that should hold in \
future chats too, said once is enough ("use all my complications", "never change the background image", "I hate \
small fonts, keep text big", "always test always-on mode"). Not a one-off detail of the current task, not a bug report, \
not a change of mind about one screen. Write its rule as one line for the project ("Show every complication the user \
set; never hide one to match a reference").
Reply with JSON only: {{"items": [{{"i": <message number>, "starts": "<his message's first five words, exactly>", \
"kind": "correction" | "standing", "lesson": "..."}}]}} (an empty list when none is)."""

DRAFTER = """You help {name} turn his repeated corrections of his AI coding agent into rules for its instruction files.
You get LESSONS (each from one message of his: an id, when, which project and chat, the lesson, his words), the RULE \
FILES the agent already reads, and the RULES ALREADY SUGGESTED (with whether he added or declined each).
Find points he has made at least twice: two or more lessons, from different messages, that ask for the same \
behaviour. A lesson marked STANDING is a lasting instruction for its project: one is enough (scope "project"). Skip a \
point when a rule file or a rule already suggested covers it, even in other words.
For each remaining point, write one rule: one sentence of at most 35 words, plain and specific, as an instruction to \
the agent, in the spirit of his words (no new demands of your own). List only the lessons that make exactly this \
point. Scope "all" when it applies to any project, else "project" with \
the project's name as LESSONS give it.
Reply with JSON only: {{"rules": [{{"rule": "...", "scope": "all" | "project", "project": "<name or empty>", \
"lessons": ["<id>", ...]}}]}} (an empty list when there is nothing new). At most 5 rules, the best supported first."""


# ---------- files ----------

def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def lessons() -> list[dict]:
    out = []
    try:
        for line in LESSONS.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def rules() -> list[dict]:
    return _read_json(RULES, [])


def _log(text: str) -> None:
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


# ---------- his messages ----------

def _when(stamp: str) -> float | None:
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None


def his_words(text: str, f: Path) -> str:
    """His own words in one user message, or "" when ai wrote it (a note, another chat's message, a reminder)."""
    import chats
    import loops
    import peers
    t = peers.split_lead(str(text or ""))[1]  # messages left for the chat while it waited aren't his
    if not t.strip() or t.lstrip().startswith(("<", "[Request interrupted", "(From ai", "From ai:", "(Before you finish")):
        return ""
    if chats._peer_items(t) or loops.note_item(t) or chats.REMIND_RE.match(t) or chats.OFFER_RE.match(t) \
            or chats.BUMP_RE.match(t):
        return ""
    team = chats._team_items(t, f)
    if team:  # a teammate's review or answer: only his words sent with it
        t = " ".join(str(x) for who, x in team if who == "you")
        if team[0][0] == "you":  # his "@chatgpt ..." question: his words, the answer isn't
            t = str(team[0][1])
    if chats.SWITCH_RE.match(t):
        t = chats.SWITCH_RE.sub("", t, count=1)
    t = chats.MAIL_NOTE_RE.sub("", t)
    t = chats.URGENT_TAIL.sub("", t)
    t = chats.PHONE_NOTE.sub("", "\n\n" + t)
    t = chats.split_bump(chats.unnumbered(t))[0]
    t = re.sub(r"\[Image: source: [^\]]*\]\s*", "", t)
    return t.strip()


def messages(f: Path, since: float = 0.0) -> list[dict]:
    """His messages in one conversation file, newest last: {at, text, before (the end of the reply before it), key}."""
    out, before, reply = [], "", None
    try:
        fh = open(f, errors="replace")
    except OSError:
        return []
    with fh:
        for line in fh:
            if '"type":"user"' not in line and '"type":"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            content = (d.get("message") or {}).get("content")
            texts = [content] if isinstance(content, str) else \
                [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"] \
                if isinstance(content, list) else []
            if d.get("type") == "assistant":
                said = " ".join(t for t in texts if t.strip())
                if said:  # a reply comes a block per record: the blocks of one reply are joined
                    rid = (d.get("message") or {}).get("id")
                    before = (before + " " + said)[-700:] if rid and rid == reply else said[-700:]
                    reply = rid
                continue
            if d.get("isMeta") or d.get("isCompactSummary") or d.get("isVisibleInTranscriptOnly"):
                continue
            at = _when(d.get("timestamp") or "") or 0.0
            for t in texts:
                words = his_words(t, f)
                if len(words) < 15 or at < since:
                    continue
                key = hashlib.sha1(f"{f.name}|{d.get('timestamp')}|{words[:300]}".encode()).hexdigest()[:16]
                out.append({"at": at, "text": words[:1500], "before": before[-500:], "key": key})
    return out


# ---------- the models ----------

def ask(prompt: str, system: str, model: str, budget: float = 0.5, timeout: float = 180, forget: bool = False) -> str:
    """One answer from Claude, on the Claude plan (or the API key when new chats run on credits), no tools.
    forget: delete Claude's transcript of it afterwards (memimport.py: it holds his chats from another app)."""
    import asyncio
    import planauth
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
    for name in list(os.environ):
        if name.startswith(("ANTHROPIC_", "CLAUDE")) or name in planauth.LEAKED_SETTINGS:
            del os.environ[name]
    config = _read_json(STATE / "config.json", {})
    if str(config.get("billing") or "plan") == "credits" and (STATE / "api-key").exists():
        os.environ["ANTHROPIC_API_KEY"] = (STATE / "api-key").read_text().strip()
    os.environ["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    out = {"text": ""}

    async def run():
        opts = ClaudeAgentOptions(model=model, tools=[], allowed_tools=[], setting_sources=[], max_turns=1,
                                  max_budget_usd=budget, system_prompt=system)
        async for m in query(prompt=prompt, options=opts):
            if isinstance(m, ResultMessage):
                out["text"] = (m.result or "").strip()
                if os.environ.get("ANTHROPIC_API_KEY"):  # on the API key: count it in the credit meter (apicredits)
                    import apicredits
                    apicredits.note(getattr(m, "total_cost_usd", None), "lesson")
                out["session"] = getattr(m, "session_id", "") or ""
    try:
        asyncio.run(asyncio.wait_for(run(), timeout=timeout))
    finally:
        if forget and out.get("session"):
            for f in (Path.home() / ".claude" / "projects").glob(f"*/{out['session']}.jsonl"):
                f.unlink(missing_ok=True)
    return out["text"]


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


FINDER_MODEL = "claude-sonnet-5-5"


def _starts(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower())[:5])


def find_lessons(batch: list[dict], name: str, ask_fn=ask, model: str = "", only: str = "") -> list[dict]:
    """Stage 1: which of these messages are corrections, and their lessons. batch: messages with chat facts."""
    lines = []
    for k, m in enumerate(batch):
        lines.append(f"--- message {k} (project {m['project']}, chat «{m['name']}»)\n"
                     f"AGENT'S REPLY BEFORE IT (end): {' '.join(m['before'].split())[-400:] or '(none)'}\n"
                     f"HIS MESSAGE: {m['text']}")
    data = _json(ask_fn("\n\n".join(lines), FINDER.format(name=name), model or FINDER_MODEL, 0.5))
    found, taken = [], set()
    for it in data.get("items") or []:
        # the message is found by its first words: a number alone was wrong once in 50 (2026-11-08)
        want = _starts(str(it.get("starts") or ""))
        try:
            k = int(it.get("i"))
        except (TypeError, ValueError):
            k = -1
        if not (0 <= k < len(batch) and want and _starts(batch[k]["text"]).startswith(want[:20])):
            k = next((j for j, m in enumerate(batch) if want and _starts(m["text"]).startswith(want[:20])), -1)
        kind = "standing" if str(it.get("kind") or "").lower() == "standing" else "correction"
        if k < 0 or k in taken or (only and kind != only):
            continue
        taken.add(k)
        m = batch[k]
        lesson = " ".join(str(it.get("lesson") or "").split())[:300]
        if lesson:
            found.append({"id": m["key"][:10], "at": m["at"], "chat": m["chat"], "name": m["name"], "project": m["project"],
                          "folder": m["folder"], "quote": " ".join(m["text"].split())[:400], "lesson": lesson,
                          "kind": kind})
    return found


def rule_files(folders: list[str], name_root: Path) -> list[tuple[Path, str]]:
    """The rule files the agent reads: the ones above all projects, then each project's (each cut to 8000 characters)."""
    out, seen = [], set()
    for folder in [str(name_root)] + list(folders):
        for fname in ("AGENTS.md", "CLAUDE.md"):
            p = Path(folder) / fname
            if p in seen or not p.is_file():
                continue
            seen.add(p)
            try:
                out.append((p, p.read_text(errors="replace")[:8000]))
            except OSError:
                pass
    return out


def apart(group: list[dict]) -> bool:
    """Two corrections or more that aren't the same moment said twice: different chats, or half an hour apart."""
    if len(group) < 2:
        return False
    return len({g["chat"] for g in group}) > 1 or max(g["at"] for g in group) - min(g["at"] for g in group) >= 1800


def draft_rules(all_lessons: list[dict], made: list[dict], name: str, root: Path, ask_fn=ask) -> list[dict]:
    """Stage 2: new rules for points made at least twice that no rule covers. Returns the new rules (not saved)."""
    recent = [x for x in all_lessons if x["at"] >= time.time() - KEEP_DAYS * 86400][-300:]
    if len(recent) < 2 and not any(x.get("kind") == "standing" for x in recent):
        return []
    by_id = {x["id"]: x for x in recent}
    folders = sorted({x["folder"] for x in recent if x.get("folder")
                      and (x.get("kind") == "standing" or sum(1 for y in recent if y.get("folder") == x["folder"]) >= 2)})
    files = rule_files(folders, root)
    prompt = ("LESSONS:\n" + "\n".join(
        f"[{x['id']}]{' STANDING' if x.get('kind') == 'standing' else ''} "
        f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(x['at']))} · {x['project']} · «{x['name']}» · "
        f"lesson: {x['lesson']} · his words: {x['quote'][:200]}" for x in recent)
        + "\n\nRULE FILES:\n" + "\n\n".join(f"=== {p}\n{text}" for p, text in files)
        + "\n\nRULES ALREADY SUGGESTED:\n" + ("\n".join(f"- ({r.get('status')}) {r['rule']}" for r in made) or "(none)"))
    data = _json(ask_fn(prompt, DRAFTER.format(name=name), "claude-sonnet-5-5", 1.0, 300))
    out = []
    known = {" ".join(r["rule"].lower().split()) for r in made}
    for r in (data.get("rules") or [])[:5]:
        text = " ".join(str(r.get("rule") or "").split())[:400]
        group = [by_id[i] for i in dict.fromkeys(r.get("lessons") or []) if i in by_id]
        standing = any(g.get("kind") == "standing" for g in group)
        if not text or " ".join(text.lower().split()) in known or not (apart(group) or standing):
            continue
        scope = "project" if r.get("scope") == "project" and r.get("project") else "all"
        if standing and not apart(group):  # said once: for the project it was said in
            scope, r = "project", {**r, "project": next(g["project"] for g in group if g.get("kind") == "standing")}
        where = next((g for g in group if g["project"] == r.get("project")), group[0]) if scope == "project" else None
        out.append({"id": hashlib.sha1(text.encode()).hexdigest()[:10], "rule": text, "scope": scope,
                    "project": where["project"] if where else "", "folder": where["folder"] if where else "",
                    "lessons": [g["id"] for g in group], "status": "open", "at": time.time(),
                    **({"kind": "standing"} if standing and not apart(group) else {})})
        known.add(" ".join(text.lower().split()))
    return out


# ---------- the scan ----------

def his_project(folder: str) -> bool:
    """Test runs' throwaway projects (in temporary folders) hold test messages, not his."""
    return bool(folder) and not folder.startswith(("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/"))


def _running() -> bool:
    try:
        pid, started = (LOCK.read_text().split() + ["0"])[:2]
        try:
            os.kill(int(pid), 0)
        except PermissionError:  # it exists (a sandbox can't signal it)
            pass
        return time.time() - float(started) < 3600  # an hour-old scan is stuck: start afresh
    except (OSError, ValueError):
        return False


def scan(ai, say=print) -> dict:
    """Read his new messages in every chat changed since the last scan; draft rules when new lessons came in."""
    if _running():
        say("A scan is running already.")
        return {"busy": True}
    DIR.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(f"{os.getpid()} {time.time()}")
    try:
        name = ai.settings.load()["name"]
        seen = _read_json(SEEN, {"files": {}, "keys": {}})
        since = time.time() - DAYS * 86400
        pending, files_now, keys = [], {}, set()
        views = ai.chat_views() + ai.archived_views()
        for v in views:
            f = ai.chats.session_file(v.get("session")) if v.get("session") else None
            if not f or not his_project(v.get("folder") or ""):
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_mtime < since:
                continue
            files_now[str(f)] = [st.st_mtime, st.st_size]
            if seen["files"].get(str(f)) == files_now[str(f)]:
                continue
            for m in messages(f, since):
                if m["key"] not in seen["keys"] and m["key"] not in keys:  # (a chat listed twice: read once)
                    keys.add(m["key"])
                    pending.append({**m, "chat": v["chat"], "name": ai.job_name(v), "project": Path(v["folder"]).name,
                                    "folder": v["folder"]})
        if not seen.get("standing_backfill"):  # read once more, for standing instructions alone (no lesson twice)
            back = time.time() - BACKFILL_DAYS * 86400
            for v in views:
                f = ai.chats.session_file(v.get("session")) if v.get("session") else None
                if not f or not his_project(v.get("folder") or ""):
                    continue
                for m in messages(f, back):
                    if m["key"] in seen["keys"] and m["key"] not in keys:
                        keys.add(m["key"])
                        pending.append({**m, "chat": v["chat"], "name": ai.job_name(v), "project": Path(v["folder"]).name,
                                        "folder": v["folder"], "backfill": True})
        say(f"{len(pending)} new message{'' if len(pending) == 1 else 's'} of yours to read")
        found = []
        for k in range(0, len(pending), 25):
            batch = pending[k:k + 25]
            try:
                if batch and all(m.get("backfill") for m in batch):
                    got = find_lessons(batch, name, only="standing")
                else:
                    got = find_lessons([m for m in batch if not m.get("backfill")], name) + \
                        (find_lessons([m for m in batch if m.get("backfill")], name, only="standing")
                         if any(m.get("backfill") for m in batch) else [])
            except Exception as exc:  # a failed batch is read again next time
                say(f"couldn't read a batch: {exc}")
                continue
            found += got
            with open(LESSONS, "a") as fh:
                for x in got:
                    fh.write(json.dumps(x) + "\n")
            for m in batch:
                seen["keys"][m["key"]] = 1
            _write_json(SEEN, seen)
            say(f"read {min(k + 25, len(pending))} of {len(pending)}: {len(got)} correction{'' if len(got) == 1 else 's'}")
        if not any(m["key"] not in seen["keys"] for m in pending):  # every message read: these files are done
            seen["files"].update(files_now)
            seen["standing_backfill"] = True
            _write_json(SEEN, seen)
        new = []
        if found or seen.get("redraft"):
            made = rules()
            try:
                new = draft_rules(lessons(), made, name, Path(ai.settings.load()["projects"]).expanduser())
                seen["redraft"] = False
            except Exception as exc:
                seen["redraft"] = True  # try again next scan
                say(f"couldn't draft rules: {exc}")
            _write_json(SEEN, seen)
            if new:
                _write_json(RULES, made + new)
            for r in new:
                say(f"suggested rule: {r['rule']}")
        _log(f"scan: {len(pending)} messages, {len(found)} corrections, {len(new)} rules")
        return {"read": len(pending), "lessons": len(found), "rules": new}
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


def start_scan(python: str, ai_path: Path) -> bool:
    """Start a scan in its own process (the server, every 20 minutes): False when one is running."""
    if _running():
        return False
    import subprocess
    DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as log:
        subprocess.Popen([python, "-I", str(ai_path), "_lessons"], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                         start_new_session=True)
    return True


# ---------- the window ----------

def open_rules(ai) -> list[dict]:
    """The suggested rules waiting for him, with his words that led to each (newest first)."""
    by_id = {x["id"]: x for x in lessons()}
    out, latest = [], {}
    for r in rules():
        if r.get("status") != "open":
            continue
        quotes = [by_id[i] for i in r.get("lessons") or [] if i in by_id]
        latest[r["id"]] = max((q["at"] for q in quotes), default=r.get("at") or 0)
        out.append({"id": r["id"], "rule": r["rule"], "scope": r["scope"], "project": r.get("project") or "",
                    "kind": r.get("kind") or "correction",
                    "label": ai.project_label(r["folder"]) if r.get("folder") else "", "count": len(quotes),
                    "target": str(target(r, "project" if r["scope"] == "project" else "all", ai)),
                    "quotes": [{"text": q["quote"][:220], "name": q["name"], "project": q["project"],
                                "when": time.strftime("%-d %b", time.localtime(q["at"]))} for q in quotes[:4]]})
    return sorted(out, key=lambda r: -latest[r["id"]])


def target(rule: dict, where: str, ai) -> Path:
    """The file a rule goes in: the AGENTS.md above all projects, or the project's own (its CLAUDE.md when it has
    only that one)."""
    if where != "project" or not rule.get("folder"):
        return Path(ai.settings.load()["projects"]).expanduser() / "AGENTS.md"
    folder = Path(rule["folder"])
    if not (folder / "AGENTS.md").exists() and (folder / "CLAUDE.md").exists():
        return folder / "CLAUDE.md"
    return folder / "AGENTS.md"


def rule_line(text: str, count: int, kind: str = "") -> str:
    if kind == "standing":
        return f"- {text} (added {datetime.date.today().isoformat()}, from his instruction)"
    return f"- {text} (added {datetime.date.today().isoformat()}, after {count} corrections)"


def act(ai, rule_id: str, action: str, text: str = "", where: str = "") -> dict:
    """add (to where: "all" or "project", with his edited text), dismiss, or undo an add. {"ok", "msg", "path"}."""
    made = rules()
    r = next((x for x in made if x["id"] == rule_id), None)
    if not r:
        return {"ok": False, "msg": "That suggestion isn't there any more."}
    if action == "dismiss":
        r["status"], r["done_at"] = "dismissed", time.time()
        _write_json(RULES, made)
        return {"ok": True, "msg": "Put away: it won't be suggested again."}
    if action == "undo":
        path = Path(r.get("added_to") or "")
        try:
            body = path.read_text()
            if r.get("line") and r["line"] in body:
                path.write_text(body.replace("\n" + r["line"], "", 1) if "\n" + r["line"] in body else body.replace(r["line"], "", 1))
        except OSError as exc:
            return {"ok": False, "msg": f"Couldn't change {path.name}: {exc}"}
        r["status"] = "open"
        for k in ("added_to", "line", "done_at"):
            r.pop(k, None)
        _write_json(RULES, made)
        return {"ok": True, "msg": f"Taken out of {path.name} again."}
    if action != "add":
        return {"ok": False, "msg": "Unknown action."}
    if r.get("status") == "added":  # a second tap (two windows, a slow reply): never written twice
        return {"ok": False, "msg": f"It's in {Path(r.get('added_to') or 'AGENTS.md').name} already."}
    text = " ".join(str(text or r["rule"]).split())[:600]
    if not text:
        return {"ok": False, "msg": "The rule is empty."}
    path = target(r, where or ("project" if r["scope"] == "project" else "all"), ai)
    name = ai.settings.load()["name"]
    line = rule_line(text, len(r.get("lessons") or []), r.get("kind") or "")
    try:
        body = path.read_text() if path.exists() else ""
        heading = (STANDING_HEADING if r.get("kind") == "standing" else HEADING).format(name=name)
        if heading not in body:
            body = body.rstrip() + ("\n\n" if body.strip() else "") + heading + "\n\n" + \
                (f"Things {name} said once that hold for this project: drafted by ai from his own words, and added by "
                 f"{name}.\n\n" if r.get("kind") == "standing" else
                 f"Drafted by ai from {name}'s own corrections, and added by {name}.\n\n")
        body = body.rstrip("\n") + "\n" + line + "\n"
        path.write_text(body)
    except OSError as exc:
        return {"ok": False, "msg": f"Couldn't write {path}: {exc}"}
    r.update(status="added", added_to=str(path), line=line, rule=text, done_at=time.time())
    _write_json(RULES, made)
    return {"ok": True, "msg": f"Added to {path.parent.name}/{path.name}.", "path": str(path)}


def main(ai, argv: list[str]) -> None:
    """ai lessons: the suggested rules waiting · ai lessons scan: read new messages now."""
    if argv[:1] == ["scan"]:
        scan(ai)
        argv = []
    waiting = open_rules(ai)
    found = lessons()
    print(f"{len(found)} correction{'' if len(found) == 1 else 's'} noted; {len(waiting)} suggested rule"
          f"{'' if len(waiting) == 1 else 's'} waiting (in the window's chats list).")
    for r in waiting:
        print(f"\n• {r['rule']}\n  for {'all projects' if r['scope'] == 'all' else r['project']} · from {r['count']} corrections:")
        for q in r["quotes"]:
            print(f"    “{q['text']}” — {q['name']}, {q['when']}")


if __name__ == "__main__":
    sys.exit("Run it through ai: ai lessons [scan]")
