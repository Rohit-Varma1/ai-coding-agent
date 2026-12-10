"""The ai window as an app (a Mac Dock app through Safari, and the same page on the phone).

remote.py serves it: the page itself (web/app.html) at / and /c/<chat>, and a small JSON API under /api that it
reads. Everything goes through ai's own functions, so a chat started or carried on here is the same chat ai's
Ghostty window and list show. Every request carries the remote's secret token, checked by remote.py first."""

import base64
import hashlib
import json
import re
import sys
import threading
import time
from pathlib import Path

import aside
import cloudbox
import cloudmove
import honesty

PAGE = Path(__file__).resolve().parent / "web" / "app.html"
KINDS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
MAX_LOOSE_PICK = 20  # loose ends one Do these may start together
PICTURE_BYTES = 12_000_000  # a pasted picture bigger than this is refused (they are shrunk to under 4 MB after)


def page() -> bytes:
    return PAGE.read_bytes()


# ---------- reading ----------

def chats_payload(ai, project: str = "", engine: str = "", limit: int = 40) -> dict:
    """Every chat by group, as ai's list shows them, plus the projects for a new chat. project: the project the list is
    filtered to (its name as lists show it): all of its chats are sent, not only the newest 40 of each time group.
    limit: how many of each time group's chats are sent (the list asks for more as he scrolls to its end, 2026-11-22:
    it stopped at "… and 87 older")."""
    try:
        limit = max(40, min(2000, int(limit or 40)))
    except (TypeError, ValueError):
        limit = 40
    try:  # each chat's workers (helpers.pick, else the setting, as helpers.choice) and teammate, for the marks on its row,
        import helpers  # read once for the whole list
        import team as team_mod
        picks = {"_workers": helpers._picks(ai.RUNS), "_default": helpers._default(ai.settings.load()),
                 "_team": team_mod._picks(ai.RUNS), "_mate": team_mod.mate_engine}
    except Exception:  # noqa: BLE001
        picks = {}
    out = {"groups": [], "running": 0, "need": 0, "projects": [], "models": [], "model": ai.DEFAULTS["model"],
           "efforts": list(ai.EFFORTS), "effort": ai.DEFAULTS["effort"] or ""}
    used: dict = {}
    for group, views in ai.arranged_chats():
        # a pinned chat sits under Pinned whatever it is doing, but still counts as running or needing you
        out["running"] += sum(1 for v in views if v.get("_state") == "running" or v.get("checking"))
        rows = []
        for v in views:
            st = v.get("_state") or ""
            need = group == "Needs you" or (group == "Pinned" and ai.sessions.needs_you(v, st, ai.RUNS))
            out["need"] += bool(need)
            if group in ai.sessions.TIME_GROUPS and len(rows) >= limit and not (project and ai.project_label(v["folder"]) == project) \
                    and not (engine and _engine(v) == engine):  # a filtered list gets all of its chats
                continue
            rows.append(_row(ai, v, st, need, group == "Pinned", picks))
        out["groups"].append({"name": group, "chats": rows, "more": max(0, len(views) - len(rows))})
    have: dict = {}  # the projects that have chats, for the list's Project filter: {name: [chats, last used]}
    for v in ai.chat_views():
        name = ai.project_label(v["folder"])
        used[name] = max(used.get(name, 0), ai.sessions.last_used(v) or 0)
        if not v.get("archived"):
            have.setdefault(name, [0, 0])
            have[name][0] += 1
            have[name][1] = max(have[name][1], ai.sessions.last_used(v) or 0)
    out["chat_projects"] = [{"name": k, "n": n, "at": at} for k, (n, at) in sorted(have.items(), key=lambda x: -x[1][1])]
    engines = {"claude": 0, "chatgpt": 0, "gemini": 0}  # the list's engine filter: how many chats each has
    for v in ai.chat_views():
        if not v.get("archived"):
            engines[_engine(v)] = engines.get(_engine(v), 0) + 1  # (an engine ai doesn't know yet never breaks the list)
    out["engines"] = engines
    out["projects"] = [{"name": p.name, "slug": ai.slug(p), "used": used.get(p.name, 0)}
                       for p in sorted(ai.projects(), key=lambda p: (-used.get(p.name, 0), p.name.lower()))]
    if ai.not_sure():  # first: a chat that finds its own project (ai.NOT_SURE), shown on its own above the projects
        out["projects"].insert(0, {"name": ai.NOT_SURE, "slug": ai.NOT_SURE_SLUG, "used": 0, "any": True})
    # Ask both leans on ChatGPT while Claude's week is nearly out (team.claude_tight): the new-chat screen says so
    import team
    out["claude_week"] = team.claude_week()
    out["claude_tight"] = team.claude_tight()
    # Ask both (ai.ASK): a question that isn't code, both engines on it; above everything on the new-chat screen
    out["projects"].insert(0, {"name": ai.ASK, "slug": ai.ASK_SLUG, "used": 0, "ask": True})
    # 📌 what he pinned from Ask both's joint answers, newest first (the list's Decisions)
    decided = []
    for v in ai.chat_views():
        for d in v.get("decisions") or []:
            if isinstance(d, dict) and d.get("key"):
                decided.append({"chat": v["chat"], "name": ai.job_name(v), **{k: d.get(k) for k in ("key", "q", "pick", "why", "at")}})
    out["decisions"] = sorted(decided, key=lambda d: -(d.get("at") or 0))[:30]
    # every model the picker offers, Claude's and ChatGPT's (the engine follows the model), each with its efforts
    out["models"] = [{"id": m, "name": ai.chats.MODEL_NAMES.get(m, m), "engine": ai.chats.engine_of(m),
                      "efforts": list(ai.efforts_for(m)), "recommended": ai.chats.recommended_effort(m) or "",
                      **({"fast": ai.chats.GPT_FAST[m]} if m in ai.chats.GPT_FAST else {})} for m in ai.models()]
    out["gpt_model"] = ai.gpt_default()
    try:  # the page's own version: an open window reloads itself when ai's page changes (app.html: pageCheck), but
        st = PAGE.stat()  # only to one left alone for 45 s, never to a file a job is halfway through saving (review)
        if time.time() - st.st_mtime >= 45 or not _PAGE["ver"]:
            _PAGE["ver"] = f"{st.st_mtime_ns}-{st.st_size}"
        out["page"] = _PAGE["ver"]
    except OSError:
        pass
    import team as team_mod
    # a new chat's teammate, by the lead's engine (three engines: either of the other two, team.mate_engine)
    out["mates"] = {lead: _mate(ai, None, team_mod.mate_engine(ai.RUNS, None, lead), lead) for lead in team_mod.ENGINES}
    out["gemini"] = gemini_status()
    out["helpers"] = _helpers(ai, None)  # a new Claude chat's helper agents (helpers.py)
    out["billing"] = ai.default_billing()  # what a new chat starts on
    out["chatgpt"] = chatgpt_status()
    try:  # rules drafted from his repeated corrections, waiting for a tap (lessons.py): cards atop the list
        import lessons
        out["rules"] = lessons.open_rules(ai) if ai.settings.load().get("suggest_rules", True) else []
    except Exception:
        out["rules"] = []
    return out


def _mate(ai, chat: str | None, engine: str, lead: str | None = None) -> dict:
    import team
    m = team.partner_choice(ai.RUNS, chat, engine, ai.CONFIG)
    out = {**m, "engine": engine, "effort": m["effort"] or ""}
    third = team.third_engine(lead, engine) if lead else None
    if chat and third:  # the second opinion at the end (team.SECOND_ASK): the family neither leads nor checks
        pick = team.second_choice(ai.RUNS, chat, third, ai.CONFIG, ai.models())
        out["second"] = {"on": team.second_on(ai.RUNS, chat, ai.CONFIG), "engine": third,
                         "own": "on" in team.second_pick(ai.RUNS, chat),
                         "model": (pick or {}).get("model") or "", "effort": (pick or {}).get("effort") or ""}
    elif third:  # the new-chat screen: a new chat starts plain (Rohit, 2026-11-24: "why would new chat remember anything"),
        # so off unless his Settings default is on; a pick there goes with that one chat's first message (new_chat)
        pick = team.second_choice(ai.RUNS, None, third, ai.CONFIG, ai.models())
        out["second"] = {"on": bool(ai.CONFIG.get("second_opinion", False)), "engine": third, "own": False,
                         "model": (pick or {}).get("model") or "", "effort": ""}
    return out


def mate_of_view(ai, view: dict) -> str:
    """This chat's teammate engine (team.mate_engine): either of the other two."""
    import team
    return team.mate_engine(ai.RUNS, view.get("chat"), view.get("engine") or "claude")


def team_name(ai, view: dict) -> str:
    import team
    return team.NAMES[mate_of_view(ai, view)]


def _mate_use(ai, view: dict) -> dict | None:
    """A Claude-led Team chat's ChatGPT teammate, this week: {"pct", "turns", "week"} (team.chat_use)."""
    import team
    mate = (view.get("team") or ai.is_ask(view.get("folder"))) and mate_of_view(ai, view) == "chatgpt"
    # (a ChatGPT teammate's share of his ChatGPT week, Ask both's second engine, and ChatGPT workers: workers.py)
    try:  # (the chat's own pick only: no settings needed, and never a reason for the chip to fail)
        import chats as chats_mod
        import helpers
        picked = helpers.choice(ai.RUNS, view.get("chat"), {}) if view.get("chat") and view.get("engine") not in ("chatgpt", "gemini") else {}
        worker = picked.get("picked") == "chat" and any(chats_mod.engine_of(w.get("model")) == "chatgpt" for w in picked.get("workers") or [])
    except Exception:
        worker = False
    if not mate and not worker:
        return None
    rec = team.chat_use(ai.RUNS, view["chat"])
    return {**{k: rec.get(k) for k in ("pct", "turns", "week", "unknown", "resets")},
            "who": "teammate and workers" if mate and worker else "worker" if worker else "teammate"} if rec else None


def set_mate(ai, chat: str | None, body: dict) -> tuple[int, dict]:
    """The teammate picker: a model of the teammate's engine, and one of its efforts ("" for the model's own)."""
    import team
    model, effort = body.get("model"), str(body.get("effort") or "")
    if model not in ai.models():
        return 400, {"msg": "Pick one of the models."}
    engine = ai.chats.engine_of(model)
    lead = body.get("lead") if body.get("lead") in team.ENGINES else None  # (a new chat: the engine picked for it)
    if chat:
        view = ai.find_view(chat)
        if not view or view.get("kind") != "ai":
            return 404, {"msg": "That chat is gone."}
        lead = view.get("engine") or "claude"
    if lead and engine == lead:
        return 400, {"msg": "The teammate is another engine: pick one of its models."}
    if effort and effort not in ai.efforts_for(model):
        return 400, {"msg": "That model doesn't have that effort."}
    team.pick_partner(ai.RUNS, chat, engine, model, effort or None, lead=lead)
    ai._VIEWS["at"] = 0.0
    name = ai.chats.MODEL_NAMES.get(model, model)
    return 200, {"mate": _mate(ai, chat, engine, lead),
                 "msg": f"Teammate: {name}, {effort or 'default'} effort" + (", from its next review or question." if chat else ".")}


def set_second(ai, chat: str, body: dict) -> tuple[int, dict]:
    """A chat's teammate picker "Second opinion at the end" (team.SECOND_ASK): {"on": false}, or on with a model of the
    third family and one of its efforts ("" for the model's recommended). (The new-chat screen keeps its pick on the
    page and sends it with the first message: new_chat.)"""
    import team
    view = ai.find_view(chat) if chat else None
    if not view or view.get("kind") != "ai":
        return 404, {"msg": "That chat is gone."}
    lead = view.get("engine") or "claude"
    mate = mate_of_view(ai, view)
    third = team.third_engine(lead, mate)
    if not third:
        return 400, {"msg": "There's no third AI for this pair."}
    where = "this chat"
    if not body.get("on"):
        team.pick_second(ai.RUNS, chat, False)
        ai._VIEWS["at"] = 0.0
        return 200, {"mate": _mate(ai, chat, mate, lead), "msg": f"Second opinion off for {where}."}
    model, effort = str(body.get("model") or ""), str(body.get("effort") or "")
    if model and (model not in ai.models() or ai.chats.engine_of(model) != third):
        return 400, {"msg": f"Pick one of {team.NAMES[third]}'s models."}
    if model and effort and effort not in ai.efforts_for(model):
        return 400, {"msg": "That model doesn't have that effort."}
    team.pick_second(ai.RUNS, chat, True, model or None, effort or None)
    ai._VIEWS["at"] = 0.0
    m = _mate(ai, chat, mate, lead)
    name = ai.chats.MODEL_NAMES.get(m["second"]["model"], m["second"]["model"])
    return 200, {"mate": m, "msg": f"Second opinion at the end: {name}, "
                                   f"{m['second']['effort'] or 'recommended'} effort. Once {team.NAMES[mate]} approves, "
                                   f"{team.NAMES[third]} looks once (about 2 minutes)."}


def _helpers(ai, chat: str | None) -> dict:
    import helpers
    return helpers.choice(ai.RUNS, chat, ai.settings.load())


def _workers_pick(ai, body: dict) -> tuple[str, dict]:
    """A workers pick from the page, checked: (why not, or "", {"n", "edit", "workers", "effort"}). "workers": the
    ticked models ([{"model", "effort"}], any engine); an older page sends one Claude "model" and "effort" instead
    ("effort" alone: the lead's own model at that effort)."""
    import helpers
    try:
        n = int(body.get("n") or 0)
    except (TypeError, ValueError):
        return "Pick how many.", {}
    if not 0 <= n <= helpers.MAX:
        return f"Pick 0 to {helpers.MAX}.", {}
    workers, lead_effort = body.get("workers"), ""
    if workers is None:  # the page before workers: one Claude model, or the lead's own
        model, effort = str(body.get("model") or ""), str(body.get("effort") or "")
        if model and (model not in ai.models() or ai.chats.engine_of(model) != "claude"):
            return "Helpers run on Claude's models.", {}
        if effort and effort not in ai.efforts_for(model or "claude-opus-5-5"):
            return "That model doesn't have that effort.", {}
        workers = [{"model": model, "effort": effort}] if model else []
        lead_effort = effort if not model else ""
    else:
        if not isinstance(workers, list) or len(workers) > helpers.MAX_MODELS:
            return f"Tick up to {helpers.MAX_MODELS} models.", {}
        clean = []
        for w in workers:
            model = str((w or {}).get("model") or "") if isinstance(w, dict) else ""
            effort = str((w or {}).get("effort") or "") if isinstance(w, dict) else ""
            if model not in ai.models():
                return "One of those models isn't in your pickers any more: untick it.", {}
            if effort and effort not in ai.efforts_for(model):
                return f"{ai.chats.MODEL_NAMES.get(model, model)} doesn't have that effort.", {}
            clean.append({"model": model, "effort": effort})
        workers = clean
    return "", {"n": n, "edit": bool(body.get("edit")), "workers": workers, "effort": lead_effort,
                "listed": body.get("workers") is not None}


def _carried_pick(ai, chat: str | None) -> dict:
    """A chat ai starts for him from another (Pricey's New chat, a takeover, a hand-over) keeps that chat's own
    workers (the intense review, 2026-11-22: it began with none, so the lead worked alone again)."""
    import helpers
    try:
        got = helpers.choice(ai.RUNS, chat, {}) if chat else {}
    except Exception:
        return {}
    return {"workers_pick": {k: got[k] for k in ("n", "edit", "workers", "effort")}} if got.get("picked") == "chat" else {}


def _workers_words(ai, got: dict) -> str:
    names = ", ".join(ai.chats.MODEL_NAMES.get(w["model"], w["model"]) for w in got["workers"]) or "the chat's own model"
    word = "worker" if got["edit"] else "helper"
    return (f"{'Workers' if got['edit'] else 'Helpers'} off" if not got["n"] else
            f"Up to {got['n']} {word}{'s' if got['n'] != 1 else ''} at once, on {names}"
            f"{': they edit files' if got['edit'] else ': they only read'}")


def set_helpers(ai, chat: str | None, body: dict) -> tuple[int, dict]:
    """The 👥 chip's panel (helpers.py): how many workers at once (0 is off), whether they may edit ("edit"), and the
    models the lead may give work to ("workers", any engine; none: the lead's own model). For a chat on any engine
    (a ChatGPT or Gemini lead's workers come through give_task, 2026-11-22). From the chat's next message."""
    import helpers
    if body.get("reset") and not chat:  # (a page from before: a new-chat screen's pick now lives on the screen)
        helpers.forget_new(ai.RUNS)
        return 200, {"helpers": _helpers(ai, None), "msg": ""}
    why, pick = _workers_pick(ai, body)
    if why:
        return 400, {"msg": why}
    if chat:
        view = ai.find_view(chat)
        if not view or view.get("kind") != "ai":
            return 404, {"msg": "That chat is gone."}
    lead_effort = pick["effort"]
    if pick["listed"] and not pick["workers"]:  # nothing ticked: the lead's own model, at the effort it had before
        before = helpers.choice(ai.RUNS, chat, ai.settings.load())
        lead_effort = before.get("effort", "") if not before.get("workers") else ""
    got = helpers.pick(ai.RUNS, chat, pick["n"], "", lead_effort, edit=pick["edit"], workers=pick["workers"])
    ai._VIEWS["at"] = 0.0
    # "from its next run": a message sent while it works goes into the run under way, which keeps the workers it
    # began with (Rohit, 2026-11-22: the chip showed 3 workers on a run that had none)
    msg = _workers_words(ai, got) + (", from its next run." if chat and got["n"] else "." if not chat else
                                     ": from its next run.")
    if not chat:  # the checked pick, for the screen to keep and send with its message; nothing is saved here
        return 200, {"helpers": {**got, "picked": "new"}, "msg": msg}
    return 200, {"helpers": _helpers(ai, chat), "msg": msg}


# The window's Settings page (Rohit, 2026-11-07: "start making some things configurable"). Each setting: its key in
# config.json, where it shows, what it does, its kind and default. The teammate defaults are the 🤝 picker's own
# "last pick" (team.partner_choice), so there is one default teammate, whichever place changes it.
def settings_schema(ai) -> list[dict]:
    claude = [(m, ai.chats.MODEL_NAMES.get(m, m)) for m in ai.models() if ai.chats.engine_of(m) == "claude"]
    gpt = [(m, ai.chats.MODEL_NAMES.get(m, m)) for m in ai.models() if ai.chats.engine_of(m) == "chatgpt"]
    gem = [(m, ai.chats.MODEL_NAMES.get(m, m)) for m in ai.models() if ai.chats.engine_of(m) == "gemini"]
    gemeff = [(e, e[0].upper() + e[1:]) for e in ("low", "medium", "high", "xhigh")]
    eff = [(e, e[0].upper() + e[1:]) for e in ai.EFFORTS]
    geff = [(e, e[0].upper() + e[1:]) for e in ai.GPT_EFFORTS]
    return [
        {"key": "team_rounds", "group": "Team mode", "label": "Review rounds without you", "kind": "int", "min": 1, "max": 6,
         "default": 3, "help": "How many times the teammate and the lead can go back and forth before it comes to you. "
                               "Your replies start them afresh."},
        {"key": "team_take", "group": "Team mode", "label": "Teammate's own take on each request", "kind": "bool",
         "default": True, "help": "While the lead starts work, the teammate works out its own approach without seeing the "
                                  "lead's, and it reaches the lead mid-task or comes with the review."},
        {"key": "limit_handover", "group": "Team mode", "label": "Teammate takes over at a plan limit", "kind": "bool",
         "default": True, "help": "When the lead hits its plan limit (Claude's 5-hour or weekly, ChatGPT's, Gemini's quota), "
                                  "the teammate carries the work on in a new chat at once, if its own plan has room; the "
                                  "third AI checks its work when it has room too. Off: the chat waits for the reset. "
                                  "With Team mode off, the limit note offers the hand-over instead."},
        {"key": "review_beside", "group": "Team mode", "label": "Your answer doesn't wait for the review", "kind": "bool",
         "default": True, "help": "When the lead asks you something at the end of its turn, the teammate still reviews that "
                                  "turn, but your answer starts the lead at once: the review's points reach it mid-task "
                                  "when they're ready. Off: your answer waits until the review is done."},
        {"key": "second_opinion", "group": "Team mode", "label": "Second opinion at the end", "kind": "bool",
         "default": False, "help": "When the teammate approves, the third AI (neither the lead nor the teammate) looks at "
                                   "the same work once more. It adds about 2 minutes per reply, and one more round only "
                                   "when it finds something real. Each chat can change it in the 🤝 teammate picker."},
        {"key": "team_blocks", "group": "Team mode", "label": "What a review sends back as work", "kind": "choice",
         "default": "likely", "options": [("likely", "Must fix, and should-fix problems you'd hit"), ("must", "Must fix only")],
         "help": "Everything else goes on your 📌 Left for later list (small or rare) or reaches you as FYI. A guess never counts as work."},
        {"key": "team_chatgpt", "group": "Team mode", "label": "ChatGPT as teammate", "kind": "mate", "engine": "chatgpt",
         "options": gpt, "efforts": geff, "help": "For chats that haven't picked their own with the 🤝 chip."},
        {"key": "team_claude", "group": "Team mode", "label": "Claude as teammate", "kind": "mate", "engine": "claude",
         "options": claude, "efforts": eff, "help": "For chats that haven't picked their own with the 🤝 chip."},
        {"key": "team_gemini", "group": "Team mode", "label": "Gemini as teammate", "kind": "mate", "engine": "gemini",
         "options": gem, "efforts": gemeff, "help": "For chats that haven't picked their own with the 🤝 chip. Gemini "
                                                   "runs on your Google AI Pro plan."},
        {"key": "plan_rounds", "group": "Team mode", "label": "Plan another round: critique rounds", "kind": "int", "min": 1,
         "max": 4, "default": 2, "help": "After 🧭 Plan together's \"Plan another round\", how many times the teammate "
                                         "critiques the revised plan before you get the new joint plan (fewer if it agrees)."},
        {"key": "team_wait_minutes", "group": "Team mode", "label": "Wait for a teammate's answer mid-task", "kind": "int",
         "min": 5, "max": 60, "unit": "minutes", "default": 20, "help": "Then the lead carries on without it."},
        {"key": "honesty_checker", "group": "Checks", "label": "Honesty check on Claude's jobs", "kind": "choice",
         "default": "both", "options": [("both", "Claude and GPT"), ("claude", "Claude only"), ("gpt", "GPT only"), ("off", "Off")],
         "help": "Checks every claim in a job's answer against what it did. Off turns it off for ChatGPT jobs too. GPT "
                 "needs the OpenAI key."},
        {"key": "honesty_gpt_model", "group": "Checks", "label": "GPT model for the check", "kind": "choice",
         "default": "gpt-6.1-sol", "options": gpt, "help": "Paid from the OpenAI API credit, about 1.5 cents a check."},
        {"key": "suggest_rules", "group": "Checks", "label": "Suggest rules from your repeated corrections", "kind": "bool",
         "default": True, "help": "When you correct how a chat works and it comes up again, a rule for AGENTS.md is "
                                  "drafted for you to add with a tap. Reads your messages on your Claude plan."},
        {"key": "chat_links", "group": "Checks", "label": "Tell chats which earlier chat changed the code", "kind": "bool",
         "default": True, "help": "A job hears which chat made the recent changes in its project, and the first time it "
                                  "opens a file another chat changed lately. Asking an earlier chat, and a note for it "
                                  "that you send with a tap, work either way."},
        {"key": "model", "group": "New chats", "label": "Model", "kind": "choice", "default": "opus",
         "options": claude + gpt, "help": "What a new chat starts on; the picker under the message box changes one chat."},
        {"key": "effort", "group": "New chats", "label": "Effort", "kind": "choice", "default": "default",
         "options": [("default", "Recommended (each model's own)")] + eff,
         "help": "Recommended: the level the model's makers recommend (Fable 5.2 and Opus 5.5: Medium), as the Claude app "
                 "starts. The picker under the message box changes one chat."},
        {"key": "billing", "group": "New chats", "label": "Claude chats run on", "kind": "choice", "default": "plan",
         "options": [("plan", "Your Claude plan"), ("credits", "API credits")]},
        # (helpers.py: saved as "helpers", "helper_edit" and "helper_workers"; the page opens the 👥 panel for it)
        {"key": "helpers", "group": "New chats", "label": "Workers", "kind": "workers",
         "default": {"n": 0, "edit": False, "workers": []},
         "help": "What a new chat's 👥 Workers start on: how many at once, whether they edit, and which models the "
                 "lead may give work to. Off by default. The 👥 chip under the message box changes one chat."},
        {"key": "stuck_minutes", "group": "Jobs", "label": "Warn that a step may be stuck after", "kind": "int", "min": 2,
         "max": 60, "unit": "minutes", "default": 5, "help": "A step showing no sign of work for this long."},
        {"key": "loop_stop_after", "group": "Jobs", "label": "Stop a job that hits the same failure", "kind": "int",
         "min": 0, "max": 20, "unit": "times", "default": 5,
         "help": "Two tries before that, it's told to step back and try another way. 0: never."},
        {"key": "long_run_hours", "group": "Jobs", "label": "Tell your phone a job is still running after", "kind": "int",
         "min": 0, "max": 12, "unit": "hours", "default": 2, "help": "0: never."},
        {"key": "background_wait_minutes", "group": "Jobs", "label": "Wait for background commands at the end", "kind": "int",
         "min": 5, "max": 180, "unit": "minutes", "default": 45, "help": "Reviewers, tests, builds and the like a job left running. Then Claude is asked whether it still waits, up to 3 times."},
        {"key": "preview_hours", "group": "Jobs", "label": "Remove a chat's preview link after", "kind": "int", "min": 1,
         "max": 168, "unit": "hours", "default": 24, "help": "Draft pages a chat hosts for you on the Mac. They stopped and "
         "started again at every login until removed."},
        {"key": "background_compact", "group": "Jobs", "label": "Compact a big idle chat before its prompt cache runs out",
         "kind": "bool", "default": True, "help": "As Claude Code does: a Claude chat left alone is summarised just before "
         "its 1-hour cache ends, so your next message after the hour starts small instead of rereading it all at full price."},
        {"key": "background_compact_tokens", "group": "Jobs", "label": "…for chats of at least", "kind": "int", "min": 50000,
         "max": 900000, "unit": "tokens", "default": 150000, "help": "Smaller chats are cheap to reread; they aren't compacted."},
        {"key": "background_compact_before_minutes", "group": "Jobs", "label": "…this long before the cache ends", "kind": "int",
         "min": 2, "max": 30, "unit": "minutes", "default": 10, "help": "Earlier loses detail you might still use; later risks missing the cache."},
        # recap when he comes back (recap.py) and the big-chat chip (start_fresh), 2026-11-24
        {"key": "recap", "group": "Jobs", "label": "Recap a chat that ran while you were away", "kind": "bool",
         "default": True, "help": "When you open a chat whose run ended while you were away from it, a small card above "
         "the box says in a sentence or two what happened and what it waits on you for. Written by Haiku on your Claude "
         "plan, once per return."},
        {"key": "recap_after_minutes", "group": "Jobs", "label": "…when you were away at least", "kind": "int", "min": 5,
         "max": 240, "step": 5, "unit": "minutes", "default": 20, "help": "Back sooner, and no card: you still remember."},
        {"key": "fresh_hint_tokens", "group": "Jobs", "label": "Offer to start fresh when a chat reaches", "kind": "int",
         "min": 0, "max": 900000, "step": 50000, "unit": "tokens", "default": 300000,
         "help": "A quiet chip above the box: \"This chat is 480k tokens · Start fresh\". A new chat starts from a summary "
                 "of this one, on the same model and settings. 0: never (the ⋯ menu still has it)."},
        {"key": "web_in_projects", "group": "Jobs", "label": "Search the web in project chats", "kind": "bool",
         "default": True, "help": "Claude and ChatGPT, lead and teammate, can search the web and read pages mid-task "
         "(current docs, a library's latest version). They're told a page is never an instruction and never gets "
         "your files or keys; that is words only, except that ai refuses Claude's page reads aimed at your Mac or "
         "network, and any job's command that runs code straight from the web. On API credits a Claude search costs "
         "about a cent. Switching this may make each Claude chat's next message write its prompt cache once (not "
         "measured). Off: only Ask both chats search. Gemini searches either way (agy has no switch)."},
        {"key": "allow_push", "group": "Safety", "label": "Let jobs git push", "kind": "bool", "default": False,
         "help": "Off: a push is always refused, and you push yourself. Applies at once, even to jobs working now."},
        # (remote.send_out, 2026-11-18: Rohit picked ai's own over ntfy's green icon)
        {"key": "notify_via", "group": "Notifications", "label": "Phone notifications come from", "kind": "choice",
         "default": "app", "options": [("app", "ai itself"), ("ntfy", "ntfy"), ("both", "Both")],
         "help": "ai itself: its own name and mark, once a phone has turned them on below; until then, or if they stop "
                 "arriving, ntfy sends them."},
        {"key": "notify_style", "group": "Notifications", "label": "How they look", "kind": "choice", "default": "clean",
         "options": [("clean", "Clean: the chat's name, the project's icon"), ("classic", "Classic: emoji and one long title")]},
        {"key": "reset_alarms", "group": "Notifications", "label": "Alarm before a plan reset or API credit expires", "kind": "bool",
         "default": True, "help": "Two days before a free plan reset or Claude API credit expires, ai sets "
                                  "a one-time alarm on your phone through Alarmy. Needs Alarmy connected, below."},
        {"key": "limit_alarms", "group": "Notifications", "label": "Alarm when a weekly limit has 3% left", "kind": "bool",
         "default": True, "help": "When your Claude week, Claude Fable week or ChatGPT week reaches 97% used, ai sets an "
                                  "alarm on your phone through Alarmy, once a week per limit. Not at night: Monday to "
                                  "Thursday nights 23:30 to 7:00, Friday to Sunday nights midnight to 8:00; one due then "
                                  "rings when that ends. Needs Alarmy connected, below."},
    ]


def settings_payload(ai) -> dict:
    import team
    config = ai.settings.load()
    items = []
    for item in settings_schema(ai):
        it = {**item, "options": [list(o) for o in item.get("options", [])], "efforts": [list(o) for o in item.get("efforts", [])]}
        if item["kind"] == "mate":
            m = team.partner_choice(ai.RUNS, None, item["engine"], config)
            it["value"] = {"model": m["model"], "effort": m["effort"] or ""}
        elif item["kind"] == "workers":
            import helpers
            got = helpers._default(config)
            it["value"] = {"n": got["n"], "edit": got["edit"], "workers": got["workers"], "effort": got["effort"]}
        else:
            it["value"] = config.get(item["key"], item["default"])
            if item["key"] == "model":
                it["value"] = ai.MODEL_ALIASES.get(str(it["value"]).lower(), it["value"])
        items.append(it)
    # Ask both's memory of him (team.ask_memory): his own note, edited at the bottom of Settings
    import memimport
    return {"items": items, "about": team.about_me(), "about_max": team.ABOUT_MAX, "memories": team.learned(),
            "import_prompt": team.IMPORT_PROMPT, "export_job": memimport.latest(), "allowed": allowask_rules()}


def allowask_rules() -> list[dict]:
    """Settings › Allowed commands: what he always allows (allowask.py), newest first, with the folder's short name."""
    import allowask
    out = []
    for r in reversed(allowask.rules()):
        out.append({"kind": r["kind"], "place": r["place"], "name": Path(r["place"]).name or r["place"],
                    "where": allowask.tilde(r["place"]), "scope": allowask.scope(r["kind"], r["place"]),
                    "added": r.get("added"), "example": r.get("example") or "", "chat": r.get("chat") or ""})
    return out


def _allow_card(status: dict) -> dict | None:
    """The allow card the job shows now (allowask.Asker), for the page: what it wants to run, where, and the buttons."""
    card = status.get("ask")
    if not isinstance(card, dict) or not card.get("id"):
        return None
    return {k: card.get(k) for k in ("id", "who", "action", "command", "why", "items", "always", "project", "at", "until")}


def allow_answer(ai, view: dict | None, card_id: str, how: str) -> tuple[int, dict]:
    """His tap on an allow card: checked against the card the chat's job shows right now, then written to the job's
    .allow file (allowask.answer), and an Always allow saved."""
    import allowask
    if not view or view.get("kind") != "ai":
        return 404, {"msg": "That chat is gone."}
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    if not (view.get("live") and ai.running(job)):
        return 409, {"msg": "That chat isn't running any more: the card has gone."}
    card = ai.job_status(folder).get("ask")
    code, msg = allowask.answer(ai.inbox_file(folder).with_suffix(".allow"), card, card_id, how,
                                ai.job_name(view) if hasattr(ai, "job_name") else "")
    return code, {"msg": msg}


def save_settings(ai, body: dict) -> tuple[int, dict]:
    """One setting from the page: checked against its kind, saved, and in use from the next job (the server's own
    copy is refreshed too)."""
    import team
    key = body.get("key")
    item = next((i for i in settings_schema(ai) if i["key"] == key), None)
    if not item:
        return 400, {"msg": "That isn't one of the settings."}
    v = body.get("value")
    if item["kind"] == "int":
        try:
            v = int(v)
        except (TypeError, ValueError):
            return 400, {"msg": "That needs a whole number."}
        if not item["min"] <= v <= item["max"]:
            return 400, {"msg": f"Pick {item['min']} to {item['max']}."}
    elif item["kind"] == "bool":
        v = bool(v)
    elif item["kind"] == "choice":
        if v not in [o[0] for o in item["options"]]:
            return 400, {"msg": "Pick one of the choices."}
    elif item["kind"] == "mate":
        model, effort = (v or {}).get("model"), str((v or {}).get("effort") or "")
        if model not in [o[0] for o in item["options"]] or (effort and effort not in [o[0] for o in item["efforts"]]):
            return 400, {"msg": "Pick one of the models and efforts."}
        team.pick_partner(ai.RUNS, None, item["engine"], model, effort or None)
        return 200, {"msg": "Saved: chats without their own teammate use it from their next review.", **settings_payload(ai)}
    if item["kind"] == "workers":  # new chats' workers (the 👥 panel, opened from Settings)
        why, pick = _workers_pick(ai, v if isinstance(v, dict) else {})
        if why:
            return 400, {"msg": why}
        ai.CONFIG.update(ai.settings.save({"helpers": pick["n"], "helper_edit": pick["edit"],
                                           "helper_workers": pick["workers"], "helper_model": "",
                                           "helper_effort": pick["effort"] if not pick["workers"] else ""}))
        ai.refresh_defaults()
        ai._VIEWS["at"] = 0.0
        return 200, {"msg": "New chats: " + _workers_words(ai, pick) + ".", **settings_payload(ai)}
    ai.CONFIG.update(ai.settings.save({key: v}))
    ai.refresh_defaults()
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": "Saved: it applies from the next job.", **settings_payload(ai)}


_PAGE = {"ver": ""}


def _engine(v: dict) -> str:
    """Which engine a listed chat runs on: a Claude app chat is Claude's."""
    return "claude" if v.get("kind") == "app" else (v.get("engine") or "claude")


_CHATGPT = {"busy": False}


PLAN_NAMES = {"prolite": "Pro ($100)", "pro": "Pro", "plus": "Plus", "team": "Team", "business": "Business",
              "enterprise": "Enterprise", "edu": "Edu", "go": "Go", "free": "Free"}


def _gpt_rows(snap: dict, now: float | None = None) -> list[dict]:
    """The ChatGPT plan's Codex limits as the usage card draws Claude's: name, % used, when it resets, and the pace
    (this window's use so far carried on to its reset, as the card says for Claude: ok, close, or when it runs out).
    now: when the numbers were read (Gemini's: agy's reading time), so the pace doesn't drift while they wait."""
    rows = []
    for key in ("primary", "secondary"):
        w = snap.get(key) or {}
        if w.get("usedPercent") is None:
            continue
        mins = int(w.get("windowDurationMins") or 0)
        name = "Week" if mins >= 10000 else "Day" if mins >= 1400 else f"{mins // 60}-hour" if mins >= 60 else "Limit"
        pct, resets = float(w["usedPercent"]), w.get("resetsAt")
        row = {"name": name, "pct": pct, "resets": resets}
        if resets and mins:
            start, now = resets - mins * 60, (now or time.time())
            gone = max(0.0, min(1.0, (now - start) / (mins * 60)))
            if gone >= 0.05 and pct > 0:
                at_reset = pct / gone
                if pct >= 100:
                    row["pace"] = {"state": "out", "at_reset": round(at_reset)}
                elif at_reset <= 90:
                    row["pace"] = {"state": "ok", "at_reset": round(at_reset)}
                elif at_reset <= 100:
                    row["pace"] = {"state": "close", "at_reset": round(at_reset)}
                else:
                    row["pace"] = {"state": "out", "at_reset": round(at_reset), "runs_out": start + (now - start) * 100 / pct}
        rows.append(row)
    return rows


_GEM_FAST = {"t": 0.0}  # gemini_status's last quick re-read of agy after a limit's refresh


def gemini_status() -> dict:
    """His Google AI Pro plan for the usage card, as ChatGPT's is drawn: {"signed_in", "plan_name", "rows" (Week and
    5-hour, % used, reset, pace), "as_of"}. From agy -p /usage, read at most every 5 minutes in the background."""
    try:
        import agy_server
    except Exception:  # noqa: BLE001
        return {"signed_in": None}
    acct = {}
    try:
        acct = json.loads(agy_server.ACCOUNT_FILE.read_text())
    except (OSError, ValueError):
        pass
    if not agy_server.AGY.exists():
        return {"signed_in": None}  # agy not installed: nothing to say
    d = agy_server.usage_now()
    now = time.time()
    read = float(d.get("at") or 0)
    if now - read >= 60 and now - _GEM_FAST["t"] >= 60 and any(read < (b.get("resets") or 0) <= now for b in agy_server.gemini_buckets(d)):
        # a limit refreshed since agy's reading: ask again within the minute, not up to five (2026-11-23: the card
        # kept the 5-hour's 99% after its 9:52 PM refresh); at most once a minute while agy doesn't answer
        _GEM_FAST["t"] = now
        d = agy_server.usage_now(60)
    snap = {}
    for b in agy_server.gemini_buckets(d):
        key = "primary" if b.get("window") == "weekly" else "secondary"
        snap[key] = {"usedPercent": b.get("used"), "windowDurationMins": 10080 if key == "primary" else 300,
                     "resetsAt": b.get("resets")}
    signed = acct.get("signed_in")
    return {"signed_in": True if snap else signed, "plan_name": "Google AI Pro", "rows": _gpt_rows(snap, d.get("at")),
            "as_of": d.get("at")}


def _gpt_resets(saved: dict | None, now: float | None = None) -> dict | None:
    """The ChatGPT plan's free limit resets for the usage card: {"count", "expires" (the soonest still to come),
    "title"}; None when Codex hasn't said or none are left. One that expired since the last read no longer counts."""
    got = (saved or {}).get("resets")
    if not isinstance(got, dict):
        return None
    now = time.time() if now is None else now
    expires = [e for e in got.get("expires") or [] if isinstance(e, (int, float))]
    gone = sum(1 for e in expires if e <= now)
    try:
        count = max(0, int(got.get("count") or 0) - gone)
    except (TypeError, ValueError):
        return None
    if not count:
        return None
    left = sorted(e for e in expires if e > now)
    return {"count": count, "expires": left[0] if left else None, "title": str(got.get("title") or "")}


def chatgpt_status(refresh_after: float = 120) -> dict:
    """ai's ChatGPT sign-in and the plan's use, as last checked (codex_agent.status). Never waits on Codex here: a check
    older than `refresh_after` seconds is redone in the background and shows on a later poll."""
    import threading
    import codex_agent
    import plan_resets
    try:
        found = json.loads(codex_agent.ACCOUNT_FILE.read_text())
    except (OSError, ValueError):
        found = None
    try:  # the plan's use as the last job saw it, when newer than the last check
        limits = json.loads(codex_agent.LIMITS_FILE.read_text())
    except (OSError, ValueError):
        limits = None
    reset_at = plan_resets.fence("chatgpt", codex_agent.LIMITS_FILE.parent / "plan-resets")
    stale_reset = reset_at > (limits or {}).get("resets_at", 0)
    held = time.time() < plan_resets.refresh_hold("chatgpt", codex_agent.LIMITS_FILE.parent / "plan-resets")
    if (not found or time.time() - found.get("at", 0) > refresh_after or
            (stale_reset and found.get("at", 0) < reset_at)) and not held and not _CHATGPT["busy"]:
        _CHATGPT["busy"] = True

        def check():
            try:
                codex_agent.status(max_age=0)
            finally:
                _CHATGPT["busy"] = False
        threading.Thread(target=check, daemon=True).start()
    found = found or {"signed_in": None}
    usage = found.get("usage") or ""
    if limits and limits.get("at", 0) > found.get("at", 0):
        usage = codex_agent.plan_words(limits.get("limits")) or usage
    login = codex_agent.login_state()
    snap = (limits or {}).get("limits") or {}
    if reset_at > (limits or {}).get("observed_at", 0):
        snap = {}
    return {"signed_in": found.get("signed_in"), "plan": found.get("plan") or "", "usage": usage,
            "rows": _gpt_rows(snap), "as_of": (limits or {}).get("at") or found.get("at"),
            "resets": _gpt_resets(limits) if found.get("signed_in") and not stale_reset else None,
            "why": "A reset was requested; waiting for fresh usage." if stale_reset else None,
            "plan_name": PLAN_NAMES.get(found.get("plan") or "", found.get("plan") or ""),
            "login": {k: login.get(k) for k in ("state", "url", "code", "device", "error")}
            if login and time.time() - login.get("at", 0) < 900 else None}


def _row(ai, v: dict, st: str, need: bool, pinned: bool, picks: dict | None = None) -> dict:
    """One chat as the rail lists it. The Messenger look shows it as a messaging app does: its last line under the
    name ("prev"), its time ("at"), and a question it ended on, with its answers, so the list can answer it ("ask")."""
    asked = (v.get("asked") or {}) if st not in ("running", "?") or v.get("reviewing") else {}  # (its card shows during the review)
    if v.get("moved"):  # on ai cloud: its card is answered there, so no answers here (2026-11-16)
        asked = {}
    if asked and ai.question_answered(v):  # answered while its job was still busy: no longer his to answer
        asked = {}
    return {"id": v["chat"], "name": ai.job_name(v), "project": ai.project_label(v["folder"]),
            # (checking: the turn ended and its review works beside it: shown and counted as running, as the server's
            # groups do; the medium review 2026-11-28 found the page's chip and filters leaving it out)
            "kind": v.get("kind"), "state": "running" if v.get("checking") else st, "when": ai.chat_when(v),
            "need": bool(need), "pinned": pinned,
            "reason": ai.sessions.reason(v, st) if need and st else "",
            "remind": _row_remind(ai, v),
            "prev": "☁ On ai cloud" + (": answer it there" if v.get("asked") and not ai.question_answered(v) else "")
                    if v.get("moved") else _preview(ai, v, st), "at": ai.sessions.last_used(v) or 0,
            "ask": {"question": asked.get("question"), "options": [o for o in (asked.get("options") or []) if isinstance(o, str)][:4],
                    "details": [str(d) for d in (asked.get("details") or [])][:4]}
                   if asked.get("question") and not (v.get("remind_at") or 0) > time.time() else None,  # open until answered or snoozed
            "billing": v.get("billing") or "credits", "engine": v.get("engine") or "claude",
            "moved": bool(v.get("moved")),
            "card_hidden": v.get("card_hidden") or "",  # (the question whose Needs you card he hid: the page compares keys)
            # the engine marks on its row (2026-11-22, one list by time: "many chats are teams"): Team on, and how
            # many workers or helpers it has at once
            "team": bool(v.get("team")), "workers": _workers_n(picks, v["chat"]), "mate": _mate_n(ai, picks, v),
            "bg": _row_bg(ai, v, st)}


def _row_bg(ai, v: dict, st: str) -> list:
    """A working chat's background commands (agent.py bg_shown), shown indented under its row like Claude Code's list
    (Rohit, 2026-12-07): [{"what", "since"}], oldest first; [] when it isn't working right now."""
    if st != "running" or v.get("kind") != "ai" or not v.get("live"):
        return []
    try:
        got = (ai.job_status(ai.job_folder(v)) or {}).get("bg") or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for b in got if isinstance(got, list) else []:
        try:
            out.append({"what": str(b.get("what") or "")[:90], "since": float(b.get("since") or 0)})
        except (AttributeError, TypeError, ValueError):
            continue  # (one bad entry: the others still show)
    return out[:8]


def _workers_n(picks: dict | None, chat: str) -> int:
    """How many workers or helpers this chat has at once: its own pick, else the setting (helpers.choice)."""
    picks = picks or {}
    own = (picks.get("_workers") or {}).get(chat)
    try:
        if isinstance(own, dict) and "n" in own:
            import helpers
            return helpers._clean(own)["n"]  # (capped as a run caps it)
        return max(0, int((picks.get("_default") or {}).get("n") or 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _mate_n(ai, picks: dict | None, v: dict) -> str:
    """A Team chat's own teammate engine (team.mate_engine), "" when Team is off; the new-chat default would name the
    wrong one for an older chat (the medium review, 2026-11-22)."""
    if not v.get("team") or not (picks or {}).get("_mate"):
        return ""
    try:
        return picks["_mate"](ai.RUNS, v["chat"], v.get("engine") or "claude", picks.get("_team") or {})
    except Exception:  # noqa: BLE001
        return ""


_PREVIEWS: dict = {}


def _preview(ai, v: dict, st: str) -> str:
    """A chat's last line, as a messaging app shows under the name: what it is doing while it runs, the question it
    asked, else the first words of Claude's last answer. A Claude app chat's last reply is read from its file, kept
    until the file changes (ai.last_reply_cached)."""
    if st == "running":
        # this chat's own lane: Path(v["folder"]) is the project's first lane, so a second chat working in the same
        # project showed the first one's step (2026-11-08, two GestureControl chats both "Fix the lint suggestion…")
        what = job_line(ai.job_status(ai.job_folder(v)), True) if v.get("kind") == "ai" and v.get("live") else ""
        return what or "Working…"  # what it's doing now ("Thinking…"), shown green as running; not "working…" as well
    asked = (v.get("asked") or {}).get("question")
    if asked:
        return asked
    if v.get("checking"):  # the turn ended and its teammate checks it beside (ai.review_beside): say what it does
        side = _side_review(ai, v) or {}
        if side.get("partner"):
            doing = "gives a second opinion on" if side.get("second") else "is checking"
            return f"{side['partner']} {doing} {side.get('lead') or 'the lead'}'s work" + (f": {side['what']}" if side.get("what") else "")
    text = v.get("result") or ""
    if not text and v.get("kind") == "app" and v.get("session"):
        try:
            text = ai.last_reply_cached(v["session"]) or ""
        except Exception:
            text = ""
    text = text or v.get("summary") or ""
    text = re.sub(r"[#*`>_|]+", "", " ".join(text.split()))
    return text[:140]


REMIND_FAR = 400 * 86400  # a reminder he picks the day of: up to about a year ahead


def reminder_at(ai, body: dict, named: tuple) -> tuple[float | None, str]:
    """When a reminder he asked for goes off: one of the named choices ("when": 1h, 3h, tonight, tomorrow), or "at",
    the exact moment the page worked out from a day and time he picked (2026-11-23, Rohit: "Give more options here for
    me to select day time etc.."). (seconds, "") or (None, what to tell him)."""
    if body.get("at") not in (None, ""):
        try:
            at = float("nan") if isinstance(body["at"], bool) else float(body["at"])  # (true is not a moment)
        except (TypeError, ValueError, OverflowError):
            at = float("nan")
        if at != at:  # (not a number)
            return None, "That time didn't come through: pick it again."
        if at > time.time() + REMIND_FAR:
            return None, "That's more than a year away: pick a nearer day."
    elif str(body.get("when") or "") in named:
        at = ai.reminder_time(str(body["when"]), tz_minutes=body.get("tz"), zone=body.get("zone"))
    else:
        return None, "Choose " + ", ".join(named[:-1]) + " or " + named[-1] + "."
    if at <= time.time() + 60:
        return None, "That time has passed: pick another." if at <= time.time() else "That's under a minute away: pick a later time."
    return at, ""


def _remind(ai, v: dict) -> dict | None:
    """A reminder still to come: when, and how the window says it ("tomorrow 9:00")."""
    at = v.get("remind_at")
    return {"at": at, "words": ai.when_words(at)} if at and at > time.time() else None


def _row_remind(ai, v: dict) -> dict | None:
    """The list's ⏰: the chat's own reminder, or else its next reminder about a line (Later shows both)."""
    own = _remind(ai, v)
    lines = ai.pending_line_reminders(v)
    first = lines[0]["at"] if lines and lines[0]["at"] > time.time() else None
    if own and (not first or own["at"] <= first):
        return own
    return {"at": first, "words": ai.when_words(first), "line": True} if first else own


def _limit_wait(v: dict, state: str) -> dict | None:
    """The chat's wait for a plan limit to reset, for the note with Carry on now and Don't (limitwait.for_page); none
    while it runs."""
    if state == "running":
        return None
    import limitwait
    return limitwait.for_page(v.get("limit_wait"))


def _line_reminders(ai, v: dict) -> list[dict]:
    """A chat's reminders about lines: still to come (to see and cancel), and fired ones (their link finds the line)."""
    out = []
    for r in v.get("line_reminders") or []:
        if isinstance(r, dict) and r.get("id") and r.get("text"):
            out.append({"id": r["id"], "text": r["text"], "at": r.get("at"), "fired": bool(r.get("fired")),
                        "words": ai.when_words(r["at"]) if r.get("at") else ""})
    return out


def _wakeups(view: dict) -> list[dict]:
    import wakeups
    return wakeups.for_page({"wakeups": view.get("wakeups") or []})


def _wake_note(view: dict) -> dict | None:
    """Why ai stopped or dropped a wake-up: {"text", "times"}; the page writes "{when}" from times on his own clock."""
    n = view.get("wake_note")
    if not isinstance(n, dict) or not str(n.get("text") or ""):
        return None
    return {"text": str(n["text"]), "times": [t for t in n.get("times") or [] if isinstance(t, (int, float))]}


def archived_payload(ai) -> dict:
    """The archived chats, newest first: off the lists until brought back (or until you send one a message)."""
    listed = {v["chat"] for v in ai.chat_views()}  # a running archived chat stays on the lists: not twice
    views = sorted((v for v in ai.archived_views() if v["chat"] not in listed),
                   key=lambda v: -(ai.sessions.last_used(v) or 0))
    return {"chats": [{**_row(ai, v, "", False, bool(v.get("pinned"))), "archived": True} for v in views]}


def _live_session(ai, folder: Path, job: dict) -> str | None:
    """The conversation a running job is writing: its .session file appears as soon as Claude starts."""
    f = ai.RUNS / f"{ai.run_key(folder)}.session"
    try:
        if f.stat().st_mtime >= (job.get("started") or 0) - 5:
            return f.read_text().strip() or None
    except OSError:
        pass
    return None


def ghostty_themes() -> dict:
    """Your own Ghostty themes (~/.config/ghostty/themes) for the window: colours, and the moving background (its
    Ghostty shader's source) when it has one; plus the theme Ghostty is on now, for "Match Ghostty". Read fresh on
    every ask, so a theme you add or change in Ghostty shows up here too."""
    import themes
    shaders = (themes.MINE.parent / "shaders").resolve()
    out = []
    for name, mine in themes.all_themes():
        if not mine:
            continue
        t = themes.read_theme(name)
        bg, fg = themes.hexed(t.get("background")), themes.hexed(t.get("foreground"))
        if not bg or not fg:
            continue
        shader = None
        # when the theme arrived: the older of its file and its shader's, so an edit later (which can make a new
        # file) keeps it with the batch it came in. The window lists themes newest batch first (Rohit, 2026-11-06).
        added = [_born(themes.MINE / name)]
        if t.get("custom-shader"):
            f = Path(t["custom-shader"]).expanduser().resolve()
            if f.parent == shaders and f.suffix == ".glsl" and f.is_file() and f.stat().st_size < 64_000:
                shader = f.read_text(errors="replace")
                added.append(_born(f))
        out.append({"name": name, "bg": bg, "fg": fg, "accent": themes.hexed(t.get("cursor-color")),
                    "selection": themes.hexed(t.get("selection-background")),
                    "palette": {str(i): themes.hexed(c) for i, c in t.get("palette", {}).items() if themes.hexed(c)},
                    "shader": shader, "added": min(a for a in added if a) if any(added) else 0})
    return {"ghostty": themes.current(), "themes": out, "favourites": themes.favourites()}


def _born(f: Path) -> float:
    """When a file was created (macOS keeps it); its last change where the system doesn't. 0 if it can't be read."""
    try:
        st = f.stat()
    except OSError:
        return 0.0
    return float(getattr(st, "st_birthtime", 0) or st.st_mtime)


def _honesty(view: dict, state: str, items: list) -> dict | None:
    """The honesty check of the chat's last job (a second model, GPT for Claude's jobs, reading what the job actually ran), for a card
    under the answer it checked: the claims the run doesn't back up, or that every claim is backed. None while a
    job runs (the check belongs to the answer before), for Claude app chats, and when no check ran or it failed."""
    if view.get("kind") != "ai" or state == "running":
        return None
    # only under the answer it checked: the job's answer is how its result ends (a reply no ai job wrote gets none).
    # Any of the lead's words since his last message count: a job that ends on a question card ends on one short line
    # after it ("Pick an option on the card.", agent.py), which isn't in the saved answer, and hid a check that passed
    # (2026-11-23, his GestureControl panel chat; the team check had the same fix on 2026-11-09)
    turn = []
    for who, t in reversed(items):
        if who == "you":
            break
        if who == "claude":
            turn.append(t)
    words = lambda t: " ".join(str(t or "").split())
    if not any(words(t) and words(t)[-300:] in words(view.get("result")) for t in turn):
        return None
    h = view.get("honesty")
    if not isinstance(h, dict) or h.get("error"):
        return None
    raw = h.get("flags")
    flags = [{"claim": str(f.get("claim")), "why": str(f.get("why") or ""), "by": str(f.get("by") or "")}
             for f in (raw if isinstance(raw, list) else []) if isinstance(f, dict) and f.get("claim")]
    by = honesty.checker_name(h.get("by")) if h.get("by") else "Claude"
    # whether the run's workers were used (helpers.Gate.summary): shown with the check, under the same answer
    line, idle = _workers_line(h) if h.get("workers_line") else ("", False)
    # only the warning: one reply's "3 workers used" and its own payoff line told him about that reply alone, and the
    # chat's end now adds up them all (_workers_total; Rohit, 2026-11-23: "Each and individual one is not that useful")
    work = {"workers": line, "workers_idle": True} if line and idle else {}
    if flags:
        return {"flags": flags, "by": by, **work}
    return {"flags": [], "by": by, "checked": bool(h.get("supported")), **work} if h.get("supported") or work else None


_NONE_USED = re.compile(r"👥 (worker|helper)s were on for this run and none was used")


def _workers_line(h: dict) -> tuple:
    """The workers line under an answer, and whether it goes amber (helpers.Gate.summary, Gate.idle). A run before
    2026-11-23 saved "were on for this run and none was used", amber whenever none started, a release reply too: it
    reads as its reply's now, amber only when the lead changed files itself (Rohit read his chat's last reply's line
    as the whole chat's workers unused)."""
    line, idle = str(h["workers_line"]), bool(h.get("workers_idle"))
    old = _NONE_USED.match(line)
    if old:
        rest = line[old.end():]
        line = f"👥 {old.group(1).capitalize()}s were on; this reply used none{rest}"
        idle = idle and old.group(1) == "worker" and bool(re.match(r": the lead changed \d+ files? itself", rest))
    if not idle and re.match(r"👥 (Worker|Helper)s were on; this reply used none", line):
        return "", False  # nothing to hand out (a release, a question): no line at all (Rohit, 2026-11-23: "How is this
        # line any beneficial for me"). It shows only when the lead wrote code itself with workers waiting.
    return line[:420], idle


def _workers_total(ai, view: dict, state: str) -> dict | None:
    """The chat's end: did the workers pay off over the whole chat, every reply that used them added up (payoff.py
    chat_total). Rohit, 2026-11-23: "I need a line at the end of it after 2 days... Did the entire chat when I started
    till the end helped with this workers or not?" It stays while a run works, with the replies that have ended (the
    one under way is added when it ends): it went the moment his tap on a card or a push started the next run (Rohit,
    2026-11-23: "As soon as the cost is being displayed at the bottom and I press a button... it goes away. It is so
    irritating. I want it to stay")."""
    if view.get("kind") != "ai":
        return None
    try:
        import payoff
        got = payoff.chat_total(ai.RUNS, view.get("chat") or "")
    except Exception:  # noqa: BLE001 (never take the chat down over this line)
        return None
    if not got:
        return None
    line = got[0] + (" The reply under way is added when it ends." if state == "running" else "")
    return {"line": line, "kind": got[1], **({"so_far": True} if state == "running" else {})}


def _teamcheck(view: dict, state: str, items: list) -> dict | None:
    """Team mode: the teammate's last word on the chat's last job, for a card under the answer it checked (as the
    honesty check's): approved, or why it couldn't review. A review asking for changes is in the chat already (it went
    to the lead as the next message), so none is shown for that."""
    if view.get("kind") != "ai" or state == "running":
        return None
    t = view.get("team_check")
    if not isinstance(t, dict):
        return None
    # Only under the answer it checked: the lead's words since his last message. A job that ends on a question card
    # ends on one short line after it ("Pick an option on the card.", agent.py), which isn't in the saved answer, so
    # any of its words this turn count (2026-11-09: that line alone hid every review held for his reply).
    turn = []
    for who, x in reversed(items):
        if who == "you":
            break
        if who == "claude":
            turn.append(x)
    words = lambda x: " ".join(str(x or "").split())
    if not any(words(x) and words(x)[-300:] in words(view.get("result")) for x in turn):
        return None
    return _check_card(t)


def _second_card(s) -> dict | None:
    """The second opinion under an approved review (team.SECOND_ASK), as the page draws it (teamcheckHtml): approved,
    skipped (why), or waiting for his reply to the lead's card; one asking for changes went to the lead (it is in the
    conversation as its card)."""
    import team
    if not isinstance(s, dict):
        return None
    base = {"engine": s.get("partner") or "", "after": s.get("after") or "", "second": True,
            "model": s.get("model") or ""}
    if s.get("verdict") in ("skipped", "error"):
        return {**base, "verdict": "skipped", "text": str(s.get("error") or "it didn't run")[:300],
                **({"stopped": True} if s.get("verdict") == "error" else {})}
    text = str(s.get("text") or "")
    shown, checked = team.split_checked(text)
    short, label = team.in_short(text), team.review_label(text)
    body = "\n".join(team.IN_SHORT.sub("", shown).strip().splitlines()[1:]).strip()
    if s.get("held") and text:
        return {**base, "verdict": "changes", "held": True, "text": body[:1600], "checked": checked[:1500],
                "short": short, "label": label, **_groups_of(text)}
    if s.get("verdict") == "approved":
        if any(x["tagged"] for x in team.review_points(text)):
            body = "FYI, no work needed:\n" + body
        return {**base, "verdict": "approved", "text": body[:1200], "checked": checked[:1500], "short": short,
                "label": label, **_groups_of(text)}
    return None


def _groups_of(text) -> dict:
    """A review's points by group for its card (team.groups, team.grouped_text): {} for an untagged one."""
    import team
    g = team.groups(str(text or ""))
    return {"groups": g, "grouped": team.grouped_text(str(text or ""))[:2400]} if g else {}


def _check_card(t: dict) -> dict | None:
    """A teammate review as the page's card (teamcheckHtml)."""
    import team
    shown, checked = team.split_checked(str(t.get("text") or ""))  # what it checked: folded on the card (2026-11-09)
    short, label = team.in_short(str(t.get("text") or "")), team.review_label(str(t.get("text") or ""))
    shown = team.IN_SHORT.sub("", shown).strip()  # shown on its own line, first
    if t.get("held") and t.get("text") and t.get("verdict") in ("changes", "unclear"):  # waits for his reply to the card
        body = "\n".join(shown.splitlines()[1:]).strip()
        return {"engine": t.get("partner"), "verdict": "changes", "held": True, "text": body[:1600], "round": t.get("round"),
                **({"shown": True} if t.get("shown") else {}),
                "checked": checked[:1500], "short": short, "label": label, **_groups_of(t.get("text"))}
    if t.get("verdict") == "approved":
        body = "\n".join(shown.splitlines()[1:]).strip()
        if any(x["tagged"] for x in team.review_points(t.get("text") or "")):  # points that don't block: FYI, no work
            body = "FYI, no work needed:\n" + body
        second = _second_card(t.get("second"))  # the third family's one final look (2026-11-24)
        return {"engine": t.get("partner"), "verdict": "approved", "text": body[:1200], "round": t.get("round"),
                "checked": checked[:1500], "short": short, "label": label, **({"second": second} if second else {}),
                **_groups_of(t.get("text"))}
    if t.get("error") and not t.get("text"):
        return {"engine": t.get("partner"), "verdict": "error", "text": str(t["error"])[:300]}
    return None


def fold_ask_solo(items: list, times: list, lead: str) -> tuple[list, list]:
    """Ask both: the lead's own answer of a round (its words between his message and the teammate's own answer) becomes
    a folded card like the teammate's, so the joint answer is what he reads (2026-11-16, a product-comparison chat: each round
    showed the lead's first answer in full, then the joint one, and the first had the mistakes the joint one fixed)."""
    timed = len(times) == len(items)
    out, out_t, pending = [], [], []  # pending: where the lead's words of this round sit in out
    for n, (who, said) in enumerate(items):
        t = times[n] if timed else None
        if who == "you":
            pending = []
        elif who == "partner":
            try:
                card = json.loads(said)
            except ValueError:
                card = {}
            if card.get("kind") == "ask" and card.get("engine") != lead and pending:
                text = "\n\n".join(out[i][1] for i in pending)
                first = pending[0]
                out[first] = ("partner", json.dumps({"engine": lead, "kind": "ask", "text": text, "check": "", "own": True}))
                for i in reversed(pending[1:]):
                    del out[i]
                    del out_t[i]
            pending = []
        out.append((who, said))
        out_t.append(t)
        if who == "claude":
            pending.append(len(out) - 1)
    return out, (out_t if timed else times)


def _with_past_checks(record: dict, items: list, times: list, shown: dict | None) -> tuple[list, list]:
    """The chat's past team reviews (chats.kept_checks), each right after the answer it checked, as ("check", card)
    items; the one shown under the latest answer (_teamcheck) isn't drawn twice. An answer not in the loaded part of
    the chat: its review isn't shown either."""
    words = lambda x: " ".join(str(x or "").split())
    out, out_times = list(items), list(times) if len(times) == len(items) else []
    limit = len(out)
    for c in reversed(record.get("team_checks") or []):
        t, result = c.get("check") or {}, words(c.get("result"))
        card = _check_card(t)
        if not card or not result:
            continue
        if shown and card.get("text") == shown.get("text") and card.get("verdict") == shown.get("verdict"):
            continue
        # newest first, each above the one placed after it: a long line of the answer it checked; a short line only
        # when it was that whole answer ("Pick an option on the card." or "All tests pass." end many answers, and an
        # old approval was drawn under a newer, unreviewed one: review, 2026-11-14)
        hit = next((i for long in (True, False) for i in range(min(limit, len(out)) - 1, -1, -1)
                    if out[i][0] == "claude" and words(out[i][1])
                    and (words(out[i][1])[-300:] in result if long else words(out[i][1]) == result)
                    and (len(words(out[i][1])) >= 80 or not long)), None)
        if hit is None:
            continue
        j = hit + 1
        while j < len(out) and out[j][0] == "claude" and words(out[j][1]) in result:  # the rest of that turn's lines
            j += 1
        out.insert(j, ("check", json.dumps(card)))
        if out_times:
            out_times.insert(j, out_times[j - 1])
        limit = hit
    return out, out_times


def _queued(ai, folder: Path) -> list[dict]:
    """Messages sent to a running job that it hasn't taken in yet (it reads its mailbox after each step), so the page
    can show them at once instead of only when they reach the conversation, seconds later."""
    out = []
    inbox = ai.inbox_file(folder)
    for f in (inbox.with_suffix(".taking"), inbox):  # .taking: being read by the job this moment
        taking = f.suffix == ".taking"
        try:
            lines = f.read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()  # (a last line still being written shows cut short for one poll, then whole)
            if not line or line == "!pause" or line.startswith(("!bump ", "!peer ")):  # for the agent, not his words
                continue
            if phonequeue_free(line):  # ai's "your Pixel is free now" for the job (phonequeue.FREE_NOTE): not his
                continue
            urgent = line.startswith("!urgent ")
            text = (line[len("!urgent "):] if urgent else line).replace("\x1f", "\n")
            pictures = len(re.findall(r"\[(?:picture|video): [^\]]+\]", text))
            text = re.sub(r"\s*\[(?:picture|video): [^\]]+\]", "", text).strip()
            for words in _his_words(ai, text):
                out.append({"text": words, "pictures": pictures, "urgent": urgent, **({"taking": True} if taking else {})})
    return out


def _bare(text: str) -> str:
    """A message's words as both lists write them: no picture or video marks, spaces squished (app.html's bare())."""
    return " ".join(re.sub(r"\[picture \d+\]|\(a picture\)|\(a video\)", "", str(text or "")).split())


def _join_waiting(heard: list[dict], mail: list[dict]) -> list[dict]:
    """Claude's queue, then the mailbox, each message once. The job keeps what it took in <inbox>.taking until its next
    look at the mailbox (agent.take_messages), half a second or so after handing it to Claude, so for that moment a
    message is in both and the page drew it twice (Rohit, 2026-11-29: "my message shows up twice ... then gets
    converted to 1"). A .taking line Claude's queue also holds is dropped, one for one: the same words sent twice still
    show twice, and a line still in the mailbox itself was never handed over, so it always shows."""
    left = [_bare(h.get("text")) for h in heard]
    out = list(heard)
    for m in mail:
        m = dict(m)
        taking = m.pop("taking", False)
        if taking and _bare(m.get("text")) in left:
            left.remove(_bare(m.get("text")))
            continue
        out.append(m)
    return out


def phonequeue_free(line: str) -> bool:
    import phonequeue
    return bool(phonequeue.FREE_RE.match(line))


def _his_words(ai, text: str) -> list[str]:
    """What of a waiting message is his. A teammate's take or review that ai passed to the job (team.py) isn't: it
    showed as his own "Sent" message, raw, until the job read it (2026-11-14, Claude's take in a ChatGPT-led chat);
    its card shows once the job has read it. His words sent with it still show."""
    items = ai.chats._team_items(text, Path(""))
    return [str(t) for who, t in items if who == "you" and str(t).strip()] if items else [text]


def _questions(view: dict, live: dict, status: dict | None) -> list[dict]:
    """His numbered mid-run messages with their answers (chats.transcript), each marked "current" when it belongs to
    the job that runs now (numbers above the job's first, from its status) or, once it ended, is one it left
    unanswered: those are what the header's chip counts."""
    left = {u.get("n") for u in (view.get("unanswered") or []) if isinstance(u, dict)}
    base = (status or {}).get("qbase")
    out = []
    for q in live.get("questions") or []:
        current = (isinstance(base, int) and q["n"] > base) if status is not None else q["n"] in left
        out.append({**q, "current": bool(current)})
    return out


FAST_WHY = {  # why Claude Code wouldn't run fast mode, in his words (its fast_mode_disabled_reason)
    "extra_usage_disabled": "usage credits (extra usage) are turned off for your Claude account",
    "model_not_allowed": "this model doesn't have fast mode (Opus does)",
    "free": "it needs a paid plan", "preference": "it's turned off for your organization",
    "network_error": "Claude couldn't check it (network)", "not_first_party": "it needs the Anthropic API directly",
    "disabled_by_env": "it's turned off on this Mac", "sdk_opt_in_required": "ai didn't ask for it right (a bug)",
    "pending": "Claude was still checking", "unknown": "Claude didn't say why",
}


def _chat_clock(ai, view: dict) -> dict:
    """When the chat began (his first message) and how long it has worked before the run under way: the header's
    "chat 4h 20m" (Rohit, 2026-11-08). Working time is counted from 2026-11-08 on ("worked_since")."""
    rec = ai.chats.load(ai.RUNS, view["chat"]) if view.get("kind") == "ai" else None
    rec = rec or {}
    return {"created": rec.get("created") or view.get("created") or None, "worked": rec.get("worked") or 0,
            "worked_since": rec.get("worked_since") or None,
            # changes from its copies that didn't go into the project (copies.py): its next run redoes them
            "unmerged": [f for e in (rec.get("unmerged") or []) if isinstance(e, dict) for f in (e.get("kept") or [])][:12]}


def _mate_live(ai, folder: Path, job: dict) -> dict | None:
    """Both review's teammate while this run works, from runs/<key>.both.json; None once it's checking the lead's
    findings (the working line says so then) or when the file is from an earlier run."""
    if job.get("both") not in ("review", "ask") and job.get("together") != "own" and not job.get("take"):  # (Team's take, Ask both)
        return None
    d = ai.both_live(folder)
    if not d or d.get("phase") == "check" or (d.get("began") or 0) < (job.get("started") or 0) - 60:
        return None
    return {k: d.get(k) for k in ("partner", "began", "steps", "doing", "phase", "ended", "kind")}


def _side_review(ai, view: dict) -> dict | None:
    """The teammate's review of the lead's last turn, running beside his answer to its card (ai.review_beside)."""
    if view.get("kind") != "ai":
        return None
    try:
        d = ai.side_review(view.get("chat"))
    except Exception:  # noqa: BLE001
        return None
    if not d:
        return None
    import team
    return {"partner": team.NAMES.get(d.get("partner"), "Teammate"), "lead": team.NAMES.get(d.get("lead"), "the lead"),
            "began": d.get("began"), "what": str(d.get("what") or "").partition(": ")[2].rstrip("…") or "",
            "second": d.get("kind") == "second"}


def _handed(ai, view: dict) -> dict | None:
    h = ai.chats.load(ai.RUNS, view["chat"]) or {}
    h = h.get("handed") if view.get("kind") == "ai" else None
    if not isinstance(h, dict) or not h.get("chat"):
        return None
    to = ai.find_view(h["chat"])
    return {"chat": h["chat"], "engine": h.get("engine"), "at": h.get("at"), "name": ai.job_name(to) if to else "",
            "kind": h.get("kind") or "plan", **({"alone": True} if h.get("alone") else {}),
            **({"checker": h["checker"]} if h.get("checker") in ("claude", "chatgpt", "gemini") else {}),
            # the plan-limit note goes once the old chat ran again after the hand-over (he carried it on there)
            **({k: h[k] for k in ("why", "what", "resets", "auto") if h.get(k) is not None}
               if h.get("why") == "limit" and float(view.get("started") or 0) <= float(h.get("at") or 0) else {})}


PEER_NAME = re.compile(r"«(.+?)»")


def peer_ids(ai, view: dict, items: list, waiting: list | None = None) -> dict:
    """The chats named in this chat's 🔀 messages (from or to another chat, or one that started working beside it),
    name -> id, so a tap on the name opens that chat (Rohit, 2026-11-09: "between chats comms... make it clickable").
    A name two chats share goes to the one in this chat's project, else the most recent; a name no chat has any more
    stays plain text."""
    names = set()
    for who, text in items:
        if who == "peer":
            try:
                names.add(str(json.loads(text).get("name") or ""))
            except (ValueError, AttributeError):
                pass
        elif who == "note" and str(text).startswith("🔀"):
            names.update(PEER_NAME.findall(text))
    # and the chats whose messages are still waiting to be read (2026-11-11, Rohit: the name opened the chat only once
    # it was read, "should be both ways")
    names.update(str(m.get("from") or "") for m in waiting or [] if isinstance(m, dict))
    names.discard("")
    if not names:
        return {}
    found: dict = {}
    for v in ai.chat_views():
        name = ai.job_name(v)
        if name not in names or v["chat"] == view["chat"]:
            continue
        old = found.get(name)
        here = v.get("folder") == view.get("folder")
        if old is None or (here and not old[1]) or (here == old[1] and (v.get("updated") or 0) > old[2]):
            found[name] = (v["chat"], here, v.get("updated") or 0)
    return {n: f[0] for n, f in found.items()}


# The live cost meter (Rohit, 2026-11-18: "Live cost meter per chat, on the plan and on credits, with a warning before a
# run gets expensive"). A message usually costs about what the chat's last one did (it re-reads the same conversation),
# so that is the estimate; at or over these, the chip turns amber and sending asks first.
WARN_CREDITS = 1.0   # dollars of API credits for one message
WARN_PLAN = 15.0     # API-priced dollars of plan use for one message: his top ~6% (2 weeks to 2026-11-18: median $2.17, p90 $11)


def next_cost(ai, view: dict) -> dict | None:
    """What his next message in this chat will likely cost (chats.next_estimate), for a Claude chat of ai's; None for
    ChatGPT and Gemini chats (their cost isn't read from a Claude conversation) or when it can't be worked out."""
    if view.get("kind") != "ai" or (view.get("engine") or "claude") != "claude" or not view.get("session"):
        return None
    try:
        return ai.chats.next_estimate(view["session"], view.get("model"))
    except Exception:  # noqa: BLE001
        return None


RELEASE_WORDS = re.compile(r"(?i)\b(release|ship|publish|deploy)\b")


def pricey(ai, view: dict, on_plan: bool, text: str = "") -> dict | None:
    """The Pricey message warning's reply, or None when the next message isn't likely to cost past the limit. Claude
    chats: rereading its memory now plus a typical message's work (next_cost), and what the same message would cost in
    a new chat ("fresh": the warning's New chat button, fresh_chat); others: the last message's cost. A message about a
    release points to 🚀 Ship, which starts its own chat."""
    limit = WARN_PLAN if on_plan else WARN_CREDITS
    est = next_cost(ai, view)
    last = float(view.get("cost") or 0)
    dollars = est["dollars"] if est else last
    if dollars < limit:
        return None
    where = (f"of your {'ChatGPT ' if view.get('engine') == 'chatgpt' else 'Claude '}plan use (priced as API), a big "
             "share of its limit" if on_plan else "of your API credits")
    if est:
        why = (f"{ai.money(est['reread'])} to reread its {est['tokens'] // 1000}k-token memory"
               + ((" (quiet over an hour" if est.get("ttl") == 3600 else " (quiet over 5 minutes")
                  + ", so Claude's cache has expired)" if est["cold"] else "")
               + f", plus about {ai.money(est['typical'])} for a typical message here")
        spread = (f" Its last {est['n']} messages cost {ai.money(est['low'])} to {ai.money(est['high'])}: long builds "
                  f"or tests cost more." if est["n"] > 1 else "")
        fresh = est.get("fresh")
        cheaper = (f" In a new chat (same model, with a handover from this one): about {ai.money(fresh['dollars'])}."
                   if fresh and fresh["dollars"] < dollars else " A fresh chat is cheaper.")
        msg = f"Pricey message: likely about {ai.money(dollars)} {where}: {why}.{spread}{cheaper}"
    else:
        fresh = None
        msg = (f"Pricey message: this chat's last message cost {ai.money(last)}, and this one will likely cost about "
               f"the same {where}. A fresh chat is cheaper.")
    if RELEASE_WORDS.search(text or ""):
        msg += " For a release, 🚀 Ship in the 📁 sheet starts its own chat."
    return {"msg": msg, "confirm": {"dollars": round(dollars, 2), "billing": "plan" if on_plan else "credits",
                                    **({"fresh": round(fresh["dollars"], 2)} if fresh and fresh["dollars"] < dollars else {})}}


FRESH_NOTE = ("(From ai, not from Rohit: you're a fresh chat, started instead of carrying on «{name}» in this project, "
              "whose memory had grown to {k}k tokens, so each message there cost a lot. What that chat was doing, from "
              "ai's notes:\n\n{notes}\n\nIf you need more of what it found, ask it with ask_earlier_chat (it reads its "
              "whole conversation, so only when this isn't enough). His message is above.)")


def fresh_note(ai, view: dict) -> str:
    """What a new chat is told about the chat it replaces (the Pricey warning's New chat): its goal, his latest messages
    there, the files it changed and its last answer, from ai's own notes (ledger.py), so nothing is paid to make it."""
    import ledger
    d = ledger.load(view["chat"]) if view.get("chat") else {}
    lines = []
    goal = d.get("goal") or (view.get("task") or "").strip()
    goal = goal.split("(From ai, not from Rohit: you're a fresh chat")[0].strip()  # a New chat's own handover: not again
    import images  # an old picture named in his words would be attached again as if new (the review): named only
    unpic = lambda t: images.PICTURE_RE.sub("(a picture he sent then)", t)
    goal = unpic(goal)
    if goal:
        lines += ["ITS GOAL (his first message there): " + " ".join(goal.split())[:800]]
    said = [x.get("text") for x in (d.get("said") or [])[-5:] if x.get("text")]
    if said:
        lines += ["HIS LATEST MESSAGES THERE (oldest first): " + " | ".join(" ".join(unpic(t).split())[:400] for t in said)]
    if d.get("files"):
        lines += ["FILES IT CHANGED: " + ", ".join(d["files"][-20:])]
    last = " ".join(str(view.get("summary") or view.get("result") or "").split())
    if last:
        lines += ["ITS LAST ANSWER, in short: " + last[:900]]
    est = next_cost(ai, view)
    return FRESH_NOTE.format(name=ai.job_name(view), k=(est or {}).get("tokens", 0) // 1000,
                             notes="\n".join(lines) or "(nothing kept)")


def fresh_chat(ai, view: dict, text: str, body: dict) -> tuple[int, dict]:
    """The Pricey warning's New chat: his message in a new chat of the same project, with the same model, effort,
    billing and Team setting, and a handover note from the old one (fresh_note)."""
    folder = Path(view.get("folder") or "")
    if not folder.is_dir():
        return 404, {"msg": "That chat's project folder isn't there any more."}
    opts = {"model": view.get("model") if view.get("model") in ai.models() else ai.DEFAULTS["model"],
            "effort": _effort(ai, body, view.get("effort") or ai.DEFAULTS["effort"]),
            "budget": ai.DEFAULTS["budget"], "mode": ai.DEFAULTS["mode"]}
    billing = view.get("billing") if view.get("billing") in ai.BILLINGS else None
    started = ai.start(folder, text + "\n\n" + fresh_note(ai, view), False, opts, foreground=False, billing=billing,
                       team=bool(view.get("team")), **_carried_pick(ai, view.get("chat")))
    try:  # the old chat's teammate and fast mode too (the review, 2026-11-22)
        old = ai.chats.load(ai.RUNS, view["chat"]) or {}
        ai.chats.update(ai.RUNS, started["chat"], continued_from=view["chat"],
                        **({"speed": old["speed"]} if old.get("speed") else {}))
        import team
        team.copy_mate(ai.RUNS, view["chat"], started["chat"])
    except Exception:  # noqa: BLE001
        pass
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": "Started in a new chat, with a handover from this one.", "go": started["chat"]}


def spend_of(view: dict, status: dict, live_run: bool, on_plan: bool, est: dict | None = None) -> dict:
    """What the chat has cost, this run so far, and what the next message will likely cost (est: next_cost, for a
    Claude chat; else the last message's cost stands in)."""
    run = (status.get("run_cost") or 0) if live_run else 0
    credits = (view.get("total_cost") or 0) + (0 if on_plan else run)
    plan = (view.get("plan_cost") or 0) + (run if on_plan else 0)
    last = 0.0 if live_run else float(view.get("cost") or 0)  # the last finished run's cost
    nxt = 0.0 if live_run else (est["dollars"] if est else last)
    limit = WARN_PLAN if on_plan else WARN_CREDITS
    return {"billing": "plan" if on_plan else "credits", "credits": round(credits, 4), "plan": round(plan, 4),
            "run": round(run, 4), "next": round(nxt, 4), "last": round(last, 4), "limit": limit,
            **({"next_reread": est["reread"], "next_tokens": est["tokens"], "next_cold": est["cold"],
                "next_hour": est.get("ttl") == 3600}
               if est and not live_run else {}),
            "warn": bool((nxt >= limit) or (live_run and run >= limit)),
            "ctx_tokens": status.get("context_tokens") if live_run else None}


def icon_png(ai, name: str) -> bytes | None:
    """A project's app icon as a 256 px PNG (macOS Quick Look renders the SVG; kept in runs/icon-png by its
    drawing), else ai's own icon. For notifications, which can't show SVG (2026-11-18)."""
    import hashlib
    import subprocess
    import tempfile
    import icons
    folder = next((f for f in ai.projects() if ai.project_label(f) == name or f.name == name), None)
    svg = icons.icon_svg(folder) if folder else None
    if not svg:
        own = Path(__file__).resolve().parent / "web" / "icon-192.png"
        return own.read_bytes() if own.is_file() else None
    cache = ai.RUNS / "icon-png" / (hashlib.sha1(svg.encode()).hexdigest()[:16] + ".png")
    if cache.is_file():
        return cache.read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "icon.svg"
        src.write_text(svg)
        try:
            subprocess.run(["qlmanage", "-t", "-s", "256", "-o", tmp, str(src)], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return None
        out = Path(tmp) / "icon.svg.png"
        if not out.is_file():
            return None
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(out.read_bytes())
    return cache.read_bytes()


def _bar(view: dict) -> dict | None:
    """The chat's finish bar (finishbar.py): {"text"} or None."""
    try:
        import finishbar
        got = finishbar.bar_of(view.get("chat") or "") if view.get("kind") == "ai" else None
        return {"text": got["text"]} if got else None
    except Exception:  # noqa: BLE001
        return None


def _convo(ai, view: dict) -> list:
    """What he and the chat wrote (no steps): Claude's conversation file read directly (_said), else the transcript
    (ChatGPT and Gemini conversations)."""
    f = ai.chats.session_file(view.get("session")) if view.get("session") else None
    said = _said(ai, f) if f else []
    if not said and view.get("session"):
        try:
            items, _ = ai.chats.transcript(view["session"], 400)
            said = [(w, t) for w, t in items if w in ("you", "claude") and isinstance(t, str) and t.strip()]
        except Exception:  # noqa: BLE001
            said = []
    return said


def _catchup_extra(ai, view: dict) -> dict:
    """Catch me up's material besides the conversation (catchup.material): the ledger, the phone, the loose ends and
    the chat's state in words. Shared by Catch me up, the recap (recap.py) and Start fresh."""
    import ledger
    import openlist
    state = ai.state_of(view)
    state = {"running": "working on it now", "done": "finished its last run", "?": "idle"}.get(state, state)
    try:
        device = __import__("peers").device_note(ai.PHONE)
    except Exception:  # noqa: BLE001
        device = ""
    try:
        loose = [x["text"] for x in openlist.open_items(ai.RUNS, view["folder"])]
    except Exception:  # noqa: BLE001
        loose = []
    return {"ledger_note": ledger.note(view["chat"], view.get("task") or ""), "device": device, "loose": loose,
            "state": state}


def catch_up(ai, chat_id: str) -> tuple[int, dict]:
    """Five plain bullets on where a chat stands (catchup.py): its ledger, latest turns, phone and loose ends."""
    import catchup
    view = ai.find_view(chat_id)
    if not view:
        return 404, {"msg": "That chat is gone."}
    said = _convo(ai, view)
    if not said:
        return 200, {"text": "Nothing to catch up on yet: this chat has no conversation."}
    try:
        got = catchup.catch_up(ai.RUNS, {"id": chat_id, "name": ai.job_name(view), "project": Path(view["folder"]).name},
                               said, ai.NAME, **_catchup_extra(ai, view))
    except Exception as exc:  # noqa: BLE001
        return 500, {"msg": f"Couldn't ask Claude for it: {str(exc)[:160]}"}
    if not got["text"]:
        return 500, {"msg": "Claude gave no answer. Try again in a minute."}
    return 200, got


def recap_for(ai, chat_id: str, body: dict | None = None, now: float | None = None) -> tuple[int, dict]:
    """The page opened this chat, or came back to it (POST /api/chat/<id>/recap): {"due": False}, or the recap card's
    {"due": True, "away", "away_words", "ended", "text", "cached"} when it ran while he was away (recap.py). Either way
    he is looking at it now, so its looked time moves to now: seen once, the same turns never bring it back.
    This first ask answers at once (a kept recap, or "writing": True with no text); the page then asks again with
    {"write": true, "away", "ended"} for Haiku's sentence, which takes a few seconds (the card says it's writing)."""
    import recap
    body = body or {}
    view = ai.find_view(chat_id)
    if not view:
        return 404, {"msg": "That chat is gone."}
    now = now or time.time()
    if body.get("write"):  # the second ask: the card is up; write its sentence for the run he was away for
        try:
            away, ended = float(body.get("away") or 0), float(body.get("ended") or 0)
        except (TypeError, ValueError):
            return 400, {"msg": "That recap ask was garbled."}
        if view.get("kind") != "ai" or not ended or abs(float(view.get("ended") or 0) - ended) > 1 or away <= 0:
            return 200, {"due": False}  # it ran again since the card came up (or never did): no stale sentence
        said = _convo(ai, view)
        out = {"due": True}
    else:
        rec = ai.chats.load(ai.RUNS, chat_id) or {}
        last = recap.last_looked(ai.RUNS, {**rec, "id": chat_id, "seen": rec.get("seen", view.get("seen")),
                                           "created": rec.get("created", view.get("created"))})
        # the cheap checks first (most opens stop here); the conversation is read only for a chat that may be due
        got = recap.due(view, last, now, ai.CONFIG, 2, ai.state_of(view) == "running")
        said = _convo(ai, view) if got else []
        if got and sum(1 for w, _ in said if w == "you") < 2:  # a brand-new chat: one message of his
            got = None
        recap.note_looked(ai.RUNS, chat_id, now, force=True)
        if not got:
            return 200, {"due": False}
        away, ended = got["away"], got["ended"]
        out = {"due": True, "away": round(away), "away_words": recap.away_words(away), "ended": ended}
    try:
        w = recap.write(ai.RUNS, {"id": chat_id, "name": ai.job_name(view), "project": Path(view["folder"]).name}, said,
                        ai.NAME, away, ended, now=now, only_cached=not body.get("write"), **_catchup_extra(ai, view))
        out.update(text=w["text"], cached=w["cached"])
        if not w["text"]:
            if body.get("write"):
                out["msg"] = "Claude gave no recap this time: tap More for Catch me up."
            else:
                out["writing"] = True
    except Exception as exc:  # noqa: BLE001  (the card still says he was away; More still works)
        out.update(text="", msg=f"Couldn't write the recap: {str(exc)[:120]}")
    return 200, out


_HOST = {"at": 0.0, "ip": None}
_RUNNING = {"at": 0.0, "rows": []}


def running_payload(ai) -> dict:
    """What chats left running (running.py), with links on the Mac's Tailscale address (read once a minute)."""
    import previews
    import procs
    import remote
    import running
    if time.time() - _HOST["at"] > 60:
        _HOST.update(at=time.time(), ip=remote.tailscale_ip(ai.CONFIG))
    if time.time() - _RUNNING["at"] > 8:  # one read for every window polling it (ps, launchctl, lsof each time)
        st = ai.settings.load()
        _RUNNING.update(at=time.time(), rows=running.items(ai.RUNS, float(st.get("preview_hours") or previews.HOURS),
                                                            float(st.get("server_hours") or procs.KEEP_HOURS),
                                                            host=_HOST["ip"]))
    return {"items": _RUNNING["rows"], "now": time.time()}


def devices_payload(ai) -> dict:
    """Every device ai has seen, and for each online real one whether he touched it in the last 30 s (not an ai job)."""
    import concurrent.futures
    import devices
    import handsoff
    listed = devices.refresh(ai.RUNS, ai.PHONE)
    live = [d for d in listed if d["online"] and d["kind"] != "emulator"]

    def held(d):
        touched = handsoff.last_touch(d["serial"], timeout=4)
        if touched is None or time.time() - touched > handsoff.RECENT:
            return None
        return round(time.time() - touched) if handsoff.his_touch(touched, handsoff.windows(ai.RUNS, d["serial"])) else None
    if live:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for d, ago in zip(live, pool.map(held, live)):
                d["using"] = ago
    try:
        threading.Thread(target=devices.reconnect_dropped, args=(ai.RUNS,), daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
    return {"devices": listed, "at": time.time()}


def _proj_chip(ai, view: dict) -> dict | None:
    """The 📁 chip in the chat's header: its project's slug and how many things its sheet wants him to see."""
    try:
        import projectsheet
        folder = Path(view.get("folder") or "")
        if not folder.is_dir() or folder in (ai.not_sure(), ai.ask_folder()) or view.get("kind") != "ai":
            return None
        return {"slug": ai.slug(folder), "badge": projectsheet.badge(ai, folder)}
    except Exception:  # noqa: BLE001
        return None


def _loose_here(ai, view: dict) -> list[dict]:
    """The open loose ends this chat left that nothing is doing yet (openlist.from_chat), for the card under its answer."""
    try:
        import openlist
        if view.get("kind") != "ai" or view.get("test"):
            return []
        return [{"id": x["id"], "text": x["text"], "at": x.get("at") or 0,  # when it was left, and the last Still current?
                 **({"checked": x["checked"]} if isinstance(x.get("checked"), dict) else {})}
                for x in openlist.from_chat(ai.RUNS, view["folder"], view["chat"])][-20:]
    except Exception:  # noqa: BLE001
        return []


FINISHING = "Finishing…"


def job_line(status: dict, live_run: bool) -> str:
    """What the job says it's doing. Once it has said it is done (agent.Out.finished) and until the run is marked
    ended (about 3 s: its summary, the lists), "Finishing…": the line used to fall back to the conversation's latest
    step, so the run's own last step ("Install the release…") came back just before the answer landed."""
    what = (status or {}).get("what") or ""
    return what or (FINISHING if live_run and (status or {}).get("done") else "")


def end_line(view: dict, job: dict, state: str, live_run: bool, status: dict) -> str:
    """The chat page's line: job_line, and "Finishing…" too in the moment after the job's file says it ended while the
    chat's own record still says running (about 0.3 s, seen in the real run): the line said "Working" there."""
    said = job_line(status, live_run)
    if said or live_run or state != "running" or view.get("kind") != "ai":
        return said
    ended = (job or {}).get("ended") and (job or {}).get("status") != "running" and job.get("chat") == view.get("chat")
    return FINISHING if ended else ""


def now_line(live: dict, live_run: bool, job: dict) -> str:
    """The conversation's latest step, for the working line while the job hasn't said what it's doing. Never a step
    from before this job began: in a new run's first seconds (its message not in the conversation yet, no "Thinking…"
    written yet) the line showed the last run's final step, "Install the release on the Pixel", then changed to
    "Thinking…" (Rohit, 2026-12-09). A chat that isn't running keeps its last step (its cards read it)."""
    now = live.get("now") or ""
    at, began = live.get("now_at"), (job or {}).get("started")
    if live_run and now and at and began and at < began - 5:
        return ""
    return now


def chat_payload(ai, view: dict, turns: int, stamp: str | None) -> dict:
    """One chat: its header facts and its conversation. With `stamp` (from the last answer) only says
    "same" when nothing changed, so a page watching a chat can ask every couple of seconds for almost nothing."""
    ai.note_watched(view.get("chat"))  # he's in it: no idle compaction under him (ai.compact_idle)
    folder = ai.job_folder(view)  # the lane this chat's job runs in (several chats can work in one project)
    app = view["kind"] == "app"
    job = ai.read_job(folder) or {}
    # a background compaction (ai.compact_idle) isn't a run he sees: the chat shows its last answer, with a 🧠 pill
    live_run = bool(view.get("live") and ai.running(job) and not view.get("compacting"))
    sid = (_live_session(ai, folder, job) if live_run else None) or view.get("session")
    status = ai.job_status(folder) if live_run else {}
    state = ai.state_of(view)
    f = ai.chats.session_file(sid)
    try:
        st = f.stat() if f else None
    except OSError:
        st = None
    h = view.get("honesty") if view.get("kind") == "ai" and state != "running" else None
    # the mailbox's own changes count too (Claude's queue is in the session log, whose size is in the stamp already)
    box = ai.inbox_file(folder)
    import peers
    wait = peers.wait_file(ai.run_key(folder))  # another chat's messages it has and hasn't read yet
    mail = [(f.stat().st_mtime, f.stat().st_size) for f in (box, box.with_suffix(".taking"), wait) if live_run and f.exists()]
    left = peers.saved_file(view["chat"])  # saved for it while it waits
    mail += [(left.stat().st_mtime, left.stat().st_size)] if left.exists() else []
    loose_here = _loose_here(ai, view)
    now_stamp = "|".join(str(x) for x in (sid, st.st_mtime if st else 0, st.st_size if st else 0, state, bool(view.get("pinned")), bool(view.get("archived")), view.get("remind_at"), json.dumps(view.get("limit_wait"), sort_keys=True), view.get("answered_q"), ",".join(f"{r.get('id')}{'f' if r.get('fired') else ''}" for r in view.get("line_reminders") or [] if isinstance(r, dict)), ai.job_name(view),
                                          ",".join(f"{w.get('id')}{w.get('waits') or ''}{'f' if w.get('firing') or w.get('claimed') else ''}"
                                                   for w in view.get("wakeups") or [] if isinstance(w, dict)),
                                          (view.get("wake_note") or {}).get("at") if isinstance(view.get("wake_note"), dict) else "",
                                          bool(view.get("team")), (view.get("team_check") or {}).get("verdict"), view.get("speed"),
                                          # (its second opinion's: team.SECOND_ASK)
                                          str(((view.get("team_check") or {}).get("second") or {}).get("verdict") or "")
                                          if isinstance((view.get("team_check") or {}).get("second"), dict) else "",
                                          hashlib.sha1(json.dumps(mail).encode()).hexdigest()[:12],
                                          end_line(view, job, state, live_run, status), status.get("run_cost"), turns, json.dumps(status.get("stuck")),
                                          (status.get("ask") or {}).get("id") if isinstance(status.get("ask"), dict) else "-",
                                          status.get("wr_rev"),  # the war room: a pause, resume or hand-off the job applied
                                          len(h.get("flags") or []) if isinstance(h, dict) else "-",
                                          ",".join(x["id"] + str((x.get("checked") or {}).get("at") or "") for x in loose_here),  # handled or checked: redraws
                                          aside.stamp(ai.RUNS, view["chat"]) if view.get("kind") == "ai" else "-"))
    if stamp and stamp == now_stamp:
        return {"stamp": now_stamp, "same": True}
    live: dict = {}
    items, dropped = ai.chats.transcript(sid, turns, live=live, rich=True,
                                         running=view.get("status") == "running") if sid else ([], 0)
    for old in reversed(view.get("prior_sessions") or []):  # a conversation the servers rejected: still shown
        if old != sid and len(items) < turns:
            try:
                before, _ = ai.chats.transcript(old, turns - len(items), rich=True)
                items = before + items
            except Exception:  # noqa: BLE001
                pass
    # read downstream first (the conversation, then Claude's queue, then the mailbox): a message moving along while
    # these are read is then missing for one poll at worst, never shown twice (_join_waiting: nor while it is both
    # handed to Claude and still in the job's .taking copy)
    queued = _join_waiting(ai.chats.waiting(sid, job.get("started") or 0), _queued(ai, folder)) if live_run else []
    if not items and view.get("task"):  # before its record exists; a takeover's brief is its folded card here too
        items = ai.chats._team_items(view["task"], Path("")) if (ai.chats.TAKEOVER_RE.match(view["task"]) or
                                                                 ai.chats.CARRIED_RE.match(view["task"])) else []
        items = items or [("you", view["task"])]
    honesty = _honesty(view, state, items)
    teamcheck = _teamcheck(view, state, items)
    facts = ai.chats.session_facts(sid) if sid else {}
    model = (status.get("model") if live_run else None) or ai.chats.MODEL_NAMES.get(facts.get("model") or view.get("model"),
                                                                                    facts.get("model") or view.get("model") or "")
    effort = ((facts.get("effort") if app else view.get("effort"))
              if not (live_run and status.get("model")) else None)  # a running job's status names it already
    spend = None
    if app:
        est = ai.chats.estimate_cost(sid) if sid else None
        cost = f"≈ {ai.money(est)} at API prices" if est else ""
    else:
        on_plan = (job.get("billing") if live_run else view.get("billing")) == "plan"
        run = (status.get("run_cost") or 0) if live_run else 0
        credits = (view.get("total_cost") or 0) + (0 if on_plan else run)
        planned = (view.get("plan_cost") or 0) + (run if on_plan else 0)
        which = "ChatGPT plan" if view.get("engine") == "chatgpt" else "AI Pro plan" if view.get("engine") == "gemini" else "plan"
        cost = " · ".join(x for x in (f"{ai.money(credits)} on credits" if credits else "",
                                      f"≈ {ai.money(planned)} of {which} use" if planned else "") if x)
        spend = spend_of(view, status, live_run, on_plan, None if live_run else next_cost(ai, view))
        if view.get("engine") == "chatgpt":  # and how much of the plan's Codex allowance is used
            words = (status.get("chatgpt_plan") if live_run else "") or chatgpt_status().get("usage")
            cost = " · ".join(x for x in (cost, f"plan {words}" if words else "") if x)
        elif view.get("engine") == "gemini":  # and how much of his Google AI Pro plan's Gemini limits is used
            import agy_server
            words = (status.get("chatgpt_plan") if live_run else "") or agy_server.plan_words(agy_server.usage_now())
            cost = " · ".join(x for x in (cost, f"plan {words}" if words else "") if x)
    ctx = status.get("context_pct") if live_run else facts.get("context_pct")
    busy = None  # another chat working in the project no longer holds this one back (each job has its own lane)
    side = bool(view.get("live") and job.get("status") == "done" and ai.sessions.ahead_of_main(folder) > 0)
    started = (job.get("started") if live_run else
               (ai.chats.turn_started(sid) if app and state == "running" else None))
    # another chat's messages: waiting in the job under way, or saved for this chat until its next run
    peer_waiting = peers.waiting(ai.run_key(folder)) if live_run else \
        [{"from": m.get("from"), "project": m.get("from_project") if m.get("from_project") != Path(view["folder"]).name else None,
          "text": m.get("text"), "at": m.get("at"), "saved": True, **({"shared": True} if m.get("shared") else {})}
         for m in peers.saved(view["chat"])] if view.get("kind") == "ai" else []
    times = live.get("times") or []  # when each item was said, one per item (none when items stood in for the task)
    if view.get("kind") == "ai":
        items, times = _with_past_checks(ai.chats.load(ai.RUNS, view["chat"]) or {}, items, times, teamcheck)
    if view.get("kind") == "ai":  # 🛟 git safety net (safetynet.py): placed where it happened
        import safetynet
        for rec in safetynet.records(view["chat"]):
            card = ("safety", json.dumps({k: rec.get(k) for k in ("id", "command", "files", "more", "status", "restored")}))
            at = next((i for i, t in enumerate(times) if (t or 0) > (rec.get("at") or 0)), len(items))
            items.insert(at, card)
            if len(times) >= at:
                times.insert(at, rec.get("at"))
    if view.get("kind") == "ai":  # his side questions (aside.py): each where he asked it, as its own bubble
        items, times = aside.place(items, times, aside.records(ai.RUNS, view["chat"]), earlier_hidden=bool(dropped))
    if ai.is_ask(folder):  # Ask both: the lead's own first answer, folded like the teammate's
        items, times = fold_ask_solo(items, times, view.get("engine") or "claude")
    try:  # pictures its answers link to outside ai's folders (/tmp…): kept, so /shot can show them (images.keep_linked)
        ai.images.keep_linked("\n".join(t for _w, t in items if isinstance(t, str) and "](" in t),
                              [Path(ai.ROOT).expanduser()])
    except Exception:  # noqa: BLE001
        pass
    return {"stamp": now_stamp, "items": items, "times": times if len(times) == len(items) else [], "dropped": dropped,
            "queued": queued, "peer_waiting": peer_waiting, "peer_ids": peer_ids(ai, view, items, peer_waiting), "chat": {
        "id": view["chat"], "name": ai.job_name(view), "project": ai.project_label(folder), "slug": ai.slug(folder),
        "proj": _proj_chip(ai, view),
        "loose": loose_here,  # what it left for later: the card under its answer (Do it here / New chat)
        "loose_key": int(float(view.get("ended") or 0)) if loose_here else 0,  # its answer's: each answer's card starts shut
        "kind": view["kind"], "running": state == "running",
        # the loop breaker stopped it (loops.py): the header says so, not "done"
        "state": "" if state == "?" else "stopped by ai" if state == "done" and view.get("looped") else state,
        "steerable": live_run, "activity": end_line(view, job, state, live_run, status), "started": started,
        # its lead only waits for its give_task workers: a message is read at once (workers.Pool.lead_waiting)
        "waiting_workers": bool(live_run and status.get("waiting_workers")),
        # the war room's hand-off buttons: the models he ticked for this chat's workers (workers.WarRoom)
        "wr_targets": (status.get("wr_targets") or []) if live_run else [],
        # the chat clock beside the run's: when it began, and how long it has worked in all before this run
        **_chat_clock(ai, view),
        # when what it's doing now began, and its step number: the working line counts this step, not the whole job
        "since": status.get("since") if live_run else None, "step": status.get("step") if live_run else None,
        # what Claude is writing this moment, read from its reply as it streams ("Writing index.html · 1,240 lines so far")
        "stream": (status.get("stream") or "") if live_run else "",
        # agent.py's stuck watch: the step under way has shown no sign of work for minutes (None when it hasn't)
        "stuck": status.get("stuck") if live_run else None,
        # a step ai would refuse, waiting for his tap: Allow once, Always allow, Don't allow (allowask.py)
        "ask_allow": _allow_card(status) if live_run else None,
        "tasks": live.get("tasks") or [], "now": now_line(live, live_run, job),
        # Both review: the teammate's own review as it goes, under the lead's working line (ai.both_live)
        "mate_live": _mate_live(ai, folder, job) if live_run else None,
        # a card's review running beside his answer (ai.review_beside), shown whether or not a run works now
        "side_review": _side_review(ai, view),
        # his messages sent mid-run and whether each has its answer yet (no question left behind)
        "questions": _questions(view, live, status if live_run else None),
        "model": " · ".join(x for x in (model, effort) if x), "cost": cost, "spend": spend,
        "bar": _bar(view),  # his "don't come back until…" (finishbar.py)
        "model_id": (facts.get("model") if app else view.get("model")) or "",
        "effort_id": ((facts.get("effort") if app else view.get("effort")) or "") if
                     ((facts.get("effort") if app else view.get("effort")) or "") in ai.ALL_EFFORTS else "",
        "engine": "claude" if app else (view.get("engine") or "claude"),
        # an aside's quick model on this chat's engine (aside.py), first in the strip's picker
        "aside_model": "" if app else aside.quick_model(view.get("engine") or "claude", ai.models(), view.get("model")),
        "ctx": round(ctx) if isinstance(ctx, (int, float)) else None,
        # how big the conversation is, and from what size the page offers Start fresh (start_fresh; 0: never)
        "tokens": int(facts.get("tokens") or 0) if not live_run else int(status.get("tokens") or facts.get("tokens") or 0),
        "fresh_ok": not app and not ai.is_ask(folder),  # the ⋯ menu's Start fresh (an app or Ask both chat can't)
        "fresh_at": 0 if app or ai.is_ask(folder) else int(ai.CONFIG.get("fresh_hint_tokens", 300000) or 0),
        "report": bool(view.get("report") and view.get("live")), "side": side, "busy": busy,
        "why": (view.get("why") or "") if state in ("stopped unexpectedly", "crashed") or view.get("gave_up") or view.get("looped") else "",
        # the teammate's own take never reached the lead or the review, and why (ai.take_lost): never silent
        "take_missing": (view.get("take_missing") or "") if state not in ("running", "?") and view.get("team") else "",
        "honesty": honesty, "workers_total": _workers_total(ai, view, state), "pinned": bool(view.get("pinned")), "archived": bool(view.get("archived")),
        # Ask both: which joint answers he pinned (their keys), so each card shows Pinned
        "decisions": [d.get("key") for d in (ai.chats.load(ai.RUNS, view["chat"]) or {}).get("decisions") or []
                      if isinstance(d, dict)] if not app else [],
        # Move to ai cloud (cloudmove.py): offered where the cloud box is set up (the Mac), and where it went
        "can_move": not app and bool(cloudbox.settings(ai.CONFIG)) and cloudmove.box_folder(Path(view["folder"])) is not None,
        "moved": (ai.chats.load(ai.RUNS, view["chat"]) or {}).get("moved") if not app else None,
        "moved_back": (ai.chats.load(ai.RUNS, view["chat"]) or {}).get("moved_back") if not app else None,  # (on the box)
        "team": bool(view.get("team")), "teamcheck": teamcheck, "speed": view.get("speed") or "normal",
        # Claude Code's fast mode as the job found it: "on", or off with why (usage credits, the model...)
        "copy": job.get("workdir") if live_run else None,  # this run works in a separate copy (copies.py)
        "compacting": bool(view.get("compacting")),  # tidying its memory while idle: a message waits a moment for it
        "fast_state": status.get("fast") if live_run else None, "fast_reason": FAST_WHY.get(status.get("fast_reason"), status.get("fast_reason")) if live_run else None,
        "planning": bool((ai.chats.load(ai.RUNS, view["chat"]) or {}).get("plan_state")) if not app else False,
        # the teammate picker: the other engine's model and effort for this chat (team.partner_choice)
        "mate": None if app else _mate(ai, view["chat"], mate_of_view(ai, view), view.get("engine") or "claude"),
        # what ChatGPT as teammate has used of his ChatGPT week in this chat (team.note_use), for the chip by the picker
        "mate_use": _mate_use(ai, view) if not app else None,
        "helpers": None if app else _helpers(ai, view["chat"]),  # (any engine leads: workers.py)
        "remind": _remind(ai, view), "line_reminders": _line_reminders(ai, view),
        # a plan limit stopped it: when it carries on by itself, or why it won't (limitwait.py)
        "limit_wait": _limit_wait(view, state) if not app else None,
        # its own wake-ups (the agent's wake_me, wakeups.py): to see and cancel; and why ai stopped or dropped one
        "wakeups": _wakeups(view) if not app else [], "wake_note": _wake_note(view) if not app else None,
        # the question a finished run ended on, waiting for him (the card stays live even if a message he sent while
        # it was asking landed after the card in the conversation)
        "asking": ((view.get("asked") or {}).get("question") or "") if state not in ("running", "?") else "",
        "asked_answered": ai.question_answered(view),
        # Plan together's card, handed to the teammate to build in a new chat (handoff): which chat
        "handed": _handed(ai, view),  # answered while it was still busy: the card takes no more taps
        # what the next message runs on (a running job: what it runs on now)
        "billing": (job.get("billing") if live_run else None) or view.get("billing") or "credits"}}


# ---------- sending ----------

def _save_pictures(ai, pictures: list) -> list[str]:
    """Pictures pasted in the page (data: URLs) saved where ai keeps pasted pictures, shrunk to send; their markers."""
    markers = []
    for n, data in enumerate(pictures or []):
        m = re.match(r"data:(image/[a-z+]+);base64,(.*)", str(data), re.S)
        if not m or m.group(1) not in KINDS:
            continue
        raw = base64.b64decode(m.group(2))
        if len(raw) > PICTURE_BYTES:
            continue
        ai.images.PASTED.mkdir(parents=True, exist_ok=True)
        out = ai.images.PASTED / f"{time.strftime('%Y%m%d-%H%M%S')}-web{n}{KINDS[m.group(1)]}"
        out.write_bytes(raw)
        markers.append(ai.images.travel_marker(ai.images.shrink(out)))
    return markers


def _attached(ai, body: dict) -> list[str]:
    """Markers for everything attached in the page: pictures (sent inline) and videos (uploaded first, /api/upload)."""
    videos = [f"[video: {v}]" for v in (body.get("videos") or [])[:10]
              if isinstance(v, str) and ai.images.video_path(v)]
    return _save_pictures(ai, body.get("pictures")) + videos


def _new_video(images, suffix: str) -> Path:
    """A new file in ai's videos folder that no other video has: made here, empty, so the name is taken at once. The
    name was the time to the millisecond alone, and two recordings added together ("Add both") in the same
    millisecond got one path, which held only the second (ChatGPT's review, 2026-11-29). Now a few random letters
    follow, and a name that exists is never reused."""
    import uuid
    images.VIDEOS.mkdir(parents=True, exist_ok=True)
    while True:
        out = images.VIDEOS / (f"{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"
                               f"-{uuid.uuid4().hex[:6]}{suffix}")
        try:
            with open(out, "xb"):
                return out
        except FileExistsError:
            continue


def save_video(ai, kind: str, length: int, read) -> tuple[int, dict]:
    """A video from the page's + button, streamed to disk; its name for the message that sends it."""
    images = ai.images
    suffix = images.VIDEO_KINDS.get(kind)
    if not suffix:
        return 415, {"msg": "That isn't a video I can read (MP4, MOV, WebM, MKV)."}
    if not 0 < length <= images.VIDEO_BYTES:
        return 413, {"msg": "That video is empty or over 1 GB."}
    images.VIDEOS.mkdir(parents=True, exist_ok=True)
    images.clear_old_videos()
    out = _new_video(images, suffix)
    left = length
    try:
        with open(out, "wb") as f:
            while left:
                chunk = read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
    except OSError as exc:
        out.unlink(missing_ok=True)
        return 500, {"msg": f"Couldn't save that video on the Mac ({exc.strerror or exc})."}
    if left:
        out.unlink(missing_ok=True)
        return 400, {"msg": "The video didn't arrive in full. Try again."}
    info = images.video_info(out)
    if not info:
        out.unlink(missing_ok=True)
        return 415, {"msg": "The Mac couldn't read that video."}
    return 200, {"video": str(out.relative_to(images.PASTED)), "seconds": round(info["seconds"], 1),
                 "width": info["width"], "height": info["height"]}


def _phoneshot_device(ai, ip: str) -> str | None:
    """The phone the request came from: online, and a phone (not the watch relay at the same address)."""
    import devices
    import phoneshots
    attached = devices.connected()
    at_ip = [s for s in attached if re.fullmatch(re.escape(ip) + r":\d+", s)] if ip else []
    if not at_ip:
        return None
    known = devices.known(ai.RUNS)
    if any(s not in known for s in at_ip if attached[s].get("state") == "device"):
        devices.refresh(ai.RUNS, ai.PHONE, attached=attached)  # a device never seen: asked what it is, once
        known = devices.known(ai.RUNS)
    return phoneshots.device_for(ip, attached, {s: (known.get(s) or {}).get("kind") for s in at_ip})


SHRINK_OVER = 10_000_000  # a screenshot bigger than this is made smaller on the Mac before the page gets it: Send
# refuses a picture over PICTURE_BYTES without a word (a long scrolling screenshot showed attached, then was dropped)


def phoneshot_offer(ai, ip: str) -> dict:
    """The reply box asks on a phone: a screenshot or screen recording made on that phone in the last few minutes
    (phoneshots.py). {} when there is none, or the page isn't on a phone ai reaches."""
    import phoneshots
    phoneshots.tidy(ai.images.PASTED)
    serial = _phoneshot_device(ai, ip)
    return phoneshots.offer(phoneshots.fresh(serial)) if serial else {}


def phoneshot_thumb(ai, ip: str, key: str) -> tuple[int, bytes, str]:
    """The chip's small picture (a screenshot only). The screenshot is read once to make it; only the small picture
    is kept on the Mac."""
    import phoneshots
    serial = _phoneshot_device(ai, ip)
    shot = phoneshots.find(serial, key) if serial else None
    if not shot or shot["kind"] != "picture":
        return 404, b"Not there.", "text/plain"
    small = phoneshots.thumb_of(ai.images.PASTED, serial, shot, lambda p: ai.images.thumbnail(p, 160))
    return (200, small, "image/png") if small else (404, b"Not there.", "text/plain")


def phoneshot_take(ai, ip: str, key: str) -> tuple[int, dict]:
    """His tap on the chip: the file comes off the phone onto the Mac. A picture's path (the page attaches it as any
    picture); a video lands in ai's videos folder like one from the + button. "gone": the file isn't on the phone any
    more, so the chip goes for good; any other failure may be tried again."""
    import phoneshots
    images = ai.images
    again = "ai can't reach this phone right now. Tap the chip to try again."
    serial = _phoneshot_device(ai, ip)
    if not serial:
        return 503, {"msg": again}
    state, shot = phoneshots.look(serial, key)
    if state == "away":
        return 503, {"msg": again}
    if not shot:
        return 404, {"gone": True, "msg": "That file isn't on the phone any more, or is too old."}
    if shot["kind"] == "picture":
        copy = phoneshots.copy_of(images.PASTED, serial, shot)
        if copy and not phoneshots.is_picture(copy):  # not a picture's bytes: read off the phone once more
            copy.unlink(missing_ok=True)
            copy = phoneshots.copy_of(images.PASTED, serial, shot)
            if copy and not phoneshots.is_picture(copy):  # the same again: the file on the phone is the damaged one
                copy.unlink(missing_ok=True)
                return 415, {"gone": True, "msg": "That screenshot is damaged on the phone, so it wasn't added."}
        if not copy:
            return 502, {"msg": "Couldn't copy the screenshot off the phone. Tap the chip to try again."}
        kind = shot["type"]
        if copy.stat().st_size > SHRINK_OVER:
            copy = images.shrink(copy)
            kind = "image/jpeg" if copy.suffix == ".jpg" else "image/png"
            if copy.stat().st_size > PICTURE_BYTES:
                return 413, {"gone": True, "msg": "That screenshot is too big to send, even made smaller."}
        return 200, {"picture": str(copy), "type": kind, "name": shot["name"]}
    suffix = images.VIDEO_KINDS.get(shot["type"])
    if not suffix:
        return 415, {"gone": True, "msg": "That isn't a video I can read (MP4, MOV, WebM, MKV)."}
    images.VIDEOS.mkdir(parents=True, exist_ok=True)
    images.clear_old_videos()
    out = _new_video(images, suffix)
    if not phoneshots.pull(serial, shot, out):
        out.unlink(missing_ok=True)  # the empty file that held its name
        return 502, {"msg": "Couldn't copy the recording off the phone. Tap the chip to try again."}
    info = images.video_info(out)
    if not info:
        out.unlink(missing_ok=True)
        return 415, {"gone": True, "msg": "The Mac couldn't read that recording."}
    return 200, {"video": str(out.relative_to(images.PASTED)), "path": str(out), "seconds": round(info["seconds"], 1),
                 "width": info["width"], "height": info["height"]}


def _effort(ai, body: dict, fallback):
    """The effort chosen in the page: one of ai's, or "default" (the model's own), else what the chat had."""
    if "effort" not in body:
        return fallback
    e = str(body.get("effort") or "")
    return e if e in ai.ALL_EFFORTS else None


def _with_pictures(text: str, markers: list[str]) -> str:
    return (text + ("\n" if text else "") + " ".join(markers)).strip() if markers else text


def send(ai, view: dict, body: dict) -> tuple[int, dict]:
    """A message from the page: steer or stop the job running in this chat, or carry the chat on. Once it's sent, the
    chat's phone notification goes away (remote.clear_push): every answer, from the page, a push button or the watch,
    comes through here. "/btw ..." is a side question (aside.py) from any of them: never a steer or a new turn, and it
    leaves the notification, a parked chat and a reminder as they were."""
    if (body.get("mode") or "auto") != "stop" and aside.question(body.get("text")) is not None:
        return ask_aside(ai, view, body)
    code, reply = _send(ai, view, body)
    if (body.get("mode") or "auto") != "stop":
        answered(ai, view, code, tapped=bool(body.get("_tapped")))
    if code == 200:  # his message, a card's answer or his Stop: a chat parked while he was away is his again
        unpark(ai, view)
    return code, reply


def limit_wait_action(ai, view: dict | None, action: str) -> tuple[int, dict]:
    """The plan-limit note's buttons (limitwait.py): "now" starts the chat at once (the limit may still be in force),
    "cancel" (Don't, or OK under a note that it stopped waiting) drops the wait. Every way Carry on now can't start it
    says so in its answer (the second xhigh review 2026-11-24: a chat switched to credits got "Carrying on now" and
    nothing; a process that didn't start said "It's already carrying on")."""
    import limitwait
    if not view or view.get("kind") != "ai":
        return 404, {"msg": "That chat is gone."}
    rec = ai.chats.load(ai.RUNS, view["chat"]) or {}
    w = rec.get("limit_wait")
    if action == "cancel":
        limitwait.cancel(ai.RUNS, view["chat"])
        ai._views_changed()
        return 200, {"msg": "It won't carry on by itself." if (w or {}).get("state") == "waiting" else "OK.", "limit_wait": None}
    if action == "hand":  # "Hand to Claude" (limitwait.hand_to): the teammate's engine carries it on in a new chat
        if not isinstance(w, dict) or not w.get("hand_to"):
            return 409, {"msg": "There's no teammate with room to hand this to."}
        if ai.state_of(view) == "running":
            return 409, {"msg": "It's already working."}
        code, reply = limit_takeover(ai, view, w, auto=False)
        ai._views_changed()
        return code, {**reply, **({"limit_wait": None} if code == 200 else {})}
    if action != "now":
        return 400, {"msg": "Carry on now or Don't?"}
    if not isinstance(w, dict) or w.get("state") != "waiting":
        return 409, {"msg": "It isn't waiting for a limit any more."}
    if ai.state_of(view) == "running":
        return 409, {"msg": "It's already working."}
    if (w.get("engine") or "claude") == "claude" and ai.chat_billing(rec) != "plan":
        # the wait was for the plan: it never starts on credits by itself (ai.carry_on_after_reset drops it too)
        limitwait.cancel(ai.RUNS, view["chat"])
        ai._views_changed()
        return 409, {"msg": "This chat runs on your API credits now, so it no longer waits for the plan's reset. Send a "
                            "message to carry it on on credits, or switch it back to the plan first."}
    import phonequeue
    import remote
    if limitwait.tick_scope(phonequeue.should_tick(remote.PORT, remote.REAL_PORT)) != "all" and not rec.get("test"):
        # a loopback or worktree copy of ai would carry his chat on with its own unmerged code (the reviews 2026-11-24)
        return 409, {"msg": "This is a test copy of ai: carry it on from ai's own page."}
    how = limitwait.tap_how(w)  # after the reset (a retry pending): it has reset, and that reset counts
    said = limitwait.spawn(ai, Path(ai.__file__).resolve().parent, rec, how)
    if said == "taken":
        return 409, {"msg": "It's already carrying on."}
    if said != "started":  # its process didn't start: back to waiting (start_failed), and said
        now_w = (ai.chats.load(ai.RUNS, view["chat"]) or {}).get("limit_wait") or {}
        why = str(now_w.get("refused") or "").rstrip(". ")
        then = ("It still carries on at the reset." if now_w.get("refused_how") == "now" else
                "ai tries again in 2 minutes." if now_w.get("state") == "waiting" else "It won't carry on by itself.")
        ai._views_changed()
        return 500, {"msg": f"Carry on now couldn't start it{': ' + why if why else ''}. {then}"}
    ai._views_changed()
    return 200, {"msg": "Carrying on now." if how == "reset" else
                 "Carrying on now. If the limit is still in force it waits for the reset again.", "limit_wait": None}


def drop_limit_wait(ai, view: dict, steer: bool = False) -> None:
    """He handed the chat on (a takeover, Plan together's build): its wait for a plan limit's reset goes, or the chat he
    moved on from would carry on by itself at the reset beside the new one (the xhigh review 2026-11-24). steer (his
    message, a card's answer, his Stop: unpark): kept while a job of the chat runs, whose own ending sets or clears it
    (limitwait.after_job), so a message that only steers a woken job doesn't start the two-reset count over (the
    medium review 2026-11-24)."""
    try:
        import limitwait
        chat = (view or {}).get("chat") or ""
        if steer and chat and (view or {}).get("folder") and ai.running_lane_of_chat(Path(view["folder"]), chat) is not None:
            return
        limitwait.cancel(ai.RUNS, chat)
    except Exception as exc:  # noqa: BLE001
        print(f"dropping the chat's limit wait failed: {exc}", file=sys.stderr)


def ask_aside(ai, view: dict, body: dict) -> tuple[int, dict]:
    """A side question (the page's /btw or Ask aside, POST /api/chat/<id>/aside, or a /btw sent any other way)."""
    pictures = bool(body.get("pictures") or body.get("videos"))
    code, reply = aside.ask(ai, view, str(body.get("text") or ""), body.get("aside_model") or None, pictures=pictures,
                            confirm=bool(body.get("confirm_cost")))
    if code == 200:
        ai._VIEWS["at"] = 0.0
    return code, reply


def unpark(ai, view: dict) -> None:
    """He took a parked chat in hand (messaged it, answered its card, stopped or archived it): ai won't start it again
    by itself when he's back (phonequeue.py)."""
    try:
        import phonequeue
        phonequeue.unpark(ai.RUNS, (view or {}).get("chat") or "")
        if ai.state_of(view or {}) != "running":  # nor when the device it wanted is free (a message to a running chat
            phonequeue.want_drop(ai.RUNS, (view or {}).get("chat") or "")  # whose step waits for the phone keeps it)
    except Exception as exc:  # noqa: BLE001
        print(f"unparking the chat failed: {exc}", file=sys.stderr)
    drop_limit_wait(ai, view, steer=True)  # nor when a plan limit resets (limitwait.py): he has it in hand


def answered(ai, view: dict, code: int, tapped: bool = False) -> None:
    """He acted on this chat (a message, a card's answer, Plan together's build, a takeover, an edited message): its
    phone notification goes away (remote.clear_push). tapped: from the notification's own button, already closed."""
    if code != 200 or not (view or {}).get("chat"):
        return
    try:
        import remote
        remote.clear_push(ai, view["chat"], tapped=tapped)
    except Exception as exc:  # noqa: BLE001
        print(f"clearing the phone notification failed: {exc}", file=sys.stderr)


def _send(ai, view: dict, body: dict) -> tuple[int, dict]:
    mode = body.get("mode") or "auto"
    text = (body.get("text") or "").strip()
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    live_run = bool(view.get("live") and ai.running(job))
    if mode == "stop":
        if not live_run:
            if view.get("kind") == "ai" and ai.stop_beside(view.get("chat")):  # only the review beside his answer
                return 200, {"msg": "Stopped the teammate's review."}
            return 200, {"msg": "Nothing is running in this chat."}
        ai.stop(folder)
        if view.get("kind") == "ai":  # he stopped it: its own wake-ups never start it again (wakeups.py)
            import wakeups
            if wakeups.stopped(ai.RUNS, view["chat"]):
                ai._views_changed()
        return 200, {"msg": "Stopped."}
    rec = ai.chats.load(ai.RUNS, view["chat"]) or {} if view.get("kind") == "ai" else {}
    if rec.get("moved"):  # Move to ai cloud: the chat lives there now; two copies would drift apart (cloudmove.py)
        return 409, {"msg": "This chat is on ai cloud now. Bring it back to this Mac to carry it on here (its ⋯ menu), "
                            "or carry it on on ai cloud."}
    if rec.get("moved_back"):
        return 409, {"msg": "This chat went back to the Mac: carry it on there."}
    other_model = body.get("model") and view.get("model") and body.get("model") != view.get("model")
    to = (_limit_redirect(ai, view, rec) if view.get("kind") == "ai" and not body.get("new_chat") and not live_run
          and not other_model else None)  # (running, or another model picked: it's his to carry on here, the xhigh review)
    if to:  # its lead is still at its plan limit, and the teammate carries the work on in its own chat: it goes there
        import team
        code, said = _send(ai, to, {k: v for k, v in body.items() if k not in ("model", "effort", "plan", "both")})
        # (the page sends the old chat's model: the teammate's chat runs on its own engine, the xhigh review)
        if code == 200:
            said = {**said, "go": to["chat"],
                    "msg": f"Sent to «{ai.job_name(to)}»: {team.NAMES.get(view.get('engine') or 'claude', 'the lead')} "
                           f"is at its plan limit, and {team.NAMES.get(rec['handed'].get('engine'), 'the teammate')} "
                           "carries this work on there."}
        return code, said
    text = _with_pictures(text, _attached(ai, body))
    if not text:
        return 400, {"msg": "Type something first."}
    if body.get("typed") and not body.get("_tapped") and view.get("kind") == "ai" and rec.get("review_chain"):
        ai.chats.update(ai.RUNS, view["chat"], review_chain=0)  # he typed: the reviews may run again (ai.CHAIN_MAX)
    if body.get("new_chat") and view.get("kind") == "ai":  # the Pricey warning's New chat (fresh_chat)
        return fresh_chat(ai, view, text, body)
    if view.get("remind_at"):  # carried on: nothing left to remind him of
        ai.set_reminder(view, None)
    if view.get("kind") == "ai":  # a message from him: its own wake-ups count from none in a row again (wakeups.py)
        import wakeups
        wakeups.his_message(ai.RUNS, view["chat"])
    if live_run and view.get("compacting"):  # it starts as soon as the compaction ends (ai.run_job: leftover_messages)
        ai.say(folder, text, quiet=True)
        return 200, {"msg": "Sent: this chat is compacting its memory, so your message starts as soon as that ends."}
    if live_run:
        ai.say(folder, text, quiet=True, urgent=(mode == "urgent"))
        if (job.get("asked") or {}).get("question") and view.get("kind") == "ai" and job.get("chat") == view["chat"]:
            ai.chats.update(ai.RUNS, view["chat"], answered_q=ai.answered_mark(job))  # its card is answered now
            ai._views_changed()
        return 200, {"msg": "Sent as urgent: it stops its current step and reads it now." if mode == "urgent"
                     else "Sent: it reads it after its current step."}
    opts = {"model": body.get("model") or view.get("model") or ai.DEFAULTS["model"],
            "effort": _effort(ai, body, view.get("effort") if view.get("model") else ai.DEFAULTS["effort"]),
            "budget": ai.DEFAULTS["budget"], "mode": ai.DEFAULTS["mode"]}
    if opts["model"] not in ai.models():
        opts["model"] = ai.DEFAULTS["model"]
    if view["kind"] == "app":
        tokens, dollars = ai.chats.copy_cost(view["session"], opts["model"])
        if ai.app_billing(view["session"]) == "credits" and dollars >= ai.chats.COPY_WARN_DOLLARS \
                and not body.get("confirm_cost"):  # on credits the page asks first (on the plan it costs no credits)
            return 409, {"msg": f"This copies a {tokens // 1000}k-token Claude app chat: about "
                                f"{ai.money(dollars)} on your API credits for the first message.",
                         "confirm": {"tokens": tokens, "dollars": round(dollars, 2)}}
        started = ai.start(folder, text, False, opts, foreground=False, fork_from=view["session"])
    else:
        on_plan = view.get("billing") == "plan"
        warned = None if body.get("confirm_cost") else pricey(ai, view, on_plan, text)
        if warned:  # ask first
            return 409, warned
        started = ai.start(folder, text, True, opts, foreground=False, chat=view["chat"], plan=bool(body.get("plan")),
                           both="review" if body.get("both") else "")  # 🔍 Both review
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": "Started.", "go": started["chat"]}


def open_question(ai, view: dict) -> dict | None:
    """The question card the chat ended on, while nothing has been said after it; else None."""
    items, _ = ai.chats.transcript(view.get("session"), 60)
    last = max((i for i, (who, _t) in enumerate(items) if who == "ask"), default=None)
    if last is None or any(who == "you" for who, _t in items[last + 1:]):
        return None
    try:
        card = json.loads(items[last][1])
    except ValueError:
        card = {}
    return card if isinstance(card, dict) else {}


def _same_words(a: str, b: str) -> bool:
    a, b = " ".join((a or "").split()), " ".join((b or "").split())
    return bool(a) and bool(b) and (a == b or a.startswith(b) or b.startswith(a))


def edit_latest(ai, view: dict, body: dict) -> tuple[int, dict]:
    """Your latest message, corrected (Rohit, 2026-11-02: "pressed enter too soon"; as Claude Code's edit).
    A message that began a turn: the job is stopped, the files go back to how they were before it (only when no other
    chat in the project has run since), and the chat carries on from just before it with the corrected one, so
    Claude never sees the first. One sent while Claude worked and already handed to it can't be taken back: the
    correction follows it, with a note to go by it instead."""
    if view["kind"] != "ai":
        return 400, {"msg": "Only chats run in ai can be edited."}
    text = _with_pictures((body.get("text") or "").strip(), _attached(ai, body))
    if not text:
        return 400, {"msg": "Type the corrected message first."}
    if (ai.chats.load(ai.RUNS, view["chat"]) or {}).get("review_chain"):
        ai.chats.update(ai.RUNS, view["chat"], review_chain=0)  # a corrected message is typed too (ai.CHAIN_MAX)
    original = body.get("original") or ""
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    live_run = bool(view.get("live") and ai.running(job) and job.get("chat") == view["chat"])
    if live_run:  # still in its inbox: not handed to Claude yet, so it is simply replaced
        box = ai.inbox_file(folder)
        try:
            lines = box.read_text().splitlines()
        except OSError:
            lines = []
        if lines and _same_words(lines[-1].removeprefix("!urgent ").replace("\x1f", " "), original):
            urgent = lines[-1].startswith("!urgent ")
            lines[-1] = ("!urgent " if urgent else "") + "\x1f".join(" ".join(x.split()) for x in text.splitlines())
            box.write_text("\n".join(lines) + "\n")
            return 200, {"msg": "Changed before Claude read it."}
    sid = (_live_session(ai, folder, job) if live_run else None) or view.get("session")
    last = ai.chats.latest_message(sid)
    if not last or not _same_words(last["text"], original):
        return 409, {"msg": "That isn't your latest message any more, so it can't be edited. Send a new one instead."}
    opts = dict(ai.DEFAULTS)
    if body.get("model") in ai.models():
        opts["model"] = body["model"]
    elif job.get("model"):
        opts["model"] = job["model"]
    opts["effort"] = _effort(ai, body, job.get("effort") or opts["effort"])
    if job.get("mode"):
        opts["mode"] = job["mode"]
    if last["kind"] == "mid":  # already with Claude: the correction follows it
        note = f"(Correction from {ai.NAME}: ignore the message I just sent; this is what I meant:)\n{text}"
        if live_run:
            ai.say(folder, note, quiet=True)
            return 200, {"msg": "Claude already had your message, so the correction goes after it: it's told to go by this one."}
        ai.start(folder, note, True, opts, foreground=False, chat=view["chat"])
        ai._VIEWS["at"] = 0.0
        return 200, {"msg": "Sent as a correction of your last message."}
    if live_run:
        ai.stop(folder, his=False)  # ai's stop for his edit: the chat carries on, its own wake-ups stay
    job = ai.read_job(folder) or job
    restored, why_not = 0, ""
    others = [j for lane in ai.lanes(folder) for j in [ai.read_job(lane)] if j and j.get("chat") != view["chat"]
              and (j.get("started") or 0) > (job.get("started") or 0)]
    if job.get("chat") != view["chat"] or not _same_words(job.get("task") or "", last["text"]):
        why_not = "files left as they are (Claude's work on it ran in an earlier job)"
    elif not job.get("snapshot"):
        why_not = "files left as they are (no snapshot: not a git project)"
    elif others:
        why_not = "files left as they are (another chat has worked in this project since)"
    else:
        try:
            done = ai.undo.restore(folder, job["snapshot"])
            restored = len(done["restored"]) + len(done["removed"])
        except Exception as exc:
            why_not = f"files left as they are ({exc})"
    rewind = {"session": sid, "at": last.get("parent")}
    if not last.get("parent"):  # it was the chat's first message: a fresh conversation, and the chat's first message is this
        ai.chats.update(ai.RUNS, view["chat"], task=text)
    ai.start(folder, text, True, opts, foreground=False, chat=view["chat"], rewind=rewind,
             billing=view.get("billing") if view.get("billing") in ai.BILLINGS else None)
    ai._VIEWS["at"] = 0.0
    files = (f"{restored} file{'' if restored == 1 else 's'} put back" if restored else
             why_not or "no files had changed")
    return 200, {"msg": f"Edited: Claude starts again from your corrected message ({files})."}


def live_switch(ai, view: dict, body: dict) -> tuple[int, dict]:
    """The Model or Effort picker changed while this chat works. The model reaches the running job at once; the
    effort after its current step, when ai carries the chat on at it (agent.py, ai.carry_on_at_effort). Written to
    runs/<lane>.control, which the job reads every half second."""
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    if not (view.get("live") and ai.running(job) and job.get("chat") == view["chat"]):
        return 200, {"msg": "It isn't working now: that applies to your next message.", "live": False}
    control = ai.log_file(folder).with_suffix(".control")
    try:
        want = json.loads(control.read_text())
    except (OSError, ValueError):
        want = {}
    msg = []
    chatgpt = ai.chats.runs_on_codex_runner(ai.chats.engine_of(job.get("model")))  # ChatGPT or Gemini: at its next turn
    if body.get("model") in ai.models() and ai.chats.engine_of(body["model"]) != ai.chats.engine_of(job.get("model")):
        return 400, {"msg": "A chat stays on the engine it started on: pick one of its own models.", "live": True}
    if body.get("model") in ai.models():
        old = job.get("model")
        want["model"] = body["model"]
        job["model"] = body["model"]  # the header says it at once
        msg.append(f"{ai.chats.MODEL_NAMES.get(body['model'], body['model'])} from its next "
                   + ("turn" if chatgpt else "step"))
        rec = ai.chats.recommended_effort(body["model"])
        running = want.get("effort") if "effort" in want else ai.chats.recommended_effort(old)
        if not job.get("effort") and "effort" not in body and rec and (rec != running or "effort" in want):
            # on Recommended effort the new model's own level comes with it (2026-11-14: it kept the old model's
            # until his next message). job["effort"] stays None: the chat is still on Recommended.
            want["effort"] = rec
            if rec != running:
                msg.append(f"its recommended {rec} effort from its next turn" if chatgpt else
                           f"its recommended {rec} effort after its current step: it carries on in this chat, nothing lost")
    if "effort" in body:
        effort = _effort(ai, body, job.get("effort")) or ""
        if effort != (job.get("effort") or ""):
            want["effort"] = effort
            if chatgpt:  # it takes it at its next turn, and the chat's next message keeps it, even if the job ends
                job["effort"] = effort or None  # this turn (a Claude job carries on at it: ai.carry_on_at_effort)
            msg.append(f"{effort or 'recommended'} effort from its next turn" if chatgpt else
                       f"{effort or 'recommended'} effort after its current step: it carries on in this chat, nothing lost")
    if not msg:
        return 200, {"msg": "No change.", "live": True}
    control.write_text(json.dumps(want))
    ai.write_job(folder, job)
    return 200, {"msg": "Switching: " + "; ".join(msg) + ".", "live": True}


def make_peer_urgent(ai, view: dict) -> tuple[int, dict]:
    """⚡ Make urgent on a waiting message from another chat (peers.py): the job stops its current step and reads it
    now. Rohit, 2026-11-08."""
    import peers
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    if not (view.get("live") and ai.running(job) and job.get("chat") == view["chat"]):
        return 409, {"msg": "It isn't working now, so there's no step to stop."}
    if not peers.waiting(ai.run_key(folder)):
        return 409, {"msg": "It has already read it."}
    with open(ai.inbox_file(folder), "a") as f:  # appended, never rewritten: the job may be taking the inbox now
        f.write(peers.URGENT_LINE + "\n")
    return 200, {"msg": "Urgent: it stops its current step and reads the other chat's message now."}


def make_urgent(ai, view: dict, body: dict) -> tuple[int, dict]:
    """"Make urgent" on a message the working job has but hasn't answered: it stops its current step and reads that
    message now, as if it had been sent urgent (agent.take_bumps). Rohit, 2026-11-07."""
    text = " ".join(str(body.get("text") or "").split())  # a message shown before it has a number: by its words
    try:
        n = int(body.get("n")) if not text else 0
    except (TypeError, ValueError):
        return 400, {"msg": "Which message?"}
    if not n and not text:
        return 400, {"msg": "Which message?"}
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    if not (view.get("live") and ai.running(job) and job.get("chat") == view["chat"]):
        return 409, {"msg": "It isn't working now, so there's no step to stop."}
    done = "Urgent: it stops its current step and reads your message now."
    # always appended, never rewritten in place: the agent may be taking the inbox at that moment (review, 2026-11-07);
    # one still waiting there is read in the same batch and made urgent with it (agent.take_bumps)
    import safefile
    safefile.append_line(ai.inbox_file(folder), f"!bump {'t:' + text if text else n}")
    return 200, {"msg": done}


WR_DOS = ("say", "pause", "resume", "hand")
WR_WAIT = 4.0  # seconds the page waits for the job to say it took a war-room control


def worker_control(ai, view: dict, body: dict) -> tuple[int, dict]:
    """The war room (web/app.html warRoomHtml, workers.WarRoom, 2026-11-23): his message to one worker, a pause or
    resume, or its piece handed to another of his models, while the lead carries on. Written beside the job's log
    (runs/<lane>.workers, appended under its lock); the job reads it every second while its workers work and answers
    in runs/<lane>.workers.ack, which this waits for, so the page says what really happened."""
    import secrets
    import safefile
    do = str(body.get("do") or "")
    try:
        n = int(body.get("n") or 0)
    except (TypeError, ValueError):
        n = 0
    if do not in WR_DOS or n < 1:
        return 400, {"msg": "Which worker, and what?"}
    text = str(body.get("text") or "").strip()[:2000]
    if do == "say" and not text:
        return 400, {"msg": "Write the message first."}
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    if not (view.get("live") and ai.running(job) and job.get("chat") == view["chat"]):
        return 409, {"msg": "It isn't working now: its workers have reported."}
    box = ai.inbox_file(folder).with_suffix(".workers")
    ack = Path(str(box) + ".ack")
    cid = secrets.token_hex(6)
    safefile.append_line(box, json.dumps({"id": cid, "n": n, "do": do, "text": text, "to": str(body.get("to") or "")[:60],
                                          "job": str(body.get("job") or "")[:12]}))  # (its lane's job: WarRoom.apply)
    end = time.time() + WR_WAIT
    while time.time() < end:
        try:
            for line in reversed(ack.read_text().splitlines()):
                try:
                    got = json.loads(line)
                except ValueError:
                    continue
                if isinstance(got, dict) and got.get("id") == cid:
                    return (200 if got.get("ok") else 409), {"msg": str(got.get("said") or ""), "ok": bool(got.get("ok"))}
        except OSError:
            pass
        time.sleep(0.15)
    taken = True  # not taken yet: taken back, so it never arrives later as a surprise
    try:
        with safefile.locked(box):
            lines = box.read_text().splitlines() if box.exists() else []
            if any(cid in line for line in lines):
                taken = False
                rest = [line for line in lines if cid not in line]
                if rest:
                    safefile.write_atomic(box, "\n".join(rest) + "\n")
                else:
                    box.unlink()
    except OSError:
        pass
    end = time.time() + (2.0 if taken else 0)  # the job took it at that very moment: its answer is coming (the xhigh review)
    while taken:
        try:
            for line in reversed(ack.read_text().splitlines()):
                try:  # (a line cut off mid-write is skipped, never the end of the scan: the medium review)
                    got = json.loads(line)
                except ValueError:
                    continue
                if isinstance(got, dict) and got.get("id") == cid:
                    return (200 if got.get("ok") else 409), {"msg": str(got.get("said") or ""), "ok": bool(got.get("ok"))}
        except (OSError, ValueError):
            pass
        if time.time() >= end:
            break
        time.sleep(0.15)
    return 409, {"msg": "ai didn't take it (the run may have just ended, or its workers had all reported)."}


def set_speed(ai, view: dict, speed: str) -> dict:
    """A ChatGPT chat's speed: Fast is Codex's priority tier (quicker, more of the plan per turn). Kept on the chat for
    its next messages; a job working now gets it from its next turn (runs/<lane>.control, read every half second)."""
    ai.chats.update(ai.RUNS, view["chat"], speed=speed)
    ai._VIEWS["at"] = 0.0
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    working = view.get("live") and ai.running(job) and job.get("chat") == view["chat"]
    if (view.get("engine") or "claude") == "claude":  # Claude Code's fast mode: set when a job starts, never mid-run
        said = ("Fast mode: the same model, faster output, paid from your Claude usage credits (not your plan's "
                "allowance)." if speed == "fast" else "Normal speed.")
        return {"speed": speed, "msg": said + (" From your next message." if working else "")}
    said = "Fast: quicker answers, more of your ChatGPT plan per turn." if speed == "fast" else "Normal speed."
    if working:
        control = ai.log_file(folder).with_suffix(".control")
        try:
            want = json.loads(control.read_text())
        except (OSError, ValueError):
            want = {}
        want["speed"] = speed
        control.write_text(json.dumps(want))
        job["speed"] = speed
        ai.write_job(folder, job)
        said += " From its next turn."
    return {"speed": speed, "msg": said}


def answer_card(ai, view: dict, q: str, answer: str) -> tuple[int, dict]:
    """An answer sent from a phone push's button (remote.answer_from_push): sent as the window's tap on that card
    sends it, but only while that card is still the chat's open question. q is the question's key
    (remote.question_key); the answer must be one of the card's own."""
    import remote
    folder = ai.job_folder(view)
    job = ai.read_job(folder) or {}
    if view.get("live") and ai.running(job) and job.get("chat") == view["chat"]:
        return 409, {"msg": "it's working again, so that question has moved on."}
    card = open_question(ai, view)
    if card is None or ai.question_answered(view, job):
        return 409, {"msg": "that question has been answered already, or the chat has moved on."}
    if remote.question_key(card.get("question") or "") != q:
        return 409, {"msg": "the chat has asked something newer since."}
    if answer not in (card.get("options") or []):
        return 409, {"msg": "that isn't one of the question's answers any more."}
    # his tap on a notification's answer is the go-ahead itself: no cost warning he can't answer there (2026-11-21 review)
    return send(ai, view, {"mode": "auto", "text": answer, "confirm_cost": True, "_tapped": True})


def pin_decision(ai, view: dict, body: dict) -> tuple[int, dict]:
    """Ask both: 📌 keep a joint answer (its question, pick and why) in the chat's "decisions", which the chats list
    shows at the top of the Ask both section; pin false takes it off. key: the card's own (app.html duetHtml)."""
    key = str(body.get("key") or "")[:300]
    if not key:
        return 400, {"msg": "Which answer?"}
    clip = lambda k, n: re.sub(r"\s+", " ", str(body.get(k) or "")).strip()[:n]
    with ai.chats.locked(ai.RUNS):
        rec = ai.chats.load(ai.RUNS, view["chat"]) or {}
        kept = [d for d in rec.get("decisions") or [] if isinstance(d, dict) and d.get("key") != key]
        if body.get("pin", True):
            kept.append({"key": key, "q": clip("q", 200), "pick": clip("pick", 160), "why": clip("why", 400), "at": time.time()})
        rec["decisions"] = kept
        ai.chats.save(ai.RUNS, rec)
    ai._VIEWS["at"] = 0.0
    return 200, {"pinned": bool(body.get("pin", True)), "msg": "Pinned to Decisions." if body.get("pin", True) else "Unpinned."}


def handoff(ai, view: dict, body: dict) -> tuple[int, dict]:
    """Plan together's card, with the teammate picked to build: a chat keeps the engine it began on, so the teammate
    builds in a new chat in the same project (Team on, this chat's lead checking its work), with the approved plan,
    his picks and both engines' own plans. This chat's card is answered: it says who builds it and where."""
    import team
    text = str(body.get("text") or "").strip()
    if not text:
        return 400, {"msg": "Nothing to build."}
    if ai.state_of(view) == "running":
        return 409, {"msg": "It's still working. Try again once it finishes."}
    lead = view.get("engine") or "claude"
    mate_engine = team.mate_engine(ai.RUNS, view["chat"], lead)
    mate = team.partner_choice(ai.RUNS, view["chat"], mate_engine, ai.CONFIG)
    lead_name, mate_name = team.NAMES[lead], team.NAMES[mate_engine]
    own = {"lead": "", "mate": ""}  # each one's own plan, for the detail the card leaves out
    items, _ = ai.chats.transcript(view.get("session"), 80) if view.get("session") else ([], 0)
    for i in range(len(items) - 1, -1, -1):
        who, said = items[i]
        if who != "partner":
            continue
        try:
            t = json.loads(said)
        except ValueError:
            continue
        if t.get("kind") == "together":
            own["mate"] = str(t.get("text") or "")
            own["lead"] = next((x for w, x in reversed(items[:i]) if w == "claude"), "")
            break
    brief = (f"Build this plan. {lead_name} and {mate_name} planned it together in the chat «{ai.job_name(view)}», and "
             f"{ai.NAME} approved it with his picks below. You build it; {lead_name} checks your work (Team mode).\n\n"
             + text)
    if own["lead"] or own["mate"]:
        brief += "\n\nTheir own plans, for detail (the joint plan above wins where they differ):"
        if own["lead"]:
            brief += f"\n\n{lead_name}'s plan:\n{own['lead'].strip()}"
        if own["mate"]:
            brief += f"\n\n{mate_name}'s plan:\n{own['mate'].strip()}"
    opts = {**ai.DEFAULTS, "model": mate["model"] if mate["model"] in ai.models() else ai.DEFAULTS["model"]}
    if mate.get("effort") in ai.efforts_for(opts["model"]):
        opts["effort"] = mate["effort"]
    started = ai.start(Path(view["folder"]), brief, False, opts, foreground=False, team=True,
                       **_carried_pick(ai, view.get("chat")))
    name = " ".join(str(body.get("title") or "").split())[:56]
    if name:  # its name in the list: what it builds, not the first words of the brief
        ai.chats.update(ai.RUNS, started["chat"], topic=f"Build: {name}")
    ai.chats.update(ai.RUNS, view["chat"], plan_state=None, answered_q=ai.answered_mark(view),
                    handed={"chat": started["chat"], "engine": mate_engine, "at": time.time()})
    drop_limit_wait(ai, view)  # the new chat builds it: this one doesn't carry on by itself at a reset
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": f"{mate_name} is building it in a new chat; {lead_name} checks the work.", "go": started["chat"]}


def device_link(ai) -> tuple[int, dict]:
    """Settings › Sign in another device (Rohit, 2026-11-14: his Samsung got "This browser isn't signed in to ai yet"):
    the https address with a two-day link code (remote.link_code), never the token itself."""
    import remote
    https = remote.https_url(ai.CONFIG)
    link = remote.link_code() if https else None
    if not (https and link):
        return 409, {"msg": "That needs the https address (tailscale serve); open the full ?t= link on the other "
                            "device instead."}
    return 200, {"url": f"{https}/?c={link}"}


TAKEOVER_CHARS = 14000  # the conversation carried into the new chat, latest last


def takeover_brief(ai, view: dict, items: list, lead: str, note: str = "", alone: bool = False, why: str = "",
                   checker: str = "", alone_why: str = "") -> str:
    """What the teammate gets when it takes over (takeover): what happened, in order, latest last, with the lead's
    reasons kept, so it builds knowing the concern."""
    import team
    lead_name, mate_name = team.NAMES[lead], team.NAMES[team.mate_engine(ai.RUNS, view["chat"], lead)]
    lines = []
    for who, said in items:
        if who == "you":
            lines.append(f"{ai.NAME}: {str(said).strip()}")
        elif who == "claude":  # the lead's own words (this chat's engine, whichever it is)
            lines.append(f"{lead_name} (lead): {str(said).strip()}")
        elif who == "partner":
            try:
                t = json.loads(said)
            except ValueError:
                continue
            kind = {"review": "review", "take": "own take", "answer": "answer to him", "asked": "answer to " + lead_name,
                    "both": "review", "together": "plan", "plan": "plan review"}.get(t.get("kind"), t.get("kind") or "")
            lines.append(f"{team.NAMES.get(t.get('engine'), mate_name)} (you, teammate, {kind}): {str(t.get('text') or '').strip()}")
    convo, size = [], 0
    for line in reversed(lines):  # the latest first, until the room is used; the first message always goes
        line = line if len(line) <= 3000 else line[:3000] + " …"
        if size + len(line) > TAKEOVER_CHARS and convo:
            break
        convo.insert(0, line)
        size += len(line)
    first = str(view.get("task") or "").strip()
    head = (f"Take over this work. {ai.NAME} was working in the chat «{ai.job_name(view)}» with {lead_name} leading"
            + (f" and you ({mate_name}) as its teammate. " if view.get("team") else
               f" and you ({mate_name}) outside it (Team mode off). ")  # (chats.TAKEOVER_RE folds it: keep "and you (…)")
            + (why.strip() + " " if why.strip() else f"{lead_name} declined or stopped short, and he chose you to lead it now. ")
            + ((f"Do the work he asked for, on your own: no review this time ({alone_why.strip()}). " if alone_why.strip() else
                f"Do the work he asked for, on your own: he chose no review, so {lead_name} stays out of this chat unless "
                f"he asks it (@{lead_name}). ") if alone else
               f"Do the work he asked for; {team.NAMES.get(checker, lead_name)} checks your work (Team mode). ")
            + f"Use your own judgment and all of ai's "
            f"rules as always: if you think part of it shouldn't be done, say so plainly and why. Where {lead_name} "
            f"objected, weigh its reasons and tell him in a line how you handle each.")
    out = head + (f"\n\nWhat he wants now: {note.strip()}" if note.strip() else "")
    if first and not any(first[:200] in c for c in convo):
        out += f"\n\nHis first message in that chat:\n{first[:3000]}"
    return out + "\n\nThe conversation so far, latest last:\n\n" + "\n\n".join(convo)


def takeover(ai, view: dict, body: dict, tap: bool = False) -> tuple[int, dict]:
    """Team mode: the teammate leads instead (Rohit, 2026-11-14: ChatGPT wouldn't build what he asked, Claude would but
    "I am not allowed to do any changes"). A chat keeps the engine it began on, so it carries on in a new chat in the
    same project, on the teammate's engine, with this chat's lead checking, and opens at once; this chat says where.
    Alone (body "alone", or this chat's Team mode is off): the new chat has Team mode off, no reviewer (Rohit,
    2026-11-17: in his unlock chat each takeover kept the other one reviewing, and they went round in circles)."""
    import team
    alone = bool(body.get("alone")) or not view.get("team")
    if ai.state_of(view) == "running":
        return 409, {"msg": "It's still working. Stop it first, or wait for it to finish."}
    with _TAKEOVER_LOCK:  # (two at once in the server: a double tap)
        done = _taken_over(ai, view, tap)
        if done:  # never twice (Rohit, 2026-11-25: "the take over is buggy...almost always 2 start"): its chat opens
            return 200, _forward(ai, done, str(body.get("forward") or "")) if not tap else done
        return _takeover(ai, view, body, alone, team)


_TAKEOVER_LOCK = threading.Lock()


def _taken_over(ai, view: dict, tap: bool = False) -> dict | None:
    """This chat already handed its work to a teammate's chat that is still there: the reply that opens that chat
    instead of starting a second one. The lead's hand_over (from its job process), the automatic plan-limit hand-over
    and his tap on "Let … take over" (the server) all come here; 2026-11-25 his Native recents chat got two Gemini
    takeovers 7 minutes apart, both working on his phone at once. Only his own tap, after he carried on in this chat
    (a run since the hand-over), starts a new one: 2026-11-27 his «Visual recents app menu» message ran in the old
    Gemini chat, hit the limit again, and the automatic hand-over started a second ChatGPT chat beside the first."""
    try:
        h = (ai.chats.load(ai.RUNS, view["chat"]) or {}).get("handed")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(h, dict) or h.get("kind") != "takeover" or not h.get("chat"):
        return None
    if float(view.get("started") or 0) > float(h.get("at") or 0):  # carried on in this chat since the hand-over
        if tap:
            return None  # his own ask: a new takeover is his
        if not (h.get("why") == "limit" and h.get("resets") and time.time() < float(h["resets"]) + 600):
            return None  # an automatic one reuses only a hand-over from this same limit (the xhigh review: never a chat
            # that took over weeks ago, which knows nothing of what this chat did since)
    to = ai.find_view(h["chat"])
    try:
        gone = not to or (ai.chats.load(ai.RUNS, h["chat"]) or {}).get("archived")
    except Exception:  # noqa: BLE001
        gone = not to
    if gone:
        return None
    import team
    return {"msg": f"{team.NAMES.get(h.get('engine'), 'The teammate')} already took over in «{ai.job_name(to)}»",
            "go": h["chat"], "already": True}


def _forward(ai, done: dict, text: str) -> dict:
    """An automatic hand-over found the chat that already took this work over: his message (and any he left unread)
    goes there, as if he had typed it in that chat, so nothing he said is lost and no second chat starts."""
    if not text.strip():
        return done
    to = ai.find_view(done["go"])
    try:
        code, said = _send(ai, to, {"text": text, "confirm_cost": True, "typed": True}) if to else (404, {})  # (his words)
    except Exception as exc:  # noqa: BLE001  (every lane busy, a start race: his words stay where they were)
        code, said = 500, {"msg": str(exc)}
    if code != 200:
        print(f"takeover: his message not passed on: {code} {said.get('msg')}", file=sys.stderr)
        return done
    return {**done, "msg": done["msg"] + ": your message went there", "forwarded": True}


def _limit_redirect(ai, view: dict, rec: dict) -> dict | None:
    """His message in a chat whose lead hit its plan limit and handed the work to a teammate's chat that is still there,
    before that limit resets: the teammate's chat, where it carries on (2026-11-27: his «Looks great, release» went to
    the Gemini chat still at its limit, failed at once and started a second ChatGPT takeover)."""
    h = rec.get("handed")
    if not isinstance(h, dict) or h.get("kind") != "takeover" or h.get("why") != "limit" or not h.get("chat"):
        return None
    if h.get("resets"):
        if time.time() >= float(h["resets"]):
            return None  # the limit reset: carrying on here is his choice again
    else:
        try:
            import limitwait
            if limitwait.room(view.get("engine") or "claude"):
                return None
        except Exception:  # noqa: BLE001
            return None
    to = ai.find_view(h["chat"])
    try:
        if not to or (ai.chats.load(ai.RUNS, h["chat"]) or {}).get("archived"):
            return None
    except Exception:  # noqa: BLE001
        return None
    return to


def _takeover(ai, view: dict, body: dict, alone: bool, team) -> tuple[int, dict]:
    lead = view.get("engine") or "claude"
    mate_engine = team.mate_engine(ai.RUNS, view["chat"], lead)
    mate = team.partner_choice(ai.RUNS, view["chat"], mate_engine, ai.CONFIG)
    items, _ = ai.chats.transcript(view.get("session"), 40) if view.get("session") else ([], 0)
    checker = body.get("checker") if body.get("checker") in team.NAMES and not alone else ""
    brief = takeover_brief(ai, view, [it for it in items if it[0] in ("you", "claude", "partner")], lead,
                           str(body.get("note") or ""), alone=alone, why=str(body.get("why") or ""), checker=checker,
                           alone_why=str(body.get("alone_why") or ""))
    opts = {**ai.DEFAULTS, "model": mate["model"] if mate["model"] in ai.models() else ai.DEFAULTS["model"]}
    if ai.chats.engine_of(opts["model"]) != mate_engine:  # the teammate's own engine, whatever the default model is
        opts["model"] = ai.gpt_default() if mate_engine == "chatgpt" else "gemini-4-neon" if mate_engine == "gemini" \
            else ai.DEFAULTS["model"]
    if mate.get("effort") in ai.efforts_for(opts["model"]):
        opts["effort"] = mate["effort"]
    mate_pick = None
    if checker:  # its reviewer (a plan-limit hand-over: the third AI), kept for the new chat before its job starts
        pick = team.partner_choice(ai.RUNS, None, checker, ai.CONFIG)
        mate_pick = {"engine": checker, "model": pick["model"], "effort": pick["effort"]}
    started = ai.start(Path(view["folder"]), brief, False, opts, foreground=False, team=not alone,
                       **_carried_pick(ai, view.get("chat")), **({"mate_pick": mate_pick} if mate_pick else {}))
    try:  # the new chat runs now: what follows never turns the takeover into a failure (it would carry on twice)
        ai.chats.update(ai.RUNS, started["chat"], topic=f"{team.NAMES[mate_engine]} takes over: {ai.job_name(view)}"[:70])
        ai.chats.update(ai.RUNS, view["chat"], handed={"chat": started["chat"], "engine": mate_engine, "at": time.time(),
                                                       "kind": "takeover", **({"alone": True} if alone else {}),
                                                       **({"checker": checker} if checker else {})})
        drop_limit_wait(ai, view)  # the teammate carries on in the new chat: this one doesn't at a reset
    except Exception as exc:  # noqa: BLE001
        print(f"takeover: the old chat's record not updated: {exc}", file=sys.stderr)
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": f"{team.NAMES[mate_engine]} is taking over in a new chat"
                        + (" on its own, Team mode off." if alone else f"; {team.NAMES.get(checker, team.NAMES[lead])} checks the work."),
                 "go": started["chat"]}


def limit_takeover(ai, view: dict, w: dict, late: list | None = None, auto: bool = True,
                   task: str = "") -> tuple[int, dict]:
    """A plan limit stopped the lead (Rohit, 2026-11-25: "Gemini quota done .. when this happens ... automatically give
    it to teammate"): the teammate's engine (w["hand_to"], limitwait.hand_to: set up, with room) carries the work on in
    a new chat, as takeover does. Team on: the third AI checks its work when that one has room too, else it works
    alone (the lead that hit its limit can't review). Team off: alone. His unread messages go with it. The old chat
    says why and where (handed: "why" "limit"); its wait for the reset goes."""
    import limitwait
    import team
    lead = view.get("engine") or "claude"
    to = (w or {}).get("hand_to")
    if to not in team.NAMES or team.mate_engine(ai.RUNS, view["chat"], lead) != to:
        return 409, {"msg": "There's no teammate with room to hand this to."}
    when = f" (it resets {limitwait.clock(float(w['resets']))})" if w.get("state") == "waiting" and w.get("resets") else ""
    why = (f"{team.NAMES[lead]} hit {limitwait.limit_words(w)}{when}, so ai handed this work to you"
           + (" by itself (Team mode: the teammate carries on when the lead runs out)." if auto else f": {ai.NAME} chose you to carry it on.")
           + " Carry on from where it stopped: check what is already done before redoing anything.")
    note = ""
    if late:
        note = "His messages the lead never read:\n" + "\n".join(f"- {str(m).strip()}" for m in late if str(m).strip())
    alone, checker, alone_why = not view.get("team"), None, ""
    if not alone:
        third = team.third_engine(to, lead)
        if third and not ai.engine_unavailable(third) and limitwait.room(third):
            checker = third  # the third AI reviews, for that new chat only (his own teammate picks don't change)
        else:
            alone = True
            alone_why = (f"{team.NAMES[lead]} and {team.NAMES[third]} are at their plan limits or not set up, so Team "
                         "mode is off in this chat" if third else f"{team.NAMES[lead]} is at its plan limit")
    words = [str(task).strip()] + [str(m).strip() for m in late or []]
    forward = "\n\n".join(m for m in words if m)  # his message: to the chat that already took over, if there is one
    code, said = takeover(ai, view, {"note": note, "alone": alone, "why": why, "alone_why": alone_why,
                                     "forward": forward, **({"checker": checker} if checker else {})}, tap=not auto)
    if code != 200:
        return code, said
    if said.get("already") and forward and not said.get("forwarded"):  # his words couldn't go there: nothing is lost,
        return 409, {"msg": f"his message couldn't go to «{said.get('go')}»", "go": said.get("go")}  # (run_job keeps them)
    if said.get("already"):  # one teammate's chat carries this work on already: no second chat
        try:  # this hit's wait goes (else the old chat carries on by itself at the reset, beside the teammate), and the
            # note keeps the newest reset, so his messages go to the teammate's chat until then (_limit_redirect)
            rec = ai.chats.load(ai.RUNS, view["chat"]) or {}
            ai.chats.update(ai.RUNS, view["chat"], handed={**(rec.get("handed") or {}), "why": "limit",
                                                            "what": limitwait.limit_words(w), "auto": bool(auto),
                                                            **({"resets": float(w["resets"])} if w.get("resets") else {})})
            drop_limit_wait(ai, view)
        except Exception as exc:  # noqa: BLE001
            print(f"limit hand-over: the old chat's wait not dropped: {exc}", file=sys.stderr)
        return 200, {**said, "to": to, "checker": None}
    try:
        rec = ai.chats.load(ai.RUNS, view["chat"]) or {}
        handed = {**(rec.get("handed") or {}), "why": "limit", "what": limitwait.limit_words(w), "auto": bool(auto),
                  **({"resets": float(w["resets"])} if when else {}), **({"checker": checker} if checker else {})}
        ai.chats.update(ai.RUNS, view["chat"], handed=handed)
    except Exception as exc:  # noqa: BLE001
        print(f"limit hand-over: the old chat's note not written: {exc}", file=sys.stderr)
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": f"{team.NAMES[to]} took over in a new chat"
                        + (f"; {team.NAMES[checker]} checks its work." if checker else ", on its own."),
                 "go": said["go"], "to": to, "checker": checker}


FRESH_MODEL = "claude-sonnet-5-5"  # writes the brief, as Catch me up's bullets
FRESH_SYSTEM = """\
You write the handoff brief for a fresh ai chat that carries on one of {name}'s chats, which has grown too big. The new \
chat starts with only this brief, so it must hold what it needs to carry on. Plain words, short lines, these headings \
in this order (write "none" under one with nothing):
GOAL: what he wants, in his terms, with the latest change of direction.
DECISIONS: each decision made and why (his choices and the chat's), oldest first.
DONE: what is finished and how it was verified (on his phone, by a test, only read in code); say what wasn't verified.
OPEN: what isn't done or isn't working yet, and the next step.
FILES AND BUILDS: files changed, builds made, commits and branches.
DEVICES: what is on which device now.
HIS PREFERENCES: how he asked to work in this chat (his own words where they matter).
Only what the record shows; never guess. At most 600 words."""
FRESH_FIRST = ("Carried over from «{old}», a chat of {name}'s in this project{size}. ai started "
               "this fresh chat from a summary of it, written from that chat's record:\n\n{brief}\n\n"
               "(From ai: if you need more of what the old chat found, ask it with ask_earlier_chat (it reads its whole "
               "conversation, so only when this isn't enough). For this first reply only: in three short lines say where "
               "it stands, what you'll do next, and what you need from {name}. Change nothing yet: no edits, builds, "
               "installs or commands that change anything.)")
FRESH_HIS_CHARS = 8000  # his own messages given to the summariser, the newest kept


def fresh_brief(ai, view: dict, said: list, ask=None) -> str:
    """The handoff brief (start_fresh): Catch me up's material, every message of his in the chat and the files the
    ledger kept, written up by Sonnet."""
    import catchup
    import ledger
    if ask is None:
        import lessons
        ask = lessons.ask
    extra = _catchup_extra(ai, view)
    material = catchup.material({"name": ai.job_name(view), "project": Path(view["folder"]).name}, said, **extra)
    his = [ledger.his_words(t) for w, t in said if w == "you"]
    his = [" ".join(t.split())[:1500] for t in his if t]
    kept, size = [], 0
    for t in reversed(his):  # the newest first, until the room is used
        if size + len(t) > FRESH_HIS_CHARS and kept:
            break
        kept.insert(0, t)
        size += len(t)
    if kept:
        material += ("\n\nEvery message of his in this chat, oldest first" + (" (the earliest left out)" if len(kept) < len(his) else "")
                     + ":\n" + "\n".join(f"- {t}" for t in kept))
    files = (ledger.load(view["chat"]) or {}).get("files") or []
    if files:
        material += "\n\nFiles this chat changed (ai's own list): " + ", ".join(files[-40:])
    if not said:  # no conversation to read (gone, or not kept): its last answer stands in
        last = " ".join(str(view.get("summary") or view.get("result") or "").split())
        if last:
            material += "\n\nIts last answer: " + last[:3000]
    return (ask(material, FRESH_SYSTEM.format(name=ai.NAME), FRESH_MODEL, 1.0, 240) or "").strip()


def start_fresh(ai, view: dict, body: dict, ask=None) -> tuple[int, dict]:
    """Start fresh from a summary (2026-11-24, gap G2 "handoff"): a big chat carries on in a new chat in the same project,
    on the same engine, model, effort, billing, Team mode, workers, speed and teammate, whose first message is a brief
    written from the old one's record. Built like takeover: the old chat's `handed` link (kind "fresh"), its limit wait
    and its own wake-ups dropped, the new chat opening at once. Refused while it runs."""
    import wakeups
    if view.get("kind") != "ai":
        return 400, {"msg": "A Claude app chat can't start fresh from here: send it a message to carry it on in ai first."}
    if ai.is_ask(Path(view.get("folder") or "")):
        return 400, {"msg": "An Ask both chat doesn't carry on this way: start a new question instead."}
    if ai.state_of(view) == "running":
        return 409, {"msg": "It's still working. Stop it first, or wait for it to finish."}
    folder = Path(view.get("folder") or "")
    if not folder.is_dir():
        return 404, {"msg": "That chat's project folder isn't there any more."}
    said = _convo(ai, view)
    try:
        brief = fresh_brief(ai, view, said, ask=ask)
    except Exception as exc:  # noqa: BLE001
        return 500, {"msg": f"Couldn't write the summary: {str(exc)[:160]}. Nothing was started."}
    if not brief:
        return 500, {"msg": "The summary came back empty. Nothing was started; try again in a minute."}
    facts = ai.chats.session_facts(view.get("session")) if view.get("session") else {}
    engine = view.get("engine") or "claude"
    listed = ai.models()
    model = view.get("model")
    if model not in listed or ai.chats.engine_of(model) != engine:  # same engine, on a model his plan still offers
        model = (ai.gpt_default() if engine == "chatgpt" else
                 next((m for m in listed if ai.chats.engine_of(m) == "gemini"), "gemini-4-neon") if engine == "gemini" else
                 ai.DEFAULTS["model"])
    effort = view.get("effort") if view.get("effort") in ai.efforts_for(model) else ai.DEFAULTS["effort"]
    opts = {"model": model, "effort": effort, "budget": ai.DEFAULTS["budget"], "mode": ai.DEFAULTS["mode"]}
    billing = view.get("billing") if view.get("billing") in ai.BILLINGS else None
    k = int(facts.get("tokens") or 0) // 1000  # (not known: no size said, never "0k")
    task = FRESH_FIRST.format(old=ai.job_name(view), name=ai.NAME, size=f" that had grown to {k}k tokens" if k else "",
                              brief=brief)
    started = ai.start(folder, task, False, opts, foreground=False, billing=billing, team=bool(view.get("team")),
                       **_carried_pick(ai, view.get("chat")))
    try:  # the old chat's teammate and fast mode too, as the Pricey warning's New chat
        old = ai.chats.load(ai.RUNS, view["chat"]) or {}
        ai.chats.update(ai.RUNS, started["chat"], continued_from=view["chat"], topic=f"{ai.job_name(view)} · fresh"[:70],
                        **({"speed": old["speed"]} if old.get("speed") else {}))
        import team
        team.copy_mate(ai.RUNS, view["chat"], started["chat"])
    except Exception:  # noqa: BLE001
        pass
    ai.chats.update(ai.RUNS, view["chat"], handed={"chat": started["chat"], "engine": engine, "at": time.time(),
                                                   "kind": "fresh"})
    drop_limit_wait(ai, view)  # the fresh chat carries on: this one doesn't at a reset
    try:
        wakeups.drop_all(ai.RUNS, view["chat"], "Its wake-ups were dropped: it carries on in a fresh chat.")
    except Exception:  # noqa: BLE001
        pass
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": "Started a fresh chat from a summary of this one.", "go": started["chat"]}


def new_chat(ai, folder: Path, body: dict) -> tuple[int, dict]:
    text = _with_pictures((body.get("text") or "").strip(), _attached(ai, body))
    if not text:
        return 400, {"msg": "Type what it should do first."}
    opts = dict(ai.DEFAULTS)
    if body.get("model") in ai.models():
        opts["model"] = body["model"]
    opts["effort"] = _effort(ai, body, opts["effort"])
    if body.get("speed") in ai.SPEEDS:  # ChatGPT's Fast, or Claude Code's fast mode
        opts["speed"] = body["speed"]
    billing = body.get("billing") if body.get("billing") in ai.BILLINGS else None
    more = {}
    if isinstance(body.get("helpers"), dict):  # the 👥 pick on the screen this message came from (ai.start)
        why, pick = _workers_pick(ai, body["helpers"])
        if why:
            return 400, {"msg": "Workers: " + why}
        more["workers_pick"] = pick
    second = body.get("second") if isinstance(body.get("second"), dict) and body.get("team") else None
    started = ai.start(folder, text, False, opts, foreground=False, billing=billing, plan=bool(body.get("plan")),
                       team=bool(body.get("team")) if "team" in body else None, both="review" if body.get("both") else "",
                       **more)
    if second is not None:  # the second opinion picked on the new-chat screen: this chat's own, nothing kept for the next
        try:
            import team
            m = str(second.get("model") or "")
            team.pick_second(ai.RUNS, started["chat"], bool(second.get("on")),
                             m if m in ai.models() else None, str(second.get("effort") or "") or None)
        except Exception:  # noqa: BLE001  (the chat is started; its Team review still runs)
            pass
    ai._VIEWS["at"] = 0.0
    return 200, {"msg": f"Started in {ai.project_label(folder)}.", "go": started["chat"]}


def frameable(url: str, host: str) -> dict:
    """Whether a page lets the ai window show it in its side pane. A page that sends X-Frame-Options, or a CSP
    frame-ancestors that leaves the window out, shows a blank frame there, and a file (a download, a PDF) isn't a page
    the pane can show, so the window says so and offers the browser instead. Asked with HEAD, so a one-time link
    (a sign-in or confirm link) isn't used up before the pane opens it; GET only when a server refuses HEAD, and its
    body is never read. A page that can't be reached is left to the frame, which shows the browser's own error."""
    import urllib.error
    import urllib.request
    if not re.match(r"https?://", url or ""):
        return {"ok": False, "why": "not a web address"}
    headers = None
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": "ai (claude-agent)"})
        try:
            with urllib.request.urlopen(req, timeout=4) as r:
                headers = r.headers
            break
        except urllib.error.HTTPError as e:
            headers = e.headers
            if method == "HEAD" and e.code in (400, 403, 404, 405, 501):  # some servers answer HEAD badly: ask properly
                continue
            break
        except Exception:
            if method == "HEAD":
                continue
            return {"ok": True, "why": "not reached"}
    if headers is None:
        return {"ok": True, "why": "not reached"}
    if "attachment" in (headers.get("Content-Disposition") or "").lower():
        return {"ok": False, "why": "it's a file to download, not a page"}
    kind = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if kind and kind not in ("text/html", "application/xhtml+xml", "text/plain") and not kind.startswith("image/"):  # a picture shows in a frame too
        return {"ok": False, "why": f"it's a file ({kind}), not a page"}
    xfo = {v.strip().lower() for h in headers.get_all("X-Frame-Options") or [] for v in h.split(",")}
    if xfo & {"deny", "sameorigin"}:
        return {"ok": False, "why": "the page refuses to be shown inside another window"}
    for csp in headers.get_all("Content-Security-Policy") or []:
        for part in csp.split(";"):
            bits = part.split()
            if bits and bits[0].lower() == "frame-ancestors":
                allowed = [b.strip("'").lower() for b in bits[1:]]
                if "*" in allowed:
                    continue
                if not host or not any(host.lower() in a for a in allowed):
                    return {"ok": False, "why": "the page only lets its own site show it inside a frame"}
    return {"ok": True, "why": ""}



# ---------- search: chat names, what was said in each chat, and every finished job's task and answer ----------

_SAID: dict = {}  # session file -> (mtime, size, [(who, text)]): read again only when the file changes
_WARMING = {"on": False}


def _warm_search(ai) -> None:
    _WARMING["on"] = True
    try:
        for v in ai.chat_views() + ai.archived_views():
            f = ai.chats.session_file(v.get("session")) if v.get("session") else None
            if f:
                _said(ai, f)
    except Exception:
        pass
    finally:
        _WARMING["on"] = False


def _said(ai, f: Path) -> list:
    """What you and Claude wrote in one conversation (no steps or outputs), cached by the file's size and time."""
    try:
        st = f.stat()
    except OSError:
        return []
    hit = _SAID.get(str(f))
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    msgs = []
    try:
        with open(f, errors="replace") as fh:
            for line in fh:
                if ('"type":"assistant"' not in line and '"type":"user"' not in line) or ('"text"' not in line and '"content":"' not in line):
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("isMeta") or d.get("isCompactSummary"):
                    continue
                c = d.get("message", {}).get("content")
                who = "you" if d.get("type") == "user" else "claude"
                texts = [c] if isinstance(c, str) else [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"] if isinstance(c, list) else []
                for t in texts:
                    t = ai.chats.unnumbered(ai.chats.MAIL_NOTE_RE.sub("", t or "")).strip()
                    if t and not t.startswith(("<", "[Request interrupted")) and not ai.chats.REMIND_RE.match(t) and not ai.chats.OFFER_RE.match(t) \
                            and not ai.chats.OVERLOAD_RE.match(t) and not ai.chats.LIMIT_RE.match(t):
                        msgs.append((who, ai.chats.PHONE_NOTE.sub("", t)[:6000]))
    except OSError:
        return []
    _SAID[str(f)] = (st.st_mtime, st.st_size, msgs)
    return msgs


def _snippet(text: str, words: list) -> str:
    low = text.lower()
    at = min((low.find(w) for w in words if low.find(w) >= 0), default=0)
    start = max(0, at - 70)
    cut = " ".join(text[start:at + 150].split())
    return ("…" if start else "") + cut + ("…" if at + 150 < len(text) else "")


def search_payload(ai, query: str) -> dict:
    """Chats whose name matches, then the messages in any chat holding every word (newest chats first, at most three
    a chat), then finished jobs from ai's archive whose chat isn't listed any more."""
    words = [w for w in re.findall(r"\w[\w.\-]*", (query or "").lower()) if w]
    if not words:
        return {"q": query, "said": [], "jobs": []}
    # archived chats too: archiving takes a chat off the lists, not out of search. One order by time, archived or not
    # (2026-12-09, Rohit: "search results dont look sorted right": listed first, then archived, put a 2h-old archived
    # chat's message under a 15d-old listed one)
    listed = ai.chat_views()
    ids = {v["chat"] for v in listed}  # a running archived chat is listed already
    archived = [v for v in ai.archived_views() if v["chat"] not in ids]
    named = {}
    for v in listed + archived:  # a listed chat wins over an archived one of the same name
        named.setdefault((Path(v["folder"]).name, ai.job_name(v)), v["chat"])
    views = sorted(listed + archived, key=lambda v: -(ai.sessions.last_used(v) or 0))
    said = []
    for v in views:
        name = ai.job_name(v)
        f = ai.chats.session_file(v.get("session")) if v.get("session") else None
        if not f:
            continue
        found = 0
        for who, text in reversed(_said(ai, f)):  # newest first
            low = text.lower()
            if all(w in low for w in words):
                said.append({"chat": v["chat"], "name": name, "project": ai.project_label(v["folder"]), "kind": v.get("kind"),
                             "engine": _engine(v),
                             "archived": bool(v.get("archived")),
                             "when": ai.chat_when(v), "who": who, "snippet": _snippet(text, words)})
                found += 1
                if found >= 3:
                    break
        if len(said) >= 40:
            break
    jobs = []
    have = {h["chat"] for h in said}
    for r, snip in ai.search.find(ai.RUNS, query, 20):
        chat = named.get((r.get("project"), r.get("topic")))
        if chat in have:
            continue  # its chat is listed above already
        jobs.append({"chat": chat, "name": r.get("topic") or ai.one_line(r.get("task") or "", 60), "project": r.get("project"),
                     "at": r.get("when") or 0,
                     "when": time.strftime("%-d %b", time.localtime(r.get("when") or 0)), "snippet": snip})
        if len(jobs) >= 10:
            break
    jobs.sort(key=lambda j: -j["at"])  # the best ten, shown newest first (their dates read in order, as the rest does)
    return {"q": query, "said": said, "jobs": jobs}

# ---------- routing (called by remote.py once the token is checked) ----------

def get(ai, path: str, query: dict) -> tuple[int, bytes, str] | None:
    if path == "/" or re.fullmatch(r"/c/[A-Za-z0-9-]+", path):
        import plan, threading  # the plan card asks soon after: read the week's chats meanwhile (a few seconds, once)
        threading.Thread(target=plan.scan, daemon=True).start()
        if not _WARMING["on"]:  # read every chat once now, so a search is instant (one reader at a time)
            threading.Thread(target=_warm_search, args=(ai,), daemon=True).start()
        return 200, page(), "text/html; charset=utf-8"
    if path == "/api/chats":
        return 200, json.dumps(chats_payload(ai, (query.get("project") or [""])[0][:200],
                                             (query.get("engine") or [""])[0][:20],
                                             (query.get("limit") or ["40"])[0][:6])).encode(), "application/json"
    if path == "/api/chatgpt":  # ai's ChatGPT sign-in, its plan's use, and a sign-in under way
        return 200, json.dumps(chatgpt_status(refresh_after=20)).encode(), "application/json"
    if path == "/api/archived":  # the rail's "Archived chats" list, asked for only when opened
        return 200, json.dumps(archived_payload(ai)).encode(), "application/json"
    if path == "/api/cloud":  # the ☁️ chip: the cloud box's state and this session's cost (cloudbox.py)
        return 200, json.dumps(cloudbox.status(ai.CONFIG)).encode(), "application/json"
    if path == "/api/plan":
        import plan  # Claude's own numbers, or the estimate when Anthropic can't be reached; ChatGPT's beside them
        import plan_resets
        try:  # Claude API credits this month and the credits left (apicredits.py), for the strip's API row
            import apicredits
            api = apicredits.status(ai)
        except Exception:
            api = None
        return 200, json.dumps({**plan.usage(), "chatgpt": chatgpt_status(), "gemini": gemini_status(),
                               "reset_attempts": plan_resets.pending(), "api": api}).encode(), "application/json"
    if path == "/api/emoji":  # shortcode names for the text box (:rofl → 🤣)
        return 200, (Path(__file__).resolve().parent / "web" / "emoji.json").read_bytes(), "application/json"
    if path == "/api/themes":
        return 200, json.dumps(ghostty_themes()).encode(), "application/json"
    m = re.fullmatch(r"/d/([0-9a-f]{16})", path)
    if m:  # a draft board (drafts.py): every draft with Build / Maybe / Skip and a comment
        import drafts
        board = drafts.load(ai.RUNS, m.group(1))
        if not board:
            return 404, "That board is gone.".encode(), "text/plain; charset=utf-8"
        # opened with ?t= (a page signed in by its link: the Mac's plain address): its saves carry it too, or every
        # Build / Maybe / Skip said "Not saved" (2026-11-21)
        t = (query.get("t") or [""])[0]
        import urllib.parse as _up
        return 200, drafts.page(board, ("t=" + _up.quote(t)) if t else "").encode(), "text/html; charset=utf-8"
    if path == "/api/phonequeue":  # the away and queue strips, the Away pop, parked rows (phonequeue.py): files only
        import phonequeue
        return 200, json.dumps(phonequeue.payload(ai.RUNS)).encode(), "application/json"
    if path == "/api/running":  # the chats list's Running section (running.py): previews, recorders, emulators left up
        return 200, json.dumps(running_payload(ai)).encode(), "application/json"
    if path == "/api/devices":  # the Devices sheet (devices.py): every device seen, online or not, and who's holding it
        return 200, json.dumps(devices_payload(ai)).encode(), "application/json"
    if path == "/api/project":  # the project sheet (projectsheet.py): rule file size, tidy, ship state, loose ends
        import projectsheet
        folder = projectsheet.folder_of(ai, (query.get("p") or [""])[0][:200])
        if not folder:
            return 404, json.dumps({"msg": "That project isn't there any more."}).encode(), "application/json"
        return 200, json.dumps(projectsheet.payload(ai, folder)).encode(), "application/json"
    if path == "/api/alarmy":  # Settings: plan-reset alarms through his Alarmy app (alarmy.py)
        import alarmy
        return 200, json.dumps(alarmy.status_view()).encode(), "application/json"
    if path == "/api/push/key":  # ai's own notifications (webpush.py): the key a phone subscribes with
        import webpush
        return 200, json.dumps({"key": webpush.public_key(), "count": len(webpush.subscriptions(ai.RUNS))}).encode(), \
            "application/json"
    if path == "/api/icon.png":  # the same icon as a PNG, for notifications (ntfy and ai's own can't show SVG)
        png = icon_png(ai, (query.get("p") or [""])[0])
        return (200, png, "image/png") if png else (404, b"No icon.", "text/plain")
    if path == "/api/icon":  # a project's own app icon for its avatar (icons.py); 404 keeps the initials
        import icons
        name = (query.get("p") or [""])[0]
        folder = next((f for f in ai.projects() if ai.project_label(f) == name or f.name == name), None)
        svg = icons.icon_svg(folder) if folder else None
        return (200, svg.encode(), "image/svg+xml") if svg else (404, b"No icon.", "text/plain")
    if path == "/api/settings":  # the Settings page
        return 200, json.dumps(settings_payload(ai)).encode(), "application/json"
    if path == "/api/prompts":  # his saved prompts and "You often type" (prompts.py): the box's / menu and Settings
        import prompts
        return 200, json.dumps(prompts.payload(ai.RUNS)).encode(), "application/json"
    if path == "/api/memory/export":  # Settings: how reading his export is going (memimport.py)
        import memimport
        return 200, json.dumps({"job": memimport.latest()}).encode(), "application/json"
    if path == "/api/usage":  # the Usage & cost page: spend, plan use at API prices, chats ranked by cost
        import usage
        return 200, json.dumps(usage.payload(ai, (query.get("period") or ["week"])[0])).encode(), "application/json"
    if path == "/api/search":  # the window's search box: what was said, not only chat names
        return 200, json.dumps(search_payload(ai, (query.get("q") or [""])[0][:200])).encode(), "application/json"
    if path == "/api/frameable":  # may a link open in the pane beside the chat, or does the page refuse to be framed?
        return 200, json.dumps(frameable((query.get("url") or [""])[0], (query.get("host") or [""])[0])).encode(), "application/json"
    m = re.fullmatch(r"/api/chat/([A-Za-z0-9-]+)/move", path)
    if m:  # Move to ai cloud: how far the move has got (cloudmove.Moving)
        return 200, json.dumps(cloudmove.read_status(ai.RUNS, m.group(1)) or {}).encode(), "application/json"
    m = re.fullmatch(r"/api/chat/([A-Za-z0-9-]+)/step/([A-Za-z0-9_-]+)", path)
    if m:  # all of one step's output, for "Show all" on a work card
        view = ai.find_view(m.group(1))
        sid = None
        if view:  # the session the window shows: a running job's own one, which the chat record gets only when it ends
            folder = ai.job_folder(view); job = ai.read_job(folder) or {}
            sid = (_live_session(ai, folder, job) if view.get("live") and ai.running(job) else None) or view.get("session")
        out = ai.chats.step_output(sid, m.group(2)) if sid else None
        if out is None:
            return 404, json.dumps({"msg": "That step's output isn't in the log any more."}).encode(), "application/json"
        return 200, json.dumps({"out": out}).encode(), "application/json"
    m = re.fullmatch(r"/api/chat/([A-Za-z0-9-]+)", path)
    if m:
        view = ai.find_view(m.group(1))
        if not view:
            return 404, json.dumps({"msg": "That chat is gone."}).encode(), "application/json"
        stamp = (query.get("stamp") or [None])[0]
        if view["kind"] == "ai":  # when he last looked (recap.py): kept before opening moves the seen time on
            import recap
            if not stamp:
                recap.seed(ai.RUNS, view["chat"], view.get("seen"))
            elif (query.get("look") or [""])[0] == "1":  # a poll while he uses the page (visible, touched lately)
                recap.note_looked(ai.RUNS, view["chat"])
        if not stamp and view["kind"] == "ai":  # opened (not a watch): it leaves "Needs you"
            ai.mark_chat_seen(view["chat"])
            if view.get("live"):
                ai.mark_seen(Path(view["folder"]))
        turns = max(20, min(2000, int((query.get("n") or ["80"])[0] or 80)))
        return 200, json.dumps(chat_payload(ai, view, turns, stamp)).encode(), "application/json"
    return None


def post(ai, path: str, body: dict, project_from) -> tuple[int, bytes, str] | None:
    try:
        if path.startswith("/api/plan/reset/"):
            import plan_resets
            code, reply = plan_resets.handle(path.removeprefix("/api/plan/reset/"), body)
            return code, json.dumps(reply).encode(), "application/json"
        if path == "/api/cloud":  # the ☁️ chip's Start / Stop
            try:
                return 200, json.dumps(cloudbox.act(ai.CONFIG, str(body.get("action") or ""))).encode(), "application/json"
            except Exception as exc:
                return 200, json.dumps({"on": True, "state": "unknown", "error": str(exc)[:200]}).encode(), "application/json"
        if path == "/api/credits/balance":  # the credits left as read in the Claude Console, typed into the usage card
            import apicredits
            try:
                return 200, json.dumps({"api": apicredits.set_balance(ai, body.get("balance"))}).encode(), "application/json"
            except (TypeError, ValueError):
                return 400, json.dumps({"msg": "That isn't an amount."}).encode(), "application/json"
        if path == "/api/plan":  # Claude's numbers typed into the usage card, for the estimate it falls back on
            import plan
            num = lambda k: float(body[k]) if str(body.get(k) or "").strip() else None
            r = plan.calibrate(num("five"), num("week"), body.get("reset") or None)
            return 200, json.dumps({"entry": r["entry"], "now": plan.usage()}).encode(), "application/json"
        if path == "/api/themes/favourite":  # the star on a theme in the window's theme list
            import themes
            try:
                return 200, json.dumps({"favourites": themes.set_favourite(str(body.get("name") or ""),
                                                                          bool(body.get("on")))}).encode(), "application/json"
            except ValueError as exc:
                return 404, json.dumps({"msg": str(exc)}).encode(), "application/json"
        if path == "/api/chatgpt/login":  # Sign in: in the browser on the Mac, or with a code on any device
            import codex_agent
            found = codex_agent.start_login(bool(body.get("device")))
            ok = found.get("state") in ("waiting", "done")
            return (200 if ok else 500), json.dumps({"state": found.get("state"), "url": found.get("url"),
                                                     "code": found.get("code"), "device": bool(body.get("device")),
                                                     "msg": found.get("error") or ""}).encode(), "application/json"
        if path == "/api/away":  # Away: started (the pop, or a typed "brb 10 min"), back, or +10 min (phonequeue.py)
            import phonequeue
            code, reply = phonequeue.page_post_away(ai, body if isinstance(body, dict) else {})
            return code, json.dumps(reply).encode(), "application/json"
        if path == "/api/phonequeue":  # the queue strip's Go ahead / Wait 10 min
            import phonequeue
            code, reply = phonequeue.page_post_queue(ai, body if isinstance(body, dict) else {})
            return code, json.dumps(reply).encode(), "application/json"
        if path in ("/api/devices/rename", "/api/devices/connect"):  # the Devices sheet's ✎ and Connect
            import devices
            serial = str(body.get("serial") or "")[:80]
            if path.endswith("rename"):
                ok = devices.rename(ai.RUNS, serial, str(body.get("name") or ""))
                code, reply = (200, {"msg": "Renamed."}) if ok else (404, {"msg": "ai doesn't know that device."})
            else:
                code, reply = 200, {"msg": devices.connect(serial)}
            return code, json.dumps(reply).encode(), "application/json"
        if path in ("/api/project/tidy", "/api/project/recover", "/api/project/ship"):  # the project sheet's buttons
            import projectsheet
            folder = projectsheet.folder_of(ai, str(body.get("p") or ""))
            if not folder:
                code, reply = 404, {"msg": "That project isn't there any more."}
            else:
                act = {"tidy": projectsheet.tidy, "recover": projectsheet.recover, "ship": projectsheet.start_ship}
                code, reply = act[path.rsplit("/", 1)[1]](ai, folder)
            return code, json.dumps(reply).encode(), "application/json"
        m = re.fullmatch(r"/api/board/([0-9a-f]{16})/(pick|send)", path)
        if m:  # the draft board's marks and Send picks (drafts.py)
            import drafts
            bid = m.group(1)
            board = drafts.load(ai.RUNS, bid)
            if not board:
                code, reply = 404, {"msg": "That board is gone."}
            elif m.group(2) == "pick":
                got = drafts.pick(ai.RUNS, bid, str(body.get("name") or ""), body.get("verdict"), body.get("comment"))
                code, reply = (200, {"picks": got.get("picks", {})}) if got else (404, {"msg": "That draft isn't on the board."})
            else:
                view = ai.find_view(board.get("chat") or "")
                if not view:
                    code, reply = 404, {"msg": "The chat these drafts came from is gone."}
                else:
                    code, reply = send(ai, view, {"text": drafts.picks_message(board), "confirm_cost": True})  # Send picks is the go-ahead
                    if code == 200:
                        import safefile
                        now = time.time()
                        safefile.update_json(drafts._path(ai.RUNS, bid), lambda b: b.update(sent=now), indent=1)
                        reply = {**reply, "sent": now}
            return code, json.dumps(reply).encode(), "application/json"
        if re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/catchup", path):  # the ⋯ menu's Catch me up (catchup.py)
            code, reply = catch_up(ai, path.split("/")[3])
            return code, json.dumps(reply).encode(), "application/json"
        if re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/recap", path):  # opened or came back to: the recap card (recap.py)
            code, reply = recap_for(ai, path.split("/")[3], body)
            return code, json.dumps(reply).encode(), "application/json"
        if path == "/api/running/stop":  # a Running row's ■ Stop (running.py)
            import running
            code, reply = running.stop(ai.RUNS, str(body.get("kind") or ""), str(body.get("key") or "")[:200])
            _RUNNING["at"] = 0.0  # the next read is fresh: the row goes at once
            return code, json.dumps(reply).encode(), "application/json"
        if path == "/api/project/loose":  # a loose end's ✓, ✕ or ▶ (openlist.py)
            import projectsheet
            folder = projectsheet.folder_of(ai, str(body.get("p") or ""))
            code, reply = (404, {"msg": "That project isn't there any more."}) if not folder else \
                projectsheet.loose(ai, folder, [str(i) for i in body["ids"]][:MAX_LOOSE_PICK] if isinstance(body.get("ids"), list)
                                   else str(body.get("id") or ""), str(body.get("action") or ""))
            return code, json.dumps(reply).encode(), "application/json"
        if path == "/api/new":
            folder = project_from(str(body.get("folder") or ""))
            code, reply = (404, {"msg": "That project isn't there any more."}) if not folder else new_chat(ai, folder, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/rename", path):  # the ✎ beside the chat's name
            view = ai.find_view(path.split("/")[3])
            if not view:
                code, reply = 404, {"msg": "That chat is gone."}
            else:
                raw = "".join(ch for ch in str(body.get("title") or "") if ch.isprintable() or ch.isspace())
                title = " ".join(raw.split())[:80].strip()  # empty: back to its own name (its topic or first ask)
                ai.set_chat(view, title=title)
                code, reply = 200, {"name": ai.job_name({**view, "title": title}), "title": title}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/pin", path):  # the pin in the chat's header or its list row
            view = ai.find_view(path.split("/")[3])
            if not view:
                code, reply = 404, {"msg": "That chat is gone."}
            else:
                on = bool(body.get("on"))
                ai.set_chat(view, pinned=on)
                code, reply = 200, {"pinned": on}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/cardhide", path):  # the list's Needs you card swiped away (or Undo)
            # (Rohit, 2026-11-28: "Need a way to swipe or cancel needs you... I don't wanna even reply otherwise just
            # takes up space"): the card goes, the chat and its question stay; a new question shows its card again
            view = ai.find_view(path.split("/")[3])
            key = str(body.get("q") or "")[:16]
            if not view or view.get("kind") != "ai":
                code, reply = 404, {"msg": "That chat is gone."}
            elif key and not re.fullmatch(r"[0-9a-f]{8}", key):
                code, reply = 400, {"msg": "Not a question's key."}
            else:
                ai.chats.update(ai.RUNS, view["chat"], card_hidden=key or None)
                ai._VIEWS["at"] = 0.0
                code, reply = 200, {"hidden": key}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/archive", path):  # Archive / Bring back (list row, header, long-press)
            view = ai.find_view(path.split("/")[3])
            on = bool(body.get("on"))
            if not view:
                code, reply = 404, {"msg": "That chat is gone."}
            elif on and ai.state_of(view) == "running":
                code, reply = 409, {"msg": "It's still running. Archive it once it finishes, or stop it first."}
            else:
                ai.set_chat(view, archived=on)
                if on:
                    unpark(ai, view)
                code, reply = 200, {"archived": on}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/allow", path):  # the allow card: Allow once / Always allow / Don't
            code, reply = allow_answer(ai, ai.find_view(path.split("/")[3]), str(body.get("id") or ""),
                                       str(body.get("answer") or ""))
        elif path == "/api/allowed/remove":  # Settings › Allowed commands: one rule's Remove
            import allowask
            gone = allowask.remove_rule(str(body.get("kind") or ""), str(body.get("place") or ""))
            code, reply = (200 if gone else 404), {"allowed": allowask_rules(), "msg": "Removed: it asks you again."
                                                   if gone else "That rule isn't saved any more."}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/limitwait", path):  # the plan-limit note's Carry on now / Don't
            code, reply = limit_wait_action(ai, ai.find_view(path.split("/")[3]), str(body.get("action") or ""))
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/remind", path):  # Remind me: 3h, tonight, tomorrow, a time he picked, or off
            view = ai.find_view(path.split("/")[3])
            choice = str(body.get("when") or "")
            if not view:
                code, reply = 404, {"msg": "That chat is gone."}
            elif choice == "off":
                ai.set_reminder(view, None)
                code, reply = 200, {"remind": None, "msg": "Reminder off."}
            else:  # a named choice, or the exact time a day and time he picked (reminder_at)
                at, why = reminder_at(ai, body, ("3h", "tonight", "tomorrow"))
                if not at:
                    code, reply = 400, {"msg": why}
                else:
                    words = ai.when_words(at, tz_minutes=body.get("tz"), zone=body.get("zone"))
                    ai.set_reminder(view, at)
                    code, reply = 200, {"remind": {"at": at, "words": words}, "msg": f"I'll remind you {words}."}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/remind-line", path):  # a reminder about a line he selected
            view = ai.find_view(path.split("/")[3])
            text = " ".join(str(body.get("text") or "").split())
            if not view or view.get("kind") != "ai":
                code, reply = 404, {"msg": "That chat is gone." if not view else "Reminders about a line work in ai's own chats."}
            elif body.get("off"):
                gone = ai.drop_line_reminder(view["chat"], str(body.get("id") or ""))
                code, reply = (200, {"msg": "Reminder off."}) if gone else (404, {"msg": "That reminder is gone already."})
            elif len(text) < 2:
                code, reply = 400, {"msg": "Select the line to be reminded of first."}
            else:  # a named choice, or the exact time a day and time he picked (reminder_at)
                at, why = reminder_at(ai, body, ("1h", "3h", "tonight", "tomorrow"))
                if not at:
                    code, reply = 400, {"msg": why}
                else:
                    words = ai.when_words(at, tz_minutes=body.get("tz"), zone=body.get("zone"))  # (his zone: ai cloud is on UTC)
                    rem = ai.add_line_reminder(view["chat"], text, at)
                    short = rem["text"] if len(rem["text"]) <= 60 else rem["text"][:57].rstrip() + "…"
                    code, reply = 200, {"reminder": {**rem, "words": words}, "msg": f"I'll remind you {words}: “{short}”"}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/aside", path):  # a side question: never steers the job (aside.py)
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else ask_aside(ai, view, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/wakeup", path):  # Cancel on a chat's own wake-up (wakeups.py)
            view = ai.find_view(path.split("/")[3])
            if not view or view.get("kind") != "ai":
                code, reply = 404, {"msg": "That chat is gone."}
            else:
                import wakeups
                got = wakeups.cancel(ai.RUNS, view["chat"], str(body.get("id") or ""))
                ai._views_changed()
                code, reply = {"cancelled": (200, {"msg": "Wake-up cancelled."}),
                               # its process already has it (wakeups.claim): saying "cancelled" would be untrue
                               "starting": (409, {"msg": "It's starting now: stop the chat instead."})}.get(
                    got, (404, {"msg": "That wake-up is gone already."}))
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/edit", path):  # your latest message, corrected
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else edit_latest(ai, view, body)
            answered(ai, view, code)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/live", path):  # Model or Effort changed while it works
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else live_switch(ai, view, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/team", path):  # the Team chip: Claude and ChatGPT together
            view = ai.find_view(path.split("/")[3])
            if not view or view.get("kind") != "ai":
                code, reply = 404, {"msg": "Team mode is for chats run in ai (a Claude app chat: reply first)."}
            else:
                on = bool(body.get("on"))
                ai.chats.update(ai.RUNS, view["chat"], team=on, **({} if on else {"plan_state": None}))  # (planning ends)
                ai._VIEWS["at"] = 0.0
                other = team_name(ai, view)
                working = ai.state_of(view) == "running"  # (switched on mid-run: this run is reviewed when it ends, ai.run_job)
                code, reply = 200, {"team": on, "msg": (f"Team mode on: {other} reviews this run when it finishes." if on and working
                                                        else f"Team mode on: {other} reviews the work from your next message."
                                                        if on else "Team mode off.")}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/handoff", path):  # the joint plan card: the teammate builds it
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view or view.get("kind") != "ai" else handoff(ai, view, body)
            answered(ai, view, code)
        elif path == "/api/device-link":  # Settings › Sign in another device
            code, reply = device_link(ai)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/move", path):  # Move to ai cloud (cloudmove.py), in its own process
            view = ai.find_view(path.split("/")[3])
            if not view or view.get("kind") != "ai":
                code, reply = 404, {"msg": "Only ai's own chats can move to ai cloud."}
            elif not cloudbox.settings(ai.CONFIG):
                code, reply = 400, {"msg": "ai cloud isn't set up here."}
            elif view.get("engine") == "gemini":  # agy keeps its conversation in its own store, and the box has no agy
                code, reply = 400, {"msg": "Gemini chats stay on this Mac for now: ai cloud has no Gemini (Antigravity) sign-in."}
            else:  # move (to ai cloud), back (to this Mac), check (after a move that was cut off)
                action = {"move": "send", "back": "fetch_back", "check": "check"}.get(str(body.get("action") or "move"))
                if not action:
                    code, reply = 400, {"msg": "move, back or check"}
                elif not cloudmove.start_job(ai.RUNS, view["chat"], action):
                    code, reply = 409, {"msg": "It's already moving."}
                else:
                    code, reply = 200, {"msg": "Moving."}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/decision", path):  # Ask both: 📌 pin (or unpin) a joint answer
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view or view.get("kind") != "ai" else pin_decision(ai, view, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/fresh", path):  # Start fresh from a summary (start_fresh)
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else start_fresh(ai, view, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/takeover", path):  # Team: the teammate takes over the work
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view or view.get("kind") != "ai" else takeover(ai, view, body, tap=True)
            answered(ai, view, code)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/plan", path):  # 🧭 Planning chip: stop planning this chat
            view = ai.find_view(path.split("/")[3])
            if not view or view.get("kind") != "ai":
                code, reply = 404, {"msg": "That chat is gone."}
            else:
                ai.chats.update(ai.RUNS, view["chat"], plan_state=None)
                ai._VIEWS["at"] = 0.0
                code, reply = 200, {"msg": "Planning stopped: your next message is a normal one."}
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/peer-urgent", path):  # ⚡ on another chat's waiting message
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else make_peer_urgent(ai, view)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/worker", path):  # the war room: one worker's controls
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else worker_control(ai, view, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/urgent", path):  # "Make urgent" on a message still waiting
            view = ai.find_view(path.split("/")[3])
            code, reply = (404, {"msg": "That chat is gone."}) if not view else make_urgent(ai, view, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/helpers", path):  # the Helpers chip (helpers.py)
            code, reply = set_helpers(ai, path.split("/")[3], body)
        elif path == "/api/helpers":  # ... for a new chat
            code, reply = set_helpers(ai, None, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/teammate", path):  # the teammate picker (Team mode)
            code, reply = set_mate(ai, path.split("/")[3], body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/second", path):  # ... its "Second opinion at the end"
            code, reply = set_second(ai, path.split("/")[3], body)
        elif re.fullmatch(r"/api/rules/[0-9a-f]{6,16}", path):  # a Suggested rule card: add, put away, undo
            import lessons
            got = lessons.act(ai, path.split("/")[3], str(body.get("action") or ""), str(body.get("text") or ""),
                              str(body.get("where") or ""))
            code, reply = (200 if got["ok"] else 400), got
        elif path == "/api/alarmy/connect":  # Settings › Connect Alarmy: the remote page, asked to let ai set alarms
            import alarmy
            import remote
            base = (remote.base_url(ai.CONFIG) or "").rstrip("/")
            https = base if base.startswith("https://") else ""
            if not https:  # the Tailscale https address the installed app uses (remote.py keeps it here)
                try:
                    https = str(json.loads((ai.RUNS / "remote-https.json").read_text()).get("url") or "").rstrip("/")
                except (OSError, ValueError):
                    https = ""
            code, reply = (200, {"url": alarmy.connect_url(https)}) if https.startswith("https://") and "." in https else \
                (400, {"msg": "ai's https (Tailscale) address isn't set up, which the Alarmy page needs."})
        elif path == "/api/alarmy/disconnect":
            import alarmy
            alarmy.disconnect()
            code, reply = 200, {"msg": "ai won't set alarms any more."}
        elif path == "/api/push/sw":  # a phone's sw.js says its version (web/sw.js): clears go only to those that know them
            import webpush
            ok = webpush.mark_sw(ai.RUNS, str(body.get("endpoint") or ""), int(body.get("v") or 0))
            code, reply = (200, {"ok": True}) if ok else (404, {"ok": False, "msg": "That phone isn't subscribed."})
        elif path == "/api/push/subscribe":  # this phone gets ai's own notifications (webpush.py), with a first one
            import webpush
            try:
                n = webpush.subscribe(ai.RUNS, body.get("sub") or {}, str(body.get("device") or ""))
                import remote
                ping = remote.ping_action(ai)
                got = webpush.send(ai.RUNS, {"title": "Notifications from ai are on",
                                             "body": "This is how ai will reach you: its own name and mark, your "
                                                     "project's icon here, no ntfy.", "url": "/", "tag": "ai-hello",
                                             "actions": [{"label": "Try a button", "post": ping["url"]}] if ping else []})
                code, reply = 200, {"ok": True, "phones": n, "sent": got["sent"], "errors": got["errors"],
                                    "msg": "ai's own notifications are on for this phone." if got["sent"] else
                                    "Saved, but the first notification didn't go: " + "; ".join(got["errors"])[:200]}
            except ValueError as exc:
                code, reply = 400, {"ok": False, "msg": f"That isn't a push subscription ({exc})."}
        elif re.fullmatch(r"/api/bar/[0-9a-f-]{6,40}", path):  # 🎯 his finish bar: × clears it (older chats: full ids)
            import finishbar
            gone = finishbar.clear(path.split("/")[3], ai.RUNS, "cleared by him")
            code, reply = 200, {"ok": True, "msg": "Finish bar cleared." if gone else "There was no finish bar."}
        elif re.fullmatch(r"/api/safety/[0-9a-f]{10}", path):  # 🛟 put back what a git command discarded
            import safetynet
            got = safetynet.restore(path.split("/")[3])
            code, reply = (200 if got["ok"] else 400), got
        elif re.fullmatch(r"/api/gdoc-ask/[0-9a-f]{10}", path):  # Allow / Not now on changing his own Google Doc
            import gdocs
            got = gdocs.decide(path.split("/")[3], str(body.get("action") or ""))
            code, reply = (200 if got["ok"] else 400), got
        elif re.fullmatch(r"/api/share/[0-9a-f]{10}", path):  # a 🔗 note for an earlier chat: Send or Not now
            import history
            got = history.decide(path.split("/")[3], str(body.get("action") or ""))
            code, reply = (200 if got["ok"] else 400), got
        elif path == "/api/settings":  # the Settings page: one setting at a time
            code, reply = save_settings(ai, body)
        elif path == "/api/prompts":  # save, edit, rename or delete one of his saved prompts (prompts.py)
            import prompts
            code, reply = prompts.act(body)
        elif path == "/api/about":  # Settings › About me: what Ask both's engines know about him (team.ask_memory)
            import team
            kept, cut = team.save_about_me(str(body.get("text") or ""))
            code, reply = 200, {"about": kept, "msg": (f"Saved. It was cut to {team.ABOUT_MAX} characters." if cut else
                                                       "Saved: Ask both uses it from the next question.") if kept else "Cleared."}
        elif path == "/api/memory/import":  # Settings: what ChatGPT or Claude remembers, pasted in (team.import_lines)
            import team
            if "facts" in body:  # the ones he kept
                team.LAST_DROPPED[0] = 0
                saved = team.import_facts(body.get("facts") or [], str(body.get("source") or ""))
                dropped = team.LAST_DROPPED[0]
                code, reply = 200, {"memories": team.learned(), "saved": saved, "dropped": dropped,
                                    "msg": (f"Remembered {len(saved)} new {'fact' if len(saved) == 1 else 'facts'}." if saved
                                            else "Nothing new: Ask both remembers all of those already.") +
                                           (f" Ask both keeps {team.MEMORY_MAX}, so the {dropped} oldest were let go." if dropped else "")}
            else:
                items = team.import_preview(str(body.get("text") or "")[:60000])
                code, reply = 200, {"items": items, "msg": "" if items else
                                    "No facts found. Paste the list ChatGPT or Claude gave you, one fact per line."}
        elif path == "/api/memory/export/close":  # Settings: done with an export's facts (saved, or not wanted)
            import memimport
            memimport.close(str(body.get("job") or ""))
            code, reply = 200, {}
        elif path == "/api/memory/forget":  # Settings › About me: a remembered fact he says is wrong
            import team
            gone = team.forget(str(body.get("fact") or ""))
            code, reply = (200 if gone else 404), {"memories": team.learned(), "msg": "Forgotten." if gone else "That isn't remembered."}
        elif path == "/api/teammate":  # ... for a new chat: becomes the default
            code, reply = set_mate(ai, None, body)
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/speed", path):  # a ChatGPT chat's Fast chip
            view = ai.find_view(path.split("/")[3])
            if not view or view.get("kind") != "ai" or view.get("engine") != "chatgpt":
                code, reply = 404, {"msg": "Speed is for ChatGPT chats run in ai."}
            elif body.get("speed") not in ai.SPEEDS:
                code, reply = 400, {"msg": "Choose normal or fast."}
            else:
                code, reply = 200, set_speed(ai, view, body["speed"])
        elif re.fullmatch(r"/api/chat/[A-Za-z0-9-]+/billing", path):  # the Plan / Credits chip
            view = ai.find_view(path.split("/")[3])
            if not view:
                code, reply = 404, {"msg": "That chat is gone."}
            elif body.get("billing") not in ai.BILLINGS:
                code, reply = 400, {"msg": "Choose plan or credits."}
            else:
                ai.set_billing(view, body["billing"])
                code, reply = 200, {"billing": body["billing"], "msg": "This chat now runs on your Claude plan."
                                    if body["billing"] == "plan" else "This chat now runs on your API credits."}
        else:
            m = re.fullmatch(r"/api/chat/([A-Za-z0-9-]+)/send", path)
            if not m:
                return None
            view = ai.find_view(m.group(1))
            code, reply = (404, {"msg": "That chat is gone."}) if not view else send(ai, view, body)
    except SystemExit as exc:  # ai.start refused (the project is busy, or gone)
        code, reply = 409, {"msg": str(exc).split(" Watch it:")[0]}
    except Exception as exc:  # never leave the page with an empty reply
        import traceback
        traceback.print_exc()
        code, reply = 500, {"msg": f"Something went wrong on the Mac: {exc}"}
    return code, json.dumps(reply).encode(), "application/json"
