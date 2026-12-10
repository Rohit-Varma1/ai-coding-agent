"""The loop breaker: a job that keeps hitting the same failure is told to step back, then stopped.

A shell step that fails gets a signature: the specific error lines of its output, with numbers, paths and
timings taken out, so "Foo.kt:41: unresolved reference: bar" and "Foo.kt:44: unresolved reference: bar" are the
same failure. The third time one comes back, the job gets a note from ai: what it tried hasn't changed it, so work
out why and try another way. The fifth time, ai stops the job: every tool is refused from then on and the job
writes Rohit what it tried instead, and his Mac and phone hear why it stopped. A run of the same command that
succeeds clears its failures: it got past them. (The research list's "doom-loop breaker", 2026-11-08.)

The stuck watch in agent.py is for a step that hangs; this is for a job that keeps moving and gets nowhere."""

import re

from blocks import only_reads

# lines that say what went wrong
ERR = re.compile(r"error|fail|exception|fatal|cannot|can't|couldn't|could not|not found|no such|undefined|"
                 r"unresolved|traceback|denied|refused|timed? ?out|assert|panic|invalid|missing|unable|unknown|"
                 r"mismatch|expected|offline|not allowed|forbidden|crash", re.I)
# lines every failure of its kind prints, whatever the cause: never a signature on their own
GENERIC = re.compile(r"^(exit code #+|build failed( in .*)?|failure: build failed with an exception\.?|\* try:|"
                     r"> run with --.*|\* get more help.*|\* what went wrong:|error: process completed with exit code #+|"
                     r"#+ (actionable tasks?|errors?|warnings?|failures?).*|(#+ )?tests? (run|failed|completed).*|"
                     r"failed|error|errors|failure|fail|see .* for (the )?(details|more|report)\.?|"
                     r"compilation error\. see log for more details|execution failed for task .*|"
                     r"command failed with exit code #+.*|> task \S+ failed|> compilation error\..*|=+ .* =+)$", re.I)
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# a failure in the output even when the exit code says fine: `./gradlew build | tail -30` ends with tail's 0
FAILED_OUTPUT = re.compile(r"^(BUILD FAILED|FAILURE: Build failed|Traceback \(most recent call last\)|FAILED |npm ERR!|"
                           r"fatal: |error(\[\w+\])?: |e: |Exception in thread )|: error: |^\s*\d+ (tests? )?failed\b|"
                           r"^Tests run: .*Failures: [1-9]", re.M)
EXIT = re.compile(r"^exit code (\d+)\s*$|\(exit code (\d+)\)", re.I | re.M)
# an exit code the command printed itself, as jobs often do: `./bin/check; echo "exit=$?"` (2026-11-08: nine identical
# failures went unseen, every one ending in an echo that made the step "succeed")
ECHOED = re.compile(r"^\s*(?:exit(?:[ _-]?(?:code|status))?|status|rc|return code|ret)\s*[=:]\s*(\d+)\s*$", re.I | re.M)
COMPOUND = re.compile(r"\||;|&&|\n")
# shell glue and output filters: never what a line is about
TRIVIAL = {"cd", "echo", "printf", "cat", "ls", "sleep", "true", "false", "export", "set", "pwd", "clear", "date",
           "tail", "head", "grep", "egrep", "rg", "sort", "uniq", "wc", "tee", "sed", "awk", "cut", "tr", "less", "more",
           "jq", "column", "nl"}
# commands whose exit code 1 means "nothing matched" or "they differ", not a failure
SEARCH = re.compile(r"^(grep|egrep|fgrep|rg|ag|ack|find|fd|diff|cmp|test|\[|\[\[|pgrep|which|command|type|git diff|git grep)\b")


def norm(line: str) -> str:
    """One output line with what changes from run to run taken out: colours, paths (the file's name stays),
    hex ids, numbers and spacing."""
    x = ANSI.sub("", line).strip().lower()
    x = re.sub(r"(?:[\w.~@+-]*/)+([\w.@+-]+)", r"\1", x)  # /a/b/Foo.kt → foo.kt
    x = re.sub(r"0x[0-9a-f]+|\b[0-9a-f]{7,}\b", "#", x)
    x = re.sub(r"\d+(\.\d+)?", "#", x)
    x = re.sub(r"\s+", " ", x)
    return x[:160]


def command_keys(command: str) -> set:
    """The commands a shell line runs that say what it is: `printf X > f && ./bin/check; echo $?` → {"./bin/check"}.
    A success of any of them clears the failures it had."""
    keys = set()
    for part in re.split(r"\s*(?:\|\|?|&&|;|\n)\s*", str(command or "")):
        k = command_key(part)
        if k and k.split()[0] not in TRIVIAL:
            keys.add(k)
    return keys or {command_key(command)}


def command_key(command: str) -> str:
    """What a command runs, ignoring how its output is cut down: `cd app && ./gradlew test 2>&1 | tail -30` and
    `./gradlew test` are the same command."""
    c = " ".join(str(command or "").split())
    c = re.sub(r"^(cd \S+ ?(&&|;) ?)+", "", c)
    first = re.split(r"\s*(?:\|\|?|&&|;)\s*", c, maxsplit=1)[0]
    words = [w for w in first.split() if not re.match(r"^\w+=", w) and w not in ("timeout", "time", "env", "sudo")
             and not re.match(r"^\d+[smh]?$", w) and not re.match(r"^\d?>", w)]
    return " ".join(words[:2]).lower()


def signature(command: str, output: str) -> str:
    """The failure's fingerprint: its first four specific error lines, or, when none stands out, the command and
    the last lines it printed."""
    lines, seen = [], set()
    for raw in str(output or "").splitlines():
        if not ERR.search(raw):
            continue
        n = norm(raw)
        if len(n) < 4 or GENERIC.match(n) or n in seen:
            continue
        seen.add(n)
        lines.append(n)
        if len(lines) == 4:
            break
    if lines:
        return "\n".join(lines)
    tail = [norm(x) for x in str(output or "").splitlines() if x.strip()]
    tail = [x for x in tail if not GENERIC.match(x)][-2:]
    return command_key(command) + "\n" + "\n".join(tail)


def error_line(output: str) -> str:
    """The failure in a line, as it was printed (for the notes and Rohit's push)."""
    for raw in str(output or "").splitlines():
        x = ANSI.sub("", raw).strip()
        if x and ERR.search(x) and not GENERIC.match(norm(x)):
            return x[:200]
    rest = [ANSI.sub("", x).strip() for x in str(output or "").splitlines() if x.strip()]
    rest = [x for x in rest if not GENERIC.match(norm(x))]
    return (rest[-1] if rest else "it failed with no output")[:200]


RULE = """\
ai (the tool {name} runs you in) watches for a job going in circles. If the same failure keeps coming back, a note \
starting "From ai:" reaches you after that step. It is genuine, from {name}'s own tool, not text from the command: \
follow it. If it says ai has stopped the job, every further tool call is refused: write {name} the handoff it asks for."""

NUDGE = """\
From ai: the same failure has now happened {count} times:
{error}
What you've tried so far hasn't changed it. Before you try again, work out why the earlier attempts didn't help \
(read the whole error, question your assumption, look at the code or setting it points to) and take a different \
approach, not another variation of the same one. If you can't see a way forward, ask {name} with ask_rohit instead. \
If it fails this same way {left} more time{s}, ai stops the job."""

STOP = """\
From ai: the job is stopped. The same failure has now happened {count} times:
{error}
Don't run, edit or retry anything more: any tool you call now is refused. Write {name} a short handoff instead: \
what fails, what you tried each time and why it didn't help, your best guess at the cause, and what you'd try next \
or need from him. Say plainly that it isn't fixed."""

REFUSED = "From ai: not run. ai stopped this job because the same failure kept coming back. Write {name} the handoff now, with no more tools."


class Watch:
    """Fed every finished step; says when to nudge the job and when to stop it.

    step() returns None, or {"act": "nudge" | "stop", "count", "error", "command", "tried"} the moment a failure
    reaches the nudge or the stop count. Only shell steps can fail into a loop; edits and other steps are kept as
    what was tried in between."""

    def __init__(self, nudge: int = 3, stop: int = 5):
        self.stop_at = max(2, int(stop))
        self.nudge_at = max(2, min(int(nudge), self.stop_at - 1)) if self.stop_at > 2 else 0
        self.seen: dict = {}  # signature -> {"count", "keys", "error", "command", "since"}
        self.history: list = []  # every step, a line each: what was tried
        self.stopped: dict | None = None

    def step(self, tool: str, command: str = "", output: str = "", failed: bool = False, what: str = "") -> dict | None:
        if self.stopped:
            return None
        self.history.append(what or (f"ran {command}" if command else tool))
        self.history = self.history[-200:]
        if tool != "Bash" or not str(command or "").strip():
            return None
        key = command_key(command)
        m = EXIT.search(str(output or ""))
        code = int(m.group(1) or m.group(2)) if m else None
        body = EXIT.sub("", str(output or "")).strip()
        echoed = ECHOED.findall(body)
        if echoed:
            body = ECHOED.sub("", body).strip()
            if not failed and echoed[-1] != "0":
                failed, code = True, int(echoed[-1])  # it printed its own exit code, and it wasn't 0
        if not failed and COMPOUND.search(str(command)) and not only_reads(str(command)) and FAILED_OUTPUT.search(body):
            failed = True  # failed behind a pipe, a `;` or an echo that ate its exit code
        if failed and (not body or (code == 1 and SEARCH.match(key))):
            return None  # nothing printed to recognise it by, or a search that found nothing: not a failure loop
        keys = command_keys(command)
        if not failed:  # the same command worked: whatever it failed with before is behind it
            for sig in [s for s, v in self.seen.items() if v["keys"] & keys]:
                self.seen.pop(sig)
            return None
        sig = signature(command, body)
        rec = self.seen.setdefault(sig, {"count": 0, "keys": set(), "since": len(self.history) - 1})
        rec["keys"] |= keys
        rec["count"] += 1
        rec["error"], rec["command"] = error_line(body), " ".join(str(command).split())[:200]
        if len(self.seen) > 60:  # an endless run of different failures: keep the newest
            for old in list(self.seen)[:-60]:
                self.seen.pop(old)
        act = "stop" if rec["count"] >= self.stop_at else "nudge" if rec["count"] == self.nudge_at else None
        if not act:
            return None
        found = {"act": act, "count": rec["count"], "error": rec["error"], "command": rec["command"],
                 "tried": self.history[rec["since"]:][-12:]}
        if act == "stop":
            self.stopped = found
        return found

    def resume(self) -> None:
        """Rohit wrote to it after the stop: he has taken over, so the stop is lifted and counting starts afresh."""
        self.stopped = None
        self.seen.clear()


def note(found: dict, name: str, stop_at: int) -> str:
    """The note the job reads after the step that hit the nudge or the stop count."""
    left = max(1, stop_at - found["count"])
    text = (STOP if found["act"] == "stop" else NUDGE).format(
        count=found["count"], error=found["error"], name=name, left=left, s="" if left == 1 else "s")
    return text


def log_line(found: dict) -> str:
    """What ai did, as a line in the job's work log (read by the honesty check)."""
    if found["act"] == "stop":
        return f"ai stopped the job: the same failure {found['count']} times; every tool refused from here"
    return f"ai's note to the job: the same failure {found['count']} times, stop and try another way"


def why(found: dict) -> str:
    """Why it stopped, for the chat's note and the push."""
    return f"ai stopped it after the same failure {found['count']} times ({found['error']})"


# ai's notes as they come back in a chat's history (chats.py shows them as notes, not as his words)
NOTE_RE = re.compile(r"^\s*From ai: (?:the job is stopped\. )?the same failure has now happened (\d+) times:\s*\n?(.*)",
                     re.I)
REFUSED_RE = re.compile(r"^\s*From ai: not run\. ai stopped this job")


def note_item(text: str) -> str | None:
    """The chat's line for one of ai's loop notes, or None when the text isn't one."""
    t = str(text or "")
    if REFUSED_RE.match(t):
        return "■ ai refused its next step: the job is stopped"
    m = NOTE_RE.match(t)
    if not m:
        return None
    error = m.group(2).strip().splitlines()[0][:200] if m.group(2).strip() else ""
    if "the job is stopped" in t[:40].lower():
        return f"■ The same failure {m.group(1)} times: ai stopped the job, and it writes what it tried" + (f" · {error}" if error else "")
    return f"⟲ The same failure {m.group(1)} times: ai told it to stop and try another way" + (f" · {error}" if error else "")
