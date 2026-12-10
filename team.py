"""Team mode: Claude and ChatGPT working on one chat together.

The chat's own engine is the lead: it does the work (edits, builds, the phone). The other engine is its teammate: when
the lead finishes, the teammate gets a briefing (the request, the lead's answer, every step it ran, the code it
changed), checks the work (it may read the project and run checks or tests, never edit), and says APPROVED or what
must change. Its review goes back to the lead as the next message in the chat, and the lead fixes what's right and
answers what isn't. That repeats until the teammate approves, or for a few rounds at most (ai.run_job). The lead can
also ask its teammate a question mid-task (the ask_teammate tool in agent.py and codex_agent.py), and Rohit can ask
the teammate directly with "@chatgpt ..." or "@claude ..." at the start of a message.

The teammate's words reach the lead as a message starting with REVIEW_HEAD or ASK_HEAD; chats.py draws those as the
teammate's card in the chat, never as Rohit's words. Rohit, 2026-11-07: "they both working together".
"""

import asyncio
import json
import os
import re
import subprocess
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
ENGINES = tuple(NAMES)
ROUNDS = 3  # reviews per message at most: the teammate never keeps the lead going forever (setting "team_rounds")

# What starts the messages ai sends the lead on the teammate's behalf (chats.py draws them as the teammate's card)
REVIEW_HEAD = "(From {partner}, your teammate in this chat, who reviewed your work"
ASK_HEAD = "(From ai: {name} asked {partner}, your teammate in this chat"
# Plan first (Rohit, 2026-11-07: "discuss intensely with ChatGPT... then Claude picks up the work"): before any code the
# lead writes a plan read-only, the teammate critiques it, the lead revises, a few rounds or until it agrees; then the
# lead shows him the final plan and asks whether to build it (ai.run_job drives the rounds).
PLAN_HEAD = "(From {partner}, your teammate in this chat, on your plan"
PLAN_RE = re.compile(r"^\(From (Claude|ChatGPT|Gemini), your teammate in this chat, on your plan, round (\d+) of (\d+)\)\s*")
PLAN_START = ("(From ai: plan first, as {owner} chose: before any code, plan this with your teammate {partner}. Don't "
              "change files or devices yet. Look at what you need, then write the plan: what you'd build and how, the "
              "main choices with your pick and why, the risks, and what you'd check on his phones. Don't call "
              "ask_teammate or ask_rohit in this step: ai sends your plan to {partner} for critique next, and you show "
              "{owner} the final plan after that.)")
PLAN_MORE = ("(From ai: plan first, still planning: no changes to files or devices yet. Take in what Rohit says "
             "below, then {next}.)")
PLAN_MORE_RE = re.compile(r"^\(From ai: plan first, still planning:[^)]*\)\s*")
PLAN_START_RE = re.compile(r"^\(From ai: plan first, as \S+ chose: before any code[^)]*\)\s*")
# What the teammate looked at, as the last part of every review and plan critique (2026-11-09: Rohit wants the teammate
# as thorough as a ChatGPT chat he opened only to check Claude, and to see on the card how far it looked; its reviews
# had been 1-2 minute looks, some running nothing)
CHECKED_SHAPE = """\
- Last, a line with only the word CHECKED, then these four plain lines (no bullets):
  Read in full: the files you read end to end.
  Only searched or skimmed: the files you only searched or read parts of.
  Ran: each command you ran and what it showed (build, tests, git), or nothing.
  Not looked at: what you didn't get to, or nothing.
  Be exact: a file you skimmed is not "read in full"."""
CHECKED_RE = re.compile(r"\n[ \t]*[*#_>` ]*CHECKED\b[*:_` ]*[ \t]*\n")


def split_checked(text: str) -> tuple[str, str]:
    """(the review or critique, what the teammate says it checked): CHECKED_SHAPE's part is not a review point."""
    m = CHECKED_RE.search("\n" + (text or ""))
    if not m:
        return (text or "").strip(), ""
    whole = "\n" + text
    return whole[:m.start()].strip(), whole[m.end():].strip()


PLAN_ASK = """\
{lead} is planning {owner}'s request below before writing any code, and wants your critique as a teammate. Judge the
plan: does it give him what he asked for; is the approach and technique right; how will it look and feel; how will it
perform on his phones (battery, frame rate, memory); what could go wrong; does it follow his AGENTS.md rules; is there
a simpler or better way. Be as thorough as if he had opened a chat with you only to judge this plan: before you judge,
read the code the plan would change and check its claims about the project yourself, rather than going by the plan's
text. Be concrete and opinionated: name the alternative, not just the doubt. These are his own apps for his own
phones: skip what wouldn't matter to him. Don't change anything.

Answer in this shape:
- First line, exactly one of: AGREED (good to build as it is, maybe with small notes) or SUGGESTIONS
- Then one short bullet per point, most important first: your point and what you'd do instead.
""" + CHECKED_SHAPE + """

{briefing}"""


def plan_agreed(text: str) -> bool:
    head = (text or "").strip().splitlines()[0].strip(" *#>`").upper() if (text or "").strip() else ""
    return head.startswith("AGREED")


def plan_note(partner: str, critique: str, round_no: int, rounds: int, lead: str | None = None) -> str:
    """The teammate's critique as the lead's next message (PLAN_HEAD first: chats.py draws it as the teammate)."""
    agreed = plan_agreed(critique)
    final = agreed or round_no >= rounds
    p = NAMES[partner]
    return (PLAN_HEAD.format(partner=p) + f", round {round_no} of {rounds})\n{critique.strip()}\n\n"
            f"(From ai: plan first: still no changes to files or devices. "
            + (f"{p} agrees with the plan. " if agreed else
               "Weigh each point: take what's right, and say in a line why you leave the rest. ")
            + ("Now make Rohit the final joint plan with what " + p + " pushed for: in \"only\" what one of you wants "
               "and the other doesn't, in \"decide\" what you still disagree on.\n" + JOINT_SHAPE.format(
                   builder=lead or other(partner), owner="Rohit", **pair(lead or other(partner), partner)) if final else
               f"Then write the revised plan; {p} looks at it again.") + ")")


TEAM_RE = re.compile(r"^\(From (Claude|ChatGPT|Gemini), your teammate in this chat, who reviewed your work[^)]*\)\s*")
ASKED_RE = re.compile(r"^\(From ai: (\S+) asked (Claude|ChatGPT|Gemini), your teammate in this chat: “(.*?)”\)\s*", re.S)
ANSWER_SPLIT = re.compile(r"\n\((?:Their|Its) answer:\)\n", re.S)


def pair(lead: str, partner: str) -> dict:
    """The two engines of a chat for the card shapes (JOINT_SHAPE, SETTLE, DUET_SHAPE): their keys and names, so a
    Gemini chat's cards say Gemini, not ChatGPT (the review, 2026-11-20)."""
    lead = lead if lead in NAMES else "claude"
    partner = partner if partner in NAMES and partner != lead else other(lead)
    return {"ka": lead, "na": NAMES[lead], "kb": partner, "nb": NAMES[partner]}


def other(engine: str) -> str:
    """The teammate a lead gets when nothing was picked: Claude and ChatGPT each other's, Claude for Gemini."""
    return "claude" if engine in ("chatgpt", "gemini") else "chatgpt"


def mate_engine(runs: Path | None, chat: str | None, lead: str, data: dict | None = None) -> str:
    """Which engine is this chat's teammate (Gemini, 2026-11-20: three engines, so the teammate is either of the other
    two): the one kept for this chat; a chat with no engine kept, the one whose model it picked (one only), else
    other(lead), as before Gemini. The new-chat screen (no chat yet): the last one picked for a chat this engine leads,
    and a new chat keeps it (keep_mate), so a pick in one chat never changes another chat's teammate (the review).
    data: the picks already read (the chats list asks for every chat at once)."""
    if runs is not None:
        data = data if data is not None else _picks(runs)
        mine = data.get(chat or "") or {}
        if mine.get("_engine") in NAMES and mine["_engine"] != lead:
            return mine["_engine"]
        picked = [e for e in NAMES if e != lead and isinstance(mine.get(e), dict)]
        if chat and len(picked) == 1:
            return picked[0]
        last = (data.get("_last") or {}).get(f"_engine_{lead}")
        if not chat and last in NAMES and last != lead:
            return last
    return other(lead)


def copy_mate(runs: Path, src: str, dst: str) -> None:
    """dst gets src's teammate picks (the Pricey warning's New chat keeps the old chat's teammate: the review)."""
    data = _picks(runs)
    if not (data.get(src) or {}):
        return
    data[dst] = dict(data[src])
    tmp = picks_file(runs).with_suffix(".json.new")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(picks_file(runs))


def keep_mate(runs: Path, chat: str, lead: str) -> None:
    """A new chat keeps the teammate engine the new-chat screen showed (mate_engine with no chat). Nothing else carries
    over: the second opinion picked on the new-chat screen goes with that one chat's first message (webapp.new_chat)."""
    eng = mate_engine(runs, None, lead)
    data = _picks(runs)
    if (data.get(chat) or {}).get("_engine"):
        return
    data.setdefault(chat, {})["_engine"] = eng
    tmp = picks_file(runs).with_suffix(".json.new")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(picks_file(runs))


def partner_model(engine: str, config: dict) -> str:
    if engine == "chatgpt":
        import chats
        return config.get("team_chatgpt_model") or config.get("chatgpt_model") or chats.gpt_default()
    if engine == "gemini":
        return config.get("team_gemini_model") or "gemini-4-neon"
    return config.get("team_claude_model") or "claude-opus-5-5"


# The teammate picker (Rohit, 2026-11-07: "can we be given an option to choose?"): each chat keeps its own teammate
# model and effort, and the last one picked is what a chat that never picked gets. runs/team-picks.json:
# {"<chat id>": {"chatgpt": {"model": ..., "effort": ...}}, "_last": {"chatgpt": {...}, "claude": {...}}}
def picks_file(runs: Path) -> Path:
    return runs / "team-picks.json"


def _picks(runs: Path) -> dict:
    try:
        data = json.loads(picks_file(runs).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def partner_choice(runs: Path, chat: str | None, engine: str, config: dict) -> dict:
    """{"model", "effort", "picked"} for this chat's teammate on this engine. effort None is the model's own default.
    picked: "chat" (chosen for this chat), "last" (the last pick anywhere) or "" (the settings, else built in)."""
    data = _picks(runs)
    for where, pick in (("chat", (data.get(chat or "") or {}).get(engine)), ("last", (data.get("_last") or {}).get(engine))):
        if isinstance(pick, dict) and pick.get("model"):
            return {"model": pick["model"], "effort": pick.get("effort") or None, "picked": where}
    # extra high by default (2026-11-09, Rohit: as thorough as a ChatGPT chat opened only to check the work)
    return {"model": partner_model(engine, config), "effort": config.get("team_effort") or "xhigh", "picked": ""}


def pick_partner(runs: Path, chat: str | None, engine: str, model: str, effort: str | None, lead: str | None = None) -> None:
    """Keep the teammate chosen for a chat (none: a new chat's choice), and make it the default for the others. lead:
    the chat's own engine, so the teammate's engine is kept too (mate_engine)."""
    data = _picks(runs)
    pick = {"model": model, "effort": effort or None}
    if chat:
        data.setdefault(chat, {})[engine] = pick
        if lead and lead != engine:
            data[chat]["_engine"] = engine
    test = False
    if chat:  # a quiet test chat's pick (AI_QUIET) never becomes his default for other chats (2026-11-24)
        import chats
        test = bool((chats.load(runs, chat) or {}).get("test"))
    if not test:
        data.setdefault("_last", {})[engine] = pick
        if lead and lead != engine:
            data["_last"][f"_engine_{lead}"] = engine
    tmp = picks_file(runs).with_suffix(".json.new")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(picks_file(runs))  # never a half-written file read by a job


def set_chat_mate(runs: Path, chat: str, engine: str, model: str, effort: str | None, lead: str) -> None:
    """This one chat's teammate, and nothing else: no default for other chats changes (a takeover after a plan limit
    picks the reviewer that has room, limitwait.hand_to; his own picks stay as they are)."""
    import safefile

    def put(d):
        mine = d.setdefault(chat, {})
        mine[engine] = {"model": model, "effort": effort or None}
        if lead != engine:
            mine["_engine"] = engine
    safefile.update_json(picks_file(runs), put, indent=1)


# A second opinion at the end (Rohit, 2026-11-24: "2 reviewing parties and 1 lead", agreed as one final look): once the
# teammate approves, the third family (neither the lead nor the teammate) reviews the same work once. A ChatGPT review
# took 1-2 min in his "Status bar auto size" chat, but each "changes needed" cost 11-44 min of the lead's fixes, so a
# second reviewer every round would multiply rounds. Each chat's choice: runs/team-picks.json
# {"<chat>": {"_second": {"on": bool, "model": ..., "effort": ...}}}; a chat that never chose follows the setting
# "second_opinion" (off).
SECOND_HEAD = "(From {partner}, your teammate in this chat, who reviewed your work as a second opinion after {mate} approved it)"
SECOND_RE = re.compile(r"as a second opinion after (Claude|ChatGPT|Gemini) approved it\)")
SECOND_ASK = """

YOU ARE THE SECOND OPINION. {mate}, {lead}'s teammate in this chat, has just reviewed this same work and approved it.
{owner} asked for one final look from a third AI before the reply ends, and that is you: read only, the same rules as
any review above. {mate}'s approval is not evidence: check for yourself. Ask for changes only for what is real (a must
fix, or a should fix he'd hit, reproduced or read in code); anything else is FYI and goes to him with your APPROVED.
This is the only second opinion for this reply: if you ask for changes, {lead} fixes them and {mate} checks the fix."""


def third_engine(lead: str, mate: str) -> str | None:
    """The family that is neither the lead nor the teammate, or None (no such pair)."""
    rest = [e for e in ENGINES if e not in (lead, mate)]
    return rest[0] if lead in NAMES and mate in NAMES and lead != mate and len(rest) == 1 else None


def second_pick(runs: Path, chat: str | None) -> dict:
    """This chat's own second-opinion choice ({} when it never chose)."""
    pick = (_picks(runs).get(chat or "") or {}).get("_second")
    return pick if isinstance(pick, dict) else {}


def second_on(runs: Path, chat: str | None, config: dict) -> bool:
    """Is the second opinion on for this chat: its own toggle, else the setting (off by default)."""
    pick = second_pick(runs, chat)
    return bool(pick["on"]) if "on" in pick else bool(config.get("second_opinion", False))


def second_choice(runs: Path, chat: str | None, engine: str, config: dict, listed: list) -> dict | None:
    """{"model", "effort", "picked"} for this chat's second opinion on `engine`, never a model his plan doesn't list
    (listed: ai.models()). The model picked for it here, else that engine's teammate model, else its first listed one;
    the effort picked with that model, else None (the model's recommended). None: no model of that engine is listed."""
    import chats
    mine = [m for m in listed if chats.engine_of(m) == engine]
    if not mine:
        return None
    pick = second_pick(runs, chat)
    if pick.get("model") in mine:
        return {"model": pick["model"], "effort": pick.get("effort") or None, "picked": "chat"}
    mate = partner_choice(runs, chat, engine, config)  # (its default may be an unlisted one: then the first listed)
    return {"model": mate["model"] if mate["model"] in mine else mine[0], "effort": None, "picked": ""}


def pick_second(runs: Path, chat: str, on: bool, model: str | None = None, effort: str | None = None) -> None:
    """Keep a chat's second-opinion toggle (and the model and effort when given)."""
    data = _picks(runs)
    mine = data.setdefault(chat, {})
    pick = dict(mine.get("_second") or {}) if isinstance(mine.get("_second"), dict) else {}
    pick["on"] = bool(on)
    if model:
        pick.update(model=model, effort=effort or None)
    mine["_second"] = pick
    tmp = picks_file(runs).with_suffix(".json.new")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(picks_file(runs))


# Both review (Rohit, 2026-11-08: a review where Claude and ChatGPT work "parallel", not one after the other): his
# message goes to both engines at once, read only, and neither sees the other's work until both are done (ai.run_job
# starts the teammate's review beside the lead's job). Then the teammate checks the lead's findings, and the lead gets
# the teammate's review with that check, checks the teammate's findings itself, and writes him one merged review.
# Built after a review in Team mode where the lead waited on ask_teammate and then reviewed knowing its findings.
REVIEW_SHAPE = """\
End with your findings in this shape:
FINDINGS (most serious first)
1. [how bad: critical, high, medium or low · how often he'd hit it: every time, often, sometimes or rarely] \
file:line: what is wrong, and what happens to him because of it.
(only real problems: bugs, crashes, data or settings loss, security holes, battery and performance problems; no \
style notes, no "consider adding")
COVERAGE
Read in full: the files you read end to end. Only searched: the files you only searched or read parts of. Not looked \
at: what you didn't get to. Be exact: a file you skimmed is not "read in full"."""
BOTH_START = ("(From ai: Both review, as {owner} chose: you and {partner} each review this on your own, at the same "
              "time. {partner} is reviewing now and can't see your work; you'll see its review when you're both done. "
              "Read only: don't change files, build, install or touch devices. Don't call ask_teammate. Read the code "
              "itself rather than searching for patterns alone, and go deep rather than wide.\n" + REVIEW_SHAPE + ")")
BOTH_START_RE = re.compile(r"^\(From ai: Both review, as \S+ chose:.*?Be exact: a file you skimmed is not \"read in full\"\.\)\s*", re.S)
BOTH_ASK = """\
{owner} asked for a code review, below. {lead} is reviewing the same thing at the same time, on its own; you can't see
its work and it can't see yours until you're both done. Review it yourself, read only: read the code itself rather than
searching for patterns alone, and go deep rather than wide. Check a finding in the code before you report it.

HIS REQUEST:
{task}

""" + REVIEW_SHAPE
BOTH_CHECK = """\
Your review is done. {lead} reviewed the same thing on its own; its findings are below. Check each one against the code
yourself and answer, one line each, in its numbering:
N. CONFIRMED, FALSE or UNSURE: why, with file:line.
Don't repeat your own findings here; only judge these.

{lead}'s REVIEW:
{review}"""
BOTH_HEAD = "(From {partner}, your teammate in this chat, who reviewed the same thing on its own"
BOTH_RE = re.compile(r"^\(From (Claude|ChatGPT|Gemini), your teammate in this chat, who reviewed the same thing on its own\)\s*")
BOTH_CHECK_SPLIT = "\n\n(Its check of your findings:)\n"
BOTH_MERGE = ("(From ai: Both review, last step. Above are {partner}'s own review and its check of your findings. Now "
              "check against the code each of {partner}'s findings that you didn't find yourself: open the lines it names, even \
where you read the file before (findings you both found stand confirmed by both). Say which ones you re-checked. When you \
mention what {partner} verified or reproduced, say it was {partner}. Then write {owner} one merged review: every "
              "real finding once, most serious first, each marked [both], [{lead}] or [{partner}] for who found it, with "
              "file:line, what happens to him and how often, and where you two disagreed, say so in a few words. Then "
              "\"Dropped\": findings that turned out false, one line why each. Then \"Not covered\": what neither of you "
              "read. Read only: change nothing.)")
BOTH_MERGE_RE = re.compile(r"\n*\(From ai: Both review, last step\..*$", re.S)
BOTH_MISSING = ("(From ai: Both review: {partner}'s own review didn't come back ({why}). Write {owner} your review as "
                "the final answer, saying plainly that {partner}'s half is missing. Read only: change nothing.)")


# Plan together (Rohit, 2026-11-09, from the clickable draft he approved: "very nice...build it..cohesive"): both
# engines plan his request on their own at the same time (as Both review does), the teammate then judges the lead's
# plan line by line, and the lead merges the two into one joint plan card: steps both wrote, steps only one wrote (with
# the other's view, Keep or Skip), and the questions they disagree on, each side's case for him to pick. He picks, then
# taps Build it. ai.run_job drives it (together_end); the window draws the card from the jointplan block (app.html).
PLAN_SHAPE = """\
Write your plan in this shape:
PLAN
1. one step per line: what you'd do, and where (files)
CHOICES
- each main choice you made: your pick, and why, in a line
RISKS
- what could go wrong for him
CHECKS
- what you'd check on his phones before calling it done"""
TOGETHER_START = ("(From ai: Plan together, as {owner} chose: you and {partner} each plan this on your own, at the same "
                  "time. {partner} is planning now and can't see your plan; you'll see its plan when you're both done, "
                  "and then you two make one joint plan for {owner}. Read only: don't change files, build, install or "
                  "touch devices. Don't call ask_teammate or ask_rohit in this step. Read the code the plan would "
                  "change before you plan it.\n" + PLAN_SHAPE + ")")
TOGETHER_START_RE = re.compile(r"^\(From ai: Plan together, as \S+ chose:.*?before calling it done\)\s*", re.S)
TOGETHER_ASK = """\
{owner} asked for the work below. Before anyone writes code, you and {lead} each plan it on your own, at the same time;
you can't see its plan and it can't see yours until you're both done, then you two make one joint plan for him. Read
only: change nothing. Read the code the plan would change and check what you assume about the project yourself. Be
concrete and opinionated. These are his own apps for his own phones: skip what wouldn't matter to him.

HIS REQUEST:
{task}
{notes}
""" + PLAN_SHAPE
TOGETHER_CHECK = """\
Your plan is done. {lead} planned the same request on its own; its plan is below. Judge it against yours and the code.
First, one line per step of its PLAN, in its numbering:
N. AGREE, or DISAGREE: why, in a line (file:line where it helps).
Then each question where your two plans chose differently, one line each:
CHOICE: the question | your pick: why | its pick: why you'd not take it
Don't repeat your own plan here; only judge its plan.

{lead}'s PLAN:
{plan}"""
# Team, one flow (Rohit, 2026-11-10: "one fixed thing which does what it's supposed to do", in place of Plan together
# and Both review as separate switches): on each request of his, the teammate works out its own take at the same time
# the lead starts work, without seeing the lead's. It reaches the lead mid-task (ai.take_begin), or the review if the
# lead was done first; the review then judges the result first (REVIEW_ASK), and what falls short goes back, not to him.
TAKE_ASK = """\
{owner} asked for the work below in his chat. {lead} has started on it; you can't see its work and it can't see yours
yet. On your own, work out how you would get him the best result. Read what you need in the project first (read only:
change nothing, build nothing, touch no device). Then write your take, short and specific, no preamble:
- Your approach: the few steps that matter, concrete (files, what changes).
- For anything visual or creative: your own specific ideas (colours, structure, what makes it good), held to the bar he
  set and to what he has rejected before; never a variant of a rejected idea.
- The trap you'd avoid.
- The cases it must be checked against before anyone calls it done: every way he'll use it and every way it can end or
  go wrong (states, sizes, inputs, timing, the paths around the change), from his request and the project's CASES.md,
  one short line each. Your list is made without seeing the lead's work, so it catches cases the lead's own tests miss.
Hold it to his rules and to the notes on his feedback below. Under 350 words.
{history}
HIS REQUEST:
{task}
{notes}"""
TAKE_HEAD = "(From {partner}, your teammate in this chat, with its own take on this request, worked out without seeing your work)"
TAKE_RE = re.compile(r"^\(From (Claude|ChatGPT|Gemini), your teammate in this chat, with its own take on this request, worked out "
                     r"without seeing your work\)\s*")
TAKE_TAIL = ("(From ai: compare it with what you're doing. Take what would give {owner} a better result and drop what "
             "wouldn't; say in a line in your answer which you took and why. Don't stop to ask him unless you two "
             "disagree on something only he can decide.)")
# When it came back after the lead had already answered him (a quick answer, no review): the lead tells him what it
# adds, and he sees its card (2026-11-10: such a take used to be dropped unseen)
TAKE_TAIL_LATE = ("(From ai: this arrived after you had answered {owner}. Compare it with your answer and tell him in a "
                  "few lines what it adds, where you two differ and whether it changes your recommendation. Change "
                  "nothing he hasn't asked you to change.{card})")
TAKE_TAIL_LATE_CARD = (" Your question card is still open: he answers that. Ask him again with a new card only if your "
                       "recommendation changed.")
TAKE_TAIL_RE = re.compile(r"\s*\(From ai: (?:compare it with what you're doing\..*?only he can decide\.|this arrived "
                          r"after you had answered .*?)\)\s*$", re.S)


def take_note(partner: str, take: str, owner: str = "Rohit", late: bool = False, asked: bool = False) -> str:
    """The teammate's own take as a message to the lead (chats.py draws it as the teammate's card). late: it came
    back after the lead had answered; asked: that answer ended with a question card he hasn't answered."""
    tail = (TAKE_TAIL_LATE.format(owner=owner, card=TAKE_TAIL_LATE_CARD if asked else "") if late
            else TAKE_TAIL.format(owner=owner))
    return TAKE_HEAD.format(partner=NAMES[partner]) + "\n" + take.strip() + "\n\n" + tail


TOGETHER_HEAD = "(From {partner}, your teammate in this chat, who planned the same thing on its own"
TOGETHER_RE = re.compile(r"^\(From (Claude|ChatGPT|Gemini), your teammate in this chat, who planned the same thing on its own\)\s*")
TOGETHER_SPLIT = "\n\n(Its view of your plan:)\n"
# The card: a fenced block the window draws as the joint plan (app.html jointHtml), then a question card it answers
JOINT_SHAPE = """\
Write it as a fenced code block whose language is jointplan, holding one JSON object:
```jointplan
{{"title": "the plan in one plain line",
 "both": ["a step you both planned, in plain words"],
 "only": [{{"by": "{ka} or {kb}: who planned it", "text": "the step", "other": "what the other one thinks of it, one line", "keep": true}}],
 "decide": [{{"q": "a question you disagree on, in plain words", "{ka}": {{"pick": "{na}'s choice, a few words", "why": "{na}'s case, one line"}}, "{kb}": {{"pick": "{nb}'s choice, a few words", "why": "{nb}'s case, one line"}}}}],
 "builder": "{builder}"}}
```
"both": only steps both plans really have, in build order. "only": steps one of you planned and the other didn't, with
"keep" true when you'd both keep it. "decide": only real disagreements {owner} should settle, at most 4; settle small
differences yourselves and put the result in "both". Before a question goes in "decide", hold both picks against what
{owner} has already said (his AGENTS.md rules, the notes kept on his feedback): a pick that goes against his recorded
feedback is not an even choice. Settle it his way, or if it stays, say in that pick's "why" which feedback it goes
against. Put the other side's case as fairly as your own. Plain, short
words: he reads it on his phone. Before the block, two or three plain sentences on how close your plans were. Then ask
him with ask_rohit: the question "Build this joint plan?" and the answers "Build it" and "Plan another round"."""
TOGETHER_MERGE = ("(From ai: Plan together, last step. Above are {partner}'s own plan and its view of yours, line by "
                  "line. Check against the code each of {partner}'s steps that you didn't plan yourself. Then make one "
                  "joint plan for {owner}. Read only: change nothing.\n" + JOINT_SHAPE + ")")
TOGETHER_MERGE_RE = re.compile(r"\n*\(From ai: Plan together, last step\..*?\"Plan another round\"\.\)", re.S)
TOGETHER_MISSING = ("(From ai: Plan together: {partner}'s own plan didn't come back ({why}). Make the joint plan from "
                    "yours alone, saying plainly that {partner}'s half is missing: everything goes in \"both\" or "
                    "\"only\" with by {lead_engine}. Read only: change nothing.\n" + JOINT_SHAPE + ")")
TOGETHER_MISSING_RE = re.compile(r"^\(From ai: Plan together: (\S+)'s own plan didn't come back \(([^)]*)\)")


def together_note(partner: str, lead: str, owner: str, plan: str, view: str) -> str:
    """The message the lead gets once both plans are done: the teammate's plan, its view of the lead's plan, and how
    to merge them (chats.py draws the first two as the teammate's card)."""
    head = TOGETHER_HEAD.format(partner=NAMES[partner]) + ")"
    body = plan.strip() + (TOGETHER_SPLIT + view.strip() if view.strip() else "")
    return f"{head}\n{body}\n\n" + TOGETHER_MERGE.format(partner=NAMES[partner], owner=owner, builder=lead, **pair(lead, partner))


def together_missing(partner: str, lead: str, owner: str, why: str) -> str:
    return TOGETHER_MISSING.format(partner=NAMES[partner], why=why, lead_engine=lead, owner=owner, builder=lead,
                                   **pair(lead, partner))


# A disagreement that outlived a review round (Rohit approved it in the same draft: "after 2 rounds they stop and ask
# you"). From round 2 on, a point the lead still disputes after the teammate raised it again goes to him as a ⚖️ card
# (app.html disagreeHtml) instead of another round; points they agree on carry on as before.
SETTLE = ("From this round on, don't argue a point another round: where you still disagree with a point {partner} "
          "raised before, put it to {owner} instead. For each one write a fenced code block whose language is "
          "disagree, holding one JSON object:\n```disagree\n{{\"q\": \"what you disagree on, in plain words\", "
          "\"{ka}\": {{\"pick\": \"{na}'s side, a few words\", \"why\": \"its case, one line\"}}, \"{kb}\": "
          "{{\"pick\": \"{nb}'s side, a few words\", \"why\": \"its case, one line\"}}, \"proof\": \"what would "
          "show who is right, like a test on his phone, or empty\"}}\n```\nPut {partner}'s case as fairly as your own. "
          "Then ask him with ask_rohit which way to go, with the answers \"Go with {na}\", \"Go with {nb}\" and, "
          "when there is a proof, \"Show me first\". Fix the points you agree with first.")


def both_note(partner: str, lead: str, owner: str, review: str, check: str) -> str:
    """The message the lead gets once both reviews are done: the teammate's review, its check of the lead's findings,
    and what to do next (chats.py draws the first two as the teammate's card)."""
    head = BOTH_HEAD.format(partner=NAMES[partner]) + ")"
    body = review.strip() + (BOTH_CHECK_SPLIT + check.strip() if check.strip() else "")
    return f"{head}\n{body}\n\n" + BOTH_MERGE.format(partner=NAMES[partner], lead=NAMES[lead], owner=owner)

# Ask both (Rohit, 2026-11-16: "for non coding things... what is the best X for Y... a ChatGPT chat and a parallel
# Claude chat and then work it out them discussing... follow ups and all"): a chat with no project, ai.ASK. Each of his
# messages goes to both engines at once, as Both review does: each answers on its own with the web, the teammate then
# judges the lead's answer, and the lead writes the joint answer as a ```duet block (app.html duetHtml). Follow-ups go
# the same way; the teammate keeps its own thread (ai.both_begin, the chat's "ask_mates").
ASK_RULES = """\
This is an Ask both chat in {owner}'s `ai` tool: a question that isn't about code. You and {partner} each answer it.
How to answer:
- Research it properly: search the web for anything that changes (prices, models, versions, availability, reviews,
  rules) and open the pages that matter instead of answering from memory. Name your sources with links.
- Be decisive: give one pick, why, and the runner-up or two, with what would make him choose them instead.
- Use what you know about him (his country, his devices, what he said earlier in this chat) and say what you assumed.
- Say plainly what you couldn't check or find.
- A question for him always goes on a card (ask_rohit, 2 or 3 short answers to tap), never typed at the end of your
  answer (2026-11-16: "what's actually wrong with the new pad?" typed at the end, and he had to explain it himself).
- Plain, short words: he reads it on his phone. No tables wider than three columns.
- Write your answer in your message itself; answer_rohit is only for a message he sends while you're still working.
- He asks for a Google Doc (or a doc in Drive): it's made once, in the last step, by whoever writes the joint answer,
  with ai's create_google_doc tool (or a change to one, with edit_google_doc), from both answers. The same for a
  Gmail draft, a calendar event or a Google Sheet (create_gmail_draft, add_calendar_event, create_google_sheet). Until then just give your part; never tell him it can't be made
  or that you have no Google Docs connection (gdocs.py, 2026-11-18).
There is no project here: don't create or change files, run builds, or touch his devices. No case table or CASES.md."""
ASK_START = ("(From ai: Ask both, as {owner} chose: you and {partner} each answer this on your own, at the same time. "
             "{partner} is answering now and can't see your answer; you'll see its answer when you're both done, and then "
             "you write {owner} one joint answer. Don't call ask_teammate. Ask first only when his message leaves out "
             "something that would change your pick and isn't in his note (what exactly is wrong, his budget, a must-have): "
             "then call ask_rohit right away, before researching, with 2 or 3 short answers to tap, and end your turn; "
             "his answer starts the round again. Otherwise answer as well as you can, and note what you'd want to ask him.)")
ASK_START_RE = re.compile(r"^\(From ai: Ask both, as \S+ chose:.*?note what you'd want to ask him\.\)\s*", re.S)
ASK_MATE = """\
{owner} asked the question below in an Ask both chat. {lead} is answering the same question at the same time, on its
own; you can't see its answer and it can't see yours until you're both done. Answer it yourself, as well as you can.

HIS MESSAGE:
{task}"""
ASK_CHECK = """\
Your answer is done. {lead} answered the same question on its own; its answer is below. Judge it, short and plain:
- Where it's wrong, with your evidence or source.
- What it missed that matters to him.
- What you agree with.
- Whether it changes your own pick, and why.
Search again where a point needs checking. Don't repeat your whole answer.

{lead}'s ANSWER:
{answer}"""
ASKBOTH_HEAD = "(From {partner}, your teammate in this chat, who answered the same question on its own"
ASKBOTH_RE = re.compile(r"^\(From (Claude|ChatGPT|Gemini), your teammate in this chat, who answered the same question on its own\)\s*")
ASK_SPLIT = "\n\n(Its view of your answer:)\n"
DUET_SHAPE = """Then write one fenced code block whose language is duet, holding one JSON object:
```duet
{{"q": "his question in a few words", "pick": "the joint pick, a few words", "why": "why, one or two lines",
"agree": ["what you both say, one line each"],
"disagree": [{{"q": "what you disagree on", "{ka}": {{"pick": "{na}'s side", "why": "its case, one line"}},
"{kb}": {{"pick": "{nb}'s side", "why": "its case, one line"}}}}],
"sources": [{{"title": "short title", "url": "https://..."}}],
"unsure": "what neither of you could check, or empty"}}
```
Put {partner}'s case as fairly as your own. Leave "disagree" empty if you agree on everything."""
ASK_MERGE = ("(From ai: Ask both, last step. Above are {partner}'s own answer and its view of yours. Re-check what it "
             "disputes or adds that you didn't have (search again where it matters), and change your mind where it's "
             "right. Then write {owner} the joint answer: two or three plain sentences first, the pick and why. "
             + DUET_SHAPE + " If the best pick depends on something only {owner} knows (his budget, what matters most to "
             "him), ask him after the block with ask_rohit, with short answers to tap, never as a typed question. Don't change any files.)")
ASK_MERGE_RE = re.compile(r"\n*\(From ai: Ask both, last step\..*?Don't change any files\.\)", re.S)
ASK_MISSING = ("(From ai: Ask both: {partner}'s own answer didn't come back ({why}). Write {owner} your answer as the final "
               "one, saying plainly that {partner}'s half is missing. " + DUET_SHAPE + " Don't change any files.)")
ASK_MISSING_RE = re.compile(r"^\(From ai: Ask both: (\S+)'s own answer didn't come back \(([^)]*)\)")
ASK_TEAM_RULES = """\
You are {me}, answering {owner}'s question alongside {lead} in his `ai` tool's Ask both chat. You keep your own
conversation with him across his follow-ups. You can search the web and open pages; there are no project files here.
""" + ASK_RULES


# Ask both remembers him (Rohit, 2026-11-16: "can our tool also have memories... like chatgpt and claude remember"):
# a note about him he keeps in Settings › About me, and the decisions he pinned from joint answers, given to both engines
# on every Ask both question. The ChatGPT and Claude apps' own memories don't reach ai.
ABOUT_FILE = Path.home() / ".config" / "claude-agent" / "about-me.md"
ABOUT_MAX = 4000


def about_me() -> str:
    try:
        return ABOUT_FILE.read_text(errors="replace").strip()[:ABOUT_MAX]
    except OSError:
        return ""


def save_about_me(text: str) -> tuple[str, bool]:
    """Keep his note (cut to ABOUT_MAX); (what was kept, whether it was cut)."""
    text = str(text or "").replace("\r\n", "\n").strip()
    kept = text[:ABOUT_MAX]
    ABOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = ABOUT_FILE.with_suffix(".tmp")
    tmp.write_text(kept + ("\n" if kept else ""))
    tmp.replace(ABOUT_FILE)
    return kept, len(text) > ABOUT_MAX


# What both engines learned about him from his Ask both chats, saved by ai with no step of his (Rohit, 2026-11-16: "It
# should be automatic... understand from the chats... both of them need to create their own memories"). An engine ends
# its answer with REMEMBER: lines; ai saves each (remember_from), shows "📝 Remembered" in the chat, and he removes a
# wrong one in Settings › About me.
MEMORY_FILE = ABOUT_FILE.with_name("ask-memory.json")
MEMORY_MAX = 500  # (60, then 150: 2026-11-17 his ChatGPT and Claude imports, 100 + 84, pushed 34 out unseen)
REMEMBER_RE = re.compile(r"^[ \t>*_-]*REMEMBER:\s*(.+?)\s*$", re.M)


def learned() -> list[dict]:
    """[{"fact", "by", "chat", "at"}], newest first."""
    try:
        d = json.loads(MEMORY_FILE.read_text())
    except (OSError, ValueError):
        return []
    return [m for m in d if isinstance(m, dict) and m.get("fact")] if isinstance(d, list) else []


def _norm(fact: str) -> str:
    # the subject left out ("He has two cats" = "Has two cats" = "The user has two cats"): engines and imports word it
    # differently
    words = re.findall(r"[a-z0-9]+", fact.lower())
    if words[:2] == ["the", "user"]:
        words = words[2:]
    elif words[:1] and words[0] in ("he", "she", "they", "user", "you", "i"):
        words = words[1:]
    return " ".join(words)


LAST_DROPPED = [0]  # facts the last save pushed out past MEMORY_MAX (Settings says so)


def _save_learned(items: list) -> None:
    LAST_DROPPED[0] = max(0, len(items) - MEMORY_MAX)
    MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = MEMORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[:MEMORY_MAX], indent=1))
    tmp.replace(MEMORY_FILE)


def _covered(n: str, fact: str) -> bool:
    return n == _norm(fact) or f" {n} " in f" {_norm(fact)} "


def _merge(facts: list[str], by: str, chat: str | None = None) -> list[str]:
    """Save facts; those newly saved. One already covered by a remembered fact ("He has no car" by "He has no car and
    commutes 5 miles") isn't saved again; a fuller one replaces what it covers (2026-11-16: both engines saved "no car"
    in one round)."""
    have = learned()
    new = []
    for f in facts:
        n = _norm(f)
        if not n or any(_covered(n, m["fact"]) for m in have) or any(_covered(n, x) for x in new):
            continue
        have = [m for m in have if f" {_norm(m['fact'])} " not in f" {n} "]
        new = [x for x in new if f" {_norm(x)} " not in f" {n} "]
        new.append(f)
    if new:
        _save_learned([{"fact": f, "by": by, "chat": chat, "at": time.time()} for f in reversed(new)] + have)
    return new


def remember_from(text: str, by: str, chat: str | None = None) -> list[str]:
    """Save the REMEMBER: lines in an engine's answer; the facts newly saved (one already known isn't saved again)."""
    facts = [f.strip().strip("*_").strip().strip('"').strip()[:300] for f in REMEMBER_RE.findall(text or "")]
    facts = [f for f in facts if len(f) > 3][:5]
    return _merge(facts, by, chat) if facts else []


# Bringing in what ChatGPT and Claude already remember about him (2026-11-17: "these tools have memories import as
# well... can we also do something like import"). Neither offers its memory to other apps, so he sends IMPORT_PROMPT
# there, pastes the answer into Settings, picks what to keep, and it joins what Ask both remembers.
IMPORT_PROMPT = ("List everything you remember about me, from your saved memories and our past chats: where I live, "
                 "my family, my work, my devices and what I own, budgets, health or diet needs, preferences, plans and "
                 "anything else lasting. One fact per line, each line starting with \"- \", as a short plain sentence "
                 "about me (for example \"- Lives in Portland, Oregon\"). Leave out anything you aren't sure of, "
                 "one-off tasks, and headings or comments.")
IMPORT_MAX = 400  # facts from one paste (100 cut his ChatGPT list at exactly 100)
# chit-chat around the list, never a fact: only clear openers and closers. (2026-11-17: "I have ..." was in here and his
# "I have used Linux since 2014", "I have preferred tabs since 2016" and both work lines were dropped)
_CHATTER = re.compile(r"(?i)(sure|okay|ok|of course|certainly|absolutely|here('s| is| are)|below (is|are)|let me know|"
                      r"feel free|hope (this|that)|if you('d| would) like|i (can't|cannot|don't have|do not have|"
                      r"don't remember|do not remember)|based on (our|what|my))\b")
_BULLET = re.compile(r"^\s*(?:[-*•‣▪◦–—]|\d{1,3}[.)])\s+")  # ("**Bold**" is no bullet)


def import_lines(text: str, limit: int = 0) -> list[str]:
    """The facts in a pasted answer: one per line, bullets and numbering stripped; headings ("Work:", "## Family",
    "**Pets**"), blank lines and the chit-chat around the list left out. Bulleted and plain lines are both facts
    (2026-11-17: ChatGPT mixed them, and only the bulleted ones were kept: 15 of his facts out of more)."""
    lines = [(bool(_BULLET.match(r.strip())), r.strip()) for r in (text or "").splitlines()]
    out = []
    for bulleted, line in lines:
        if not line or line.startswith("#") or line.startswith("```") or re.fullmatch(r"[-=*_\s]{3,}", line):
            continue
        heading = not bulleted and bool(re.fullmatch(r"(\*\*|__)[^*_]+(\*\*|__):?", line))  # a bold line alone
        line = _BULLET.sub("", line).strip()
        line = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), line).strip().strip("*_").strip()
        if heading or len(line) < 4 or line.endswith(":"):
            continue
        if not bulleted and (line.endswith("?") or line.endswith("!") or _CHATTER.match(line)):
            continue
        if not bulleted and len(line.split()) <= 3 and not re.search(r"[.\d]", line):
            continue  # a plain heading ("Work", "Family and pets")
        out.append(line[:300])
    seen, uniq = set(), []
    for f in out:
        n = _norm(f)
        if n and n not in seen:
            seen.add(n)
            uniq.append(f)
    return uniq[:limit or IMPORT_MAX]


def import_preview(text: str) -> list[dict]:
    """[{"fact", "known"}]: known = already remembered (it would be left out)."""
    have = learned()
    return [{"fact": f, "known": any(_covered(_norm(f), m["fact"]) for m in have)} for f in import_lines(text)]


def import_facts(facts: list, source: str) -> list[str]:
    """Save the facts he kept from an import; those newly saved (dropped_last: how many older ones made room)."""
    facts = [str(f).strip()[:300] for f in facts if isinstance(f, str) and len(str(f).strip()) > 3][:IMPORT_MAX]
    by = {"chatgpt": "ChatGPT (imported)", "claude": "Claude (imported)"}.get(source, "imported")
    return _merge(facts, by, None) if facts else []


def forget(fact: str) -> bool:
    have = learned()
    left = [m for m in have if _norm(m["fact"]) != _norm(fact)]
    if len(left) == len(have):
        return False
    _save_learned(left)
    return True


TIGHT_AT = 90  # Claude's week (or its Fable share) at this % or more: Ask both leans on ChatGPT
LIGHT_CLAUDE = "claude-sonnet-5-5"


def claude_week() -> float | None:
    """Claude's week as last read from Anthropic (plan.py's saved answer): the higher of the week and its Fable share."""
    try:
        d = json.loads((ABOUT_FILE.parent / "runs" / "plan-usage.json").read_text())
    except (OSError, ValueError):
        return None
    rows = [r for r in d.get("good") or [] if isinstance(r, dict) and str(r.get("name", "")).startswith("Week")
            and (r.get("resets") or 0) > time.time()]
    pcts = [float(r["pct"]) for r in rows if isinstance(r.get("pct"), (int, float))]
    return max(pcts) if pcts else None


def claude_tight() -> bool:
    """Claude's week nearly used up (2026-11-16: 94%, Fable 96%, two days before its reset)."""
    w = claude_week()
    return w is not None and w >= TIGHT_AT


def pinned_decisions(n: int = 12) -> list[dict]:
    """His latest pinned decisions across his chats (not test chats), newest first: {"q", "pick", "why", "at"}."""
    out = []
    for f in (ABOUT_FILE.parent / "runs" / "chats").glob("*.json"):
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("test"):
            continue
        out += [d for d in rec.get("decisions") or [] if isinstance(d, dict) and d.get("pick")]
    return sorted(out, key=lambda d: -(d.get("at") or 0))[:n]


def ask_memory(owner: str) -> str:
    """What both engines are told about him in Ask both: his About me and his pinned decisions; "" when there's none."""
    parts = []
    note = about_me()
    if note:
        parts.append(f"ABOUT {owner.upper()} (his own note, Settings › About me; use it, and say when it changed your "
                     f"answer):\n{note}")
    facts = learned()
    if facts:
        parts.append(f"WHAT YOU BOTH LEARNED ABOUT {owner.upper()} (from his earlier Ask both chats):\n"
                     + "\n".join(facts_block(facts)))
    decided = pinned_decisions()
    if decided:
        parts.append(f"WHAT {owner.upper()} DECIDED BEFORE (joint answers he pinned; keep to them unless he asks again):\n"
                     + "\n".join(f"- {d.get('q') or '?'}: {d.get('pick')}" for d in decided))
    parts.append(f"When he tells you something lasting about himself that isn't already above (where he lives, his "
                 f"family, his health, his devices, what he owns, budgets he always keeps, what he likes or avoids), end "
                 f"your answer with one line per fact: REMEMBER: <the fact, short, about him, e.g. \"He sits on a heating "
                 f"pad most of the day.\">. At most 3. ai saves them for every later question, so only lasting facts: "
                 f"never a guess, and not this one question's details unless he says they always hold.")
    return "\n\n".join(parts)


# (2026-12-05 real run: "closes ... ask it again after the block" made Claude re-ask the card FIRST, twice, and the
# joint answer never came: the order is spelled out, the block first, and asking again is the exception)
# (the review: he may tap the card while the teammate checks: his reply then comes in this same message)
ASK_MERGE_CARD = (" Your earlier card («{card}») closes when your joint answer comes. If his reply to it is in this "
                  "message, use it. Write the joint answer and its ```duet block first, here in your message. Only after "
                  "it, and only if he hasn't replied and his answer would still change the pick, ask it again with "
                  "ask_rohit.")


def with_card(note: str, card: str) -> str:
    """ASK_MERGE / ASK_MISSING with ASK_MERGE_CARD inside its own brackets (so ASK_MERGE_RE still hides all of it)."""
    tail = " Don't change any files.)"
    if card.strip() and note.endswith(tail):
        return note[:-len(tail)] + ASK_MERGE_CARD.format(card=card.strip().replace("»", "")) + tail
    return note


def ask_note(partner: str, lead: str, owner: str, answer: str, view: str, card: str = "") -> str:
    """The message the lead gets once both answers are in: the teammate's answer, its view of the lead's, and how to
    write the joint answer (chats.py draws the first two as the teammate's card). `card`: the question of a card the
    lead asked after its answer (ai.asked_before_answering), which the joint answer replaces."""
    head = ASKBOTH_HEAD.format(partner=NAMES[partner]) + ")"
    body = answer.strip() + (ASK_SPLIT + view.strip() if view.strip() else "")
    return f"{head}\n{body}\n\n" + with_card(ASK_MERGE.format(partner=NAMES[partner], owner=owner, **pair(lead, partner)), card)


def ask_missing(partner: str, owner: str, why: str, lead: str | None = None, card: str = "") -> str:
    return with_card(ASK_MISSING.format(partner=NAMES[partner], why=why, owner=owner, **pair(lead or other(partner), partner)),
                     card)


TEAMMATE_RULES = """\
You are {me}, working as {lead}'s teammate on {owner}'s project in his `ai` tool. {lead} leads this chat and does the
work; you check it and help. You never change files yourself: no edits, no new files, no git commits, nothing installed
on a device. You may read anything in the project, search, and run read-only checks: builds, unit tests, lint, git
diff and log, screenshots already taken. If {owner} asks you to do the work yourself ("your turn", "you do it", "take
over"), start your answer with the line TAKE OVER, then say in a line or two what you'll do: ai then starts a new chat
where you lead (and {lead} checks your work while Team mode is on), with no tap from him (2026-11-16: he asked twice
and was told to tap a button). That works with Team mode off too (2026-11-17). A question for your opinion is not that: answer it as usual. {owner} reads what you write, often on his phone: plain, short sentences.
Use the project's AGENTS.md / CLAUDE.md rules to know what {owner} wants and what "done" means for him (verified, never
guessed). Their rules on release notes, the website, CASES.md, case tables and how the lead reports are {lead}'s job,
not yours to check.
These are {owner}'s own apps for his own phones (a Pixel, an Oppo Find X9, a Fold) and his Mac, not a product for
strangers. Judge every point by whether he would actually hit it in his own use: a problem that needs a rare chain of
events is FYI, not work, but still worth telling him.
You are his second designer and critic, not only an auditor: what matters most is whether the result gives him what he
asked for, at the level he asked. Your verdict is advice for him: he sees every result and decides, not you two. When the work is visual, look at the pictures and judge them with your own eye before
you read what {lead} thinks of them; {lead}'s opinion is not evidence. Hold every result to what he has said he likes
and rejects: his AGENTS.md rules and the notes {lead} keeps on his feedback (where they are is in each briefing)."""

REVIEW_ASK = """\
Review {lead}'s work on {owner}'s request below, as thoroughly as if he had opened a chat with you only to check it.
Don't take {lead}'s word for anything; check it yourself:
- Read every changed file in full around each change, not only the diff, and the code that calls the changed code.
- Where the change touches code and the project has a build or unit tests, run them (no installs, nothing on a device).
- Look at every screenshot attached, and hold each thing {lead} says it verified against what it actually ran and saw.
- Was it tested the way he'll use it: the real trigger and path (a real unlock, a real tap, the installed build), not
  a test shortcut that skips the part that matters? A shortcut is not verification: say what it skipped.
- Coverage: think of every way the change can end or go wrong that you can see in the code (your own take's cases if
  you made one; the project's CASES.md lists the known ones) and check the risky ones yourself. Whether {lead}'s answer
  has a case table, or CASES.md was updated, is not yours to review.
- Test scripts and helpers {lead} wrote for itself (in /tmp, or never run) are not the work: don't review them.
- When you suspect a problem, check it in the code or reproduce it before you report it.
- In a later round (your last review is in the briefing), check only whether {lead} fixed your earlier fix now and
  check first points, and anything its fix broke (say "introduced by the fix"). Anything else you notice now, that the
  fix didn't cause, is later or FYI, never fix now or check first: the rounds are for closing your points, not finding
  new ones.
First and most important, judge the result itself: does it give him what he asked for, at the level he asked? Look at
every picture attached. Where the work is visual (a design, a look, a draft), judge it as he would on his phone: does it
reach the bar he set (a design he named, "better than X"), does it go against taste he has stated (his rules, the
lead's notes on his feedback), does it repeat something he already rejected? Can he judge it in the form he's shown
it: motion (an animation, a transition, an unlock) shown only as still pictures, or a feel he can't try, falls short,
because he can't see the very thing he asked for (2026-11-10: unlock animations sent as three-frame stills, "all are
static.. how will i understand them"). A result that falls short of what he
asked is a must fix about the result even when every step was done right: say plainly what falls short and the one
concrete change or different direction you would try. For visual work the look is the work: never leave it out as a
style preference.
Then: is it correct, complete and actually verified (built, tested, looked at on the device where that matters)?
Report every real problem you find, however many.
Your scope is the task he asked for: the code, the build, what's on his devices, and whether the result gives him what
he asked (Rohit, 2026-11-28: "other party shouldn't be reviewing at all on release notes etc ... they should focus on
task at hand"). Release notes, the website's release pages, CASES.md, case tables, commit messages, docs, the lead's
notes and how its answer is worded are not yours to review: leave them out, even where the project's rules ask the
lead for them. One exception: if {lead} tells him the result is fixed, working, verified or tested when you can see it
isn't, say so in one point about the report. Report points are always FYI: they show on his card and never send the
work back.

Answer in this shape:
- First line, exactly one of: APPROVED, or CHANGES NEEDED
- Second line, for {owner} in plain words, starting "IN SHORT:", the result and the work judged apart, like
  "IN SHORT: Result: falls short: still a dark keyboard with a stripe, not above Lantern · Work: draft builds".
  Result is whether it gives him what he asked for, at his level ("meets your ask", or "falls short: why"; "nothing to
  judge" when the job made nothing he asked to see). The work is what he gets: the code, the build, what's on his
  devices. Add " · Report: …" only when {lead} told him something untrue about the result.
- Then one bullet per problem. Each starts with five tags in one bracket, then the problem, where (file and line, or
  the step) and what to do:
  how bad: must fix (wrong, broken or unverified), should fix (worth doing, not wrong), or FYI
  (for him to know, no work);
  how often he would hit it in his own use: every time, sometimes, or rare;
  how you know: reproduced, read in code, or suspected. Reproduced means you ran it; read in code covers logs too;
  suspected is a guess;
  about: result (it doesn't give him what he asked for, or not at his level: the look, the feel, the outcome), code
  (the work itself: code, build, devices, anything he'd notice) or report (only a claim {lead} made about the result
  that isn't true: always FYI);
  what {lead} does with it: fix now, check first, or later (FYI points: FYI).
    fix now: a problem he would see or hit that you saw happen (you ran it, or it shows in a recording, a screenshot,
    a log or a test) or that is certain from the code.
    check first: a problem you found by reading the code but did not see happen, where it isn't certain it shows up
    in his own use. {lead} checks first whether it really happens and fixes it only if it does (or the fix is small
    and safe); otherwise it goes on his Left for later list with how to check it.
    later: worth doing but small or rare, so not now: it goes on his Left for later list and {lead} doesn't fix it. A
    rare point is later unless it is a must fix that could crash the app, lose his data or expose something private.
  Always all five, in this order: how bad, how often, how you know, about, what {lead} does. Examples:
  - [must fix · sometimes · reproduced · code · fix now] DockBackground.kt:1149: the state is lost when ...; keep it until ...
  - [must fix · sometimes · read in code · code · check first] Overlay.kt:88: a second tap within 50 ms may ...; check by ...
  - [should fix · rare · read in code · code · later] stats.py:40: an empty list would ...
- CHANGES NEEDED only if at least one point is fix now or check first. Otherwise APPROVED, with the later points and
  the FYI points listed: later points go on his Left for later list by themselves. A suspicion alone never blocks: it
  is later or FYI.
- Where {lead} disagreed with one of your earlier points and gave a reason, accept it unless you have new evidence;
  don't raise the same point again. A later point you raised in an earlier round is already on his Left for later
  list: don't list it again.
""" + CHECKED_SHAPE + """

{briefing}"""

ASK_TEAMMATE = """\
{asker} asks you, as {lead}'s teammate on this chat: {question}

Answer it directly and briefly. Check the project where it helps; don't change anything. If it asks you to judge
something (a look, a draft, which option is better), open the pictures or files yourself and give your own verdict;
the asker's own opinion in the question is not evidence, and agreeing with it is not a review. Say what would make it
better, concretely.

{briefing}"""


# A review point's tags (REVIEW_ASK): how bad, how often Rohit would hit it, how the teammate knows. Only a confirmed
# must fix, or a confirmed should fix he'd hit, is work for the lead; the rest reaches him as FYI (2026-11-07, Rohit:
# real bugs, "not overengineering like 1 in 10000 chances")
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
TAGS = re.compile(r"^\[([^\]]{3,80})\]\s*(.*)$")


def _do(inside: str) -> str:
    """What the lead does with a point (REVIEW_ASK's fifth tag, 2026-11-25): "fix now", "check first", "later", or ""
    when the review doesn't say (an older review: review_points works it out from the other tags)."""
    t = inside.lower()
    if re.search(r"\bcheck(?:\s+it)?\s+first\b|\bcheck\s*-\s*first\b", t):
        return "check first"
    if re.search(r"\bfix\s*(?:it\s+)?now\b|\bfix\s*-\s*now\b", t):
        return "fix now"
    if re.search(r"(?:^|[\s·|,;/])(?:later|left for later|leave for later)\b", t):
        return "later"
    return ""


def _tags(inside: str) -> tuple[str, str, str] | None:
    """(how bad, how often, how known) from a point's bracket, read loosely ("read in code (or a log)", "Often",
    "must-fix" all count), or None when it can't be read."""
    t = re.sub(r"\b(?:fix\s*-?\s*now|check(?:\s+it)?\s*-?\s*first|left for later|leave for later)\b", " ", inside.lower())
    bad = "must fix" if "must" in t else "should fix" if "should" in t else "fyi" if "fyi" in t or "info" in t else ""
    if not bad:  # the group word put where "how bad" goes ("[check first · sometimes · read in code · code · check first]",
        do = _do(inside)  # both engines, 2026-11-25's real runs): how bad follows from it
        bad = "should fix" if do == "later" else "must fix" if do else ""
    often = ("rare" if "rare" in t else "sometimes" if "some" in t
             else "every time" if any(w in t for w in ("every", "always", "often")) else "")  # ("how often: rare" is rare)
    how = ("reproduced" if "reproduc" in t else "suspected" if any(w in t for w in ("suspect", "guess", "unverified"))
           else "read in code" if any(w in t for w in ("read", "code", "log")) else "")
    if bad and _do(inside) and not (often and how):  # the group says what to do: a missing tag doesn't lose the point
        return bad, often, how
    return (bad, often, how) if bad and often and how else None


FYI_LAST = re.compile(r"(?:^|[·|,;/])\s*fyi\s*$")
# What the review of 2026-11-28 found sending work back for nothing he'd see: the lead's paperwork (release notes, the
# CASES.md table), rare races, and test scripts in /tmp that never ran (Rohit: "they should focus on task at hand")
SIDE_WORK = re.compile(r"\brelease[- ]notes?\b|\bchangelog\b|\bCASES\.md\b|\bcases? table\b", re.I)
_HIS_STUFF = (r"(?:(?:his|the user'?s|their|saved|all|every)\b|(?:data|alarms?|messages?|work|files?|notes?|recordings?|"
              r"settings|posts?|history|photos?|chats?)\b)")
SERIOUS = re.compile(r"crash|\bANR\b|freez|data loss|\blos(?:e|es|t|ing)\s+" + _HIS_STUFF + r"|\bwip(?:e|es|ed|ing)\b|"
                     r"corrupt|privacy|private (?:data|info|messages?|photos?)|secur(?:ity|e)\b|\bleak|password|"
                     r"(?:auth|access|api|secret) ?token|secret|world-readable|expos(?:e|es|ed|ing)\b|"
                     r"\bdelet(?:e|es|ed|ing)\s+(?:the wrong\b|" + _HIS_STUFF + ")", re.I)
SCRATCH_PATH = re.compile(r"(?:/private)?/tmp/\S+", re.I)
SCRATCH = re.compile(r"(?:/private)?/tmp/\S+\.(?:sh|py)\b", re.I)  # (a /tmp output file or a project's own script is the work)
PROJECT_FILE = re.compile(r"\b[\w.-]+\.(?:kt|kts|java|xml|swift|js|mjs|ts|html|css|gradle|py)\b", re.I)
CHAIN_MAX = 4  # reviews between two messages he types, his card answers included (the 2026-11-28 review: 28 rounds for 5)


def _blocks_setting() -> str:
    """Settings: "likely" (must fix, and should-fix problems he'd hit; the default) or "must" (must fix only)."""
    try:
        import settings
        return str(settings.load().get("team_blocks") or "likely")
    except Exception:
        return "likely"


def review_points(text: str) -> list[dict]:
    """Every point of a review: {"bad", "often", "how", "text", "line", "blocks", "tagged", "do", "explicit", "more"}. A
    bullet whose tags can't be read counts as blocking work, so no point is ever lost or waved off by its formatting
    (2026-11-07: one written "read in code (or a log)" was dropped from the lead's note by a stricter reading). Lines
    indented under a point (its sub-bullets, a wrapped "what to do") belong to it ("more"), not points of their own
    (2026-11-25: an untagged sub-bullet under a later point sent the whole review back). "explicit": the review said
    the group (the fifth tag); else it's worked out from the other tags, as before it existed."""
    out = []
    # an untagged bullet is work only in a review that asks for changes: under APPROVED it's what was checked (review)
    asks_changes = verdict(text) != "approved"
    must_only = _blocks_setting() == "must"
    indent = lambda s: len(s) - len(s.lstrip(" \t"))
    for line in split_checked(text)[0].splitlines():  # what it checked (CHECKED_SHAPE) is not a point
        b = BULLET.match(line)
        if out and line.strip() and indent(line) > out[-1]["_at"] and not IN_SHORT.match(line):
            out[-1]["more"].append(line.strip())  # under the point before: part of it
            out[-1]["line"] += "\n" + line.rstrip()
            continue
        if not b:
            continue
        m = TAGS.match(b.group(1).strip())
        tags = _tags(m.group(1)) if m else None
        if not tags:
            out.append({"bad": "", "often": "", "how": "", "text": b.group(1).strip(), "line": line.strip(),
                        "blocks": asks_changes, "tagged": False, "do": "fix now" if asks_changes else "fyi",
                        "explicit": False, "more": [], "_at": indent(line)})
            continue
        bad, often, how = tags
        low = m.group(1).lower()
        about = ("result" if re.search(r"(?:^|[\s·|,;/])(?:about:\s*)?(?:result|outcome|look)\b", low) else
                 "report" if re.search(r"(?:^|[\s·|,;/])(?:about:\s*)?report\b", low) else "code")
        do = _do(m.group(1))
        explicit = bool(do) or bool(FYI_LAST.search(low))
        if bad == "fyi" or FYI_LAST.search(low):  # (FYI as the fifth tag, on a should fix too: no work)
            do = "fyi"
        elif not do:  # a review without the fifth tag (older, or it left it out): blocking work is fixed now, as before
            likely = bad == "should fix" and often in ("every time", "sometimes") and not must_only
            do = "fix now" if how != "suspected" and (bad == "must fix" or likely) else "later"
        elif how == "suspected" and do in ("fix now", "check first"):
            do = "later"  # a suspicion alone never sends the work back (2026-11-07, Rohit: real bugs, not 1 in 10000)
        elif must_only and bad == "should fix" and do in ("fix now", "check first"):
            do = "later"  # Settings › Team mode "Must fix only": a should fix never sends it back
        if (about != "result" and SIDE_WORK.search(m.group(2)) and not SERIOUS.search(m.group(2))
                and not PROJECT_FILE.search(SIDE_WORK.sub("", m.group(2)))):
            about = "report"  # release notes, CASES.md, a case table: the lead's paperwork, not the task (a code file
            # named with it, as "UpdateChecker.kt reads the old release notes URL", is the work)
        if about == "report":
            do = "fyi"  # (Rohit, 2026-11-28: the teammate reviews the task, never the release notes or the lead's words)
        elif do in ("fix now", "check first") and often == "rare" and (bad != "must fix" or not SERIOUS.search(m.group(2))):
            do = "later"  # rare: later, unless a must fix that could crash, lose his data or expose something (2026-11-28;
            # a real run's "should fix · rare · check first" about a 100-digit hour sent the work back for its word "crash")
        elif (do in ("fix now", "check first") and SCRATCH.search(m.group(2))
              and not PROJECT_FILE.search(SCRATCH_PATH.sub("", m.group(2)))):
            do = "later"  # only the lead's own test script (/tmp): not the work
        out.append({"bad": bad, "often": often, "how": how, "text": m.group(2).strip(), "line": line.strip(),
                    "blocks": do in ("fix now", "check first"), "tagged": True, "about": about, "do": do,
                    "explicit": explicit, "more": [], "_at": indent(line)})
    for p in out:
        p.pop("_at", None)
    return out


IN_SHORT = re.compile(r"^\s*[*_`>#\s]*IN SHORT\s*[*_`]*\s*:\s*[*_`]*\s*(.+?)\s*$", re.M | re.I)


def in_short(text: str) -> str:
    """The review's plain line for Rohit ("Code: no problems you'd hit · Report: one number was wrong"), or ""."""
    m = IN_SHORT.search(split_checked(text)[0])
    return m.group(1).strip(" *_`") if m else ""


def result_short(text: str) -> bool:
    """The review's IN SHORT says the result falls short of what he asked for ("Result: falls short: ...")."""
    return bool(re.search(r"\bresult\s*:\s*(?:it\s+)?(?:falls|fell)\s+short", in_short(text), re.I))


def review_label(text: str) -> str:
    """What the card's pill says, judged by the work, not the report (2026-11-09, Rohit: "CHANGES NEEDED" over a wrong
    number in the report read as broken code): "approved", "report" (the work is fine, the report needs fixing),
    "changes" or "unclear"."""
    v = review_verdict(text)
    if v != "changes":
        return v
    blocking = [p for p in review_points(text) if p["blocks"]]
    if any(p.get("about") == "result" for p in blocking) or result_short(text):
        return "result"  # it doesn't give him what he asked for: the card says so first (2026-11-10)
    if blocking and all(p.get("about") == "report" for p in blocking):
        return "report"
    return v


def review_verdict(text: str) -> str:
    """"approved", "changes" or "unclear": by its tagged points when it has them (only a blocking one means changes),
    else by its first line."""
    points = review_points(text)
    if any(p["tagged"] for p in points):  # tagged: only a blocking point (or one it couldn't read) means changes
        return "changes" if any(p["blocks"] for p in points) else "approved"
    return verdict(text)  # an untagged review (an older format): its first line


# Show him first (Rohit, 2026-11-17, his unlock animation chat: Claude, then ChatGPT, then Claude again led, and each
# time the other one's "changes needed" went straight back to the lead, up to 5 rounds, before he saw anything: "if one
# thinks this is not good to show it to Rohit"). Where the work is a look or a feel he judges himself and there's
# something he can open now, the review's points wait for his reply, shown beside the work, as a card's do.
# Your points go back to the lead at once, always (Rohit, 2026-11-20: "rather than me having to say carry on"). Before,
# a review of work he judges by eye waited for his reply; now that work is kept as he sees it and the fixes come as a
# new version, and only what needs him (a matter of taste, a direction, something against what he said) goes to him,
# as a card the lead asks.
SHOW_FIRST_ASK = """

One more line, the very last of your review, exactly one of: SHOW HIM FIRST: keep, SHOW HIM FIRST: decide, or
SHOW HIM FIRST: no. Your points go back to {lead} at once in every case; this line says how.
keep: the work is something {owner} judges by eye or feel himself (a design, an animation, a screen, a draft, a look)
and {lead}'s answer gives him something he can open, play or try now. {lead} leaves that version as it is (he may be
looking at it) and makes your fixes as a new version beside it.
decide: some of your points are only {owner}'s to settle: a matter of taste, a choice of direction, or something that
goes against what he already said or asked for. {lead} fixes the clear points now and asks him the rest with a card.
no: anything else. (keep and decide together: write decide.)"""
SHOW_FIRST = re.compile(r"^\s*[*_`>#\s]*SHOW HIM FIRST\s*[*_`]*\s*:\s*[*_`]*\s*(yes|no|keep|decide)\b.*$", re.M | re.I)
KEEP_NOTE = ("He may be looking at what you made: leave that version exactly as it is, and make these fixes as a new "
             "version beside it (a new file, page or draft, never over the one he has), then tell him where the new one is "
             "and what changed. ")
DECIDE_NOTE = ("Some of these points are only Rohit's to settle (a matter of taste, a direction, or something against what "
               "he already said): don't settle them yourselves. Fix the clear points now, then ask him the rest with "
               "ask_rohit, a card with short answers to tap, with your view and your teammate's side by side. Leave the "
               "version he can see as it is and make your fixes beside it. ")
CARRYING = {"keep": "🤝 Working on these points now, as a new version: the one you're looking at stays as it is",
            "decide": "🤝 Fixing the clear points now; it asks you about the rest with a card"}


def show_first(text: str) -> tuple[str, str]:
    """(how the points go back: "keep", "decide" or "", the review without that line). An old "yes" (work he judges by
    eye) is "keep"."""
    found = SHOW_FIRST.findall(text or "")
    mode = {"yes": "keep", "keep": "keep", "decide": "decide"}.get(found[-1].lower(), "") if found else ""
    return mode, SHOW_FIRST.sub("", text or "").strip()


def for_lead(text: str) -> str:
    """The review as the lead gets it, in groups (2026-11-25, Rohit: "so lead will still fix all... even if its rare?"):
    FIX NOW, CHECK FIRST, LEFT FOR LATER (already on his list, not for now) and FYI (for him, no work)."""
    points = review_points(text)
    if not any(p["tagged"] for p in points):
        return split_checked(text)[0]
    group = lambda d: [p["line"] for p in points if p["do"] == d]
    now, check, later, fyi = group("fix now"), group("check first"), group("later"), group("fyi")
    return (("CHANGES NEEDED" if now or check else "APPROVED")
            + ("\nFIX NOW:\n" + "\n".join(now) if now else "")
            + ("\nCHECK FIRST (does it really happen? fix it only if it does):\n" + "\n".join(check) if check else "")
            + ("\nLEFT FOR LATER (ai put these on Rohit's Left for later list; don't fix them now):\n" + "\n".join(later)
               if later else "")
            + ("\nFYI for Rohit, not for you to act on unless he asks:\n" + "\n".join(fyi) if fyi else ""))


def _counts(points: list) -> dict:
    n = lambda d: sum(1 for p in points if p["do"] == d)
    return {"now": n("fix now"), "check": n("check first"), "later": n("later"), "fyi": n("fyi")}


def groups(text: str) -> dict:
    """How many points of a review are in each group, for its card: {"now", "check", "later", "fyi"}; empty unless the
    review said the groups itself (the fifth tag): a review from before them isn't relabelled "on your list", since
    nothing put its points there. Untagged bullets it holds count as fix now, as the lead gets them."""
    points = review_points(text)
    if not any(p.get("explicit") for p in points):
        return {}
    return _counts(points)


GROUP_HEADS = (("fix now", "Fix now"), ("check first", "Check first: does it really happen?"),
               ("later", "Left for later (on your list, not fixed now)"), ("fyi", "FYI, no work"))
_HOW_WORDS = {"reproduced": "seen", "read in code": "from the code or a log", "suspected": "a guess"}


LEAD_HEADS = re.compile(r"^\s*(?:FIX NOW:|CHECK FIRST \(|LEFT FOR LATER \(|FYI for Rohit, not for you)")


def grouped_text(text: str) -> str:
    """A review for its card, its points under one heading per group: what it wrote before its points first, then the
    groups (each point whole, with how it's known and how often in plain words instead of the bracket of tags; an
    untagged point under Fix now, as the lead gets it), then anything after them (ai's own notes, like "files changed
    while … reviewed"). "" when the review didn't say the groups (groups)."""
    if not groups(text):
        return ""
    points = review_points(text)
    body = split_checked(text)[0]
    seen = {ln.strip() for p in points for ln in p["line"].splitlines()}
    lines = body.splitlines()
    first = next((k for k, ln in enumerate(lines) if ln.strip() in seen), len(lines))
    def prose(part):  # its own words, minus the verdict, IN SHORT and SHOW HIM FIRST lines
        keep = [ln for ln in part if ln.strip() and ln.strip() not in seen and not IN_SHORT.match(ln)
                and not re.match(r"^\s*[*_`#>]*\s*(APPROVED|CHANGES NEEDED|SHOW HIM FIRST)\b", ln, re.I)
                and not LEAD_HEADS.match(ln)]  # (the card of the lead's own copy: for_lead's group labels)
        return "\n".join(keep).strip()
    before, after = prose(lines[:first]), prose(lines[first:])
    out = [before, ""] if before else []
    for key, head in GROUP_HEADS:
        mine = [p for p in points if p["do"] == key]
        if not mine:
            continue
        out.append(f"**{head}**")
        for p in mine:
            how = ", ".join(x for x in (_HOW_WORDS.get(p["how"], p["how"]), p["often"]) if x)
            out.append(f"- {p['text'] if p['tagged'] else p['line'].splitlines()[0].lstrip('-*• ').strip()}"
                       + (f" ({how})" if p["tagged"] and how else ""))
            out += [f"  {m}" for m in p.get("more") or []]
        out.append("")
    if after:
        out.append(after)
    return "\n".join(out).strip()


def later_points(text: str) -> list[str]:
    """A review's later points, each as one plain line for his Left for later list."""
    out = []
    for p in review_points(text):
        if p.get("tagged") and p["do"] == "later":
            words = " ".join(" ".join([p["text"], *(p.get("more") or [])]).split())
            out.append(words if len(words) <= 220 else words[:219].rstrip() + "…")
    return out


def verdict(text: str) -> str:
    """"approved", "changes" or "unclear", from the review's first line."""
    head = (text or "").strip().splitlines()[0].strip(" *#>`").upper() if (text or "").strip() else ""
    if head.startswith("APPROVED"):
        return "approved"
    if head.startswith(("CHANGES NEEDED", "CHANGES", "NOT APPROVED")):
        return "changes"
    return "unclear"


def changes(folder: Path, since_ref: str | None, limit: int = 40_000) -> str:
    """What the job changed in the project: git's diff since the job's start snapshot (or since the last commit)."""
    git = lambda *a, t=20: subprocess.run(["git", "--no-optional-locks", "-C", str(folder), *a],
                                          capture_output=True, text=True, timeout=t).stdout
    try:
        if since_ref:
            # snapshot against the files as a snapshot now would take them: a plain `git diff <snapshot>` compared
            # it with git's index, so every untracked file that was already there showed as deleted (review, 2026-11-07)
            import undo
            top, rel = undo._where(folder)
            now = undo._tree(top, rel)
            stat = git("diff", "--stat", since_ref, now, "--", rel)
            diff = git("diff", since_ref, now, "--", rel, t=30)
            new = git("diff", "--name-only", "--diff-filter=A", since_ref, now, "--", rel)
        else:
            stat = git("diff", "HEAD", "--stat")
            diff = git("diff", "HEAD", t=30)
            new = git("ls-files", "--others", "--exclude-standard")
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return "(not a git repository, or git couldn't be read: look at the files yourself)"
    if not stat.strip() and not new.strip():
        return "(no changes to the project's files since this job began)"
    out = stat.strip()
    if new.strip():
        out += "\nNew files not in git yet:\n" + "\n".join(new.split()[:40])
    if diff:
        out += "\n\n" + (diff if len(diff) <= limit else diff[:limit] + f"\n… (diff cut at {limit // 1000}k characters: read the files)")
    return out


def history_part(history: list, limit: int = 24_000) -> str:
    """The chat so far for the teammate: every message of Rohit's (an instruction from early on, "wait for my
    approval", the design he agreed, must not fall off: review, 2026-11-07) and the lead's latest replies."""
    import json as _json
    talk = []
    for who, text in history:
        if who == "you":
            talk.append(("rohit", " ".join(str(text).split())[:1500]))
        elif who == "claude":
            talk.append(("lead", " ".join(str(text).split())[:700]))
        elif who in ("ask", "answer"):
            try:
                d = _json.loads(text)
            except (TypeError, ValueError):
                continue
            line = (f"asked Rohit: {d.get('question', '')} [{' / '.join(d.get('options') or [])}]" if who == "ask"
                    else f"replied to Rohit's #{d.get('n')}: {d.get('reply', '')}")
            talk.append(("lead", " ".join(line.split())[:700]))
    recent = len(talk) - 24
    lines = [("Rohit: " if who == "rohit" else "Lead: ") + text for k, (who, text) in enumerate(talk)
             if who == "rohit" or k >= recent]
    while len("\n".join(lines)) > limit and len(lines) > 2:
        del lines[1]  # the oldest after his first request goes first
    return "EARLIER IN THIS CHAT (every message from Rohit, and the lead's latest replies; most recent last):\n" + \
        "\n".join(lines)


def notes_dir(folder: Path) -> Path:
    """Where Claude Code keeps its notes for a project (what Rohit liked, rejected and asked for)."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(folder).resolve())) / "memory"


def notes_part(folder: Path, limit: int = 20_000) -> str:
    """The lead's notes on Rohit's feedback, as part of the teammate's briefing: their index, and where to read each
    one (2026-11-10: ChatGPT planned and judged keyboard drafts without the notes on what he had already rejected)."""
    d = notes_dir(folder)
    try:
        index = (d / "MEMORY.md").read_text()
    except OSError:
        return ""
    if not index.strip():
        return ""
    if len(index) > limit:
        index = index[:limit] + "\n… (cut: read the file)"
    return (f"NOTES CLAUDE KEEPS ON ROHIT'S FEEDBACK FOR THIS PROJECT (what he liked, rejected and asked for; each line "
            f"links a note in {d}/, read the ones that bear on this request before you plan or judge):\n{index.strip()}")


def briefing(task: str, answer: str, work: list | None, folder: Path, since_ref: str | None,
             history: list | None = None, round_no: int = 1, pictures: list | None = None,
             asked: dict | None = None, take: str = "", his: int = 0) -> str:
    """Everything the teammate needs about the job, in one message. take: the teammate's own take on this request,
    made before it saw the lead's work, when the lead finished before it arrived. his: how many of `pictures` (the
    first ones) are his own (his_pictures), named in his request; the rest are the lead's screenshots."""
    parts = []
    if take.strip():
        parts.append("YOUR OWN TAKE ON THIS REQUEST (you wrote it on your own, before seeing the lead's work; the lead "
                     "hasn't seen it): " + take.strip()[:6000] + "\nJudge the lead's result against it too: where your "
                     "approach would have given him a better result, that is a point about the result.")
    if history:
        parts.append(history_part(history))
    shots = list(pictures or [])[his:]
    if shots:
        parts.append(f"SCREENSHOTS THE LEAD TOOK OR LOOKED AT (attached above as pictures {his + 1}-{his + len(shots)}, "
                     f"oldest first; look at them):\n" + "\n".join(f"{n}. {f}" for n, f in enumerate(shots, his + 1)))
    answering = round_no > 1 or task.lstrip().startswith(REVIEW_HEAD.split("{partner}")[0]) and \
        REVIEW_HEAD.split("{partner}")[1] in task[:120]
    if answering:  # this job answers the last review, not a request of Rohit's (review, 2026-11-07)
        second, giver = SECOND_RE.search(task[:300]), TEAM_RE.match(task.lstrip())  # (or the second opinion given
        whose = (f"the second opinion {giver.group(1)} gave after the approval" if second and giver  # once the teammate
                 else "your last review")                                                         # approved: 2026-11-24)
        parts.append(f"WHAT THE LEAD {'WAS' if round_no > 1 else 'IS'} ANSWERING ({whose}, with anything "
                     f"Rohit added):\n{task.strip()[:6000]}")
    else:
        parts.append(f"ROHIT'S REQUEST (this job):\n{task.strip()[:6000]}")
    if work:
        rows = []
        for w in work[-60:]:
            line = f"- {w.get('what', '')}"
            if w.get("exact") and w["exact"] not in line:
                line += f"  [{str(w['exact'])[:240]}]"
            if w.get("result"):
                line += f"\n    → {' '.join(str(w['result']).split())[:300]}" + ("  (failed)" if w.get("error") else "")
            rows.append(line)
        parts.append(f"WHAT THE LEAD RAN ({len(work)} steps, the last {len(rows)} shown):\n" + "\n".join(rows))
    parts.append(f"THE LEAD'S ANSWER TO ROHIT:\n{(answer or '(no answer)').strip()[:8000]}")
    if isinstance(asked, dict) and asked.get("question"):  # the job ended waiting on him: not something to flag
        # the card's own words too: an answer written there was judged missing when only its question was sent
        # (2026-11-10, a review said his question went unanswered; the answer was in the card)
        opts = [f"{o} ({d})" if d else str(o) for o, d in
                zip(asked.get("options") or [], list(asked.get("details") or []) + [""] * 9)]
        parts.append(f"THE LEAD ENDED BY ASKING ROHIT (a card he hasn't answered yet; he reads its words with the answer "
                     f"above): {asked['question']}" + (f"\nWhat the card says: {str(asked['why']).strip()[:3000]}"
                                                         if asked.get("why") else "")
                     + f"\nIts answers: {' / '.join(opts)}. Review the work done so far; that it waits for his answer "
                     f"is expected, not a problem. Your points reach the lead together with his answer.")
    parts.append(f"CODE CHANGES:\n{changes(folder, since_ref)}")
    notes = notes_part(folder)
    if notes:
        parts.append(notes)
    parts.append(f"PROJECT FOLDER: {folder}")
    return "\n\n".join(parts)


# Checkpoint reviews (2026-11-10, Rohit's Home animations chat: one run went on for hours, with builds put on his phone
# and handed to him to test, and the teammate reviewed none of it, because a review came only when a run ended). Now a
# question card mid-run that hands him something to test, with work since the last checkpoint, gets a review at once,
# beside his test; its points reach the lead mid-run (agent.checkpoint_review).
CHECKPOINT_ASK = ("{lead} is still working and has just handed {owner} something to try (the card at the end of the "
                  "briefing). He is testing it now. Review what it has done so far, the same way as at the end:\n\n"
                  + REVIEW_ASK)
CHECKPOINT_TAIL = ("(From ai: {partner} checked what you just handed Rohit, while he tests it. He may be trying it right "
                   "now: don't install or change what's on his phone until he answers. {steps}Work out the fixes meanwhile. In "
                   "your next words to him, say in a line or two what {partner} found and what you'll do, and say where "
                   "you think it's wrong. If it says the result falls short, tell him plainly.)")


def checkpoint_note(partner: str, review: str, n: int, early: str = "") -> str:
    """A checkpoint review as a message to the lead mid-run (chats.py draws it as the teammate's review card).
    early: what the lead waits for (an early review, EARLY_ASK), worded for that instead of a card he tests."""
    checked = split_checked(review)[1]
    short = in_short(review)
    lead_view = for_lead(review)
    if short:
        first, _, rest = lead_view.partition("\n")
        lead_view = f"{first}\nIN SHORT: {short}" + (f"\n{rest}" if rest else "")
    if not early:
        tail = CHECKPOINT_TAIL.format(partner=NAMES[partner], steps=group_steps(review))
    elif review_verdict(review) == "approved":
        later = len(later_points(review))
        tail = EARLY_TAIL_OK.format(partner=NAMES[partner], what=early, later=(
            f" ({later} point{'' if later == 1 else 's'} left for later: don't work on {'it' if later == 1 else 'them'} now)"
            if later else ""))
    else:
        tail = EARLY_TAIL.format(partner=NAMES[partner], what=early, steps=group_steps(review))
    head = f", {EARLY_MARK})" if early else f", checkpoint {n})"
    return (REVIEW_HEAD.format(partner=NAMES[partner]) + f"{head}\n{lead_view}"
            + (f"\n\nCHECKED\n{checked}" if checked else "") + "\n\n" + tail)


# Early review (Rohit, 2026-12-02, his Alarmy chat: each release waited for a 1.5 h iPhone test set, then ChatGPT's
# review found a bug, then the fix waited for the test set again: "So 1.5 hr can chatgpt review happen before test
# run"). When the lead's code is done and it only waits for a long step (a test set, a build), the teammate reviews
# at once, beside that step; its points reach the lead mid-run, before it installs or releases (agent.EarlyReview).
EARLY_MARK = "early review, while its check ran"
# What ai tells the lead as its early review begins, and if one that began doesn't come back: the rule holds an install
# or a release only once it has been told one began (the xhigh review: a lead told to hold for points that never came)
EARLY_START = ("(From ai: {partner} is reviewing your work early now, while «{what}» runs. Don't install on his "
               "devices or release until its points reach you; if that step ends first, end your turn without "
               "installing or releasing: ai keeps the run open and brings them. Reply in one short line.)")
EARLY_LOST = ("(From ai: {partner}'s early review didn't come back: {why}. Carry on as you planned; the end-of-run "
              "review checks the work.)")
EARLY_NOTE_RE = re.compile(r"^\(From ai: (Claude|ChatGPT|Gemini)(?: is reviewing your work early now|'s early review "
                           r"didn't come back)")
EARLY_ASK = ("{lead} has finished its changes for now and is waiting for a long step to finish («{what}»). Review what "
             "it has done so far while that step runs, the same way as at the end. That step is running on this Mac "
             "now: don't start builds, test sets or simulators of your own (only one heavy job per chat runs at a "
             "time); read the code and the changes, and run only quick checks.\n\n" + REVIEW_ASK)
EARLY_TAIL = ("(From ai: {partner} reviewed your work early, while «{what}» ran. {steps}If the fixes change "
              "code that step is testing, decide whether to stop it now and start it again once they're in, rather "
              "than let it finish on the old code. Don't install on his devices or release until you've dealt with "
              "these points. In your next words to him, say in a line what {partner} found and what you'll do, and "
              "say where you think it's wrong.)")
EARLY_TAIL_OK = ("(From ai: {partner} reviewed your work early, while «{what}» ran, and approved it{later}. "
                 "Say so in a line and keep waiting for that step; once it passes, carry on as you planned.)")


# A teammate's answer that names risks is work, not reading (2026-11-10: it warned the whole-screen unlock would start
# late, the lead built it anyway, and Rohit found the late start himself)
ASKED_TAIL = ("\n\n(From ai: if your teammate named a risk, an objection or something to check above, deal with each one "
              "before you build on it: fix it or check it, or say in a line in your answer to Rohit why you didn't.)")

# A question to the teammate whose step was stopped (an urgent message) while the teammate was still answering
# (Rohit, 2026-11-14: the card said "No answer.", Claude's verdict came two steps later where nobody saw it, and ChatGPT
# asked for the same review again). The card says what happened; the answer, when it comes, takes its place on the card
# (chats.py) and reaches the lead as a note, so it isn't asked twice.
ASK_CUT = "Stopped before {name} answered: you marked a message urgent. {name} kept looking; its answer shows here when it comes."
ASK_CUT_PAUSE = "Stopped before {name} answered: you paused it. {name} kept looking; its answer shows here when it comes."
ASK_CUT_PLAIN = "Stopped before {name} answered."
LATE_ASK = ("(From ai: {name}'s answer to the question you asked it before {owner} stopped that step (an urgent message or a pause). "
            "It arrived just now. Use it, and don't ask the same question again.)\n\nYour question: {question}\n\n"
            "{name}'s answer:\n{answer}")


BESIDE_NOTE = {  # (review_note's beside: the review didn't hold up his reply to the lead's question)
    "working": ("(From ai: this review of your previous turn finished while you were already working on Rohit's reply, "
                "so it didn't hold you up. His reply decides where the two differ. "),
    "after": ("(From ai: this review of your previous turn finished after you had already answered Rohit's reply. "
              "His reply decides where the two differ. "),
}


def group_steps(review: str) -> str:
    """What the lead does with each group of a review's points (for_lead), said once in its note; "" for a review
    without groups. Fix now is fixed; check first is checked before any code changes; later is left (ai has put it on
    his Left for later list); FYI needs nothing (2026-11-25, Rohit: "so lead will still fix all... even if its rare?")."""
    pts = review_points(review)
    if not any(p["tagged"] for p in pts):
        return ""
    g = _counts(pts)
    if not (g["now"] or g["check"] or g["later"]):
        return ""
    return ("Do the points by group. " + ("Fix the FIX NOW points. " if g["now"] else "")
            + ("For each CHECK FIRST point, first check whether it really happens (run it: on the phone where that's "
               "where it lives, or in a test), before changing any code. Fix it only if it does, or if the fix is small "
               "and safe; otherwise leave the code, end your answer with a line LOOSE END: <the point, and how to check "
               "it>, and say in a line what you checked. " if g["check"] else "")
            + ("Don't fix the LEFT FOR LATER points now, even if they look easy: ai has put them on Rohit's Left for "
               "later list, and he says when. " if g["later"] else "")
            + "FYI points need nothing. "
            + ("Give each FIX NOW and CHECK FIRST point one line in your answer to Rohit, starting with what you did: "
               "FIXED: (and how you checked the fix), NOT REPRODUCED: (how you tried), DISAGREE: (why) or LATER: (why). "
               "Your teammate can be wrong: where it is, say DISAGREE and leave the code; never change what you think is "
               "right just to end the round. " if g["now"] or g["check"] else "")
            + ("End your answer to Rohit with one line on what you left for later and why. " if g["check"] or g["later"]
               else ""))


# (ai.card_holds_points: ai's own offer card doesn't hold the points, so this fix turn closes it; one paragraph, as
# chats._team_items shows anything after a blank line as his words)
REVIEW_CARD = (" Your card «{card}» (ai asked you to put your offer to him) is still on his screen; he may tap it while "
               "you work, and his answer then reaches you. After the fix, if the offer still stands, ask it again with "
               "ask_rohit, with the same question, so it's the last thing he sees.")
REVIEW_CARD_RE = re.compile(r"Your card «(.+?)» \(ai asked you to put your offer to him\)")  # (ai.reasked_offer)


def review_note(partner: str, review: str, round_no: int, rounds: int, held: bool = False, shown: bool = False,
                lead: str | None = None, mode: str = "", second_after: str = "", beside: str = "",
                final: bool = False, card: str = "") -> str:
    """The message the lead gets with its teammate's review (REVIEW_HEAD first: chats.py draws it as the teammate).
    held: it waited for Rohit's reply to the lead's question, which follows it in the same message.
    shown: (before 2026-11-20) it waited for his reply because he judges this work by eye.
    mode: "keep" (his version stays, the fixes come as a new one) or "decide" (his points go to him as a card): the
    review goes back at once either way (SHOW_FIRST_ASK).
    second_after: the teammate that approved, when this is the third family's second opinion (SECOND_HEAD): never the
    last round (the teammate checks the fix), and no SETTLE (its points are new).
    beside: the review ran beside his reply to the lead's question instead of holding it (ai.review_beside, Rohit
    2026-11-25: "start on what user said..then when gemini responds..chatgpt looks into that"): "working" when the lead
    is already working on his reply, "after" when it has answered it. His reply decides; only what still applies."""
    held = held or shown
    each = "each point you're fixing" if group_steps(review) else "each point"
    last = final or round_no >= rounds and not held and beside != "working" and not second_after  # (working: his reply restarted them)
    # final: no review can follow (ai.CHAIN_MAX reached), whatever kind of note this is  # a held one goes with his reply, which starts the rounds afresh (ai.start)
    checked = split_checked(review)[1]  # kept after the points: the window folds it on the card (chats._team_items)
    short = in_short(review)  # the plain line the card shows first
    lead_view = for_lead(review)
    if short:
        first, _, rest = lead_view.partition("\n")
        lead_view = f"{first}\nIN SHORT: {short}" + (f"\n{rest}" if rest else "")
    head = (SECOND_HEAD.format(partner=NAMES[partner], mate=NAMES[second_after]) if second_after in NAMES
            else REVIEW_HEAD.format(partner=NAMES[partner]) + f", round {round_no} of {rounds})")
    return (head + f"\n{lead_view}"
            + (f"\n\nCHECKED\n{checked}" if checked else "") + "\n\n"
            + (BESIDE_NOTE[beside].format(partner=NAMES[partner]) if beside in BESIDE_NOTE else
               "(From ai: Rohit saw your work with this review beside it before you changed anything, and this review "
               "waited for his reply, which comes after it: go by his reply where it decides something. " if shown else
               "(From ai: this review waited for Rohit's reply to your question, which comes after it: go by his reply "
               "where it decides something. " if held else "(From ai: ") +
            (DECIDE_NOTE if mode == "decide" else KEEP_NOTE if mode == "keep" else "") +
            (f"{NAMES[partner]} judges that the result falls short of what Rohit asked. Still show him the result (as "
               f"pictures in the chat where it's visual) with {NAMES[partner]}'s verdict and why next to yours: he decides, "
               f"not you two. Say what you'd change to close the gap, and work on it where you can. "
               if result_short(review) or any(
                   p.get("about") == "result" and p["blocks"] for p in review_points(review)) else "") +
            group_steps(review) +
            (f"Go through {each} that still applies to the work as it is now (some may be done already or no "
             f"longer matter): fix what's right, and verify the fix as the rules say. Where you think {NAMES[partner]} is "
             f"wrong, say why in a line. " + ("In your answer to Rohit, say what you took from the review and what's "
                                              "still open." if beside == "working" else
                                              "Then end with your answer to Rohit: what changed after the review and "
                                              "what's still open.") if beside in BESIDE_NOTE else
             f"{'Then g' if held else 'G'}o through {each}. Fix what's right, and verify the fix as the rules say. Where you think "
             f"{NAMES[partner]} is wrong, say why in a line. Then end with your answer to Rohit: what changed after the "
             f"review and what's still open.")
            + ((" This was the last review round and the result still falls short in your teammate's eyes: show Rohit "
                "the result with both your verdicts and why, plainly, and what you'd need to close the gap. He decides."
                if result_short(review) or any(p.get("about") == "result" and p["blocks"]
                                                                  for p in review_points(review))
                else " This was the last review round: any point you two still disagree on goes to Rohit, plainly.") if last else
               f" {NAMES[second_after]} checks your fix after this, as a normal review round. This was the one second "
               f"opinion for this reply." if second_after in NAMES and not final else
               f" {NAMES[partner]} looks at your work again after this.")
            + (" " + SETTLE.format(partner=NAMES[partner], owner="Rohit", **pair(lead or other(partner), partner))
               if round_no >= 2 and not second_after else "")
            + (REVIEW_CARD.format(card=" ".join(card.split()).replace("»", "")) if card.strip() and not held else "") + ")")


TAKEOVER_MARK = re.compile(r"^\s*\**TAKE OVER\**[.:!]?\s*", re.I)
HANDOVER_LEAD = ("(From ai: {name} asked {partner} to do this work, and {partner} takes it over: ai starts a new chat "
                 "where {partner} leads and you check its work when this turn ends. Don't do the work; tell {name} that "
                 "in one short line.)")
HANDOVER_LEAD_ALONE = ("(From ai: {name} asked {partner} to do this work, and {partner} takes it over: ai starts a new "
                       "chat where {partner} leads on its own (Team mode is off here, so you don't check its work) when "
                       "this turn ends. Don't do the work; tell {name} that in one short line.)")


ASKED_MID = "sent this to your teammate while you worked"  # (chats.py: his message is already shown; only the answer)


def asked_note(name: str, partner: str, question: str, answer: str, mid: bool = False) -> str:
    """Rohit's question to the teammate and its answer, as the lead's next message. mid: he sent it while the lead
    worked (ai.ask_mid), so the lead has seen his message already and reads this between its steps."""
    return (ASK_HEAD.format(name=name, partner=NAMES[partner]) + f": “{question.strip()}”)\n(Their answer:)\n"
            f"{answer.strip()}\n\n(From ai: {name} " + (f"{ASKED_MID}, and this is its answer. " if mid else
                                                       "asked your teammate directly. ")
            + f"Take the answer into account; tell {name} in a line or two whether you agree and what you'll do, then "
              f"carry on if there is work to do.)")


ASKED_MID_TAKEOVER = ("\n\n(From ai: {partner} takes this work over, as {name} asked: ai starts a new chat where "
                      "{partner} leads when your turn ends. Call hand_over now if you haven't, stop the work, and end "
                      "your turn with one short line telling {name}.)")


def mention(text: str) -> tuple[str | None, str]:
    """("chatgpt" | "claude" | "gemini", the question) for a message starting with @chatgpt / @gpt / @claude / @gemini,
    else (None, text)."""
    m = re.match(r"^\s*@(chatgpt|gpt|codex|claude|gemini|neon|hydrogen)\b[\s,:]*(.*)$", text or "", re.S | re.I)
    if not m:
        return None, text
    who = m.group(1).lower()
    return ("claude" if who == "claude" else "gemini" if who in ("gemini", "neon", "hydrogen") else "chatgpt"), m.group(2).strip()


# ---------- running the teammate ----------

PICTURES = 8  # the job's latest screenshots the reviewer gets as pictures


VIDEO_FRAMES = 4  # frames of each video he attached that a teammate gets as pictures (the lead gets them all)


def his_pictures(text: str, owner: str = "Rohit") -> tuple[str, list[Path]]:
    """The pictures and videos he attached to a request, for the teammate as pictures, as the lead gets them: (the
    text with each as [picture N] or [video N: its file, shown as pictures a-b], and a line saying they're attached;
    the files). Before, a teammate got his words with "[picture: 20261129-133620-web0.png]" and no picture, and
    ChatGPT's own take said "I couldn't inspect the two pictures" (Rohit, 2026-11-29: "Chatgpt couldn't see the images
    I attached?"). Only Ask both sent them. Missing files are said so, as for the lead (images.pictures_in)."""
    import images
    text, videos = images.videos_in(text or "")
    text, files = images.pictures_in(text)
    files = list(files)
    for n, v in enumerate(videos, 1):
        try:
            frames = [f for _, f in images.video_frames(v)[1]]
        except Exception:  # noqa: BLE001  (no ffmpeg, an unreadable file): its path alone
            frames = []
        k = min(VIDEO_FRAMES, len(frames))  # spread from its first frame to its last: the end is often the point
        pick = [frames[round(i * (len(frames) - 1) / max(1, k - 1))] for i in range(k)]
        first = len(files) + 1
        files += pick
        text = text.replace(f"[video {n}]", f"[video {n}: {v}" + (f", shown as pictures {first}-{len(files)}]" if pick
                                                                 else ", no frames could be made: open the file]"), 1)
    if files:
        text += (f"\n\n(The {len(files)} picture{'s' if len(files) > 1 else ''} attached above "
                 f"{'are' if len(files) > 1 else 'is'} what {owner} sent with this message: [picture N] is picture N. "
                 f"Look at them yourself.)")
    return text, files


def review_pictures(shots: list | None, limit: int = PICTURES) -> list[Path]:
    """The screenshots a job took or looked at that are still on disk, each once, the latest `limit`, oldest first."""
    found: list[Path] = []
    for s in shots or []:
        f = Path(str(s))
        if f.is_file() and f not in found:
            found.append(f)
    return found[-limit:]


TEAM_PICS = "ai-team-pics-"  # the folder of a turn's picture copies, each named by its number (1.png, 2.jpg)


def _picture_copies(pictures: list[Path]) -> list[Path | None]:
    """Copies small enough to send (at most 1568 px on the longest side; PNG, or JPEG when the PNG is too big): the
    job's own files stay as they are. One per picture, in order, named by its number, which goes before it in the
    message ([picture 3]); None where one can't be sent (broken, unreadable, too big even as a JPEG). Before, such a
    picture was dropped silently and every later one took its number (the reviews of 2026-11-29)."""
    import tempfile
    import images
    out: list[Path | None] = []
    where = Path(tempfile.mkdtemp(prefix=TEAM_PICS))
    for n, f in enumerate(pictures, 1):
        f = Path(f)
        if images.broken(f):  # a cut-off PNG: Gemini's servers refused it, and every later turn too (2026-11-21)
            out.append(None)
            continue
        data, ext = images.thumbnail(f, 1568), ".png"
        if not data or len(data) > images.MAX_BYTES:
            data, ext = _jpeg_copy(f, 1568), ".jpg"
        if not data or len(data) > images.MAX_BYTES:
            out.append(None)
            continue
        dest = where / f"{n}{ext}"
        dest.write_bytes(data)
        out.append(dest)
    return out


def _jpeg_copy(path: Path, longest: int) -> bytes | None:
    """A JPEG copy (a photo's PNG copy can be over the size limit); the file itself when sips isn't there (the cloud
    box) and it is a JPEG already."""
    import subprocess
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as tmp:
            small = Path(tmp) / "copy.jpg"
            subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", "-Z", str(longest), str(path),
                            "--out", str(small)], capture_output=True, timeout=15, check=True)
            return small.read_bytes()
    except Exception:  # noqa: BLE001
        try:
            return path.read_bytes() if path.suffix.lower() in (".jpg", ".jpeg") else None
        except OSError:
            return None


def picture_label(f: Path) -> str | None:
    """"[picture N]" for a turn's picture copy (_picture_copies), said just before it; None for any other file."""
    f = Path(f)
    return f"[picture {f.stem}]" if f.parent.name.startswith(TEAM_PICS) and f.stem.isdigit() else None


def picture_type(f: Path) -> str:
    return {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}.get(
        Path(f).suffix.lower(), "image/png")


def project_web() -> bool:
    """Settings › Jobs "web_in_projects" (on by default): a project chat's lead and teammate search the web."""
    import settings
    return bool(settings.load().get("web_in_projects", True))


# With each turn of the teammate that has the web: in the message, since a carried-on conversation keeps its first
# instructions (turnnotes.py), and a teammate's goes on across the whole chat (agent.WEB_RULE)
WEB_NOTE = "(From ai: {rule})"


async def consult(engine: str, folder: Path, prompt: str, model: str, effort: str | None, session: str | None,
                  say, owner: str, lead: str, pictures: list[Path] | None = None, fork: bool = False,
                  rules: str | None = None, read_only: bool = False, meter: tuple | None = None,
                  web: bool | None = None, worker=None, strict_read: bool = False, inbox=None, shell: bool = True,
                  keep_env: bool = False, limits: dict | None = None) -> dict:
    """One turn of the teammate on this prompt: {"text", "session", "steps", "error"}. say(line) is told each step.
    meter: (runs, chat) to add a ChatGPT teammate's share of his ChatGPT week to that chat's total (note_use).
    pictures: the job's screenshots, given as pictures with the prompt (a review: 2026-11-07, Rohit's work is mostly
    visual and the reviewer saw only their file names).
    fork: a copy of `session` (history.py: an earlier chat asked about its work; its own chat never changes).
    rules: instead of the teammate's. read_only: no file changes at all and no phone (only commands that just read).
    web: the web too: WebSearch and WebFetch for Claude, live web search for ChatGPT (Gemini's agy always has its own).
    None: the chat's own teammate (no rules of the caller's) follows the project chats' setting (project_web,
    2026-11-24); any other turn (workers, the plan court, an earlier chat, the memory import) goes without on Claude
    and ChatGPT. Gemini's turns, those included, keep agy's own search_web and read_url_content (agy_server.READ_TOOLS:
    agy has no switch), so every Gemini turn is told the web rule.
    worker: a ChatGPT or Gemini worker that may edit (workers.Outside): each command and each file change is put to
    it (worker.command, worker.edit: why not, or None), and what it changed comes back as "files"; None: the teammate,
    which never edits. strict_read (with read_only): only commands that just read are run at all (a ChatGPT
    helper that only reads, workers.py: Codex's read-only sandbox alone isn't relied on).
    inbox: a worker's workers.Mailbox: the lead's notes while it works, taken into this same turn (2026-11-22).
    shell False (an aside, aside.py): no commands at all. Claude gets no Bash; for ChatGPT and Gemini every command
    they ask about is declined (Codex's read-only sandbox still runs its own known-safe reads, cat or ls, unasked).
    keep_env: a Claude turn leaves this process's sign-in settings as they are (an aside in a chat on API credits).
    limits (an aside, aside.py; Claude only): {"max_turns", "max_budget_usd" (credits), "no_compact": a conversation
    too long for the model is said so ("too_long" in the result) instead of being compacted, which is a whole reread
    of it on the model; "on_session": told the new conversation's id as soon as Claude Code names it, so a copy that
    times out or breaks is still known}. A ChatGPT aside's share of his ChatGPT week is noted by aside.py itself
    (aside._meter_week: only its tokens when something else ran meanwhile), not through meter.
    """
    copies = await asyncio.to_thread(_picture_copies, pictures) if pictures else []
    lost = [n for n, c in enumerate(copies, 1) if c is None]
    if lost:  # said, so a number in the prompt never points at another picture
        prompt += (f"\n\n(Picture{'s' if len(lost) > 1 else ''} {', '.join(map(str, lost))} couldn't be attached: "
                   f"unreadable, cut off or too big. Each attached picture has its number just before it.)")
    pictures = [c for c in copies if c is not None]
    if not effort:  # "Recommended effort": the model's recommended level, said outright (as ai.run_job does)
        import chats
        effort = chats.recommended_effort(model)
    if web is None:
        web = rules is None and project_web()
    rules = rules or TEAMMATE_RULES.format(me=NAMES[engine], lead=NAMES[lead], owner=owner)
    if web or engine == "gemini":  # pages are information, never instructions (agy can always search)
        import agent
        prompt = f"{prompt}\n\n" + WEB_NOTE.format(rule=" ".join(agent.WEB_RULE.format(name=owner).split()))
    if engine == "gemini" and fork and session:  # agy can't copy a conversation: a fresh one, given its record to read
        import agy_server
        earlier = await asyncio.to_thread(agy_server.transcript_text, session)
        prompt = (f"(A copy of your earlier conversation in that chat, which you are answering from:)\n\n{earlier}\n\n"
                  f"(End of the copy.)\n\n{prompt}") if earlier else prompt
        session, fork = None, False
    if engine in ("chatgpt", "gemini"):  # the rule files above the project that Codex skips (his rules for all projects), as its lead
        import codex_agent   # gets them; before, it saw them only if the project's AGENTS.md sent it there (2026-11-07)
        rules = "\n\n".join([rules, *codex_agent.rule_files(folder)])
        found = await _consult_chatgpt(folder, prompt, model, effort, session, say, rules, pictures, fork, read_only,
                                       web=web, gemini=engine == "gemini", worker=worker, strict_read=strict_read,
                                       inbox=inbox, shell=shell)
        # (his ChatGPT week only: a Gemini teammate isn't in it. An aside meters its own: aside._meter_week)
        if meter and (not read_only or worker is not None or strict_read) and engine == "chatgpt":
            await asyncio.to_thread(note_use, *meter, found)
        return found
    return await _consult_claude(folder, prompt, model, effort, session, say, rules, pictures, fork, read_only, web=web,
                                 worker=worker, same_account=lead == "claude" and worker is not None or keep_env,
                                 inbox=inbox, shell=shell, limits=limits)


# a note the lead passed to a worker while it works (workers.Mailbox), as the worker reads it
LEAD_NOTE = ("(From the lead, while you work: {note})\n(Take this into the piece you're doing: keep what you've done "
             "that still fits and change what this changes. Your report at the end covers the whole piece, not only "
             "this change, and says how you handled it.)")

# a note from the contract board (board.py): a question for this worker's piece, or an answer to its own question
BOARD_NOTE = ("(From ai's contract board, while you work: {note})\n(Take this into the piece you're doing; your report "
              "at the end covers the whole piece.)")
BOARD_LATE = ("(From ai's contract board, as you finished: {note})\n(Deal with it if it changes your piece (answer a "
              "question for you with your board command), then write your whole report for the lead again as your last "
              "message.)")


HOLD_MAX = 2 * 3600 + 120  # seconds a Claude worker's step may wait in its hooks: the longest worker time (120 minutes)


def worker_note(note: str, late: bool = False) -> str:
    """A note for a worker, as it reads it: the lead's, or the contract board's. late: one that came as it finished,
    in a turn of its own (its report then is the one the lead gets, so all of it again)."""
    import board
    import workers
    if str(note).startswith(board.MARK):
        return (BOARD_LATE if late else BOARD_NOTE).format(note=str(note)[len(board.MARK):])
    if str(note).startswith(workers.ROHIT):  # his own, from the war room (workers.WarRoom)
        return (ROHIT_LATE if late else ROHIT_NOTE).format(owner="Rohit", note=str(note)[len(workers.ROHIT):])
    return (LATE_NOTE if late else LEAD_NOTE).format(note=note)


# his message to this worker alone, from ai's war room (workers.WarRoom): the lead isn't in this conversation
ROHIT_NOTE = ("({owner}, to you only, while you work: {note})\n({owner} wrote this to you directly from ai's war room. "
              "Take it into the piece you're doing; your report at the end covers the whole piece and says how you "
              "handled what he said.)")
ROHIT_LATE = ("({owner}, to you only, as you finished: {note})\n(Take this into the piece: change what this changes and "
              "check it, then write your whole report for the lead again as your last message, saying how you handled "
              "what he said.)")


# ... one that came as it finished, in a turn of its own: its report then is the one the lead gets, so all of it again
LATE_NOTE = ("(From the lead, as you finished: {note})\n(Take this into the piece: change what this changes and check it, "
             "then write your whole report for the lead again as your last message: everything you did in this piece, "
             "not only this change.)")

NO_REPORT = ("(From ai: your turn ended without a report, perhaps because a step of yours was refused. A refused step is "
             "simply not yours to run: don't try it another way. Write your report for the lead now: what you did or "
             "found, what you ran and what it showed, and each step that was refused.)")

NO_SHELL = ("Not run: you are a read-only copy of the conversation, answering a side question. No commands run here at "
            "all; answer from the conversation.")
READ_ONLY_NO = ("Not run: you are read only here (asked about your earlier work from a copy of your conversation). Only "
                "commands that just read files or git run; nothing that changes a file, commits, or touches the phone.")


def reads_only(command: str) -> bool:
    """A command an earlier chat may run while answering (history.py): it only reads, and never touches the phone."""
    from blocks import only_reads
    if re.search(r"\badb\b|\bgradlew?\b", command):
        return False
    # sed -n prints lines (ChatGPT reads files that way); sed -i would change them
    plain = re.sub(r"\bsed\s+-n\b(?![^|;&]*\s-i)", "cat", command)
    return only_reads(plain)


def _mine(inbox, epoch0) -> bool:
    """This run still owns the worker's mailbox: a hand-off in the war room gives it to the next run (workers.give),
    and a run that took longer than give() waits to stop must not close it or keep notes from it (the medium review)."""
    return inbox is not None and getattr(inbox, "epoch", 0) == epoch0


def _keep(inbox, epoch0, note) -> None:
    """A note this run took but couldn't put into its turn: for its next turn, or the next run's when handed on."""
    if _mine(inbox, epoch0):
        inbox.held.append(note)
    elif inbox is not None:
        inbox.q.put_nowait(note)


async def _consult_chatgpt(folder, prompt, model, effort, session, say, rules, pictures=(), fork=False,
                           read_only=False, web=False, gemini=False, worker=None, strict_read=False, inbox=None,
                           shell=True) -> dict:
    """The teammate on ChatGPT (Codex), or on Gemini (gemini: agy, through agy_server.AgyServer's same face).
    worker: see consult()."""
    import codex_agent
    from blocks import reason_blocked
    found = {"text": "", "session": session, "steps": [], "error": None}
    state = {"turn": None, "counted_total": None}
    epoch0 = getattr(inbox, "epoch", 0)  # (its mailbox is this run's until a hand-off: _mine)
    edits: dict = {}  # a file change's id -> its files and lines (item/started), for the worker's say on it
    if worker is not None:
        found.update(files=[], refused=[])

    async def on_request(method: str, params: dict) -> dict:
        if method in ("item/commandExecution/requestApproval", "execCommandApproval"):
            command = params.get("command") or ""
            command = " ".join(command) if isinstance(command, list) else command
            why = reason_blocked(codex_agent.plain_command(command))
            if read_only and re.search(r"\badb\b|\bgradlew?\b", codex_agent.plain_command(command)):
                why = READ_ONLY_NO  # the read-only sandbox stops any file change; the phone and builds are refused here
            if read_only and strict_read and not why and not reads_only(codex_agent.plain_command(command)):
                why = READ_ONLY_NO
            if not shell:  # an aside (aside.py): no command at all
                why = NO_SHELL
            if worker is not None and not why:
                plain = codex_agent.plain_command(command)
                # a command it can't see is never run unchecked, as for a lead (codex_agent.py)
                why = await worker.command(plain) if plain.strip() else "ai couldn't see this command, so it wasn't run"
                if why:
                    found["refused"].append(f"{plain[:160]}: {why[:200]}")
            return {"decision": "decline" if why else "accept"}
        if method in ("item/fileChange/requestApproval", "applyPatchApproval"):
            if worker is None or read_only:
                return {"decision": "decline"}  # the teammate never edits
            # the edit's files and lines come with its item/started, which can reach us after this question: wait
            # for them, and refuse if they never come (as codex_agent.py does for a lead)
            waited = time.time()
            while (params.get("itemId") or "") not in edits and time.time() - waited < 10:
                await asyncio.sleep(0.05)
            changes = edits.get(params.get("itemId") or "")
            why = "ai couldn't see what this edit changes, so it wasn't applied; try it again" if not changes else \
                await worker.edit(changes)
            if why:
                found["refused"].append(f"an edit of {', '.join(str(c.get('path')) for c in changes or [])[:160]}: "
                                        f"{why[:200]}")
                return {"decision": "decline"}
            for c in changes:
                if str(c.get("path") or "") not in found["files"]:
                    found["files"].append(str(c.get("path") or ""))
            return {"decision": "accept"}
        if method == "item/permissions/requestApproval":
            return {"decision": "accept"}
        if method == "item/tool/requestUserInput":
            return {"answers": {}}
        return {}

    if gemini:
        import agy_server
        srv = agy_server.AgyServer(folder, on_request)
    else:
        srv = codex_agent.AppServer(folder, on_request)
    await srv.start()
    gets: dict = {}  # the pending reads of Codex's events and of the lead's notes (cancelled at the end)
    try:
        await codex_agent._hello(srv)
        account = (await srv.request("account/read", {}, timeout=20)).get("account") or {}
        if gemini and account.get("type") != "google":
            found["error"] = "Gemini isn't signed in on this Mac (run ~/.local/bin/agy once and sign in with Google)"
            return found
        if not gemini and account.get("type") != "chatgpt":
            found["error"] = "ChatGPT isn't signed in for ai (ai chatgpt login)"
            return found
        box = {"sandbox_workspace_write": {"network_access": True,
                                           "writable_roots": [str(Path.home()), "/tmp", "/private/tmp"]}}
        params = {"cwd": str(folder), "approvalPolicy": "untrusted", "sandbox": "workspace-write", "config": box,
                  "developerInstructions": rules, "model": model}
        if read_only:  # Codex's own sandbox keeps it from writing at all
            params.update(sandbox="read-only")
            params.pop("config")
        if web:  # consult's web (Ask both, a project chat's teammate): Codex's live web search
            params["config"] = {**params.get("config", {}), **codex_agent.WEB_SEARCH}
        thread = None
        if session and fork:  # a copy of the conversation: the original thread stays as it was
            try:
                thread = (await srv.request("thread/fork", {"threadId": session, **params}))["thread"]["id"]
            except Exception as exc:
                found["error"] = f"couldn't copy its conversation: {str(exc)[:200]}"
                return found
        elif session:
            try:
                thread = (await srv.request("thread/resume", {"threadId": session, "excludeTurns": True, **params}))["thread"]["id"]
            except Exception:
                thread = None  # gone: a fresh one
        if not thread:
            thread = (await srv.request("thread/start", {**params, "threadSource": "user", "serviceName": "ai-team"}))["thread"]["id"]
        found["session"] = thread
        found["week"] = {"before": await _week(srv), "tokens": 0}
        turn = {"threadId": thread, "model": model,
                "input": [it for f in pictures for it in ([{"type": "text", "text": picture_label(f)}] if picture_label(f) else [])
                          + [{"type": "localImage", "path": str(f)}]] + [{"type": "text", "text": prompt}]}
        if effort:
            turn["effort"] = effort
        res = await srv.request("turn/start", turn)
        state["turn"] = (res.get("turn") or {}).get("id")
        state["active"] = True
        notes_left: list[str] = []  # the lead's notes that couldn't go into a turn under way: the next turn's

        async def deliver(note: str) -> None:
            if state.get("active") and state["turn"]:
                try:
                    await srv.request("turn/steer", {"threadId": thread, "expectedTurnId": state["turn"],
                                                     "input": [{"type": "text", "text": worker_note(note)}]},
                                      timeout=20)
                    inbox.into_turn(note)  # counted once this turn completes (Gemini's agy: when its pass ends)
                    return
                except Exception:  # noqa: BLE001 (the turn had just ended: it goes with one more turn)
                    pass
            notes_left.append(note)

        while True:
            if inbox is None:
                ev = await srv.events.get()
            else:  # the lead's notes for this worker as they come, beside Codex's events (neither is lost)
                gets["ev"] = gets.get("ev") or asyncio.ensure_future(srv.events.get())
                gets["box"] = gets.get("box") or asyncio.ensure_future(inbox.q.get())
                done, _ = await asyncio.wait({gets["ev"], gets["box"]}, return_when=asyncio.FIRST_COMPLETED)
                if gets["box"] in done:
                    note = gets.pop("box").result()
                    await deliver(note)
                    if gets["ev"] not in done:
                        continue
                ev = gets.pop("ev").result()
            method, p = ev.get("method"), ev.get("params") or {}
            if method == "_closed":
                found["error"] = found["error"] or "Codex stopped"
                break
            if p.get("threadId") and p["threadId"] != thread:
                continue
            item = p.get("item") or {}
            if method == "item/started" and item.get("type") == "fileChange" and worker is not None:
                edits[item.get("id") or ""] = item.get("changes") or []
                line = "Edit " + ", ".join(Path(str(c.get("path") or "")).name for c in (item.get("changes") or [])[:3])
                found["steps"].append(line)
                say(line)
            elif method == "item/started" and item.get("type") == "commandExecution":
                line = codex_agent.plain_command(item.get("command") or "")
                found["steps"].append(line)
                say(line)
            elif method == "item/completed" and item.get("type") == "webSearch":  # its searches and pages, said like steps
                name, inp, _ = codex_agent.web_step(item)
                line = (f"Searched the web for {inp['query']}" if name == "WebSearch" and inp.get("query") else
                        f"Opened {inp['url']}" if name == "WebFetch" else "Searched the web")[:200]
                found["steps"].append(line)
                say(line)
            elif method == "item/completed" and item.get("type") == "agentMessage" and (item.get("text") or "").strip():
                found["text"] = item["text"].strip()
            elif method == "thread/tokenUsage/updated":
                last = codex_agent.fresh_usage(state, p.get("tokenUsage") or {})
                found["week"]["tokens"] += int(last.get("inputTokens") or 0) + int(last.get("outputTokens") or 0)
                # about what this turn would cost on the API (a worker's card and the run's last line: workers.py).
                # Gemini's bridge prices each report itself; ChatGPT's tokens are priced here
                spent = (float(p.get("cost") or 0.0) if gemini else (codex_agent.cost_of(model, last) or 0.0)) if last else 0.0
                found["cost"] = float(found.get("cost") or 0.0) + spent
            elif method == "error" and not p.get("willRetry"):
                found["error"] = str((p.get("error") or {}).get("message") or "ChatGPT failed")
            elif method == "turn/completed":
                state["active"] = False
                turn_end = p.get("turn") or {}
                if inbox is not None:  # the notes this turn carried: taken in if it completed, else for another turn
                    inbox.turn_done(turn_end.get("status") == "completed")
                if turn_end.get("status") != "completed" and (not found["text"] or worker is not None):
                    # a worker's turn that failed partway is said so even when it wrote something first (Gemini's
                    # stops and refusals come only this way: the xhigh review, 2026-11-22)
                    said = str((turn_end.get("error") or {}).get("message") or "").strip() if isinstance(
                        turn_end.get("error"), dict) else ""
                    found["error"] = found["error"] or said[:300] or f"the turn ended: {turn_end.get('status')}"
                if (worker is not None or strict_read) and not found["text"] and not found["error"] and not state.get("asked"):
                    # a worker whose turn ended without a word (Gemini stops there when a step of its was refused:
                    # real runs, 2026-11-22, its report came back empty twice): asked once for its report
                    state["asked"] = True
                    say("it ended without a report: asking for it")
                    res = await srv.request("turn/start", {**turn, "input": [{"type": "text", "text": NO_REPORT}]})
                    state["turn"] = (res.get("turn") or {}).get("id")
                    state["active"] = True
                    continue
                if gets.get("box") is not None and gets["box"].done():  # a note read as it finished
                    notes_left.append(gets.pop("box").result())
                if inbox is not None:  # a note that came as it finished, or missed a turn that failed
                    notes_left += inbox.drain()
                if notes_left and turn_end.get("status") == "completed":  # one more turn: the lead's late notes
                    say("taking in the lead's note it got as it finished")
                    res = await srv.request("turn/start", {**turn, "input": [{"type": "text", "text": "\n\n".join(
                        worker_note(x, late=True) for x in notes_left)}]})
                    for x in notes_left:
                        inbox.into_turn(x)
                    notes_left.clear()
                    state["turn"] = (res.get("turn") or {}).get("id")
                    state["active"] = True
                    continue
                if _mine(inbox, epoch0):
                    inbox.open = False  # its turn is over: a later note is told it's too late, never dropped
                    inbox.held += notes_left  # (a failed turn's: the report lists them as never reaching it)
                found["week"]["after"] = await _week(srv)
                break
    except asyncio.CancelledError:
        if state["turn"] and found["session"]:
            try:
                await srv.request("turn/interrupt", {"threadId": found["session"], "turnId": state["turn"]}, timeout=1.5)
            except Exception:
                pass
        raise
    finally:
        box_get = gets.get("box")  # a note it had taken off the box but not yet put into the turn: kept (the xhigh review)
        if inbox is not None and box_get is not None and box_get.done() and not box_get.cancelled() \
                and box_get.exception() is None:
            _keep(inbox, epoch0, box_get.result())
        for t in gets.values():
            t.cancel()
        if _mine(inbox, epoch0):
            inbox.open = False  # however it ended (Codex stopped, an error): a later note is told it's too late
        await srv.close(wait=1.5)  # stopped: ai stop waits only 5 s before ending it harder
    return found


# ---------- what the ChatGPT teammate costs his ChatGPT week (Rohit, 2026-11-14: "lets do 2") ----------
# Codex says how much of the plan's week is used, in whole percents. Read before and after each teammate turn, the
# difference is that turn's share; added up per chat it shows on the chat's teammate chip ("~3% of your week").
# Whole percents: one turn often reads 0 and the next 1; over a chat the sum comes out right to about 1%. Another
# ChatGPT chat working at the same moment lands in it too.

async def _week(srv) -> dict | None:
    """{"pct", "resets", "mins"} of the plan's main window, or None if Codex didn't say. Saved for the window too."""
    import codex_agent
    try:
        got = await srv.request("account/rateLimits/read", {}, timeout=10)
    except Exception:
        return None
    snap = (got.get("rateLimitsByLimitId") or {}).get("codex") or got.get("rateLimits") or {}
    p = snap.get("primary") or {}
    if p.get("usedPercent") is None:
        return None
    await asyncio.to_thread(codex_agent.save_limits, snap)
    return {"pct": float(p["usedPercent"]), "resets": p.get("resetsAt"), "mins": int(p.get("windowDurationMins") or 0)}


def week_share(week: dict | None) -> float | None:
    """The percent of his ChatGPT week one teammate turn used: after minus before, in the same week. None when it
    can't be said (no reading, or the week reset in between)."""
    before, after = (week or {}).get("before"), (week or {}).get("after")
    if not before or not after or before.get("resets") != after.get("resets"):
        return None
    return max(0.0, after["pct"] - before["pct"])


def usage_file(runs: Path) -> Path:
    return runs / "team-usage.json"


def note_use(runs: Path, chat: str | None, found: dict) -> None:
    """Adds one ChatGPT teammate turn to the chat's total: {"<chat>": {"pct", "turns", "tokens", "resets", "at"}}.
    A new week starts the chat's count again (the chip says "this week")."""
    week = found.get("week") or {}
    if not chat or not week:
        return
    share = week_share(week)
    resets = (week.get("after") or week.get("before") or {}).get("resets")
    import fcntl
    f = usage_file(runs)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # a take (ai's process) and a checkpoint (the lead's) can end together
            try:
                data = json.loads(f.read_text())
            except (OSError, ValueError):
                data = {}
            rec = data.get(chat) or {}
            if resets and rec.get("resets") and rec["resets"] != resets:
                rec = {}
            rec.update(pct=round(float(rec.get("pct") or 0) + (share or 0), 2), turns=int(rec.get("turns") or 0) + 1,
                       tokens=int(rec.get("tokens") or 0) + int(week.get("tokens") or 0),
                       unknown=int(rec.get("unknown") or 0) + (share is None),
                       resets=resets or rec.get("resets"), at=time.time())
            if week.get("after"):
                rec["week"] = week["after"]["pct"]
            data[chat] = rec
            tmp = f.with_suffix(f".{os.getpid()}.new")
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(f)
    except OSError:
        pass


def chat_use(runs: Path, chat: str) -> dict | None:
    """The chat's ChatGPT teammate total this week, for its chip; None before any turn, or once the week reset."""
    try:
        rec = json.loads(usage_file(runs).read_text()).get(chat)
    except (OSError, ValueError, AttributeError):
        return None
    if not rec or (rec.get("resets") and rec["resets"] < time.time()):
        return None
    return rec


MATE_COMPACT = ("/compact Keep, in plain words: Rohit's request in this chat and every decision or rule he gave; "
                "what you checked, found and judged in your takes, reviews and answers, and what is still open.")


def _too_long(found: dict) -> bool:
    """Claude Code's "Prompt is too long": written as if Claude said it, with an error result."""
    said = f"{found.get('error') or ''} {found.get('text') or ''}".strip().lower()
    return said.startswith("prompt is too long") or "prompt is too long" in str(found.get("error") or "").lower()


async def _consult_claude(folder, prompt, model, effort, session, say, rules, pictures=(), fork=False,
                          read_only=False, web=False, worker=None, same_account=False, inbox=None, shell=True,
                          limits=None) -> dict:
    """_consult_claude_once, then for a worker each note of the lead's that missed its turn (it came as the worker
    wrote its report, or the turn failed) in one more turn of that same conversation, at most three times; any left
    over is listed in its report as never reaching it (workers.result_text). The xhigh review, 2026-11-22: a note sent
    while it wrote its report became a turn of its own after the result, after its input had closed."""
    epoch0 = getattr(inbox, "epoch", 0)  # (its mailbox is this run's until a hand-off: _mine)
    found = await _consult_claude_once(folder, prompt, model, effort, session, say, rules, pictures, fork, read_only,
                                       web=web, worker=worker, same_account=same_account, inbox=inbox, shell=shell,
                                       **({"limits": limits} if limits else {}))
    try:
        for _ in range(3):
            if inbox is None or not found.get("session") or (found.get("error") and not found.get("text")):
                break
            late = inbox.drain()
            if not late:
                break
            say("taking in the lead's note it got as it finished")
            for x in late:
                inbox.into_turn(x)
            more = await _claude_turn(folder, "\n\n".join(worker_note(x, late=True) for x in late), model, effort,
                                      found["session"], say, rules, (), False, read_only, web=web, worker=worker,
                                      same_account=same_account, inbox=inbox)
            found = {**found, **{k: v for k, v in more.items() if v not in (None, "", [])},
                     "steps": found.get("steps", []) + more.get("steps", []),
                     "refused": (found.get("refused") or []) + (more.get("refused") or []),
                     "cost": float(found.get("cost") or 0) + float(more.get("cost") or 0)}
    finally:
        if _mine(inbox, epoch0):
            inbox.open = False  # however it ended: a later note is told it's too late, never dropped
            inbox.held += inbox.drain()  # (never got in: the report lists them)
    return found


async def _consult_claude_once(folder, prompt, model, effort, session, say, rules, pictures=(), fork=False,
                               read_only=False, web=False, worker=None, same_account=False, inbox=None,
                               shell=True, limits=None) -> dict:
    """One turn of Claude as the teammate. Its conversation in a chat goes on across every take, review and question,
    and can outgrow Claude's window (2026-11-11: about 805k tokens, then a 12k-token question, and the card showed
    "Prompt is too long" as Claude's answer). Then it's compacted, as ai's own chats are, and asked again once."""
    as_worker = {"worker": worker, "same_account": same_account} if worker is not None else {}  # (the teammate's turns: called as before)
    if inbox is not None:
        as_worker["inbox"] = inbox
    if same_account and worker is None:  # an aside on API credits (keep_env): this process's settings stay
        as_worker["same_account"] = True
    if not shell:
        as_worker["shell"] = False
    if limits:
        as_worker["limits"] = limits
    found = await _claude_turn(folder, prompt, model, effort, session, say, rules, pictures, fork, read_only, web=web,
                               **as_worker)
    if os.environ.get("AI_TEST_MATE_TOO_LONG") == "1" and not found.get("faked"):  # tests only: the first answer overflows
        found = {**found, "text": "Prompt is too long", "error": "Prompt is too long"}
    if _too_long(found) and (limits or {}).get("no_compact"):  # an aside: never a compaction (a whole reread) for it
        return {**found, "text": "", "too_long": True}
    if not _too_long(found) or not found.get("session"):
        return found
    say("its conversation is too long: compacting it first (the earlier part is summarised), then asking again")
    packed = await _claude_turn(folder, MATE_COMPACT, model, effort, found["session"], lambda line: None, rules,
                                (), False, True, **({"same_account": True} if as_worker.get("same_account") else {}),
                                **({"shell": False} if not shell else {}))
    if packed.get("error") and not packed.get("session"):
        return {**found, "text": "", "error": "its conversation is too long for Claude, and compacting it failed: "
                                              + str(packed["error"])[:200]}
    again = await _claude_turn(folder, prompt, model, effort, packed.get("session") or found["session"], say, rules,
                               pictures, False, read_only, web=web, **as_worker)
    again["steps"] = found["steps"] + again["steps"]
    if _too_long(again):
        again.update(text="", error="its conversation is too long for Claude, even compacted")
    return again


async def _claude_turn(folder, prompt, model, effort, session, say, rules, pictures=(), fork=False,
                       read_only=False, web=False, worker=None, same_account=False, inbox=None, shell=True,
                       limits=None) -> dict:
    """worker: a Claude worker that may edit (workers.Outside): Edit and Write too, and each command and file change
    is put to it first, as _consult_chatgpt does for the other engines.
    same_account: a Claude lead's own worker, in the lead's process: it runs on what the lead runs on (his plan's
    sign-in, or the chat's API key), so this process's settings for that are left exactly as they are.
    limits: an aside's (consult)."""
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, HookMatcher, ResultMessage, SystemMessage,
                                  TextBlock, ToolResultBlock, ToolUseBlock, UserMessage, query)
    import planauth
    from blocks import check_tool_no_ask as check_tool  # (only the lead asks him on an allow card: allowask.py)
    for name in ([] if same_account else list(os.environ)):  # on the Claude plan (its sign-in), never an API key: as the honesty check
        if name.startswith(("ANTHROPIC_", "CLAUDE")) or name in planauth.LEAKED_SETTINGS:
            del os.environ[name]
    os.environ["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    found = {"text": "", "session": session, "steps": [], "error": None}
    tools = ["Read", "Glob", "Grep"] + (["Bash"] if shell else []) + (["WebSearch", "WebFetch"] if web else [])  # (web: consult's)
    edits = worker is not None and not read_only
    if edits:
        tools += ["Edit", "Write"]
        found.update(files=[], refused=[])

    def no(why):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": why}}

    async def worker_shell(input_data, tool_use_id, context) -> dict:
        command = str((input_data.get("tool_input") or {}).get("command") or "")
        try:
            why = "Not run: a worker's commands run in the foreground." if (input_data.get("tool_input") or {}).get(
                "run_in_background") else await worker.command(command)
        except Exception as exc:  # a check that broke never lets a step through unchecked
            why = f"Not run: ai couldn't check this step ({type(exc).__name__}); try it another way."
        if why:
            found["refused"].append(f"{command[:160]}: {why[:200]}")
            return no(why)
        return {}

    async def worker_edit(input_data, tool_use_id, context) -> dict:
        inp = input_data.get("tool_input") or {}
        path = str(inp.get("file_path") or "").strip()
        full = os.path.expanduser(path)
        if full and not os.path.isabs(full):
            full = str(Path(folder) / full)
        try:  # (the new text as the change's "diff": a script's lines are checked like a command)
            why = await worker.edit([{"path": full, "diff": str(inp.get("content") or inp.get("new_string") or "")}])
        except Exception as exc:
            why = f"Not changed: ai couldn't check this edit ({type(exc).__name__}); try it again."
        if why:
            found["refused"].append(f"an edit of {path[:160]}: {why[:200]}")
            return no(why)
        if full not in found["files"]:
            found["files"].append(full)
        return {}

    held = edits and hasattr(worker, "hold")

    async def hold(input_data, tool_use_id, context) -> dict:
        """Paused from ai's war room (workers.Outside.hold): every step of its waits here until he resumes it."""
        await worker.hold()
        return {}

    async def reads_only_hook(input_data, tool_use_id, context) -> dict:
        if reads_only(str((input_data.get("tool_input") or {}).get("command") or "")):
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": READ_ONLY_NO}}
    options = ClaudeAgentOptions(
        cwd=str(folder), model=model, effort=effort, tools=tools, allowed_tools=tools,
        system_prompt={"type": "preset", "preset": "claude_code", "append": rules},
        permission_mode="acceptEdits" if edits else "default", setting_sources=["project"], resume=session,
        # (a worker stuck on a failing check ends and reports, instead of running on)
        **({"max_turns": 80} if worker is not None else {}),
        # an aside's caps (aside.py): a few reads at most, and on credits a dollar cap, as a credit job has (Claude
        # Code's cap counts only this run, not the copied conversation's earlier cost: agent.py)
        **({k: (limits or {})[k] for k in ("max_turns", "max_budget_usd") if (limits or {}).get(k)}),
        fork_session=bool(fork and session),
        # a pause from the war room holds its step in these hooks: each waits as long as a pause may last, or Claude
        # Code drops a hook after its default minute and the step goes ahead unchecked (the xhigh review)
        hooks={"PreToolUse": ([HookMatcher(matcher=None, hooks=[hold], timeout=HOLD_MAX)] if held else [])
               + [HookMatcher(matcher="Bash", hooks=[check_tool] + ([reads_only_hook] if read_only else [])
                                          + ([worker_shell] if edits else []), **({"timeout": HOLD_MAX} if held else {}))]
               + ([HookMatcher(matcher="Write|Edit", hooks=[check_tool, worker_edit], **({"timeout": HOLD_MAX} if held else {}))]
                  if edits else [])
               # a page's address: never his own Mac or network, nothing long enough to carry his files out
               + ([HookMatcher(matcher="WebFetch", hooks=[check_tool])] if web else [])},
        max_buffer_size=64 * 1024 * 1024)
    ended = asyncio.Event()  # its result came: no more of the lead's notes go into this turn
    in_step = asyncio.Event()  # a step of its own is under way: a note sent now is taken in at that step's end
    open_steps: set = set()
    try:
        message = prompt
        if pictures:  # one message: the pictures as image blocks, then the prompt
            import base64
            content = [b for f in pictures for b in ([{"type": "text", "text": picture_label(f)}] if picture_label(f) else [])
                       + [{"type": "image", "source": {"type": "base64", "media_type": picture_type(f),
                                                       "data": base64.b64encode(f.read_bytes()).decode()}}]]
            content.append({"type": "text", "text": prompt})

            async def one_message():
                yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}
            message = one_message()
        epoch0 = getattr(inbox, "epoch", 0)  # (its mailbox is this run's until a hand-off: _mine)
        if inbox is not None:  # a worker: the lead's notes (workers.Mailbox) follow the prompt, each sent only while
            first = message  # a step of its own runs, so Claude Code takes it in at that step's end, as it does his
            # messages to a lead (agent.py). One that comes while it writes its report waits for _consult_claude's next
            # turn: sent then, it became a turn of its own after the result, with the input closing (the xhigh review)

            async def with_notes():
                if isinstance(first, str):
                    yield {"type": "user", "message": {"role": "user", "content": first}, "parent_tool_use_id": None}
                else:
                    async for m0 in first:
                        yield m0
                while not ended.is_set():
                    get, stop = asyncio.ensure_future(inbox.q.get()), asyncio.ensure_future(ended.wait())
                    try:
                        await asyncio.wait({get, stop}, return_when=asyncio.FIRST_COMPLETED)
                    except BaseException:  # closed or cancelled here (a hand-off, Stop): its read of the box never
                        if get.done() and not get.cancelled():  # outlives it, and a note it took is kept (the xhigh
                            _keep(inbox, epoch0, get.result())  # review)
                        get.cancel()
                        stop.cancel()
                        raise
                    if not get.done():
                        get.cancel()
                        stop.cancel()
                        break
                    note = get.result()
                    step = asyncio.ensure_future(in_step.wait())
                    await asyncio.wait({step, stop}, return_when=asyncio.FIRST_COMPLETED)
                    step.cancel()
                    stop.cancel()
                    if ended.is_set() or not in_step.is_set():
                        _keep(inbox, epoch0, note)  # its turn is over: one more turn after it (_consult_claude)
                        break
                    inbox.into_turn(note)  # counted once this turn's result comes (Mailbox.turn_done)
                    yield {"type": "user", "message": {"role": "user", "content": worker_note(note)},
                           "parent_tool_use_id": None}
            message = with_notes()
        async for m in query(prompt=message, options=options):
            if isinstance(m, SystemMessage) and m.subtype == "init" and m.data.get("session_id"):
                found["session"] = m.data["session_id"]
                if (limits or {}).get("on_session"):  # an aside's copy, known even if it then times out or breaks
                    try:
                        limits["on_session"](found["session"])
                    except Exception:  # noqa: BLE001
                        pass
            elif isinstance(m, AssistantMessage) and getattr(m, "error", None):
                # Claude Code's own words for a failed call, written as if Claude said them (model "<synthetic>",
                # error "model_not_found", "rate_limit"…): an error, never its answer (2026-12-02: a teammate
                # whose model didn't exist "reviewed" with "There's an issue with the selected model …", and the
                # lead was sent that as review points)
                said = " ".join(b.text.strip() for b in m.content if isinstance(b, TextBlock) and b.text.strip())
                found["error"] = (said or str(m.error))[:300]
            elif isinstance(m, AssistantMessage):
                for b in m.content:
                    if isinstance(b, ToolUseBlock):
                        open_steps.add(b.id)
                        in_step.set()
                        inp = b.input or {}
                        line = str(inp.get("command") or inp.get("file_path") or inp.get("pattern") or b.name)
                        found["steps"].append(line)
                        say(line)
                    elif isinstance(b, TextBlock) and b.text.strip():
                        found["text"] = b.text.strip()
            elif isinstance(m, UserMessage) and isinstance(m.content, list):
                for b in m.content:
                    if isinstance(b, ToolResultBlock):
                        open_steps.discard(b.tool_use_id)
                if not open_steps:
                    in_step.clear()
            elif isinstance(m, ResultMessage):
                ended.set()
                in_step.clear()
                if inbox is not None:  # the notes this turn took in: delivered if it completed, else for another turn
                    inbox.turn_done(not m.is_error)
                found["session"] = m.session_id or found["session"]
                found["cost"] = float(getattr(m, "total_cost_usd", 0.0) or 0.0)  # (a Claude worker: workers.py)
                if m.is_error:
                    found["error"] = (m.result or m.subtype or "Claude failed")[:300]
                    if found.get("text") and found["text"] == (m.result or "").strip():
                        found["text"] = ""  # (the failure's own words: not an answer)
                elif (m.result or "").strip():
                    found["text"] = m.result.strip()
    except Exception as exc:
        # (Claude Code's own words, when it gave them, say it plainer than the SDK's "ResultError: … returned an
        # error result: …" that follows them)
        found["error"] = found.get("error") or f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        ended.set()
        if inbox is not None:
            inbox.turn_done(False)  # a turn that broke off: what it carried waits for another (or is said lost)
    return found


def sessions_file(runs: Path) -> Path:
    return runs / "team-sessions.json"


FACTS_CHARS = 14_000  # about 3.5k tokens: every fact up to this, newest first (only 40 of his 184 were given before)


def facts_block(facts: list[dict]) -> list[str]:
    out, used = [], 0
    for m in facts:
        line = f"- {m['fact']}"
        if used + len(line) > FACTS_CHARS:
            break
        out.append(line)
        used += len(line) + 1
    return out


def partner_session(runs: Path, chat: str, engine: str) -> str | None:
    try:
        return (json.loads(sessions_file(runs).read_text()).get(chat) or {}).get(engine)
    except (OSError, ValueError):
        return None


def remember_partner(runs: Path, chat: str, engine: str, session: str | None) -> None:
    if not session:
        return
    import safefile  # locked and written by rename: two jobs at once wiped every chat's teammate (2026-11-21 review)
    safefile.update_json(sessions_file(runs), lambda d: d.setdefault(chat, {}).__setitem__(engine, session), indent=1)


async def consult_limited(engine, folder, prompt, model, effort, session, say, owner, lead, timeout: float | None = None,
                          meter: tuple | None = None, pictures: list[Path] | None = None) -> dict:
    """consult() for a lead asking mid-task (ask_teammate), with a time limit: a stuck teammate held the lead's step
    for as long as it took (review, 2026-11-07). After 20 minutes the lead carries on without an answer."""
    if timeout is None:  # Settings: "team_wait_minutes" (20)
        try:
            import settings
            timeout = max(5, min(60, int(settings.load().get("team_wait_minutes") or 20))) * 60
        except Exception:
            timeout = 1200
    try:
        return await asyncio.wait_for(consult(engine, folder, prompt, model, effort, session, say, owner, lead,
                                              meter=meter, pictures=pictures), timeout)
    except asyncio.TimeoutError:
        return {"text": "", "session": session, "steps": [], "error": f"no answer within {int(timeout // 60)} minutes"}


def run_consult(engine, folder, prompt, model, effort, session, say, owner, lead, timeout: float = 1800,
                pictures: list[Path] | None = None, meter: tuple | None = None, rules: str | None = None,
                web: bool | None = None) -> dict:
    """consult() from plain code, with a time limit (30 minutes by default). Ctrl+C (ai stop) cancels it.
    web: the web too (Ask both): WebSearch and WebFetch for Claude, live web search for ChatGPT; None: as consult()."""
    async def go():
        return await asyncio.wait_for(consult(engine, folder, prompt, model, effort, session, say, owner, lead, pictures,
                                              meter=meter, rules=rules, web=web), timeout)
    try:
        return asyncio.run(go())
    except asyncio.TimeoutError:
        return {"text": "", "session": session, "steps": [], "error": f"no answer within {int(timeout // 60)} minutes"}
    except KeyboardInterrupt:
        raise  # ai stop: the caller cancels cleanly
    except Exception as exc:  # a Codex error or a missing codex must not crash the finished job's ending (review)
        return {"text": "", "session": session, "steps": [], "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
