"""Side questions that don't steer a running job (Rohit, 2026-11-24, gap G6 of the harness comparison: "what version
is on my Pixel?" or "why that colour?" answered while the job keeps going, without derailing it).

"/btw <question>" typed in the box (or the composer's Ask aside button while a job runs) never reaches the job. A
separate process (ai.py _aside) asks a read-only, one-turn copy of the chat's conversation, on a cheap fast model of the
chat's own engine unless he picked one:
- Claude: fork_session, a new session made from the chat's; the original file never gets the question;
- ChatGPT: Codex's thread/fork, a new thread;
- Gemini: agy can't copy a conversation, so a fresh one is given the chat's record as text (team.consult does this).
Read only: Claude gets Read, Glob and Grep and nothing else; ChatGPT and Gemini run read-only and every command and
file change they ask about is declined (team.consult with shell=False). Its answer is kept in runs/asides/<chat>.json
and drawn in the chat at the moment he asked, as its own bubble marked aside (webapp.chat_payload: place). Its cost is
added to the chat's spend (and on credits ai's credit meter; a ChatGPT aside's tokens in the chat's share of his
ChatGPT week, which no chip shows for a ChatGPT-led chat). An aside never notifies.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

QUICK = {"claude": "claude-haiku-5-5", "chatgpt": "gpt-6-luna", "gemini": "gemini-3.8-flash"}  # cheap and fast
EFFORT = "low"
MAX_OPEN = 3  # asides being answered at once in one chat
TIMEOUT = 10 * 60  # s: no answer by then, the bubble says so
KEEP = 60  # asides kept per chat (the oldest go)
GRACE = 30  # s: a process that hasn't been seen alive for this long after it began is taken as gone
Q_MAX = 2000
MAX_TURNS = 10  # a Claude aside's steps (each read is one): it answers from the conversation, a few reads at most
WARN_CREDITS = 1.0  # $ of API credits an aside may likely cost before he's asked first (as a message: webapp.pricey)
ANSWER_ALLOWANCE = 4000  # output tokens priced into an aside's estimate, beside rereading the conversation

BTW = re.compile(r"^\s*/btw(?![\w-])[ \t]*:?\s*(.*)\Z", re.I | re.S)

RULES = ("You are answering {owner}'s side question about this chat, in a read-only copy of its conversation. The "
         "chat's own run carries on separately and never sees this question or your answer. Read only: change "
         "nothing, run no commands, touch no phone, watch or other device, and don't carry on the work. Plain words, "
         "short.")
ASK = ("(From ai: {owner} asks this on the side, while this chat's own work carries on without you. You are a copy of "
       "the conversation, made only to answer it: the chat never sees this question or your answer. Answer from the "
       "conversation above (and files you can read, if you need one), in a few plain sentences. Don't carry on the "
       "work, change anything, run commands or touch any device. If you can't tell from what you have, say so.)\n\n"
       "{owner}'s question: {question}")
NO_TALK = ("(From ai: this chat has no conversation yet. It was asked: “{task}”.)\n\n")
FAILED = {"gone": "it stopped before it answered (its process ended: the Mac restarted, or it was stopped)",
          "timeout": f"no answer within {TIMEOUT // 60} minutes",
          "turns": f"it took more than {MAX_TURNS} steps without answering",
          "too_long": "this chat's conversation is too long for {model} to read as an aside (an aside never compacts it: "
                      "that is a whole reread on the model). Ask it in the chat itself, or after it compacts"}


def question(text: str | None) -> str | None:
    """His question when the message is an aside ("/btw why that colour?"): the words after /btw ("" for a bare /btw),
    else None."""
    m = BTW.match(str(text or ""))
    return " ".join(m.group(1).split()) if m else None


def asides_dir(runs: Path) -> Path:
    return Path(runs) / "asides"


def path(runs: Path, chat: str) -> Path:
    return asides_dir(runs) / f"{re.sub(r'[^A-Za-z0-9-]', '', chat)}.json"


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def _derived(r: dict, now: float) -> dict:
    """One aside as it is now: one still "thinking" whose process is gone (after GRACE) is said as failed (not
    written: its process may only be slow to start); so is one past its time limit, whatever its pid says (a pid can be
    reused by another process after a restart, and the bubble said "Asking…" for ever: the F2 review)."""
    if r.get("status") != "thinking":
        return r
    age = now - float(r.get("at") or 0)
    if age > TIMEOUT + GRACE:
        return {**r, "status": "error", "error": FAILED["timeout"]}
    if age > GRACE and not _alive(r.get("pid")):
        return {**r, "status": "error", "error": FAILED["gone"]}
    return r


def _open(d: list, now: float) -> int:
    """How many of these asides are still being answered."""
    return sum(isinstance(r, dict) and bool(r.get("id")) and _derived(r, now).get("status") == "thinking" for r in d)


def records(runs: Path, chat: str, now: float | None = None) -> list[dict]:
    """This chat's asides, oldest first, each as it is now (_derived)."""
    import safefile
    got = safefile.read_json(path(runs, chat), [])
    now = time.time() if now is None else now
    out = [_derived(r, now) for r in (got if isinstance(got, list) else []) if isinstance(r, dict) and r.get("id")]
    return sorted(out, key=lambda r: float(r.get("at") or 0))


def find(runs: Path, chat: str, aid: str) -> dict | None:
    return next((r for r in records(runs, chat) if r.get("id") == aid), None)


class Full(Exception):
    """MAX_OPEN asides are being answered in this chat already (_change with limit)."""


def err_path(runs: Path, aid: str) -> Path:
    """The aside process's stderr (spawn): removed when it ends empty, and with its record when that is let go."""
    return asides_dir(runs) / f"{re.sub(r'[^A-Za-z0-9-]', '', aid)}.err"


def _change(runs: Path, chat: str, aid: str | None = None, add: dict | None = None, limit: int | None = None,
            **fields) -> list:
    """add: a new aside, refused (Full, nothing written) when `limit` are being answered already: the count and the
    add are one step under the file's lock, so two requests at once can't both pass (the phone server answers in
    parallel: the F2 review). The oldest past KEEP go, with their .err files."""
    import safefile
    asides_dir(runs).mkdir(parents=True, exist_ok=True)
    dropped: list = []

    def fn(d):
        d = d if isinstance(d, list) else []
        if add:
            if limit is not None and _open(d, time.time()) >= limit:
                raise Full
            d.append(add)
        if aid:
            for r in d:
                if isinstance(r, dict) and r.get("id") == aid:
                    r.update(fields)
        dropped.extend(r.get("id") for r in d[:-KEEP] if isinstance(r, dict) and r.get("id"))
        return d[-KEEP:]
    got = safefile.update_json(path(runs, chat), fn, default=[], indent=1, retype=True)  # (fn mends a non-list file)
    for old in dropped:
        try:
            err_path(runs, str(old)).unlink(missing_ok=True)
        except OSError:
            pass
    return got


_STAMPS: dict = {}  # path: (mtime_ns, size, [(at, pid) of the asides written as thinking])


def stamp(runs: Path, chat: str, now: float | None = None) -> str:
    """For the chat's stamp: changes when an aside starts, answers or fails, a failure worked out as it's read
    included (its process gone, or past its time limit: _derived, which writes nothing). The file alone stayed the
    same then, so an open page kept saying "Asking…" (the F2 review). The file is read again only when it changed."""
    f = path(runs, chat)
    try:
        st = f.stat()
    except OSError:
        return "-"
    key = (st.st_mtime_ns, st.st_size)
    got = _STAMPS.get(str(f))
    if not got or got[0] != key:
        import safefile
        d = safefile.read_json(f, [])
        thinking = [{"at": r.get("at"), "pid": r.get("pid"), "status": "thinking"}
                    for r in (d if isinstance(d, list) else []) if isinstance(r, dict) and r.get("id")
                    and r.get("status") == "thinking"]
        got = _STAMPS[str(f)] = (key, thinking)
    now = time.time() if now is None else now
    still = sum(_derived(r, now).get("status") == "thinking" for r in got[1])
    return f"{key[0]}:{key[1]}:{still}"


def quick_model(engine: str, offered: list[str], own: str | None = None) -> str:
    """The cheap fast model of this engine, if offered; else the cheapest-looking one offered; else the chat's own."""
    import chats
    if QUICK.get(engine) in offered:
        return QUICK[engine]
    mine = [m for m in offered if chats.engine_of(m) == engine]
    for word in ("haiku", "luna", "flash", "sonnet", "terra", "sol"):
        hit = next((m for m in mine if word in m), None)
        if hit:
            return hit
    return own or (mine[0] if mine else QUICK.get(engine) or "")


def pick_model(engine: str, wanted: str | None, offered: list[str], own: str | None = None) -> str:
    """The model he picked when it's one of this engine's offered models, else the quick one."""
    import chats
    wanted = str(wanted or "").strip()
    if wanted and wanted in offered and chats.engine_of(wanted) == engine:
        return wanted
    return quick_model(engine, offered, own)


def refusal(view: dict | None, rec: dict | None, q: str | None, pictures: bool = False) -> str:
    """Why this can't be asked aside, or ""."""
    if not view or view.get("kind") != "ai":
        return "An aside asks a chat run in ai: carry this Claude app chat on in ai first."
    if (rec or {}).get("moved"):
        return "This chat is on ai cloud now: ask it there."
    if (rec or {}).get("moved_back"):
        return "This chat went back to the Mac: ask it there."
    if pictures:
        return "An aside takes words only: send the picture as a normal message."
    if not q:
        return "Write your question after /btw, like: /btw why that colour?"
    return ""


def estimate(session: str | None, model: str) -> dict | None:
    """{"dollars", "tokens"}: what a Claude aside on this model likely costs at API prices: the copy rereads the whole
    conversation, written to Claude's cache anew (the chat's own cache is for its job's model, instructions and tools,
    which an aside's differ from), plus its answer. None when the conversation or the model's price isn't known."""
    import chats
    price = chats.PRICES.get(model or "")
    tokens = int((chats.session_facts(session) if session else {}).get("tokens") or 0)
    if not price or not tokens:
        return None
    # priced as a run's tokens are (chats._usage_cost): Haiku's long-prompt price past 100k tokens included (it was
    # left out, so a 400k-token chat's "On Haiku 5.5" figure was 5x too low: the F2 review)
    return {"dollars": round(chats._usage_cost(model, {"cache_creation_input_tokens": tokens,
                                                        "output_tokens": ANSWER_ALLOWANCE}), 4), "tokens": tokens}


def ask(ai, view: dict, text: str, model: str | None = None, pictures: bool = False,
        confirm: bool = False) -> tuple[int, dict]:
    """Start an aside in this chat: (code, reply for the page). Nothing reaches the job, whether one runs or not.
    A Claude aside on API credits likely to cost WARN_CREDITS or more asks first, as a message does (409 with
    "confirm"; confirm: he said send anyway)."""
    import chats
    q = question(text)
    if q is None:  # the button sends the box's words as they are
        q = " ".join(str(text or "").split())
    rec = chats.load(ai.RUNS, view.get("chat") or "") if view and view.get("kind") == "ai" else None
    why = refusal(view, rec, q, pictures)
    if why:
        return (404 if not view or view.get("kind") != "ai" else 409 if (rec or {}).get("moved") or
                (rec or {}).get("moved_back") else 400), {"msg": why}
    chat = view["chat"]
    full = f"{MAX_OPEN} asides are being answered in this chat already: wait for one of them."
    if sum(r.get("status") == "thinking" for r in records(ai.RUNS, chat)) >= MAX_OPEN:  # (counted again as it's added)
        return 429, {"msg": full}
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    # a compaction while he's away (ai.compact_idle) isn't a run he sees: the aside reads the chat's conversation as
    # it was, and nothing is started, as on an idle chat
    live = bool(view.get("live") and ai.running(job) and job.get("chat") == chat and not job.get("background_compact"))
    session = None
    if live:  # the conversation the job is writing now
        try:
            f = ai.RUNS / f"{ai.run_key(folder)}.session"
            if f.stat().st_mtime >= (job.get("started") or 0) - 5:
                session = f.read_text().strip() or None
        except OSError:
            session = None
    session = session or view.get("session") or (rec or {}).get("session")
    # a job working in its own copy of the project (copies.py, when another chat is busy there): the aside reads the
    # files the job is editing, and Claude Code finds the job's conversation where it writes it, under the copy's folder
    run_in = Path(job["workdir"]) if live and job.get("workdir") and Path(job["workdir"]).is_dir() else Path(folder)
    own = view.get("model") or (rec or {}).get("model") or ai.DEFAULTS["model"]
    engine = view.get("engine") or chats.engine_of(own)
    offered = ai.models()
    picked = pick_model(engine, model, offered, own)
    billing = ai.chat_billing(rec) if engine == "claude" else "plan"  # ChatGPT and Gemini: always their plans
    budget = None
    if engine == "claude" and billing != "plan":  # credits: the Pricey warning and a dollar cap, as a message has
        est = estimate(session, picked)
        if est and est["dollars"] >= WARN_CREDITS and not confirm:
            quick = quick_model(engine, offered, own)
            cheap = estimate(session, quick) if quick != picked else None
            name = chats.MODEL_NAMES.get(picked, picked)
            return 409, {"msg": f"Pricey aside: likely about {ai.money(est['dollars'])} of your API credits: {name} "
                                f"rereads this chat's {est['tokens'] // 1000}k-token conversation (an aside can't use "
                                f"the chat's cache)." + (f" On {chats.MODEL_NAMES.get(quick, quick)}: about "
                                                         f"{ai.money(cheap['dollars'])}." if cheap else ""),
                         "confirm": {"dollars": round(est["dollars"], 2), "billing": "credits"}}
        budget = round(max(float(ai.DEFAULTS.get("budget") or 2.0), (est or {}).get("dollars", 0.0) * 1.5), 2)
    a = {"id": uuid.uuid4().hex[:10], "q": q[:Q_MAX], "at": time.time(), "status": "thinking", "engine": engine,
         "model": picked, "session": session, "folder": str(run_in), "project": str(Path(folder)), "billing": billing,
         "running": live, "task": "" if session else str(view.get("task") or (rec or {}).get("task") or "")[:1500],
         **({"budget": budget} if budget else {})}
    try:
        _change(ai.RUNS, chat, add=a, limit=MAX_OPEN)
    except Full:  # another request filled the last slot while this one was being made ready
        return 429, {"msg": full}
    try:
        pid = spawn(ai, chat, a["id"])
    except OSError as exc:
        _change(ai.RUNS, chat, a["id"], status="error", error=f"couldn't start: {exc}", ended=time.time())
        _drop_err(ai.RUNS, a["id"])
        return 500, {"msg": f"Couldn't start the aside: {exc}"}
    _change(ai.RUNS, chat, a["id"], pid=pid)
    name = chats.MODEL_NAMES.get(picked, picked)
    return 200, {"msg": f"Asked aside on {name}: a copy of this chat answers it"
                        + ("; the job carries on and never sees it." if live else "; nothing is started."),
                 "aside": a["id"]}


def spawn(ai, chat: str, aid: str) -> int:
    """Its own process, so the server never waits for an engine and an aside outlives a restart of the server."""
    log = err_path(ai.RUNS, aid)
    with open(log, "a") as err:
        p = subprocess.Popen([sys.executable, "-I", str(Path(ai.__file__).resolve()), "_aside", chat, aid],
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                             env={**os.environ})
    return p.pid


async def _consult(engine, folder, prompt, model, session, owner, keep_env, timeout, limits=None):
    import team
    try:
        return await asyncio.wait_for(team.consult(
            engine, folder, prompt, model, EFFORT, session, lambda line: None, owner, engine, fork=bool(session),
            rules=RULES.format(owner=owner), read_only=True, shell=False, keep_env=keep_env, limits=limits), timeout)
    except asyncio.TimeoutError:
        return {"text": "", "session": None, "steps": [], "error": FAILED["timeout"]}


def _drop_err(runs: Path, aid: str) -> None:
    """Its stderr file, when nothing was written to it (an aside that worked): every aside left one (the F2 review).
    One with something in it stays, as evidence, until its record is let go (_change)."""
    try:
        f = err_path(runs, aid)
        if f.stat().st_size == 0:
            f.unlink()
    except OSError:
        pass


def _others_ran(ai, aid: str, began: float, ended: float) -> bool:
    """Something else of ai's that may have used his ChatGPT week while this aside ran: a job (any chat, its own
    included; whatever its engine, as a Claude job's teammate or workers can be ChatGPT) or another ChatGPT aside. His
    week is read for the whole account before and after a turn (team.week_share), so its rise then isn't this
    aside's alone (the F2 review)."""
    import safefile
    try:
        for j in ai.all_jobs():
            start = float(j.get("started") or 0)
            if start and start <= ended and (ai.running(j) or float(j.get("ended") or 0) >= began):
                return True
        for f in asides_dir(ai.RUNS).glob("*.json"):
            for r in safefile.read_json(f, []) or []:
                if not isinstance(r, dict) or r.get("id") == aid or r.get("engine") != "chatgpt":
                    continue
                at = float(r.get("at") or 0)
                if at <= ended and (_derived(r, ended).get("status") == "thinking" or float(r.get("ended") or 0) >= began):
                    return True
    except Exception:  # noqa: BLE001 (can't tell: its share isn't said)
        return True
    return False


def _meter_week(ai, chat: str, aid: str, found: dict, began: float, ended: float) -> None:
    """A ChatGPT aside in the chat's share of his ChatGPT week (team.note_use): its tokens always; the percent its turn
    raised the week only when nothing else of ai's ran meanwhile, else that share is unknown (not another run's)."""
    week = found.get("week") or {}
    if not week:
        return
    if _others_ran(ai, aid, began, ended):
        week = {"after": week.get("after"), "tokens": week.get("tokens") or 0}  # (no "before": week_share is None)
    try:
        import team
        team.note_use(ai.RUNS, chat, {**found, "week": week})
    except Exception:  # noqa: BLE001
        pass


def _note_fork(runs: Path, fork: str | None, session: str | None) -> None:
    """The copy repeats the original's steps, commits included: the ledger and "seen before" never read it."""
    if not fork or fork == session:
        return
    try:
        import history
        history.note_fork(fork, runs)
    except Exception:  # noqa: BLE001
        pass


def _note_plan_run(runs: Path, session: str, began: float, ended: float) -> None:
    """A Claude aside on his plan: its copy's replies in that time count as plan use in ai's own estimate of his plan
    (plan.py reads runs/plan-runs.jsonl, as agent.note_plan_run writes it for a job)."""
    try:
        with open(Path(runs) / "plan-runs.jsonl", "a") as fh:
            fh.write(json.dumps({"session": session, "from": began, "to": ended}) + "\n")
    except OSError:
        pass


def run(ai, chat: str, aid: str, timeout: float = TIMEOUT) -> dict | None:
    """The aside's own process (ai.py _aside): asks the copy, keeps the answer and adds its cost to the chat."""
    import chats
    a = find(ai.RUNS, chat, aid)
    if not a or a.get("status") != "thinking":
        return a
    _change(ai.RUNS, chat, aid, pid=os.getpid())
    engine, model, session = a.get("engine") or "claude", a.get("model") or "", a.get("session")
    on_plan = a.get("billing") == "plan"
    keep_env, limits, before, seen = False, None, 0.0, {}
    began = time.time()

    def on_session(sid):  # the copy's id as soon as Claude Code names it: a fork from then on, however it ends
        seen["fork"] = sid
        _note_fork(ai.RUNS, sid, session)
        if engine == "claude" and session:
            # the saved cost read again now Claude Code has copied the conversation (its init message): a job of this
            # chat that ended in the seconds the CLI took to start wrote a newer total, which the copy put back into
            # its own and run_job books too. The larger reading is taken off: booking too little beats counting the
            # job's cost twice (the F2 review)
            try:
                import agent
                seen["before"] = max(seen.get("before") or 0.0, agent.restored_cost(session) or 0.0)
            except Exception:  # noqa: BLE001
                pass
    try:
        if engine == "claude":  # the chat's own billing, never switched by itself
            import agent
            if on_plan:
                agent.clean_environment(None)  # Claude Code's own sign-in: his plan
            else:
                agent.clean_environment(agent.load_key())  # the API key, as the chat's runs
                keep_env = True
            limits = {"max_turns": MAX_TURNS, "no_compact": True, "on_session": on_session,
                      **({"max_budget_usd": float(a["budget"])} if not on_plan and a.get("budget") else {})}
            if session:  # Claude Code puts the conversation's cost so far back into the copy's running total, as
                before = agent.restored_cost(session) or 0.0  # for any resumed run: taken off below (agent.py)
        prompt = (NO_TALK.format(task=a["task"]) if a.get("task") and not session else "") + \
            ASK.format(owner=ai.NAME, question=a.get("q") or "")
        # the job's own copy of the project (copies.py) is removed when the job ends: an aside asked in its last
        # seconds starts in the project instead of a folder that is gone (the F2 review)
        folder = Path(a.get("folder") or ".")
        if not folder.is_dir() and a.get("project") and Path(a["project"]).is_dir():
            folder = Path(a["project"])
        found = asyncio.run(_consult(engine, folder, prompt, model, session, ai.NAME, keep_env, timeout, limits))
    except SystemExit as exc:  # agent.load_key: no API key
        found = {"text": "", "error": str(exc) or "no API key", "session": None}
    except Exception as exc:  # noqa: BLE001 (a missing codex or agy, a sign-in): said on the bubble
        found = {"text": "", "error": f"{type(exc).__name__}: {str(exc)[:300]}", "session": None}
    fork = found.get("session") or seen.get("fork")  # (a copy that timed out or broke still has its id)
    _note_fork(ai.RUNS, fork, session)
    before = max(before, seen.get("before") or 0.0)
    total = float(found.get("cost") or 0.0)
    # Claude: what the engine reports is the copy's running total, the original's cost so far included
    cost = max(total - before, 0.0) if engine == "claude" else total
    text = (found.get("text") or "").strip()
    # an error with text is still an error: Claude Code says "Not logged in · Please run /login" or a plan limit as
    # if Claude had answered, with an error result (seen in the loopback check, 2026-11-24)
    error = str(found.get("error") or "").strip() or ("" if text else "it gave no answer")
    if found.get("too_long"):
        error = FAILED["too_long"].format(model=chats.MODEL_NAMES.get(model, model))
    elif error == "error_max_turns":
        error = FAILED["turns"]
    elif error == "error_max_budget_usd":
        error = f"it reached its cap of {ai.money(a.get('budget') or 0)} of API credits"
    if error:
        text = ""
    _change(ai.RUNS, chat, aid, status="answered" if text else "error", answer=text[:20_000], error=error[:400],
            cost=round(cost, 6), ended=time.time(), fork=fork if fork != session else None)
    if cost > 0:
        add_cost(ai.RUNS, chat, cost, on_plan)
        if not on_plan:  # credits: ai's credit meter, its balance and the Usage page's month of credits count it
            # (apicredits.spent_since); the Usage page's period totals are jobs only (history.jsonl)
            try:
                import apicredits
                apicredits.note(cost, "aside", ai.RUNS)
            except Exception:  # noqa: BLE001
                pass
    if engine == "claude" and on_plan and fork and fork != session:
        _note_plan_run(ai.RUNS, fork, began, time.time())
    if engine == "chatgpt":  # his ChatGPT week: the chat's share (team.note_use)
        _meter_week(ai, chat, aid, found, began, time.time())
    _drop_err(ai.RUNS, aid)
    return find(ai.RUNS, chat, aid)


def add_cost(runs: Path, chat: str, cost: float, on_plan: bool) -> None:
    """Into the chat's spend: credits spent, or (on a plan) what it would have cost on the API, as a run's is
    (chats.add_spend: added to what the record says now, under the lock)."""
    import chats
    with chats.locked(runs):
        rec = chats.load(runs, chat)
        if rec:
            chats.add_spend(runs, chat, cost, on_plan, aside_cost=(rec.get("aside_cost") or 0) + cost)  # (its share)


def card(a: dict) -> dict:
    """What the page draws for one aside."""
    import chats
    return {"id": a.get("id"), "q": a.get("q") or "", "status": a.get("status") or "thinking",
            "answer": a.get("answer") or "", "error": a.get("error") or "",
            "model": chats.MODEL_NAMES.get(a.get("model") or "", a.get("model") or ""),
            "cost": a.get("cost"), "billing": a.get("billing"), "running": bool(a.get("running")),
            "at": a.get("at"), "ended": a.get("ended")}


def place(items: list, times: list, asides: list[dict], earlier_hidden: bool = False) -> tuple[list, list]:
    """Each aside as an ("aside", json) item where he asked it: before the first item said after it. The times belong
    to the last len(times) items (a conversation the servers rejected is put in front without times: webapp), so an
    aside is placed among those. One older than the first timed item goes where they start, or isn't shown while the
    earlier part of the chat isn't loaded (earlier_hidden: it shows once he loads it). Up to 60 old asides piled up at
    the top of a long chat's window, and with any untimed item every aside went to the end, after later turns (the F2
    review). No times at all (an old conversation): after everything."""
    items, times = list(items), list(times)
    if len(times) > len(items):  # (never, but a mismatch must not misplace everything)
        times = times[len(times) - len(items):]
    off = len(items) - len(times)
    first = next((float(t) for t in times if t), None)
    for a in sorted(asides, key=lambda r: float(r.get("at") or 0)):
        it = ("aside", json.dumps(card(a)))
        at = float(a.get("at") or 0)
        if not times:
            items.append(it)
            continue
        if earlier_hidden and first is not None and at < first:
            continue
        k = next((i for i, t in enumerate(times) if (t or 0) > at), len(times))
        items.insert(off + k, it)
        times.insert(k, at)
    return items, times
