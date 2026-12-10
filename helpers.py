"""Helper agents (Rohit, 2026-11-11: "fable 5.2 medium or whatever i choose as orchestrator and they guide child agents").

In a Claude chat the lead may hand pieces of the job to helper agents (Claude Code's Agent tool), which work at the same
time and report back. Rohit sets, per chat (the Helpers chip) or for new chats (Settings): how many may work at once
(0 is off), their model ("" is the lead's own) and their effort ("" is that model's recommended level). The lead decides
each time whether a job needs any, and how many up to that limit.

Helpers read and search, with shell commands that only read (Gate.guard holds them to it: no builds, no phone, nothing
that changes a file). The lead makes every change and runs every build and phone step, so two helpers can't fight over
a file, Gradle or the device. They can't start helpers of their own or ask Rohit anything. ai's safety hooks see each
helper's steps too.

Workers (Rohit, 2026-11-22: "main agent being big frontier models like fable orchestration planning work… and then
giving work to other models like opus sonnet gpt gemini to do"): the same pick, grown. He also picks whether they may
edit ("edit") and which models the lead may give work to ("workers": any Claude, ChatGPT or Gemini model, each with its
effort). A Claude worker is still Claude Code's Agent tool, one kind per ticked Claude model; a ChatGPT or Gemini worker
is ai's give_task tool (workers.py). Workers that edit change files and run commands that check their work; builds,
the phone, installs and git stay the lead's (Gate.guard), and two workers never change the same file (Gate.claim).
The lead plans, hands out, checks each report and pulls it together, all inside its own turn: no other chats, no
server pass.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

MAX = 5  # the most he can pick
NAME = "helper"  # a helper that only reads (Claude Code's own kinds are switched off)
WORKER = "worker"  # a worker that edits
MAX_MODELS = 8  # the most models he can tick
TASK_TOOL = "give_task"  # a ChatGPT or Gemini worker (workers.py)

HELPER_PROMPT = (
    "You are a helper: the lead agent working for Rohit sent you on one piece of a job. Do only that piece, then "
    "report back to the lead: what you found (file paths with line numbers), what you ran and what it showed, and what "
    "you couldn't check. Read and search: Read, Glob, Grep, and shell commands that only read (rg, grep, git log/diff/"
    "show, cat, sed -n, head, tail, ls, find, jq). Anything else is refused: no builds or tests (Gradle), no adb or "
    "phone, no scripts, nothing that writes, moves or deletes a file, installs or commits. If the piece needs one of "
    "those, say so in your report and the lead runs it. You can't ask Rohit anything; if the piece can't be done, say "
    "why. Keep the report short and concrete: the lead reads it, not Rohit.")

WORKER_PROMPT = (
    "You are a worker: the lead agent working for Rohit gave you one piece of a job. Do only that piece, then report "
    "back to the lead. You may read, search, edit and create files, and run commands that check your own work (unit "
    "tests, a script, a linter). Refused, because the lead does them once after every worker has reported: Gradle "
    "builds, adb and anything on the phone, installs on a device, git commands that change anything (commit, push, "
    "checkout, reset, stash…), and starting other agents, releases or installers. Other workers are changing other files at the same time: change only the files your task names, "
    "and change them with your edit tools, not with shell commands (sed -i, cat >, a script that rewrites them): ai "
    "keeps two workers off one file by watching the edits. "
    "If you need a change in another file, or an edit is refused because another worker is changing that file, leave "
    "it and say so in your report. Don't edit CASES.md, AGENTS.md, CLAUDE.md or notes: put the cases you'd add in your "
    "report. You can't ask Rohit anything; if the piece can't be done, say why. End with a short, concrete report for "
    "the lead, not Rohit: each file you changed and what changed in it, what you ran and what it showed, what you "
    "couldn't check, and what the lead must still do (a build, a phone test).")

WORKER_NO = ("Not run: a worker edits files and runs checks of its own work; {what} the lead's, once after every worker "
             "has reported. Say in your report what should be run and why.")
CLAIMED_NO = ("Not changed: {other} is changing {path} right now, and two workers never change the same file. Leave it "
              "and say in your report what you needed there; the lead decides.")
OUTSIDE_NO = "Not changed: {path} is outside this job's folder ({folder}). A worker changes files inside it only."
# A worker's shell step that is the lead's. Judged by the command each part runs, not by a word anywhere in it (the
# xhigh review, 2026-11-22: `cat app/build.gradle.kts`, `rg adb src` and `git stash list` were refused). A command ai
# can't read that way (sh -c '…', eval, $(…), xargs) is judged by its words, as before.
BUILD_TOOLS = {"adb", "gradle", "gradlew", "fastboot", "xcodebuild", "emulator"}
# other agents, releases and installers: a worker never starts those (ai's own install.sh is live the moment it runs)
OTHER_TOOLS = {"claude", "codex", "agy", "gemini", "gh", "ai", "wrangler", "firebase", "gcloud", "aws", "launchctl",
               "install.sh", "brew", "sudo"}
LEADING = {"env", "command", "exec", "time", "nohup", "caffeinate", "builtin"}
GIT_READS = {"status", "diff", "log", "show", "blame", "grep", "ls-files", "rev-parse", "describe", "shortlog",
             "cat-file", "ls-tree", "merge-base", "rev-list", "name-rev", "for-each-ref", "show-ref", "reflog",
             "help", "version", "check-ignore", "whatchanged", "count-objects", "var", "diff-tree", "diff-files",
             "diff-index", "show-branch", "range-diff", "cherry", "annotate", "verify-commit", "ls-remote"}
GIT_WORDS_ANY = re.compile(r"\bgit\b[^|;&\n]*?(?<![\w./-])(commit|push|pull|fetch|tag|merge|rebase|cherry-pick|reset|"
                           r"checkout|switch|stash|restore|revert|am|apply|add|rm|mv|branch|update-ref|worktree|clean|"
                           r"init|clone)(?![\w./-])")
BUILD_WORDS_ANY = re.compile(r"\badb\b|\bgradlew?\b|\bfastboot\b|\bxcodebuild\b")
WRAPPED = re.compile(r"\b(?:ba|z)?sh\s+-\w*c\b|\beval\b|\bxargs\b|\$\(|`|\bfind\b[^|;&]*-exec")
SHELL_SCRIPTS = (".sh", ".bash", ".zsh", ".command")


SHELL_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "fi", "done", "(", ")", "time"}
# wrappers that run the command after their own words: how many value words follow each option-less form
WRAPPERS_WITH_VALUE = {"timeout": 1, "gtimeout": 1, "stdbuf": 0, "nice": 0, "ionice": 0, "xcrun": 0, "arch": 0}


def _command_of(words: list[str]) -> tuple[str, list[str], str]:
    """A simple command's program (its file name), the words after it, and the program as written: past VAR=x,
    shell keywords (then, do, !, a bracket) and wrappers like env, time, nice -n 5 or timeout 60."""
    k = 0
    while k < len(words):
        w = words[k].lstrip("({")
        if not w or w in SHELL_KEYWORDS or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w) or w in LEADING:
            k += 1
            continue
        name = w.rsplit("/", 1)[-1]
        if name in WRAPPERS_WITH_VALUE:
            k += 1
            while k < len(words) and words[k].startswith("-"):  # its options, each with its value where it's apart
                k += 2 if re.fullmatch(r"-[a-zA-Z]", words[k]) and k + 1 < len(words) and not words[k + 1].startswith("-") \
                    and name != "stdbuf" else 1
            k += WRAPPERS_WITH_VALUE[name]
            continue
        if k and words[k - 1] in LEADING and w.startswith("-"):
            k += 1
            continue
        return name, words[k + 1:], w
    return "", [], ""


def _git_changes(rest: list[str]) -> bool:
    """A git command's words after `git`: does it change anything (the repository, the index, the files)?"""
    k = 0
    while k < len(rest):  # git's own options before the subcommand
        w = rest[k]
        if w in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            k += 2
        elif w.startswith("-"):
            k += 1
        else:
            break
    if k >= len(rest):
        return False  # `git`, `git --version`
    sub, args = rest[k], rest[k + 1:]
    if sub in GIT_READS:
        return False
    plain = [a for a in args if not a.startswith("-")]
    if sub == "branch":  # listing: no name given, and no flag that deletes, moves, copies or sets
        return bool(plain) and not any(a in ("--list", "-l", "--contains", "--merged", "--no-merged", "--points-at")
                                       for a in args) or any(re.fullmatch(r"-[a-zA-Z]*[dDmMcCu][a-zA-Z]*", a) or a in (
                                           "--delete", "--move", "--copy", "--set-upstream-to", "--unset-upstream",
                                           "--edit-description") for a in args)
    if sub == "stash":
        return not (plain[:1] and plain[0] in ("list", "show"))
    if sub == "tag":
        return bool(plain) and not any(a in ("-l", "--list", "--contains", "--points-at", "-n") or
                                       re.fullmatch(r"-n\d*", a) for a in args) or any(a in ("-d", "--delete") for a in args)
    if sub == "remote":
        return bool(plain) and plain[0] not in ("show", "get-url")
    if sub == "worktree":
        return plain[:1] != ["list"]
    if sub == "config":
        return not any(a in ("--get", "--get-all", "--list", "-l", "--get-regexp") for a in args)
    return True


READ_ONLY_NO = ("Not run: a helper only reads (rg, grep, git log/diff/show, cat, sed -n, head, tail, ls, find, jq). Builds, "
                "tests, adb and the phone, scripts and anything that changes a file are the lead's: say in your report "
                "what should be run and why.")

LEAD_HELD = ("Not written yet: Rohit turned workers on so that they write the code and you lead, and no worker has "
             "started in this run. Give this piece to a worker now (write its task in full). If the whole change "
             "really is only a few lines, or this file is yours (a note, CASES.md, a task for a worker), run this "
             "step again unchanged: it goes through, and say in your answer that you did it yourself and why.")
LEAD_HELD_LINES = 15  # a change this small is the lead's own without a word

FULL = ("{n} {word}{s} {are} already working, the most Rohit allows at once in this chat. Wait for one to report, then "
        "start the next.")


def picks_file(runs: Path) -> Path:
    return runs / "helper-picks.json"


def _picks(runs: Path) -> dict:
    try:
        got = json.loads(picks_file(runs).read_text())
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _workers(pick: dict) -> list[dict]:
    """The models he ticked, each {"model", "effort"}; an old pick's one model counts as its only one."""
    got, seen = [], set()
    listed = pick.get("workers")
    if not isinstance(listed, list):
        listed = [{"model": pick.get("model"), "effort": pick.get("effort")}] if pick.get("model") else []
    for w in listed:
        if not isinstance(w, dict):
            continue
        model = str(w.get("model") or "").strip()
        if not model or model in seen:
            continue
        seen.add(model)
        got.append({"model": model, "effort": str(w.get("effort") or "")})
    return got[:MAX_MODELS]


def _clean(pick: dict) -> dict:
    try:
        n = max(0, min(MAX, int(pick.get("n") or 0)))
    except (TypeError, ValueError):
        n = 0
    workers = _workers(pick)
    # "model" and "effort": the first ticked model, as picks were before workers (2026-11-22); "" is the lead's own
    return {"n": n, "model": workers[0]["model"] if workers else "",
            "effort": workers[0]["effort"] if workers else str(pick.get("effort") or ""),
            "edit": bool(pick.get("edit")), "workers": workers}


def _default(config: dict) -> dict:
    return _clean({"n": config.get("helpers"), "model": config.get("helper_model"), "effort": config.get("helper_effort"),
                   "edit": config.get("helper_edit"), "workers": config.get("helper_workers") or None})


def choice(runs: Path, chat: str | None, config: dict) -> dict:
    """{"n", "model", "effort", "edit", "workers", "picked"} for this chat. picked: "chat" (its own) or "" (Settings ›
    New chats › Workers: a chat with no pick of its own, and the new-chat screen).

    No shared slots (the intense review, 2026-11-22). Before, a new-chat screen's pick sat in one "_new" entry here
    until its chat started, and anything else starting a chat first took it: Rohit's first Workers chat began with
    none. And a chat with no pick took "_last", the last pick made in any chat: some 350 older chats would have
    been given another chat's helpers. Now a screen's pick stays on that screen and is sent with its message
    (ai.start workers_pick), and a chat with no pick has the setting."""
    data = _picks(runs)
    pick_ = data.get(chat) if chat else None
    if isinstance(pick_, dict) and "n" in pick_:
        return {**_clean(pick_), "picked": "chat"}
    return {**_default(config), "picked": ""}


def _update(runs: Path, change) -> None:
    """helper-picks.json changed under a lock and written by rename: the server's threads and each job's process
    all write it (the review: two saves at once could lose a pick or tear the file)."""
    import safefile
    runs.mkdir(parents=True, exist_ok=True)

    def go(data):
        for k in ("_new", "_last"):  # the shared slots of before: gone
            data.pop(k, None)
        change(data)
    safefile.update_json(picks_file(runs), go, indent=1)


def pick(runs: Path, chat: str | None, n, model: str = "", effort: str = "", edit: bool = False,
         workers: list | None = None) -> dict:
    """Keep a chat's choice. workers: the models he ticked ([{"model", "effort"}]); without it, the one model (as
    before workers). No chat: nothing is kept (a new-chat screen's pick lives on that screen); the pick comes back
    checked, for a page that still asks."""
    got = _clean({"n": n, "model": model, "effort": effort, "edit": edit, "workers": workers})
    if chat:
        _update(runs, lambda data: data.__setitem__(chat, got))
    return got


def adopt_new(runs: Path, chat: str, config: dict) -> dict:
    """A chat just made without a pick sent with its message (the CLI, a queue, a takeover): the setting, as its own."""
    got = _default(config)
    _update(runs, lambda data: data.__setitem__(chat, got))
    return got


def forget_new(runs: Path) -> None:
    """(Kept for a page from before: there is no shared new-chat pick to forget any more.)"""
    if any(k in _picks(runs) for k in ("_new", "_last")):
        _update(runs, lambda data: None)


def allowed(tool: str, inp: dict) -> bool:
    """What a helper may do: read and search, with shell commands that only read."""
    if tool in ("Read", "Glob", "Grep"):
        return True
    if tool == "Bash":
        import team
        return team.reads_only(str((inp or {}).get("command") or ""))
    return False


def tools_for(can_run: bool) -> list[str]:
    return ["Read", "Glob", "Grep"] + (["Bash"] if can_run else [])


def model_for(model: str, lead_model: str) -> str:
    return model or lead_model


def effort_for(effort: str, model: str) -> str | None:
    import chats
    return effort or chats.recommended_effort(model)


def _short(model: str) -> str:
    """A model's word in a kind's name: claude-sonnet-5-5 -> sonnet, claude-fable-5-2 -> fable."""
    m = re.match(r"claude-([a-z]+)", model or "")
    return m.group(1) if m else re.sub(r"[^a-z0-9]+", "-", (model or "x").lower()).strip("-")


def plan(pick: dict, lead_model: str, can_run: bool, can_edit: bool, lead_engine: str = "claude") -> dict:
    """What a Claude job gets from the chat's pick: {"n", "edit", "kinds": {name: {"model", "effort"}} (Claude workers,
    by the Agent tool's kind), "outside": [{"id", "model", "effort", "engine"}] (ChatGPT and Gemini workers, by
    give_task's worker)}. Nothing ticked: one kind on the lead's own model. Only ChatGPT or Gemini models ticked: no
    Claude worker at all (the medium review, 2026-11-22: he ticks only GPT to keep work off his Claude plan, and the
    lead could still start sub-agents on its own model). A read-only job's workers only read."""
    import chats
    edit = bool(pick.get("edit")) and can_edit and can_run
    base = WORKER if edit else NAME
    claude, outside = [], []
    for w in pick.get("workers") or []:
        # Claude Code's own sub-agents (the Agent tool) are only a Claude lead's helpers that read. Every worker
        # that edits, a Claude one too, is a give_task worker: a sub-agent ends with its lead's step, so an urgent
        # message of his threw its work away (2026-11-22); a give_task worker carries on (workers.Pool). And a
        # ChatGPT or Gemini lead has no Agent tool at all
        (claude if chats.engine_of(w["model"]) == "claude" and lead_engine == "claude" and not edit else outside).append(w)
    if not claude and not outside:  # nothing ticked: the lead's own model
        (claude if lead_engine == "claude" and not edit else outside).append(
            {"model": lead_model, "effort": pick.get("effort", "")})
    kinds, used = {}, set()
    for w in claude:
        name = base if len(claude) == 1 else f"{base}-{_short(w['model'])}"
        if name in used:  # two models of one family (Fable 5.1 and 5.2): the whole id tells them apart
            name = f"{base}-{re.sub(r'[^a-z0-9]+', '-', w['model'].lower().replace('claude-', ''))}"
        used.add(name)
        kinds[name] = {"model": w["model"], "effort": effort_for(w.get("effort") or "", w["model"])}
    outs, used = [], set()
    for w in outside:
        wid = _short(w["model"])
        if wid in used:  # two models of one family: the whole id tells them apart
            wid = re.sub(r"[^a-z0-9]+", "-", w["model"].lower().replace("claude-", "")).strip("-")
        if wid in used:
            continue
        used.add(wid)
        outs.append({"id": wid, "model": w["model"], "effort": w.get("effort") or "",
                     "engine": chats.engine_of(w["model"])})
    return {"n": int(pick.get("n") or 0), "edit": edit, "kinds": kinds, "outside": outs}


def tools_of(edit: bool, can_run: bool) -> list[str]:
    return tools_for(can_run) + (["Edit", "Write"] if edit else [])


def describe_kind(edit: bool, model: str) -> str:
    import chats
    who = chats.MODEL_NAMES.get(model, model)
    if edit:
        return (f"A worker on {who} for one self-contained piece of the job: it edits the files the task names, runs "
                f"checks of its own work, then reports. No builds, phone, installs or git.")
    return (f"A helper on {who} for one self-contained piece of the job: it reads, searches and runs checks, then "
            f"reports. It never edits.")


def lead_note(found: dict, can_run: bool, board: bool = False, court: bool = False) -> str:
    """What the lead is told (its instructions) for this job's workers (plan()). board: it has the contract_board tool
    (board.py)."""
    import chats
    n, kinds, outside = found["n"], found["kinds"], found["outside"]
    if not found["edit"] and len(kinds) == 1 and not outside:  # Helpers, as before workers
        return note(n, next(iter(kinds.values()))["model"], can_run)
    name = lambda m: chats.MODEL_NAMES.get(m, m)  # noqa: E731
    lines = [f"- {name(k['model'])}: the Agent tool, subagent_type \"{kind}\"" for kind, k in kinds.items()]
    lines += [f"- {name(o['model'])} ({ {'chatgpt': 'ChatGPT', 'gemini': 'Gemini'}.get(o['engine'], 'Claude') }"
              f"{', on his own plan for it' if o['engine'] != 'claude' else ''}): the {TASK_TOOL} tool, worker "
              f"\"{o['id']}\"" for o in outside]
    if outside:  # a Claude lead's tools list it as mcp__ai__give_task: a Sonnet lead called it "give_task" and was
        lines.append(f"(The {TASK_TOOL} tool may be listed as mcp__ai__{TASK_TOOL}: call it by the name your tools "
                     "list.)")  # refused, then asked him whether to do the work itself (a real run, 2026-11-22)
    many = f"up to {n} at once" if n != 1 else "one at a time"
    if not found["edit"]:
        return (f"\n\n(Helpers: you may hand pieces of this job to helper agents, {many}. Rohit picked these:\n"
                + "\n".join(lines) + "\nUse them for pieces that can go on at the same time and don't depend on each "
                "other: searching or reading different parts of the code, reading a log, comparing options. Start "
                "several in one message so they work together. They only read and search (no builds, tests, phone or "
                "edits): you make every change and run every build and phone step. They don't see this conversation, "
                "so give each a self-contained task with the paths and facts it needs. Check what they report before "
                "you rely on it. For a small job you can do in a few steps, don't use them.)")
    # The lead hands the building out by default (Rohit, 2026-11-22, his first Workers chat: Fable had the workers
    # and wrote the four pill looks itself, because this note said "one that doesn't split into separate files, do
    # it yourself": "why is orchestration not working… i didnt specify workers..why should i right..if its already
    # showing worker").
    return (f"\n\n(Workers: Rohit turned workers on for this chat, so you lead and the workers build. That is what "
            f"he expects to see, without asking for it again in each message. You read, decide the design, write "
            f"each worker its task, check what comes back and pull it together; the workers write the code "
            f"({many}). Don't write the change yourself unless all of it is a few lines; then say in one line that "
            f"you did it yourself and why. (Where another note of ai's says you \"do the work\", as Team mode's "
            f"does, with workers on that means you lead it.) The workers he picked:\n"
            + "\n".join(lines) + "\nHow to lead:\n"
            "1. Read what you need, settle the design, and split the building into pieces. Pieces that change "
            "different files go to different workers at the same time. Two workers never change the same file (ai "
            "refuses the second one's edit), so pieces in one file go to one worker as one task, or one after the "
            "other. Work that doesn't split is still a worker's: give all of it to one worker, with your design. A "
            "piece that needs another's result waits for it.\n"
            + ("   Before two or more pieces work at the same time, write the contract board with the contract_board "
               "tool (it may be listed as mcp__ai__contract_board): for each piece its title, its worker, the files it "
               "owns and what it exposes to the others (exact function names and signatures, data shapes, paths), "
               "and the conventions they share. Joins between pieces are where runs with several workers break: the "
               "board is what each worker builds to. ai gives every worker the board with its task, keeps each "
               "piece's files to its own worker, and lets them ask each other on it; a question for you comes back as "
               "the result of your give_task wait: answer it with give_task, again: the asker's task number, task: "
               "your answer, then carry on collecting.\n" if board else "")
            + ("   Before that, put your plan to the plan court with the plan_court tool (it may be listed as "
               "mcp__ai__plan_court): critics from the other AI families (Rohit's workers from them, else ai's pick) "
               "each question it once; answer every objection (accept and change the plan, or reject and say why) with "
               "plan_court again. Points you reject go to Rohit on a card; carry on your way meanwhile, and follow "
               "his pick when it reaches you.\n"
               if court else "")
            + "2. Give each piece to the worker that fits: a cheaper model for clear, well-specified work, a stronger "
            "one for the hard part; where Rohit named a model for something, use it; when he ticked several, use "
            "more than one where the job has the pieces for it. A worker doesn't see this conversation, so write "
            "its task in full: what to change, in which files (name them), the design and the facts and paths it "
            "needs, and how it should check its work. Start the pieces that don't depend on each other in one "
            "message, so they work at the same time.\n"
            "3. Workers edit files and run checks of their own work (unit tests, scripts). ai refuses their Gradle "
            "builds, adb and phone steps, git changes, releases and other agents: you do those, once, after their "
            "reports. Their shell commands can still write files, so the diff is yours to read.\n"
            "4. Check every report yourself before you rely on it: read the diff of the files it changed and run its "
            "check. If a piece falls short, give it back to a worker with the exact points (twice at most), or fix a "
            "small thing yourself.\n"
            "5. Then build, run the tests and do the phone steps yourself, as for any job, and follow Rohit's rules "
            "for reporting. In your answer say which worker did what, naming each by its model and its piece (not by a "
            "number: the cards he sees are numbered differently), and what you checked yourself.\n"
            "Yours alone: reading, the design, builds, the phone, installs, git, the last check, showing him the "
            "result and his question cards. Drafts and looks he judges by eye are building too: you decide each "
            "look and brief it, a worker writes the draft's files, you check them and show him. A message with "
            "nothing to write (a question, a look at something) needs no worker.\n"
            "ai holds your first big edit back once if no worker has started, to ask you this again.\n"
            "If a message of Rohit's stops your step while workers are working, the give_task workers carry on: "
            "answer him, then collect their reports with give_task and waiting: true. Never give the same piece out "
            "a second time.)")


def note(n: int, model: str, can_run: bool) -> str:
    """What the lead is told (its instructions)."""
    import chats
    who = chats.MODEL_NAMES.get(model, model)
    return (f"\n\n(Helpers: you may hand pieces of this job to up to {n} helper agent{'s' if n != 1 else ''} at once "
            f"with the Agent tool (they run {who}). Use them for pieces that can go on at the same time and don't "
            f"depend on each other: searching or reading different parts of the code, reading a log, "
            f"comparing options. Start several in one message so they work together. They only read and search "
            f"({'with shell commands that only read; ' if can_run else ''}no builds, tests, phone or edits): you make "
            f"every change and run every build and phone step. They don't see this conversation, so give each a self-contained task with the paths and facts "
            f"it needs. Check what they report before you rely on it. For a small job you can do in a few steps, "
            f"don't use them.)")


def record(report: str, steps: list[str]) -> str:
    """A helper's step in the honesty check's work log: its report and the steps it took (the check can't see a
    helper's own steps otherwise, and flagged "the helpers only read files" as unbacked, 2026-11-11)."""
    shown = steps[:40] + ([f"… and {len(steps) - 40} more"] if len(steps) > 40 else [])
    # its steps first: the check's work log keeps only the start of a long result (honesty.work_log_text)
    return "[The helper's own steps: " + ("; ".join(shown) if shown else "none") + "]\n" + str(report or "")[:2400]


class Gate:
    """Holds the number working to the chosen limit, and keeps every helper one of ai's: its kind, in the foreground
    (the lead waits for its report in the same turn; a background helper let the lead end its turn before the reports
    came, checked 2026-11-11), with the model and effort set in its definition.

    Workers (edit): kinds are the Claude kinds this job has (plan()); a kind the lead made up runs as the first.
    folder: where the job works (its copy, when it has one): a worker's edits stay inside it. needs(command): what a
    shell step would take a turn for (peers.needs: the phone, a Gradle build); those are the lead's. ChatGPT and
    Gemini workers (workers.py) count in the same limit (take, give) and the same file claims (claim)."""

    def __init__(self, n: int, edit: bool = False, kinds: list | None = None, folder: Path | None = None, needs=None):
        self.n = n
        self.live = 0
        self.started = 0
        self.edit = edit
        self.kinds = list(kinds or [WORKER if edit else NAME])
        self.folder = Path(folder).resolve() if folder else None
        self.needs = needs
        self.claims: dict = {}  # a file -> the worker changing it, until every worker has reported
        self.ids: set = set()  # the Agent calls that hold a place, by tool-use id (ended)
        self.shells: dict = {}  # a worker's shell step under way: its tool-use id -> (the worker, when it began)
        self._reading: set = set()  # (a script that runs itself)
        self.lead_held = False  # the lead's first big edit of its own was held back once (lead_edit_no)
        self.lead_edits = 0  # files the lead changed itself, for the run's last line
        self.costs: dict = {}  # a worker's model name -> about what its pieces cost in this run (spent)
        self.claude_cost = 0.0  # ... of which Claude give_task workers: added to the chat's own cost (its account)
        self.meter = None  # payoff.Meter: did the workers pay off? (the run's numbers for its last line)
        self.board = None  # board.Board: the contract board (who owns which file, what each piece exposes)
        self.began_at: dict = {}  # a give_task worker's id -> when its task began
        self.done_at: dict = {}  # ... -> when it ended (its files are free for a task begun after: _free_for)

    def full(self) -> str:
        if self.live < self.n:
            return ""
        return FULL.format(n=self.live, s="" if self.live == 1 else "s", are="is" if self.live == 1 else "are",
                           word="worker" if self.edit else "helper")

    def take(self) -> str:
        """A worker starts ("" when it may; else why not)."""
        why = self.full()
        if not why:
            self.live += 1
            self.started += 1
        return why

    def give(self) -> None:
        """A worker reported (or failed, or was stopped)."""
        self.live = max(0, self.live - 1)
        if not self.live:
            self.claims.clear()  # everyone reported: a piece sent back may be fixed by another worker

    def key(self, path: str) -> str:
        """A file as one spelling, whichever way a worker names it."""
        import os
        path = os.path.expanduser(str(path).strip())  # (Claude Code's tools trim a path and open ~/ as his home)
        try:
            return str(Path(path).resolve() if Path(path).is_absolute() or not self.folder
                       else (self.folder / path).resolve())
        except OSError:
            return str(path)

    def began(self, worker: str) -> None:
        self.began_at[worker] = time.time()

    def ended_task(self, worker: str) -> None:
        self.done_at[worker] = time.time()

    def _free_for(self, holder: str, worker: str) -> bool:
        """A file a finished task changed, asked for by a task the lead gave after it ended (a fix sent to it, a next
        piece): it may. A worker that was already working when it ended still may not (a real run, 2026-11-22: the
        lead's follow-up fix to README.md was refused as "another worker is changing it" because one other worker was
        still working, so the claims of the finished one were kept)."""
        return holder in self.done_at and self.began_at.get(worker, 0) > self.done_at[holder]

    def holder(self, worker: str, path: str) -> str:
        """Who else is changing this file ("" when nobody)."""
        got = self.claims.get(self.key(path))
        return "another worker" if got and got != worker and not self._free_for(got, worker) else ""

    def claim(self, worker: str, path: str) -> str:
        """This worker is about to change this file ("" when it may; else who is changing it)."""
        key = self.key(path)
        held = self.claims.get(key)
        if held and held != worker and self._free_for(held, worker):
            self.claims[key] = worker
            return ""
        holder = self.claims.setdefault(key, worker)
        return "" if holder == worker else "another worker"

    def shell_changes(self, worker: str, since: float) -> list[str]:
        """A worker's shell step ended: the files it changed are its own from now on, as if it had edited them (a
        real run, 2026-11-22: one worker changed dates.py with a shell command, ai never knew the file was taken, and
        another worker's edit of it went in). The files git sees as changed, that were written since the step began
        and that nobody holds yet; returned. A file another worker holds is left as it is: ai can't tell whether this
        step or its holder wrote it (a worker running its tests while another edits would be blamed wrongly)."""
        if not self.folder:
            return []
        try:
            top = subprocess.run(["git", "-C", str(self.folder), "rev-parse", "--show-toplevel"],
                                 capture_output=True, timeout=20)
            got = subprocess.run(["git", "-C", str(self.folder), "status", "--porcelain", "-uall", "-z"],
                                 capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return []
        if got.returncode != 0 or top.returncode != 0:
            return []
        root = Path(top.stdout.decode(errors="replace").strip() or self.folder)  # git names files from its top folder
        mine, entries = [], got.stdout.decode(errors="replace").split("\0")
        k = 0
        while k < len(entries):
            entry = entries[k]
            k += 1
            if len(entry) < 4:
                continue
            if entry[0] in "RC":  # a rename or copy: its old name follows
                k += 1
            path = entry[3:]
            full = root / path
            try:
                if full.stat().st_mtime < since - 1:
                    continue
            except OSError:
                continue  # deleted: nothing to hold
            if "__pycache__" in full.parts or full.suffix == ".pyc":
                continue
            if self.key(str(full)) not in self.claims:
                if any(w != worker and time.time() - at < 600 for w, at in self.shells.values()):
                    continue  # another worker's shell step is still running: ai can't tell which of them wrote it
                try:  # the contract board gives it to another piece: never claimed for this one (board.not_theirs)
                    if self.board is not None and self.board.pieces and self.board.not_theirs(worker, str(full)):
                        continue
                except Exception:  # noqa: BLE001
                    pass
                self.claim(worker, str(full))
                mine.append(str(full))
        return mine

    def shell_began(self, use_id, worker: str) -> None:
        if use_id:
            self.shells[use_id] = (worker, time.time())

    async def after_shell(self, input_data, tool_use_id, context) -> dict:
        """After a worker's shell step: what it changed is claimed for it (shell_changes)."""
        import asyncio
        began = self.shells.pop(tool_use_id or input_data.get("tool_use_id"), None)
        if not began or not self.edit:
            return {}
        try:
            await asyncio.to_thread(self.shell_changes, *began)
        except Exception:
            pass  # never spoil a step over this
        return {}

    def inside(self, path: str) -> bool:
        if not self.folder:
            return True
        try:
            Path(self.key(path)).relative_to(self.folder)
            return True
        except (OSError, ValueError):
            return False

    def shell_no(self, command: str) -> str:
        """Why a worker's shell step isn't run ("" when it is): the phone, builds, git changes, other agents,
        releases and installers are the lead's. Not a sandbox: it catches these on the command line and in a shell
        script a worker wrote in this job, which is how a worker reaches for them by mistake."""
        from blocks import _segments
        want = []
        try:
            want = self.needs(command, self.folder) if self.needs and self.folder else []
        except Exception:
            want = []
        if want:
            return WORKER_NO.format(what="builds, adb and the phone are")
        if WRAPPED.search(command):  # sh -c '…', eval, $(…): ai can't see which command each part runs, so its
            # words are judged
            if BUILD_WORDS_ANY.search(command):
                return WORKER_NO.format(what="builds, adb and the phone are")
            if GIT_WORDS_ANY.search(command):
                return WORKER_NO.format(what="git commands that change anything are")
        for words in _segments(command):
            name, rest, written = _command_of(words)
            if name in BUILD_TOOLS:
                return WORKER_NO.format(what="builds, adb and the phone are")
            if name == "git" and _git_changes(rest):
                return WORKER_NO.format(what="git commands that change anything are")
            ran = [name] + ([w.rsplit("/", 1)[-1] for w in rest[:3] if not w.startswith("-")]
                            if name in ("sh", "bash", "zsh", "source", ".", "npx", "make", "npm", "pnpm", "yarn") else [])
            if any(w in OTHER_TOOLS or re.search(r"(^|[-_.])(deploy|release|publish)([-_.]|$)", w) for w in ran):
                return WORKER_NO.format(what="other agents, releases and installers are")
            why = self._script_no([written] + rest if name.endswith(SHELL_SCRIPTS) else rest
                                  if name in ("sh", "bash", "zsh", "source", ".") else [])
            if why:
                return why
        return ""

    def _script_no(self, words: list[str]) -> str:
        """A shell script a worker wrote in this job and now runs: its lines are judged like a command's."""
        for w in words[:6]:
            if w.startswith("-") or not w.endswith(SHELL_SCRIPTS):
                continue
            key = self.key(w)
            if key not in self.claims or key in self._reading:
                continue  # the project's own script: peers.needs has looked inside it for the phone and builds
            try:
                text = Path(key).read_text(errors="replace")[:200_000]
            except OSError:
                continue
            self._reading.add(key)  # (a script that runs itself is read once)
            try:
                for line in text.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        why = self.shell_no(line)
                        if why:
                            return why
            finally:
                self._reading.discard(key)
        return ""

    def lead_edit_no(self, text: str, path: str = "") -> str:
        """The lead is about to write code itself. Held back once, when workers that edit are on and none has
        started in this run: the instructions alone didn't make a lead hand work out (Rohit's first Workers chat,
        2026-11-22: Fable had three workers and wrote it all). A small change, or its second try, goes through."""
        if not self.edit or self.started or self.lead_held:
            return ""
        if len([ln for ln in str(text or "").splitlines() if ln.strip()]) <= LEAD_HELD_LINES:
            return ""
        if Path(path).name in ("CASES.md", "AGENTS.md", "CLAUDE.md", "README.md"):
            return ""
        self.lead_held = True
        return LEAD_HELD

    def spent(self, name: str, dollars: float, claude: bool = False) -> None:
        """A worker's piece cost about this much (API prices: his plans aren't billed in dollars). claude: a Claude
        give_task worker, which runs beside the lead on the same Claude account: the chat's cost counts it too."""
        if dollars and dollars > 0:
            self.costs[name] = self.costs.get(name, 0.0) + float(dollars)
            if claude:
                self.claude_cost += float(dollars)

    def cost_words(self) -> str:
        """The workers' cost for the run's last line, or "" when nothing was priced."""
        if not self.costs:
            return ""
        each = ", ".join(f"{name} \u2248 ${v:.2f}" for name, v in sorted(self.costs.items(), key=lambda x: -x[1]))
        return f" \u00b7 workers \u2248 ${sum(self.costs.values()):.2f} at API prices ({each})"

    def summary(self) -> str:
        """The run's last line about its workers: how many started, what they cost, and what the lead wrote itself."""
        word = "worker" if self.edit else "helper"
        if not self.started:  # "this reply", not "this run": it sits under one answer, and his chat's earlier replies
            # may have used many (Rohit, 2026-11-23, a release reply's line read as the whole chat's workers unused)
            return (f"👥 {word.capitalize()}s were on; this reply used none"
                    + (f": the lead changed {self.lead_edits} file{'' if self.lead_edits == 1 else 's'} itself" if self.lead_edits else ""))
        return (f"👥 {self.started} {word}{'' if self.started == 1 else 's'} used" + self.cost_words()
                + (f"; the lead changed {self.lead_edits} file{'' if self.lead_edits == 1 else 's'} itself" if self.lead_edits and self.edit else ""))

    def idle(self) -> bool:
        """The line under the answer goes amber: workers that edit were on, none started, and the lead changed files
        itself, the work they were there for. A reply with nothing to hand out (a release, a question, a check) used
        none and says so plainly: amber there read as a fault (Rohit, 2026-11-23: "why does it say none of the
        workers were used", under the release reply of a chat whose six replies before had used 19)."""
        return not self.started and self.edit and self.lead_edits > 0

    def edit_no(self, worker: str, path: str) -> str:
        """Why a worker's edit of this file isn't made ("" when it is)."""
        if not self.inside(path):
            return OUTSIDE_NO.format(path=path, folder=self.folder)
        other = self.claim(worker, path)
        if other:
            return CLAIMED_NO.format(other=other.capitalize(), path=path)
        return ""

    def ended(self, use_id) -> None:
        """An Agent call's result came, however it ended. Its hook says so (after), and so does the job when the
        result reaches it: a call another hook refused never gets its after-hook, and its place stayed taken for the
        rest of the job (2026-11-22, found reading the code: three such and no helper could start)."""
        if use_id and use_id in self.ids:
            self.ids.discard(use_id)
            self.give()
            if self.meter is not None:
                try:
                    self.meter.helper_ended(use_id)
                except Exception:  # noqa: BLE001
                    pass

    async def before(self, input_data, tool_use_id, context) -> dict:
        why = self.take()
        if why:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": why}}
        use_id = tool_use_id or input_data.get("tool_use_id")
        if use_id:
            self.ids.add(use_id)
            if self.meter is not None:  # how long it worked, for the run's payoff line (payoff.py)
                try:
                    self.meter.helper_began(use_id)
                except Exception:  # noqa: BLE001
                    pass
        ask = dict(input_data.get("tool_input") or {})
        if ask.get("subagent_type") not in self.kinds:
            ask["subagent_type"] = self.kinds[0]
        ask["run_in_background"] = False
        for k in ("model", "name", "isolation"):  # its model is the one he picked; no named or separate-copy helpers
            ask.pop(k, None)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                       "updatedInput": ask}}

    def _deny(self, why: str) -> dict:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": why}}

    async def guard(self, input_data, tool_use_id, context) -> dict:
        """A helper's own step (its hook input names the helper): only reading and searching run. A worker's: edits
        inside the job's folder to files no other worker is changing, and shell steps that aren't the lead's."""
        worker = input_data.get("agent_id")
        if not worker:  # the lead's step: its own rules, but for its first big edit with workers waiting
            try:
                tool, inp = str(input_data.get("tool_name") or ""), input_data.get("tool_input") or {}
                if tool in ("Edit", "Write"):
                    why = self.lead_edit_no(str(inp.get("content") or inp.get("new_string") or ""), str(inp.get("file_path") or ""))
                    if why:
                        return self._deny(why)
                    self.lead_edits += 1
            except Exception:
                pass
            return {}
        try:
            return self._guard(str(worker), input_data, tool_use_id)
        except Exception as exc:  # a check that broke never lets a worker's step through unchecked
            return self._deny(f"Not run: ai couldn't check this step ({type(exc).__name__}); try it another way.")

    def _guard(self, worker: str, input_data: dict, tool_use_id) -> dict:
        tool, inp = str(input_data.get("tool_name") or ""), input_data.get("tool_input") or {}
        if not self.edit:
            return {} if allowed(tool, inp) else self._deny(READ_ONLY_NO)
        if tool in ("Read", "Glob", "Grep"):
            return {}
        if tool in ("Edit", "Write"):
            why = self.edit_no(worker, str(inp.get("file_path") or ""))
            return self._deny(why) if why else {}
        if tool == "Bash":
            command = str(inp.get("command") or "")
            if inp.get("run_in_background"):
                return self._deny("Not run: a worker's commands run in the foreground, so ai sees what each one "
                                  "changed. Run it again without run_in_background.")
            why = self.shell_no(command)
            if why:
                return self._deny(why)
            from blocks import only_reads
            if not only_reads(command):  # what it changes is its own file from then on (after_shell)
                self.shell_began(tool_use_id or input_data.get("tool_use_id"), worker)
            return {}
        return self._deny("Not run: a worker reads, edits files and runs shell commands; anything else is the lead's.")

    async def after(self, input_data, tool_use_id, context) -> dict:
        use_id = tool_use_id or input_data.get("tool_use_id")
        if use_id:
            self.ended(use_id)
        else:
            self.give()
        return {}
