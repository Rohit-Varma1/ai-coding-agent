"""Did the workers pay off? (Rohit, 2026-11-22: "i wanna know if this mode is helpful".)

At the end of a run that used workers that write code, one honest line, in the run's last lines and under its answer:
was it faster, and cheaper, than the lead doing the whole job alone? The lead can't also do every job alone (it would
cost twice), so "alone" is an estimate built from this run's own numbers, and the line says it is one, with how far
off it has been.

This run (measured): its time, as the run's foot line counts it, and its cost: the lead's (as the foot line shows it:
for a Claude lead the honesty check is in it, said apart), plus each worker's at API prices.

The lead alone (estimated) is this run's lead, less what handing the work out cost it, plus writing the workers' code
itself:
- time: less the time a give_task call was under way, plus back what the lead did itself meanwhile (a ChatGPT lead
  checks one worker while another works), less the time it took to write briefs while no worker worked, plus the
  workers' code at the lead's own writing speed in this run (Meter.speed);
- cost: less the calls it made only to wait (a ChatGPT lead polls with Codex's wait), its briefs (written, then re-read
  at each later step) and the reports it read (into its context, then re-read), plus the workers' code at its own
  prices (written, then re-read).
It assumes the lead would have written about the code the workers wrote, and done the same reading, checks and builds.
That holds for some leads (Fable writes about as much as its workers) and not for others (GPT-6.2 Astra alone wrote
6.8k characters where its workers wrote 21.9k), so how far off the estimate has been is measured per kind of lead
against real alone runs of the same job (CHECKED), and the verdict leaves room for it: "no" only when this run is
beyond what the estimate could be off by, with the gap "at least"; "yes" the same; between, "can't tell". A lead kind
not checked yet gets the widest bounds seen. A part ai can't know (a model with no price, a lead whose speed couldn't
be measured) is said as "not measured", never guessed.

Helpers that only read write no code: the lead alone would have read those files itself, which ai can't price from
this run, so their line says "not measured" with how long they worked side by side.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path

CODE_CHARS = 3.6  # characters per token in code (the workers' changes)
TEXT_CHARS = 4.0  # ... in English (briefs, reports)
# How far off the estimate has been: the estimate over the real alone run of the same job, in identical projects
# (2026-11-22, CASES.md "Did the workers pay off?"), lowest and highest seen, for time and for cost, per kind of lead.
# A ChatGPT lead's lowest is held at 1.0 (seen 1.6 and 2.2 at the least, four runs only: not enough to claim more).
CHECKED = {"claude": {"time": (0.94, 1.25), "cost": (0.98, 1.37), "runs": 5},
           "chatgpt": {"time": (1.0, 3.4), "cost": (1.0, 3.2), "runs": 4}}
SLACK = 1.05  # beyond the bounds seen, before a yes or a no
CHECKED_ON = "one small job"  # what CHECKED was measured on, said with it (the medium review: few runs, one job)
LINE_MAX = 460  # the line under the answer (webapp._honesty)
BINARY = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".jar", ".apk", ".aab", ".so",
          ".dylib", ".class", ".pyc", ".woff", ".woff2", ".ttf", ".otf", ".mp4", ".mov", ".mp3", ".wav", ".db")
SHELL_FILE_MAX = 40_000  # the most one file a shell command wrote counts as code (it may hold earlier work: see below)
GENERATED = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "pipfile.lock", "cargo.lock", "go.sum",
             "composer.lock", "gemfile.lock", "uv.lock"}
GENERATED_DIRS = {"node_modules", "dist", "build", "out", "coverage", ".next", "__pycache__", ".venv", "venv", "target",
                  ".gradle", ".pytest_cache", ".mypy_cache"}


def _span(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds}s"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m}m {s}s" if s else f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h {m}m"


def _usd(value: float) -> str:
    return f"${value:.2f}"


def name_of(model: str) -> str:
    try:
        import chats
        return chats.MODEL_NAMES.get(model, model)
    except Exception:  # noqa: BLE001
        return model


ENGINE_NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}


def bounds(engine: str, what: str) -> tuple[float, float, bool]:
    """(lowest, highest) estimate over the real alone run seen for this kind of lead, and whether it was checked;
    a kind not checked yet gets the widest seen."""
    got = CHECKED.get(engine)
    if got:
        return got[what][0], got[what][1], True
    return min(c[what][0] for c in CHECKED.values()), max(c[what][1] for c in CHECKED.values()), False


def prices(model: str, engine: str, cache_1h: bool = True) -> tuple[float, float, float] | None:
    """A model's list price per token as (output, new input written to its context, input re-read from cache), or None
    for a model ai has no price for. Claude: a cache write at Claude Code's rate (an hour, unless the run's own usage
    showed five minutes); ChatGPT and Gemini: uncached input."""
    try:
        if engine == "claude":
            import chats
            p = chats.PRICES.get(model)
            return (p[1] / 1e6, (p[3] if cache_1h else p[2]) / 1e6, p[4] / 1e6) if p else None
        if engine == "gemini":
            import agy_server
            steps = agy_server.PRICES.get(model)
            if not steps:
                return None
            _, inp, cached, out = [s for s in steps if s[0] <= time.time()][-1]
            return out / 1e6, inp / 1e6, cached / 1e6
        import codex_agent
        p = codex_agent.price_for(model)
        return (p[2] / 1e6, p[0] / 1e6, p[1] / 1e6) if p else None
    except Exception:  # noqa: BLE001  (never a wrong price: none)
        return None


def added_text(change: dict) -> str:
    """The text a file change wrote: a new file's whole text, an edit's added lines (a unified diff), or, from a Claude
    worker, the new text itself."""
    import codex_agent
    diff = str(change.get("diff") or "")
    kind = (change.get("kind") or {}).get("type") if isinstance(change.get("kind"), dict) else None
    if kind == "delete":
        return ""
    new = codex_agent.diff_sides(diff)[1]
    hunks = any(line.startswith("@@") for line in diff.splitlines()[:40])
    if kind in ("add", None) and not hunks:
        return diff  # a new file's text as it is (its own lines may start with "+"), or a Claude worker's new text
    return new


def added_chars(folder: Path, path: str) -> int:
    """What a shell command of a worker's wrote to a file: its added lines by git, or a new text file's size; nothing
    for a picture, an archive, any file with a NUL byte, a lock file or anything under a build or dependency folder
    (generated, not written: npm install's package-lock.json counted 40k characters, the medium review). Known: a
    tracked file that already had uncommitted work counts that too (ai has no copy from just before the command), so
    each file counts at most SHELL_FILE_MAX. Code counted that the lead alone wouldn't have written makes the estimate
    of the lead alone slower and dearer, which leans toward a "yes": the reason a yes needs the bounds and more."""
    p = Path(path)
    if p.suffix.lower() in BINARY or p.name.lower() in GENERATED or p.name.lower().endswith((".min.js", ".min.css", ".map", ".lock")) \
            or any(part in GENERATED_DIRS for part in p.parts):
        return 0
    try:
        with open(p, "rb") as fh:
            if b"\0" in fh.read(8192):
                return 0
        known = subprocess.run(["git", "-C", str(folder), "ls-files", "--error-unmatch", "--", str(path)],
                               capture_output=True, timeout=20)
        if known.returncode != 0:
            return min(SHELL_FILE_MAX, p.stat().st_size)
        got = subprocess.run(["git", "-C", str(folder), "diff", "--no-color", "-U0", "--", str(path)],
                             capture_output=True, timeout=20)
        lines = got.stdout.decode(errors="replace").splitlines()
        return min(SHELL_FILE_MAX, sum(len(x) for x in lines if x.startswith("+") and not x.startswith("+++")))
    except (OSError, subprocess.SubprocessError):
        return 0


def _union(spans: list) -> float:
    total, end = 0.0, None
    for a, b in sorted(spans):
        if b <= a:
            continue
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total


def _clip(spans: list, within: list) -> list:
    """The parts of spans that fall inside the windows `within`."""
    out = []
    for a, b in spans:
        for x, y in within:
            lo, hi = max(a, x), min(b, y)
            if hi > lo:
                out.append((lo, hi))
    return out


class Meter:
    """One run's numbers for the line (helpers.Gate.meter). The runners tell it about the lead's model calls (a Claude
    lead's from Claude Code's record at the end, calls_from_session; a ChatGPT lead's as Codex reports them: turn_began,
    lead_emitted, lead_output; a Gemini lead's per turn: turn_began, step_*, turn_output); workers.Pool about the
    lead's waits, briefs and reports; workers.give about each worker.

    calls: an id -> [began, ended, output tokens, cost or None, wrote (it asked for a step or said something)]."""

    def __init__(self, lead_model: str, lead_engine: str, edit: bool, clock=time.time, price_times: float = 1.0,
                 on_plan: bool = True):
        self.clock = clock
        self.lead_model, self.lead_engine, self.edit = lead_model, lead_engine, bool(edit)
        self.price_times = float(price_times or 1.0)  # (ChatGPT's Fast tier: its prices times this)
        self.on_plan = bool(on_plan)  # a Claude chat on his plan, not API credits (the Claude sentence's words)
        self.calls: dict = {}
        self.order: list = []
        self.cache_1h = True
        self.call_began = clock()  # (a ChatGPT lead) when its model's current call began
        self.first_emit = None  # ... and when that call first asked for a step or said something
        self.turn_at = None  # (a Gemini lead) when its turn began
        self.steps: dict = {}  # (ChatGPT, Gemini leads) its steps: an id -> [start, end or None, its own (not give_task)]
        self.spans: list = []  # [start, end or None]: while a give_task call was under way (once, however many)
        self.waits = 0
        self.briefs: list = []  # (tokens, when, written while a worker was working)
        self.reports: list = []  # (tokens, when)
        self.workers: list = []  # {"name", "model", "engine", "start", "end", "cost", "code", "why"}
        self.helpers: dict = {}  # a Claude helper's call id -> [start, end]
        self.started = 0  # workers started through give_task (worker_started); each ends in worker()
        self.kept = False  # its row is in runs/workers/payoff.jsonl (verdict, broke): the chat's line counts it once
        self.extra: list = []  # (what, ≈ $) of this mode's own besides the workers: the plan court's critics (court.py)
        self.extra_spans: list = []  # (start, end): its own waits besides give_task's (the plan court sitting)

    # A ChatGPT lead (Codex). Codex reports a call's tokens once the steps it asked for have run, then the next call
    # begins; so each report closes one call, and the call's writing ended when it first asked for a step. (The first
    # version timed calls by the report and paired reports with steps in order: a step started while the model was
    # idle, the second command of an exec cell, shifted every later call by one: the xhigh review.)
    def turn_began(self) -> None:
        now = self.clock()
        self.turn_at = self.call_began = now
        self.first_emit = None

    def lead_emitted(self) -> None:
        if self.first_emit is None:
            self.first_emit = self.clock()

    def lead_output(self, out_tokens, cost: float | None = None) -> None:
        now = self.clock()
        try:
            out = int(out_tokens or 0)
        except (TypeError, ValueError):
            out = 0
        key = f"call-{len(self.order)}"
        self.calls[key] = [self.call_began, self.first_emit if self.first_emit is not None else now, out, cost,
                           self.first_emit is not None]
        self.order.append(key)
        self.call_began, self.first_emit = now, None

    # A Gemini lead: agy reports its tokens once a turn, not per model call
    def step_began(self, step_id, own: bool = True) -> None:
        if step_id:
            self.steps.setdefault(step_id, [self.clock(), None, bool(own)])

    def step_ended(self, step_id) -> None:
        if step_id in self.steps and self.steps[step_id][1] is None:
            self.steps[step_id][1] = self.clock()

    def turn_output(self, out_tokens, cost: float | None = None) -> None:
        """A Gemini lead's turn reported its output tokens: its model worked for the turn's time less its steps'."""
        now = self.clock()
        began = self.turn_at if self.turn_at is not None else self.call_began
        busy = _union(_clip([(a, b if b is not None else now) for a, b, _own in self.steps.values()], [(began, now)]))
        try:
            out = int(out_tokens or 0)
        except (TypeError, ValueError):
            out = 0
        key = f"turn-{len(self.order)}"
        self.calls[key] = [began, began + max(0.0, now - began - busy), out, cost, True]
        self.order.append(key)
        self.turn_at = now

    def calls_from_session(self, path, since: float) -> bool:
        """A Claude lead's model calls from Claude Code's own record of the conversation: each message's output tokens,
        its cost at list prices, and when it began (the line before it) and ended (its last block). The SDK's stream
        can't be used: its message carries the token count as it stood when the message began (a real run, 2026-11-22:
        34 tokens for the whole run, the lead's speed read 11 tokens a second instead of about 110). False when the
        record can't be read: the time is then not measured, never guessed."""
        from datetime import datetime
        calls: dict = {}
        order: list = []
        steps: dict = {}  # its own steps (not give_task, not a helper): when each ran, for what it did while waiting
        prev = None
        try:
            import chats
        except Exception:  # noqa: BLE001
            chats = None
        try:
            with open(path, errors="replace") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                        t = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00")).timestamp()
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
                    if not isinstance(row, dict) or t < since or row.get("isSidechain"):
                        continue
                    msg = row.get("message") if isinstance(row.get("message"), dict) else {}
                    if row.get("type") == "assistant" and msg.get("id") and msg.get("model") != "<synthetic>":
                        u = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
                        got = calls.get(msg["id"])
                        if got is None:
                            calls[msg["id"]] = got = [prev if prev is not None else t, t, 0, None, True]
                            order.append(msg["id"])
                        got[1], got[2] = t, max(got[2], int(u.get("output_tokens") or 0))
                        if u and chats is not None:  # its usage is the same on each of its lines: priced once
                            try:
                                got[3] = chats._usage_cost(str(msg.get("model") or self.lead_model), u)
                            except Exception:  # noqa: BLE001
                                pass
                        cache = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
                        if int(cache.get("ephemeral_5m_input_tokens") or 0) and not int(cache.get("ephemeral_1h_input_tokens") or 0):
                            self.cache_1h = False
                    blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
                    for b in blocks:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "tool_use" and b.get("id") and not str(b.get("name") or "").endswith(
                                ("give_task", "Agent", "Task")):
                            steps.setdefault(b["id"], [t, None, True])
                        elif b.get("type") == "tool_result" and b.get("tool_use_id") in steps:
                            steps[b["tool_use_id"]][1] = t
                    if row.get("type") in ("assistant", "user"):
                        prev = t
        except OSError:
            calls, order = {}, []
        self.calls, self.order = calls, order
        self.steps.update({k: v for k, v in steps.items() if v[1] is not None})
        return bool(calls)

    # give_task (workers.Pool)
    def waiting(self, n: int) -> None:
        now = self.clock()
        if n > 0 and not (self.spans and self.spans[-1][1] is None):
            self.spans.append([now, None])
        elif n <= 0 and self.spans and self.spans[-1][1] is None:
            self.spans[-1][1] = now
        self.waits = n

    def brief(self, text: str, while_working: bool) -> None:
        self.briefs.append((len(str(text or "")) / TEXT_CHARS, self.clock(), bool(while_working)))

    def report(self, text: str) -> None:
        self.reports.append((len(str(text or "")) / TEXT_CHARS, self.clock()))

    def worker_started(self) -> None:
        self.started += 1

    def worker(self, name: str, model: str, engine: str, start: float, end: float, cost, code_chars: int) -> None:
        """One worker's piece ended (reported, failed, ran out of time, stopped): what it took, cost and wrote. cost
        None: it never said (a worker that failed or ran out of time before its engine reported its use: the medium
        review found those counted as $0)."""
        unpriced = prices(model, engine) is None
        self.workers.append({"name": name, "model": model, "engine": engine, "start": float(start), "end": float(end),
                             "cost": None if unpriced or cost is None else float(cost),
                             "why": "no price" if unpriced else "not reported" if cost is None else "",
                             "code": max(0, int(code_chars or 0))})

    # Claude helpers (the Agent tool, helpers.Gate)
    def helper_began(self, use_id) -> None:
        if use_id:
            self.helpers.setdefault(use_id, [self.clock(), None])

    def helper_ended(self, use_id) -> None:
        if use_id in self.helpers and self.helpers[use_id][1] is None:
            self.helpers[use_id][1] = self.clock()

    def used(self) -> bool:
        return bool(self.workers or self.helpers)

    def _waits(self, now: float) -> list:
        return [(a, b if b is not None else now) for a, b in self.spans]

    @staticmethod
    def _inside(call, waits) -> bool:
        return any(a <= call[0] and call[1] <= b for a, b in waits)

    def polls(self, waits: list) -> list:
        """Calls made only to wait for workers: inside a wait, asking for no step and saying nothing (Codex's wait:
        27 of them in one real run). Calls that did something meanwhile (a ChatGPT lead checks one worker's files while
        another works) are the lead's own work, kept (the xhigh review: all of them were taken off at first)."""
        return [c for c in self.calls.values() if not c[4] and self._inside(c, waits)]

    def speed(self) -> float | None:
        """The lead's writing speed in this run, in output tokens a second, or None when it can't be told. Fitted as a
        delay per call plus tokens a second (time = a + tokens / speed) from its calls that wrote something (a wait's
        call is timed with its wait): many small calls are mostly delay, and dividing their tokens by their time read
        a ChatGPT lead at 10 tokens a second."""
        pts = [(c[2], c[1] - c[0]) for c in self.calls.values() if c[4] and c[1] > c[0]]
        if not pts or sum(o for o, _ in pts) <= 0:
            return None
        n = len(pts)
        mo, mt = sum(o for o, _ in pts) / n, sum(t for _, t in pts) / n
        var = sum((o - mo) ** 2 for o, _ in pts)
        if n >= 3 and var > 0:
            slope = sum((o - mo) * (t - mt) for o, t in pts) / var
            if slope > 0 and mt - slope * mo > -3:
                rate = 1 / slope
                return rate if 5 <= rate <= 3000 else None
        big = [(o, t) for o, t in pts if o >= 300]  # too few calls to fit: its big ones, where the delay matters less
        rate = sum(o for o, _ in big) / sum(t for _, t in big) if big and sum(t for _, t in big) >= 2 else None
        return rate if rate and 5 <= rate <= 3000 else None

    def facts(self, seconds: float, lead_cost: float | None, worker_costs: dict | None = None,
              check_cost: float = 0.0) -> dict:
        """The run's numbers and the estimate of the lead alone (None where it can't be known). lead_cost: the lead's
        own (a Claude lead's without its honesty check, which is check_cost)."""
        now = self.clock()
        waits = self._waits(now)
        waited = _union(waits + [tuple(x) for x in self.extra_spans])  # (the plan court's sitting: overhead too)
        polls = self.polls(waits)
        polled_ids = {id(c) for c in polls}
        own = [c for c in self.calls.values() if id(c) not in polled_ids]
        if self.lead_engine == "gemini":  # one call a turn: its steps stand for its model's calls (each follows one)
            later = lambda at: sum(1 for a, _b, mine in self.steps.values() if mine and a >= at)  # noqa: E731
        else:
            later = lambda at: sum(1 for c in own if c[0] >= at)  # noqa: E731  (each later call re-reads it)
        speed = self.speed()
        code = sum(w["code"] for w in self.workers) / CODE_CHARS
        spans = [(w["start"], w["end"]) for w in self.workers] + [
            (a, b if b is not None else now) for a, b in self.helpers.values()]
        # what the lead did itself while a give_task call was under way: its calls that began during a wait and wrote
        # something, and its own steps (a give_task step isn't). A call that began before the wait is the one handing
        # the work out (a Claude lead writes its next brief while its first worker starts): that is handing out
        began_inside = [c for c in own if any(a <= c[0] < b for a, b in waits)]
        busy = _union(_clip([(c[0], c[1]) for c in began_inside] + [(a, b if b is not None else now)
                                                                     for a, b, mine in self.steps.values() if mine], waits))
        check = float(check_cost or 0.0)
        f = {"seconds": round(float(seconds), 1), "waited": round(waited, 1), "busy_while_waiting": round(busy, 1),
             "speed": round(speed, 1) if speed else None, "lead_calls": len(self.order),
             "calls_while_waiting": len(polls), "code_tokens": round(code),
             "brief_tokens": round(sum(b[0] for b in self.briefs)),
             "report_tokens": round(sum(r[0] for r in self.reports)), "workers": len(self.workers),
             "helpers": len(self.helpers), "side_by_side": round(_union(spans), 1),
             "back_to_back": round(sum(b - a for a, b in spans), 1), "lead_cost": lead_cost, "check_cost": round(check, 4),
             "worker_costs": [[w["name"], w["cost"]] for w in self.workers], "lead": self.lead_model,
             "engine": self.lead_engine, "edit": self.edit, "on_plan": self.on_plan, "price_times": self.price_times}
        # this run
        priced = all(w["cost"] is not None for w in self.workers)
        helper_cost = float(sum((worker_costs or {}).values())) if self.helpers and worker_costs else 0.0
        extra = sum(c for _, c in self.extra)
        f["extra_cost"] = round(extra, 4)
        f["run_cost"] = (lead_cost + check + sum(w["cost"] for w in self.workers) + helper_cost + extra) \
            if lead_cost is not None and priced else None
        f["claude_cost"] = None
        if self.lead_engine == "claude" and lead_cost is not None and any(w["engine"] != "claude" for w in self.workers):
            f["claude_cost"] = lead_cost + check + sum(w["cost"] or 0.0 for w in self.workers if w["engine"] == "claude")
        # the lead alone (only for workers that wrote code: the lead would have written it)
        f["alone_seconds"] = f["alone_cost"] = None
        f["why_not"] = f["time_why"] = f["cost_why"] = ""
        if not self.edit or not self.workers:
            f["why_not"] = ("they only read, and ai estimates the lead alone only for workers that write code"
                            if self.helpers or not self.edit else "no worker finished")
            return f
        if speed:
            brief_time = sum(b[0] for b in self.briefs if not b[2]) / speed
            alone = seconds - waited + busy - brief_time + code / speed
            f["alone_seconds"] = round(max(alone, 1.0), 1)
        else:
            f["time_why"] = f"{name_of(self.lead_model)}'s writing speed couldn't be measured in this run"
        p = prices(self.lead_model, self.lead_engine, self.cache_1h)
        unpriced = sorted({name_of(w["model"]) for w in self.workers if w.get("why") == "no price"})
        unreported = sorted({w["name"] for w in self.workers if w.get("why") == "not reported"})
        working = max(0, self.started - len(self.workers))
        if p and lead_cost is not None:
            out_p, write_p, read_p = (x * self.price_times for x in p)
            hand = sum(t * (out_p + write_p + read_p * later(at)) for t, at, _ in self.briefs) + \
                sum(t * (write_p + read_p * later(at)) for t, at in self.reports)
            write = sum(w["code"] / CODE_CHARS * (out_p + write_p + read_p * later(w["end"])) for w in self.workers)
            polled = sum(c[3] or 0.0 for c in polls)  # (a call whose cost isn't known counts as kept: never a guess)
            f["alone_cost"] = round(max(lead_cost - polled - hand, 0.0) + write + check, 4)
            f["polls_cost"] = round(polled, 4)
        if not p:
            f["cost_why"] = f"ai has no price for {name_of(self.lead_model)}"
        elif lead_cost is None:
            f["cost_why"] = f"{name_of(self.lead_model)}'s cost wasn't measured in this run"
        elif unpriced:
            f["cost_why"] = f"ai has no price for {', '.join(unpriced)}"
        elif unreported:
            f["cost_why"] = (f"{', '.join(unreported)} ended without reporting its use (it failed, ran out of time or "
                             f"was stopped)")
        if working:  # a worker still on its piece when the run ended: neither its time nor its cost is known
            f["alone_seconds"] = f["alone_cost"] = f["run_cost"] = None
            f["time_why"] = f["cost_why"] = (f"{working} worker{'s were' if working > 1 else ' was'} still working when "
                                             f"the run ended")
        return f


def _side(this: float | None, alone: float | None, low: float, high: float):
    """("yes" the workers did better, "no", "close" or None for not measured, and the gap that is sure). The real lead
    alone lies between alone / high and alone / low (how far off the estimate has been for this kind of lead)."""
    if this is None or alone is None:
        return None, 0.0
    fastest, slowest = alone / high, alone / low
    if this > slowest * SLACK:
        return "no", this - slowest
    if this < fastest / SLACK:
        return "yes", fastest - this
    return "close", 0.0


HEAD = {("yes", "yes"): "Yes", ("no", "no"): "No", ("close", "close"): "Can't tell",
        ("yes", "no"): "Faster, but dearer", ("no", "yes"): "Cheaper, but slower", ("yes", "close"): "Faster",
        ("close", "yes"): "Cheaper", ("no", "close"): "No: slower", ("close", "no"): "No: dearer",
        ("yes", None): "Faster", ("no", None): "Slower", ("close", None): "Can't tell",
        (None, "yes"): "Cheaper", (None, "no"): "Dearer", (None, "close"): "Can't tell"}


def estimate_words(engine: str) -> str:
    t_low, t_high, checked = bounds(engine, "time")
    c_low, c_high, _ = bounds(engine, "cost")
    if not checked:
        return (f"an estimate not yet checked against a {ENGINE_NAMES.get(engine, engine)} lead working alone (for "
                f"other leads it has run up to {max(t_high, c_high):.1f}× high)")
    low = min(t_low, c_low)
    return (f"an estimate, which for a {ENGINE_NAMES.get(engine, engine)} lead has come out up to "
            f"{max(t_high, c_high):.1f}× high" + (f" and {round((1 - low) * 100)}% low" if low < 1 else "")
            + f" against real alone runs of {CHECKED_ON}")


def words(f: dict, word: str = "workers") -> tuple[str, str]:
    """The line, and its kind for the page: "yes", "no", "close", "mixed" or "unknown"."""
    lead = name_of(str(f.get("lead") or "the lead"))
    engine = str(f.get("engine") or "claude")
    this_t, alone_t = f.get("seconds"), f.get("alone_seconds")
    this_c, alone_c = f.get("run_cost"), f.get("alone_cost")
    t, t_gap = _side(this_t, alone_t, *bounds(engine, "time")[:2])
    c, c_gap = _side(this_c, alone_c, *bounds(engine, "cost")[:2])
    check = float(f.get("check_cost") or 0.0)
    lead_is = ""
    extra = float(f.get("extra_cost") or 0.0)
    if this_c is not None and f.get("lead_cost") is not None and this_c - f["lead_cost"] - check >= 0.005:
        lead_is = (f" ({lead} {_usd(f['lead_cost'])}" + (f", the honesty check {_usd(check)}" if check >= 0.005 else "")
                   + f", {word} {_usd(this_c - f['lead_cost'] - check - extra)}"
                   + (f", the plan court {_usd(extra)}" if extra >= 0.005 else "") + ")")
    if t is None and c is None:
        why = f.get("why_not") or "; ".join(x for x in (f.get("time_why"), f.get("cost_why")) if x) or \
            "the lead alone couldn't be estimated"
        side = (f" They worked {_span(f['side_by_side'])} side by side ({_span(f['back_to_back'])} back to back)."
                if f.get("back_to_back") else "")
        cost = f" This run {_span(this_t or 0)}" + (f", {_usd(this_c)}{lead_is}" if this_c is not None else "") + "."
        return f"👥 Did the {word} pay off? Not measured: {why}.{side}{cost}"[:LINE_MAX], "unknown"
    # the gaps are the sure part: against the estimate stretched as far as it has been off for this kind of lead
    parts = []
    if t == "yes":
        parts.append(f"at least {_span(t_gap)} faster")
    elif t == "no":
        parts.append(f"at least {_span(t_gap)} slower")
    elif t == "close":
        parts.append("too close to call on time")
    if c == "yes":
        parts.append(f"at least {_usd(c_gap)} cheaper")
    elif c == "no":
        parts.append(f"at least {_usd(c_gap)} dearer")
    elif c == "close":
        parts.append("too close to call on cost")
    this = [f"this run {_span(this_t)}"] + ([f"{_usd(this_c)}{lead_is}"] if this_c is not None else [])
    alone = ([f"≈ {_span(alone_t)}"] if alone_t is not None else []) + ([f"≈ {_usd(alone_c)}"] if alone_c is not None else [])
    text = (f"👥 Did the {word} pay off? {HEAD[(t, c)]}. Against {lead} alone: {', '.join(parts)} "
            f"({', '.join(this)}; {lead} alone {', '.join(alone)}: {estimate_words(engine)}).")
    if t is None:
        text += f" Time not measured: {f.get('time_why') or 'unknown'}."
    if c is None:
        text += f" Cost not measured: {f.get('cost_why') or 'unknown'}."
    if f.get("claude_cost") is not None and alone_c is not None:  # what lands on his Claude plan, the scarce one
        k, gap = _side(f["claude_cost"], alone_c, *bounds(engine, "cost")[:2])
        where = "Your Claude plan" if f.get("on_plan", True) else "Your Claude API credits"
        text += {"yes": f" {where}: at least {_usd(gap)} less use.",
                 "no": f" {where}: at least {_usd(gap)} more use.",
                 "close": f" {where}: too close to call."}[k]
    sides = {t, c}
    kind = ("mixed" if {"yes", "no"} <= sides else "yes" if "yes" in sides else "no" if "no" in sides else "close")
    return text[:LINE_MAX], kind


def keep(runs: Path, chat: str | None, f: dict, line: str) -> None:
    """Every run's numbers, for checking the estimate later (runs/workers/payoff.jsonl; past 2 MB it moves to a file
    named for when, payoff-<date>.jsonl, and none is ever deleted)."""
    try:
        folder = Path(runs) / "workers"
        folder.mkdir(parents=True, exist_ok=True)
        log = folder / "payoff.jsonl"
        if log.exists() and log.stat().st_size > 2_000_000:
            log.replace(folder / f"payoff-{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
        with open(log, "a") as fh:
            fh.write(json.dumps({"at": time.time(), "chat": chat or "", "line": line, **f}) + "\n")
    except OSError:
        pass


def verdict(meter: Meter | None, seconds: float, lead_cost: float | None, runs: Path | None = None,
            chat: str | None = None, worker_costs: dict | None = None, word: str = "workers",
            check_cost: float = 0.0) -> tuple[str, str] | None:
    """The run's payoff line and its kind, or None when no worker or helper was used (the summary says so already)."""
    if meter is None:
        return None
    if not meter.used():
        court = sum(c for _, c in meter.extra if c)
        if runs is not None and court:  # the plan court sat and no worker ran: its critics still count in the chat's line
            keep(runs, chat, {"seconds": seconds, "workers": 0, "helpers": 0, "court_only": True, "extra_cost": court,
                              "lead": meter.lead_model, "engine": meter.lead_engine, "edit": meter.edit}, "")
            meter.kept = True
        return None
    f = meter.facts(seconds, lead_cost, worker_costs, check_cost)
    line, kind = words(f, word)
    if runs is not None:
        keep(runs, chat, f, line)
        meter.kept = True
    return line, kind


# ---- The whole chat (Rohit, 2026-11-23: "I need a line at the end of it after 2 days... Did the entire chat when I
# started till the end helped with this workers or not?"). One line at the chat's end, under its last answer, adding up
# every reply that used workers: the per-reply lines told him about one reply only (a release reply's said nothing).

MEASURED_FROM = 1795421579  # main moved to 7de61e4 (this file) at 2026-11-23 03:12:59: a job loads its code when it
# starts, so one that started before kept no numbers, however late it ended (the xhigh review)
BEFORE = "before.jsonl"  # runs/workers/: the replies before that which used workers, read once from their logs
_CACHE: tuple = ((), [])  # (the folder's files with their sizes and times, their rows): swapped whole, never cleared
_USED = None  # the run's own "  👥 3 workers used · workers ≈ $4.06 at API prices" line (helpers.Gate.summary)


def _used_line(text: str):
    """((workers, helpers), their cost or None) from a run's log: its last "used" line, or None. Only the line the run
    printed itself (two spaces, then 👥, its own line): an answer or a step that quotes it doesn't count (the medium
    review, 2026-11-23: four replies of the chat that built this line quoted it, and counted as replies with workers)."""
    import re
    global _USED
    _USED = _USED or re.compile(r"^ {2}👥 (\d+) (worker|helper)s? used(?: · (?:worker|helper)s ≈ \$([\d.]+))?", re.M)
    found = None
    for found in _USED.finditer(re.sub(r"\x1b\[[0-9;]*m", "", text)):
        pass
    if not found:
        return None
    n = int(found.group(1))
    return (n, 0) if found.group(2) == "worker" else (0, n), float(found.group(3)) if found.group(3) else None


def backfill(runs: Path) -> int:
    """Write runs/workers/before.jsonl once: every reply that used workers before MEASURED_FROM, from its job's own
    record and log (runs/joblogs/<chat>/<start>-<status>/, or a lane's own files while it hasn't run another job).
    Their numbers against the lead alone were never kept, so they count as used, not as measured. Returns how many."""
    runs = Path(runs)
    out = runs / "workers" / BEFORE
    if out.exists():
        return 0
    seen, rows = set(), []
    kept = [r for r in _rows(runs) if not r.get("before")]  # a run that kept its numbers already counts as measured
    pairs = [(d / "job.json", d / "job.log") for d in (runs / "joblogs").glob("*/*") if d.is_dir()]
    pairs += [(j, j.with_suffix(".log")) for j in runs.glob("*.json") if j.with_suffix(".log").exists()]
    for rec, log in pairs:
        try:
            job = json.loads(rec.read_text())
            if not isinstance(job, dict) or not job.get("chat") or not job.get("started") or not job.get("ended"):
                continue
            if float(job["started"]) >= MEASURED_FROM or (job["chat"], int(job["started"])) in seen:
                continue
            got = _used_line(log.read_text(errors="replace"))
        except (OSError, ValueError, TypeError):
            continue
        if not got or not sum(got[0]):
            continue
        if any(r.get("chat") == job["chat"] and abs(float(r.get("at") or 0) - float(job["ended"])) < 120 for r in kept):
            continue
        seen.add((job["chat"], int(job["started"])))
        rows.append({"at": float(job["ended"]), "chat": job["chat"], "started": float(job["started"]),
                     "seconds": float(job["ended"]) - float(job["started"]), "workers": got[0][0], "helpers": got[0][1],
                     "worker_cost": got[1], "lead": job.get("model") or "", "engine": job.get("engine") or "",
                     "before": True})
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f"{BEFORE}.{os.getpid()}.{threading.get_ident()}.tmp")  # two requests at once: each its own
        tmp.write_text("".join(json.dumps(r) + "\n" for r in sorted(rows, key=lambda r: r["at"])))
        tmp.replace(out)
    except OSError:
        return 0
    return len(rows)


def broke(meter, runs: Path, chat: str | None, seconds: float, why: str) -> None:
    """The estimate broke at a run's end: the reply still counts in the chat's total, as used and not measured (the
    medium review: it kept no row and left the chat's line short of it)."""
    try:
        if meter is not None and not getattr(meter, "kept", False) and (meter.used() or meter.started or meter.extra):
            keep(runs, chat, {"seconds": seconds, "workers": max(len(meter.workers), int(meter.started or 0)),
                              "helpers": len(meter.helpers), "extra_cost": sum(c for _, c in meter.extra if c),
                              "lead": meter.lead_model, "engine": meter.lead_engine, "edit": meter.edit,
                              "why_not": why}, "")
            meter.kept = True
    except Exception:  # noqa: BLE001
        pass


def unkept(meter, runs: Path, chat: str | None, seconds: float) -> None:
    """A run's very end (its finally): one stopped or crashed with workers never reached verdict, so it kept no row and
    the chat's line left it out, which tilts it towards "paid off" (the xhigh review). Kept as used, not measured;
    nothing when its row is kept already, or no worker ever started."""
    broke(meter, runs, chat, seconds, "the run ended before its numbers were in (stopped or crashed)")


def _rows(runs: Path) -> list:
    """Every reply's numbers (payoff.jsonl and the files it rolled into) and the replies before (before.jsonl)."""
    global _CACHE
    folder = Path(runs) / "workers"
    try:
        files = sorted([*folder.glob("payoff*.jsonl"), *folder.glob(BEFORE)])
        key = (str(folder),) + tuple((f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in files)
    except OSError:
        return []
    got_key, got = _CACHE
    if got_key == key:
        return got
    rows = []
    for f in files:
        try:
            for line in f.read_text(errors="replace").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("chat"):
                    rows.append(r)
        except OSError:
            continue
    _CACHE = (key, rows)
    return rows


def _engine(r: dict) -> str:
    """A row's kind of lead; an old row without one, by its model's name (a GPT lead judged by Claude's bounds read
    as a sure "faster": the medium review)."""
    e = str(r.get("engine") or "")
    if e:
        return e
    lead = str(r.get("lead") or "").lower()
    return "chatgpt" if lead.startswith(("gpt", "o3", "o4", "codex")) else "gemini" if "gemini" in lead else "claude"


def chat_total(runs: Path, chat: str) -> tuple[str, str] | None:
    """The chat's line, and its kind for the page ("yes", "no", "mixed", "close" or "unknown"); None when no reply in
    it used workers. Only replies that used workers count: one the lead did alone (a release) costs the same either
    way. A reply counts against the lead alone when both its time and its cost were estimated; the totals of those are
    judged as one run is (_side), with the widest bounds of their leads."""
    if not chat:
        return None
    if not (Path(runs) / "workers" / BEFORE).exists():
        backfill(runs)  # once (a tenth of a second on his Mac, 2026-11-23)
    rows = [r for r in _rows(runs) if r.get("chat") == chat]
    court_only = [r for r in rows if r.get("court_only")]  # the plan court sat, and no worker ran in that reply
    rows = [r for r in rows if not r.get("court_only")]
    court_said = ""
    if court_only:
        court_said = (f" The plan court also sat in {len(court_only)} repl{'y' if len(court_only) == 1 else 'ies'} where no "
                      f"worker ran (its critics ≈ {_usd(sum(float(r.get('extra_cost') or 0) for r in court_only))}).")
    if not rows:
        return ((f"👥 No workers ran in this chat.{court_said}")[:LINE_MAX], "unknown") if court_only else None
    many = lambda n, one: f"{n} " + (one if n == 1 else one[:-1] + "ies" if one.endswith("y") else one + "s")  # noqa: E731

    def pieces(rs):
        w = sum(int(r.get("workers") or 0) for r in rs)
        h = sum(int(r.get("helpers") or 0) for r in rs)
        return ", ".join(x for x in ((many(w, "worker") if w else ""), (many(h, "helper") if h else "")) if x)

    def cost_of(rs):
        priced = [float(r["worker_cost"]) for r in rs if r.get("worker_cost") is not None]
        if not priced:
            return ""
        total = sum(priced)
        return ("cost under $0.01" if total < 0.005 else f"cost ≈ {_usd(total)}") + (
            "" if len(priced) == len(rs) else ", not all priced")

    word = "workers" if any(r.get("workers") for r in rows) else "helpers"
    kept = [r for r in rows if not r.get("before")]
    before = [r for r in rows if r.get("before")]
    timed = [r for r in kept if r.get("seconds") is not None and r.get("alone_seconds") is not None]
    priced = [r for r in kept if r.get("run_cost") is not None and r.get("alone_cost") is not None]
    if word == "helpers" and not timed and not priced and not court_only:
        return None  # helpers only read: never estimated, so a line would only ever say "not known" (the xhigh review)
    if not kept:
        cost = cost_of(before)
        return (f"👥 {word.capitalize()} in this chat: {many(len(before), 'reply')} used them ({pieces(before)}"
                + (f"; they {cost}" if cost else "") + "). Whether they paid off isn't known: ai has measured that only "
                "since 23 Nov, 3 AM." + court_said)[:LINE_MAX], "unknown"
    early = ""
    if before:
        cost = cost_of(before)
        early = (f" Also {many(len(before), 'earlier reply')} with {word} ({pieces(before)}" + (f"; they {cost}" if cost else "")
                 + ") ran before ai measured this.")
    used = f"{many(len(kept), 'reply')} used them ({pieces(kept)})"
    if not timed and not priced:
        return (f"👥 Did the {word} pay off in this chat? Not known: {used}, and the lead alone couldn't be estimated for "
                f"{'it' if len(kept) == 1 else 'any of them'}." + early + court_said)[:LINE_MAX], "unknown"
    names = {name_of(str(r.get("lead") or "")) for r in timed + priced}
    lead = names.pop() if len(names) == 1 else "the lead"

    def widest(rs, what):  # the widest bounds of the leads of the replies judged (a ChatGPT lead's run 3.4x high)
        got = [bounds(_engine(r), what)[:2] for r in rs]
        return min(g[0] for g in got), max(g[1] for g in got)

    # time and cost each over the replies that have that estimate (a ChatGPT lead's speed can go unmeasured while its
    # cost is known: a real run, 2026-11-23); totals never mix replies, and a part over fewer replies says how many
    this_t = sum(float(r["seconds"]) for r in timed) if timed else None
    alone_t = sum(float(r["alone_seconds"]) for r in timed) if timed else None
    this_c = sum(float(r["run_cost"]) for r in priced) if priced else None
    alone_c = sum(float(r["alone_cost"]) for r in priced) if priced else None
    t, t_gap = _side(this_t, alone_t, *widest(timed, "time")) if timed else (None, 0.0)
    c, c_gap = _side(this_c, alone_c, *widest(priced, "cost")) if priced else (None, 0.0)
    parts = ([{"yes": f"at least {_span(t_gap)} faster", "no": f"at least {_span(t_gap)} slower",
               "close": "too close to call on time"}[t]] if t else []) + \
            ([{"yes": f"at least {_usd(c_gap)} cheaper", "no": f"at least {_usd(c_gap)} dearer",
               "close": "too close to call on cost"}[c]] if c else [])
    court = sum(float(r.get("extra_cost") or 0) for r in priced)
    court_part = f" (the plan court ≈ {_usd(court)} of it)" if court >= 0.005 else ""
    one = len(kept) == 1
    if timed and priced and len(timed) == len(priced) == len(kept):
        took = (f"it took {_span(this_t)} and cost {_usd(this_c)}" if one else f"{_span(this_t)} and {_usd(this_c)} in all")
        said = f"{took}{court_part}, against ≈ {_span(alone_t)} and ≈ {_usd(alone_c)} for {lead} alone"
    else:
        who = lambda rs: "it" if one else "they" if len(rs) == len(kept) else f"{len(rs)} of them"  # noqa: E731
        bits = ([f"{who(timed)} took {_span(this_t)} against ≈ {_span(alone_t)}"] if timed else []) + \
               ([f"{who(priced)} cost {_usd(this_c)}{court_part} against ≈ {_usd(alone_c)}"] if priced else [])
        bits[0] += f" for {lead} alone"
        said = ", and ".join(bits)
    missing = ("time" if not timed else "") or ("cost" if not priced else "")
    text = (f"👥 Did the {word} pay off in this chat? {HEAD[(t, c)]}. {used.capitalize()}: {said}, so {' and '.join(parts)}"
            + (f"; {'its' if one else 'their'} {missing} couldn't be estimated" if missing else "")
            + ". The lead-alone numbers are estimates." + early + court_said)
    sides = {t, c} - {None}
    kind = "mixed" if {"yes", "no"} <= sides else "yes" if "yes" in sides else "no" if "no" in sides else "close"
    return text[:LINE_MAX], kind
