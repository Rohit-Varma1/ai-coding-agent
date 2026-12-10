"""Plan court (idea 3 of Rohit's orchestration list, 2026-11-22: "The lead posts its plan. Two models from other
families each get one round to question it with specific objections. The lead must answer each in writing or change
the plan. Rohit gets one card with the questions, the answers, and any point still in dispute, with a button for each
side.")

- With workers that edit, the lead calls plan_court with its plan before pieces work at the same time (a second piece
  handed out with no court is held once, workers.Pool.run, as for the contract board).
- ai asks its critics at once: workers he ticked from a family the lead isn't (Claude, ChatGPT, Gemini), two at most,
  one from each such family first (critics()); only when he ticked none outside the lead's family, ai's teammate model
  for each other family, and his card says ai picked them. Each gets one round, read only, and writes numbered
  objections (team.consult with COURT_RULES). One that fails is said; the other's objections still count.
- The lead answers every objection with plan_court again: accept (and change the plan) or reject (and why), and the
  plan as it now stands. An answer list that leaves an objection out is refused.
- Rohit gets one card in the chat (drawn from the tool's result: chats.py, app.html courtHtml), made by ai, not
  worded by the lead: every objection in full, the lead's answer to each, and on each point still in dispute (one it
  rejected) a button for each side. The lead goes on its way meanwhile; his tap reaches it as his message ("Plan court
  O3: GPT-6.2 Astra's way"), and it changes course (and tells its workers) if he picks a critic's side. (The first
  version made a card only when something was in dispute, cut the critics' proposals short, and dropped points past
  the card's length: the xhigh review.)
- The critics get his request as the chat has it (its goal and his messages since: ledger.py), not only his latest
  message (a real run's critic, given "Save cards in a file", argued against what he'd just picked).
- What the critics cost is counted in the run (payoff.Meter.extra, the workers' line).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

TOOL = "plan_court"
CLAUDE_TOOL = "mcp__ai__plan_court"
CARD_OPEN, CARD_CLOSE = "<court-card>", "</court-card>"  # the card, at the end of the tool's result (chats.py)
MINUTES = 6  # the longest a critic may take
MAX_OBJECTIONS = 5
TEXT_MAX = 2000  # the most of one objection or answer kept (cut with "…")
ANSWER_PREFIX = "Plan court "  # his tap on the card: "Plan court O3: …" (that message holds no court of its own)
FAMILIES = ("claude", "chatgpt", "gemini")
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}

DESCRIPTION = (
    "Plan court: before workers build pieces of a job at the same time, put your plan to critics from the other AI "
    "families (Rohit's workers from them, two at most, else ai's pick). First call: plan (what you'll build, the "
    "pieces and who builds each, the design choices and why). ai returns their numbered objections (O1, O2…). Second "
    "call: answers, one per objection (accept, and change the plan, or reject, and why), and plan: the plan as it now "
    "stands. Points you reject go to Rohit on one card, a button for each side; carry on your way meanwhile, and "
    "follow his pick when it reaches you.")

SCHEMA = {"type": "object", "properties": {
    "plan": {"type": "string", "description": "Your plan (first call), or the plan as it now stands (second call)."},
    "answers": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "string", "description": "The objection's id: O1, O2…"},
        "verdict": {"type": "string", "enum": ["accept", "reject"]},
        "answer": {"type": "string", "description": "What you changed, or why you keep your way."}},
        "required": ["id", "verdict", "answer"]},
        "description": "Second call: one answer for every objection."}},
    "required": ["plan"]}

COURT_RULES = """\
You are {me}, on a plan court: the lead agent ({lead}) working for {owner} wrote the plan below for a job its workers
will build. Question it, once. Write up to {most} specific objections, each on its own line starting O1:, O2:, …: what
in the plan goes wrong or is missing, why, and what you'd do instead. Only real problems: a wrong design, a join between
pieces that won't fit, something {owner} asked for that the plan misses, a risk to his phone or data, a much cheaper or
faster way. No praise, no style points, nothing the plan already covers. You may read the project to check (read only:
nothing that changes a file). If you have no real objection, write only: O1: none."""

ASKED = ("The plan court's {critics} ({names}) {object}:\n{lines}\nAnswer every objection now: call {tool} again with "
         "answers (one per id: accept, and change the plan, or reject, and why) and plan: the plan as it now stands. "
         "{owner} gets a card with every objection and your answer; on the points you reject he can pick a side. "
         "Carry on your way meanwhile.")
WAITING = "The objections are waiting for your answers: call {tool} with answers for {ids}, and plan."
NONE = ("The plan court's {critics} ({names}) found nothing to object to{why}. Build to your plan.")
FAILED = "(The plan court couldn't hear {who}: {why}.)"
MISSING = "Answer every objection: {ids} {are} missing. Call {tool} again with all of them."
CLOSED = ("Plan court closed: {n} objection{s} answered, {accepted} taken into the plan, {disputed} in dispute. {owner} "
          "has a card with each objection and your answer.{card} Build to the plan as it now stands.")
CARD_SAID = (" On the point{s} in dispute he can pick a side; carry on your way meanwhile. If his pick reaches you as a "
             "message (\"Plan court O3: …'s way\") and it's a critic's side, change course and tell the workers it "
             "touches (give_task again: n).")
HELD = ("Not started yet: pieces that work at the same time go to the plan court first, so a wrong plan is caught "
        "before workers build it. Call {tool} with your plan{working}{board}. Then give this piece again. If the job "
        "really needs {neither}, give it again unchanged: it starts.")


def critics(lead_engine: str, pick: dict, config: dict) -> list[dict]:
    """The critics: workers he ticked, from a family the lead isn't. The strongest of each such family first, then the
    next strongest other model he ticked, two at most (his Audio Steps chat, 2026-11-23: a Claude lead with Opus and
    two GPT-6.2 workers gets GPT-6.2 Astra and Sol; before, each family he ticked none of got ai's teammate model, and
    Gemini 4 Neon objected on his card: "why it is showing objections from Gemini? That's confusing"). Only when he
    ticked none outside the lead's family: ai's teammate model for each other family (team.partner_model), marked
    "picked": "ai" so his card says who chose them."""
    import chats
    import team
    theirs = []  # (family, worker) for each model he ticked outside the lead's family, once each
    for w in pick.get("workers") or []:
        model = str((w if isinstance(w, dict) else {}).get("model") or "").strip()
        family = chats.engine_of(model) if model else ""
        if family in FAMILIES and family != lead_engine and all(model != t["model"] for _, t in theirs):
            theirs.append((family, {"model": model, "effort": str(w.get("effort") or "")}))
    ranked = sorted(theirs, key=lambda fw: -_price(fw[1]["model"], fw[0]))  # the strongest first (a stable sort)
    seats: list = []
    for family, w in ranked:  # one from each family first,
        if not any(f == family for f, _ in seats):
            seats.append((family, w))
    for family, w in ranked:  # then the next strongest of what's left
        if all(w["model"] != s["model"] for _, s in seats):
            seats.append((family, w))
    out = [{"engine": family, "model": w["model"], "effort": w.get("effort") or "", "picked": "worker",
            "name": chats.MODEL_NAMES.get(w["model"], w["model"])} for family, w in seats[:2]]
    if out:
        return out
    for family in FAMILIES:
        if family != lead_engine:
            model = team.partner_model(family, config)
            out.append({"engine": family, "model": model, "effort": "", "picked": "ai",
                        "name": chats.MODEL_NAMES.get(model, model)})
    return out


def _price(model: str, engine: str) -> float:
    try:
        import payoff
        p = payoff.prices(model, engine)
        return p[0] if p else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _cut(text: str, most: int = TEXT_MAX) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


# an objection's marker at a line's start, however a model writes it: "O1:", "- O1:", "**O1 (high):**", "### O1 —"
O_LINE = re.compile(r"^\s*(?:[-*•]\s*)?(?:#{1,4}\s*)?(?:\*\*)?\s*O(\d+)\b(?![-'’])[^:\n—–]{0,40}?(?:\*\*)?\s*(?::|—|–|\s-\s)\s*(?:\*\*\s*)?(.*)$",
                    re.I)
N_LINE = re.compile(r"^\s*(?:\*\*)?(\d+)[.)]\s+(.+)$")  # "1. …": only when it wrote no O-lines
NONE_WORDS = ("none", "no objections", "no objection", "nothing", "no real objection", "no real objections")


def _none(text: str) -> bool:
    """"none", "No objections — the plan is sound.": it has none (the medium review: a reason after it read as one)."""
    t = " ".join(str(text or "").lower().split()).strip(" .*!")
    for w in NONE_WORDS:
        rest = t[len(w):].lstrip() if t.startswith(w) else None
        if rest is not None and (not rest or rest[0] in "—–-:;,.("):  # ("None of the pieces…" is an objection)
            return True
    return False


def parse(text: str) -> list[str]:
    """A critic's objections: each from its O1:, O2:… line to the next (lines that follow it are its why and its
    instead), at most MAX_OBJECTIONS; one that says only "none" is none. A numbered list counts when it wrote no
    O-lines; neither: the whole text is one objection, unless it says only that it has none. (The xhigh review: "- O1:"
    and "**O1 (high):**" were run together, "None of the pieces…" read as no objection, and lines after the first
    were lost.)"""
    lines = str(text or "").splitlines()
    for pattern in (O_LINE, N_LINE):
        got: list[list[str]] = []
        for line in lines:
            m = pattern.match(line)
            if m:
                got.append([m.group(2).strip().strip("*").strip()])
            elif got and line.strip():
                got[-1].append(line.strip())
        if got:
            out = [_cut(" ".join(x).replace("**", "")) for x in got]
            return [x for x in out if x and not _none(x)][:MAX_OBJECTIONS]
    whole = _cut(text)
    return [] if not whole or _none(whole) else [whole]


class Court:
    """One job's plan court. consult: team.consult (tests pass their own)."""

    def __init__(self, lead_engine: str, lead_name: str, judges: list[dict], folder: Path, owner: str, request,
                 consult=None, minutes: float = MINUTES, meter=None, usage=None):
        """request: his request as the chat has it (a string, or a function that returns it when the court sits).
        usage: (runs, chat) for a ChatGPT critic's share of his ChatGPT week (team.consult's meter)."""
        self.lead_engine, self.lead_name, self.judges = lead_engine, lead_name, judges
        self.folder, self.owner, self.request = Path(folder), owner, request
        self.usage = usage
        self.consult, self.minutes, self.meter = consult, minutes, meter
        self.state = "none"  # none, asked (objections out), closed
        self.objections: list[dict] = []  # {"id", "by", "text", "verdict", "answer"}
        self.plan = ""
        self.failed: list[str] = []
        self.held_keys: set = set()  # pieces held for want of a court (workers.Pool.run)
        self.skipped = False  # the lead gave a held piece again unchanged: no court for this job
        self.costs: list = []  # (critic's name, ≈ $)

    def wanted(self) -> bool:
        return self.state != "closed" and not self.skipped

    async def hear(self, plan: str, say=None) -> tuple[str, bool]:
        """The first call: the critics' objections."""
        plan = str(plan or "").strip()
        if len(plan) < 40:
            return "Write the plan in full: what you'll build, the pieces, who builds each, and the design choices.", True
        if self.state == "closed":
            return "The plan court for this job has closed already: build to the plan.", True
        if self.state == "asked":  # one round each: answer what they said
            return WAITING.format(tool=TOOL, ids=", ".join(o["id"] for o in self.objections)), True
        if self.state == "sitting":  # (a second call while the critics work: the medium review saw both pay twice)
            return "The plan court is sitting now: its objections come back as the result of your first call.", True
        self.plan = plan
        self.state = "sitting"  # (a second call while the critics work is refused the same way)
        import team
        consult = self.consult or team.consult
        try:
            request = self.request() if callable(self.request) else str(self.request or "")
        except Exception:  # noqa: BLE001
            request = ""
        prompt = (f"{self.owner}'s request, as the chat has it:\n{str(request)[:8000]}\n\nThe lead's plan:\n{plan[:12000]}")
        began = time.time()
        if self.meter is not None:
            try:
                self.meter.brief(plan, False)  # the lead wrote it to hand the job to the court (payoff.py)
            except Exception:  # noqa: BLE001
                pass

        async def one(j):
            rules = COURT_RULES.format(me=j["name"], lead=self.lead_name, owner=self.owner, most=MAX_OBJECTIONS)
            more = {}
            if self.usage and j["engine"] == "chatgpt":
                try:
                    runs, chat = self.usage
                    chat = chat() if callable(chat) else chat
                    if chat:
                        more["meter"] = (runs, chat)
                except Exception:  # noqa: BLE001
                    pass
            try:
                found = await asyncio.wait_for(consult(
                    j["engine"], self.folder, prompt, j["model"], j["effort"] or None, None,
                    (lambda line: say(j["name"], line)) if say else (lambda line: None), self.owner, self.lead_engine,
                    rules=rules, read_only=True, strict_read=True, **more), self.minutes * 60)
            except asyncio.TimeoutError:
                return j, {"error": f"no answer within {self.minutes:g} minutes"}
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  (a missing engine: the other critic still counts)
                return j, {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            return j, found if isinstance(found, dict) else {}
        try:
            heard = await asyncio.gather(*[one(j) for j in self.judges])
        except asyncio.CancelledError:  # his message stopped the lead's step: the court may sit again
            self.state = "none"
            raise
        if self.meter is not None:  # the court's time is overhead, as a wait for workers is (payoff.py)
            try:
                self.meter.extra_spans.append((began, time.time()))
            except Exception:  # noqa: BLE001
                pass
        self.objections, self.failed = [], []
        for j, found in heard:
            if found.get("cost"):
                self.costs.append((f"plan court ({j['name']})", float(found["cost"])))
                if self.meter is not None:
                    try:
                        self.meter.extra.append((f"plan court ({j['name']})", float(found["cost"])))
                    except Exception:  # noqa: BLE001
                        pass
            text = str(found.get("text") or "").strip()
            said = parse(text)
            if not text or (found.get("error") and not O_LINE.search(text) and not any(O_LINE.match(x) for x in text.splitlines())):
                # nothing, or it broke off after some narration: not an objection
                self.failed.append(FAILED.format(who=j["name"], why=found.get("error") or "it said nothing"))
                continue
            for body in said:
                self.objections.append({"id": f"O{len(self.objections) + 1}", "by": j["name"], "text": body,
                                        "verdict": None, "answer": None})
        names = ", ".join(j["name"] for j in self.judges)
        critics = "critic" if len(self.judges) == 1 else "critics"  # (one when he ticked one other-family model)
        failed = (" " + " ".join(self.failed)) if self.failed else ""
        if not self.objections:
            self.state = "closed"
            if len(self.failed) == len(self.judges):
                return ("The plan court couldn't hear " + ("either critic." if len(self.judges) > 1 else "its critic.")
                        + failed + " Build to your plan."), False
            return NONE.format(critics=critics, names=names, why="") + failed, False
        self.state = "asked"
        lines = "\n".join(f"{o['id']} ({o['by']}): {o['text']}" for o in self.objections)
        text = ASKED.format(critics=critics, object="objects" if len(self.judges) == 1 else "object", names=names,
                            lines=lines, tool=TOOL, owner=self.owner) + failed
        if self.meter is not None:
            try:
                self.meter.report(lines)  # the objections, read by the lead (payoff.py)
            except Exception:  # noqa: BLE001
                pass
        return text, False

    def answer(self, answers, plan: str) -> tuple[str, bool]:
        """The second call: every objection answered. The card for the points in dispute, if any, is at the end of the
        text (CARD_OPEN … CARD_CLOSE), where chats.py draws it."""
        if self.state != "asked":
            return ("There are no objections waiting for answers: call plan_court with your plan first."
                    if self.state in ("none", "sitting") else "The plan court has closed already: build to the plan."), True
        given = {}
        for a in answers if isinstance(answers, list) else []:
            if isinstance(a, dict) and str(a.get("id") or "").strip():
                given[str(a["id"]).strip().upper()] = a
        missing = [o["id"] for o in self.objections if o["id"] not in given or
                   str(given[o["id"]].get("verdict") or "").lower() not in ("accept", "reject") or
                   not str(given[o["id"]].get("answer") or "").strip()]
        if missing:
            return MISSING.format(ids=", ".join(missing), are="is" if len(missing) == 1 else "are", tool=TOOL), True
        for o in self.objections:
            a = given[o["id"]]
            o.update(verdict=str(a["verdict"]).lower(), answer=_cut(a["answer"]))
        if self.meter is not None:
            try:
                self.meter.brief(" ".join(o["answer"] for o in self.objections) + " " + str(plan or ""), False)
            except Exception:  # noqa: BLE001
                pass
        if str(plan or "").strip():
            self.plan = str(plan).strip()
        self.state = "closed"
        disputed = [o for o in self.objections if o["verdict"] == "reject"]
        accepted = len(self.objections) - len(disputed)
        text = CLOSED.format(n=len(self.objections), s="" if len(self.objections) == 1 else "s", accepted=accepted,
                             disputed=len(disputed), owner=self.owner,
                             card=CARD_SAID.format(s="" if len(disputed) == 1 else "s") if disputed else "")
        return text + f"\n{CARD_OPEN}{json.dumps(self.card())}{CARD_CLOSE}", False

    def card(self) -> dict:
        """One card for him (app.html courtHtml): every objection in full with who raised it, the lead's answer and
        whether it took it, and on each point in dispute a button for each side."""
        mine = [j["name"] for j in self.judges if j.get("picked") == "ai"]
        note = ({"note": f"ai picked {' and '.join(mine)}: the court asks AI families other than the lead's "
                         f"({NAMES.get(self.lead_engine, self.lead_engine)}), and you ticked no worker from one."}
                if mine else {})  # (true whether he ticked only the lead's family or nothing: the xhigh review)  # (his workers need no line: he ticked them)
        return {"lead": self.lead_name, "judges": [j["name"] for j in self.judges], **note,
                "objections": [{"id": o["id"], "by": o["by"], "text": o["text"], "verdict": o["verdict"],
                                "answer": o["answer"]} for o in self.objections],
                "taken": sum(1 for o in self.objections if o["verdict"] == "accept"),
                "disputed": sum(1 for o in self.objections if o["verdict"] == "reject"),
                "failed": list(self.failed)}

    def status(self) -> str:
        """For the run's workers line: what the court came to, or that it didn't sit (the xhigh review: skipping it,
        or leaving the objections unanswered, went unsaid)."""
        if self.skipped:
            return "plan court skipped by the lead"
        if self.state == "asked":
            spent = sum(c for _, c in self.costs)
            return f"plan court: {len(self.objections)} objections left unanswered" + (
                f" · critics ≈ ${spent:.2f} at API prices" if spent >= 0.005 else "")
        spent = sum(c for _, c in self.costs)
        cost = f" · critics ≈ ${spent:.2f} at API prices" if spent >= 0.005 else ""
        if self.state == "closed" and self.objections:
            d = sum(1 for o in self.objections if o["verdict"] == "reject")
            return (f"plan court: {len(self.objections)} objection{'' if len(self.objections) == 1 else 's'}, "
                    f"{len(self.objections) - d} taken, {d} in dispute{cost}")
        if self.state == "closed":
            return f"plan court: nothing objected{cost}"
        return ""

    def summary(self) -> str:
        """For the lead's later reports and the job's record."""
        if not self.objections:
            return ""
        return "Plan court: " + " | ".join(
            f"{o['id']} {o['by']}: {o['text'][:120]} → {o['verdict'] or 'unanswered'}"
            + (f" ({o['answer'][:100]})" if o["answer"] else "") for o in self.objections) + "."


def request_of(chat: str, task: str) -> str:
    """His request as the chat has it (ledger.py): its first message (the goal) and his messages since, ending with
    this one, so the critics don't argue against what he already decided."""
    import ledger
    now = ledger.his_words(task) or str(task or "")
    try:
        d = ledger.load(chat) if chat else {}
    except Exception:  # noqa: BLE001
        d = {}
    goal = str(d.get("goal") or "").strip()
    said = [str(x.get("text") or "").strip() for x in d.get("said") or [] if isinstance(x, dict)]
    earlier = [x for x in said if x and x != now and x != goal]
    parts = []
    if goal and goal != now:
        parts.append(f"His first message in this chat (the goal): {goal}")
    if earlier:
        parts.append("His messages since, oldest first (answers to cards included): " + " | ".join(earlier[-6:]))
    parts.append(f"His message now: {now}")
    return "\n".join(parts)


def card_of(text: str) -> dict | None:
    """The card at the end of a plan_court result (chats.py), or None."""
    text = str(text or "")
    at = text.rfind(CARD_OPEN)
    if at < 0:
        return None
    end = text.find(CARD_CLOSE, at)
    try:
        got = json.loads(text[at + len(CARD_OPEN):end if end > 0 else None])
    except ValueError:
        return None
    return got if isinstance(got, dict) and isinstance(got.get("objections"), list) and got["objections"] else None


def strip_card(text: str) -> str:
    text = str(text or "")
    at = text.rfind(CARD_OPEN)
    return text[:at].rstrip() if at >= 0 else text
