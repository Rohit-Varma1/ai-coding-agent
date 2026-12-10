"""Move to ai cloud and back (Rohit, 2026-11-15: "about to leave, so the Mac would be off; maybe
before leaving I can do handoff and it gets hand off to cloud"). CASES.md "Move to ai cloud".

Moving (`send`, on the Mac): a running chat's step is stopped first. The project's unfinished work (uncommitted files,
new files, deletions, commits not on GitHub) becomes one commit object made with an index of its own, so his folder,
branch and index are never touched; a hidden ref (refs/ai-move/<chat>) keeps it for the way back. It is pushed over SSH
straight into the box's copy of the project (never GitHub); a project the box lacks is cloned there from GitHub first.
The chat's conversation (Claude's or ChatGPT's saved files, a Team teammate's too) goes with the Mac's paths changed to
the box's. On the box (`receive`, detached, so a Mac that closes mid-move doesn't cut it in half): its copy must have no
work of its own (or already be exactly the Mac's); it takes the Mac's branch and commit with the unfinished work laid
over it, uncommitted; the chat record is written; a chat whose step was stopped carries on there. Only then does the
Mac mark the chat moved and the page say "Safe to close your Mac".

Bringing it back (`fetch_back`, on the Mac, when he's home): the Mac's copy must be exactly as it was when the chat
left (else nothing is touched and the page says which files differ). The box stops the chat's step if it's working,
packs its own state the same way, and the Mac fetches it, takes the box's branch and commits with the box's unfinished
work laid over, uncommitted, and the conversation back. Then the box's copy is put back to its last commit (its
unfinished work kept in a ref, refs/ai-back-kept/<chat>), the cloud chat is marked as gone back and archived there,
and a chat that was working carries on on the Mac.

Progress: runs/moves/<chat>.json ({"kind": "move" | "back", stage, done, skipped, notes, state}), read by the page."""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAC_ROOT = Path.home() / "AndroidStudioProjects"  # (on the box: given by the Mac in each request)
BOX_HOME = "/home/ubuntu"
BOX_ROOT = BOX_HOME + "/projects"
STAGES = {"move": ["stop", "work", "box", "send", "open"], "back": ["box", "stop", "work", "convo", "open"]}
MOVE_NOTE = ("(From ai: Rohit moved this chat from his Mac to ai cloud (this box) because his Mac is about to go off; "
             "this is the same conversation. Your last step was stopped for the move. Carry on with the task he gave "
             "you where you left off, redoing the stopped step if it's still needed. The project's files came with it "
             "exactly as they were on the Mac, uncommitted changes included: treat them as work in progress, as you "
             "would have on the Mac, and don't commit them just because they moved. Commit and push only what you would "
             "have finished anyway, as the box rules say.)")
BACK_NOTE = ("(From ai: Rohit brought this chat back from ai cloud to his Mac; this is the same conversation. Your last "
             "step on ai cloud was stopped for the move. Carry on with the task he gave you where you left off, redoing "
             "the stopped step if it's still needed. The project's files came back exactly as they were on ai cloud, "
             "uncommitted changes included: treat them as work in progress and don't commit them just because they "
             "moved. Paths are the Mac's again; devices are reached from the Mac as usual.)")
SIDE_FILES = ("team-sessions.json", "team-picks.json", "helper-picks.json")  # a chat's entries in these go with it


def encoded(path: str) -> str:
    """Claude Code's folder name for a project under ~/.claude/projects."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def to_box(text: str, mac_root: str | None = None) -> str:
    """The Mac's project paths in a saved conversation, as the box's."""
    mac = mac_root or str(MAC_ROOT)
    return text.replace(mac + "/", BOX_ROOT + "/").replace(encoded(mac) + "-", encoded(BOX_ROOT) + "-")


def to_mac(text: str, mac_root: str | None = None) -> str:
    """The box's project paths, as the Mac's."""
    mac = mac_root or str(MAC_ROOT)
    return text.replace(BOX_ROOT + "/", mac + "/").replace(encoded(BOX_ROOT) + "-", encoded(mac) + "-")


def box_folder(folder: Path) -> str | None:
    """The project's folder on the box, for a project directly in ~/AndroidStudioProjects."""
    folder = Path(folder)
    return f"{BOX_ROOT}/{folder.name}" if folder.parent == MAC_ROOT else None


def git(folder: Path, *args, env: dict | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})


IDENT = {"GIT_AUTHOR_NAME": "ai", "GIT_AUTHOR_EMAIL": "ai@localhost", "GIT_COMMITTER_NAME": "ai",
         "GIT_COMMITTER_EMAIL": "ai@localhost"}
JUNK = re.compile(r"(^|/)(build|\.gradle|\.idea|node_modules|\.venv|__pycache__|\.cxx|\.kotlin|captures)/?$")


class Refused(Exception):
    """The move can't go on; what has changed so far (nothing, normally) is said with it."""


def files_tree(folder: Path) -> str:
    """The folder's files as git would commit them (new files too), without touching its index."""
    with tempfile.TemporaryDirectory() as d:
        env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
        if git(folder, "rev-parse", "-q", "--verify", "HEAD").returncode == 0 and \
                git(folder, "read-tree", "HEAD", env=env).returncode:
            return ""
        if git(folder, "add", "-A", env=env, timeout=300).returncode:
            return ""
        return git(folder, "write-tree", env=env).stdout.strip()


def snapshot(folder: Path, message: str = "ai: unfinished work moved to ai cloud") -> dict:
    """The project as it is, as one commit on top of HEAD, made with an index of its own: the folder, branch and index
    stay exactly as they are. {"branch", "head", "commit", "tree", "changed" (files), "ignored_skipped"}."""
    top = git(folder, "rev-parse", "--show-toplevel")
    if top.returncode or Path(top.stdout.strip()).resolve() != Path(folder).resolve():
        raise Refused(f"{Path(folder).name} isn't a git project of its own, so its work can't be sent.")
    branch = git(folder, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    if not branch:
        raise Refused(f"{Path(folder).name} isn't on a branch (a detached HEAD), so the other side wouldn't know where "
                      "to put it.")
    head = git(folder, "rev-parse", "-q", "--verify", "HEAD").stdout.strip()
    if not head:
        raise Refused(f"{Path(folder).name} has no commits yet.")
    tree = files_tree(folder)
    if not tree:
        raise Refused(f"Couldn't read {Path(folder).name}'s files.")
    with tempfile.TemporaryDirectory() as d:
        env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
        git(folder, "read-tree", tree, env=env)
        changed = [l for l in git(folder, "diff-index", "--cached", "--name-only", "HEAD", env=env).stdout.splitlines() if l]
    commit = git(folder, "commit-tree", tree, "-p", head, "-m", message, env=IDENT).stdout.strip()
    if not commit:
        raise Refused(f"Couldn't pack {Path(folder).name}'s unfinished work.")
    ignored = [l[3:] for l in git(folder, "status", "--porcelain", "--ignored=matching").stdout.splitlines()
               if l.startswith("!! ") and not JUNK.search(l[3:])]
    return {"branch": branch, "head": head, "commit": commit, "tree": tree, "changed": changed,
            "ignored_skipped": ignored[:20]}


def apply_work(folder: Path, bundle: dict, expect: dict | None = None) -> str | None:
    """Another side's branch, commit and unfinished work into this copy of the project; why not, or None when done.
    `expect` ({"head", "commit"}): the state this copy may be in with uncommitted work (the way back: the Mac exactly
    as the chat left it). Otherwise it must be clean, or already exactly the incoming state. Refused with nothing
    changed when this copy has work of its own (uncommitted, or commits the other side lacks)."""
    folder = Path(folder)
    if not (folder / ".git").exists():
        return f"There's no git copy of {folder.name} at {folder}."
    g = lambda *a: git(folder, *a)
    ref = f"refs/ai-move/{bundle['chat']}"
    here = g("rev-parse", "-q", "--verify", "HEAD").stdout.strip()
    target_tree = g("rev-parse", f"{bundle['commit']}^{{tree}}").stdout.strip()
    if not target_tree:
        return "The work didn't arrive (its commit is missing)."
    now = files_tree(folder)
    if here == bundle["head"] and now == target_tree:
        return None  # already exactly that (another chat of the project moved, or a move tried again)
    base = None
    if expect:
        if here != expect["head"] or now != g("rev-parse", f"{expect['commit']}^{{tree}}").stdout.strip():
            return "changed"
        base = expect["commit"]
    elif g("status", "--porcelain").stdout.strip():
        return (f"The copy of {folder.name} there has work of its own not committed; nothing was changed. Look at it "
                "there first.")
    if here and g("merge-base", "--is-ancestor", here, bundle["head"]).returncode:
        return (f"The copy of {folder.name} there has commits this side doesn't have; nothing was changed. Push them "
                "to GitHub and let the other side take them in first.")
    branch = bundle["branch"]
    has = g("rev-parse", "-q", "--verify", f"refs/heads/{branch}").stdout.strip()
    if has and has != here and g("merge-base", "--is-ancestor", has, bundle["head"]).returncode:
        return f"Branch {branch} there has commits this side doesn't have; nothing was changed."
    point = [("update-ref", f"refs/heads/{branch}", bundle["head"]), ("symbolic-ref", "HEAD", f"refs/heads/{branch}")]
    if base:  # the way back: its unfinished work tracked for a moment, so files the other side deleted go too
        steps = [("read-tree", "--reset", "-u", base), ("read-tree", "--reset", "-u", bundle["commit"]), *point]
    elif here:  # clean: onto the branch and commit, then the unfinished work laid over
        steps = [("checkout", "-q", "-f", "-B", branch, bundle["head"]), ("read-tree", "--reset", "-u", bundle["commit"])]
    else:  # a copy just made, with no commit yet
        steps = [("read-tree", "--reset", "-u", bundle["commit"]), *point]
    steps.append(("reset", "-q", bundle["head"]))  # the work uncommitted, as it was
    for args in steps:
        r = g(*args)
        if r.returncode:
            return f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:200]}"
    if g("rev-parse", "-q", "--verify", f"refs/remotes/origin/{branch}").returncode == 0:
        g("branch", "-q", "--set-upstream-to", f"origin/{branch}", branch)
    g("update-ref", "-d", ref)
    if files_tree(folder) != target_tree:
        return "The files didn't come out as sent (checked after); look at the project."
    return None


def side_entries(runs: Path, chat: str) -> dict:
    out = {}
    for name in SIDE_FILES:
        try:
            v = json.loads((runs / name).read_text()).get(chat)
        except (OSError, ValueError, AttributeError):
            v = None
        if v is not None:
            out[name] = v
    return out


def put_side_entries(runs: Path, chat: str, entries: dict) -> None:
    for name, v in (entries or {}).items():
        if name not in SIDE_FILES:
            continue
        f = runs / name
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            data = {}
        data[chat] = v
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(f)


def conversation_files(sessions: list[str], dest_folder: str, rewrite, codex_home: Path, codex_chats: Path,
                       required: str | None = None) -> list[dict]:
    """Saved conversations by id (Claude's, ChatGPT's mirror and Codex's own files), as files for the other side:
    {"path" (from the home folder), "data" (base64)}. A Claude conversation goes to `dest_folder`'s Claude folder."""
    home, out = Path.home(), []

    def add(path: Path, rel: str):
        data = path.read_bytes()
        if path.suffix in (".jsonl", ".json", ".txt", ".md"):
            data = rewrite(data.decode("utf-8", "replace")).encode()
        out.append({"path": rel, "data": base64.b64encode(data).decode()})

    claude_dir = ".claude/projects/" + encoded(dest_folder)
    for sid in [s for s in sessions if s]:
        found = False
        claude = next((home / ".claude" / "projects").glob(f"*/{sid}.jsonl"), None)
        if claude:
            found = True
            add(claude, f"{claude_dir}/{sid}.jsonl")
            side = claude.with_suffix("")  # its helpers' conversations and long tool outputs, when there are any
            if side.is_dir():
                for f in side.rglob("*"):
                    if f.is_file() and f.stat().st_size < 20_000_000:
                        add(f, f"{claude_dir}/{sid}/{f.relative_to(side)}")
        mirror = codex_chats / f"{sid}.jsonl"
        if mirror.exists():
            add(mirror, str(mirror.relative_to(home)))
        for f in (codex_home / "sessions").rglob(f"rollout-*{sid}.jsonl"):
            found = True
            add(f, str(f.relative_to(home)))
        if sid == required and not found:
            raise Refused("This chat's saved conversation can't be found, so it can't be carried on there.")
    return out


def write_files(files: list[dict], old: Path | None = None) -> None:
    """Conversation files from the other side, under the home folder (never outside it). A Codex rollout of the same
    conversation under another date is moved aside to `old`, so Codex finds this one."""
    home = Path.home().resolve()
    for f in files or []:
        dest = (home / f["path"]).resolve()
        if home not in dest.parents:
            continue
        m = re.search(r"rollout-.*?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$", dest.name)
        if m and old is not None:
            for other in dest.parents[3].rglob(f"rollout-*{m.group(1)}.jsonl") if len(dest.parents) > 3 else []:
                if other.resolve() != dest:
                    old.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(other), str(old / other.name))
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(base64.b64decode(f["data"]))
        tmp.replace(dest)


# ---------------------------------------------------------------- the Mac's side: talking to the box

def status_file(runs: Path, chat: str) -> Path:
    return runs / "moves" / f"{chat}.json"


def read_status(runs: Path, chat: str) -> dict | None:
    """How far a move has got. A move whose process has gone (the Mac slept or restarted) reads as cut off."""
    try:
        s = json.loads(status_file(runs, chat).read_text())
    except (OSError, ValueError):
        return None
    gone = (not _alive(s["pid"])) if s.get("pid") else time.time() - s.get("started", 0) > 60  # (never got going)
    if s.get("state") == "moving" and gone and time.time() - s.get("started", 0) > 5:
        s.update(state="cut", error="The move was cut off before ai cloud confirmed (the Mac slept, restarted or "
                                    "lost its connection).")
    return s


class Moving:
    """The progress file: each stage, where it is, and how it ended."""

    def __init__(self, runs: Path, chat: str, kind: str):
        self.path = status_file(runs, chat)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.s = {"chat": chat, "kind": kind, "started": time.time(), "stage": "", "done": [], "skipped": [],
                  "notes": [], "state": "moving", "pid": os.getpid()}
        self.save()

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s))
        tmp.replace(self.path)

    def stage(self, name: str):
        if self.s["stage"] and self.s["stage"] not in self.s["done"]:
            self.s["done"].append(self.s["stage"])
        self.s["stage"] = name
        self.save()

    def skip(self, name: str):
        self.s["skipped"].append(name)
        self.save()

    def note(self, text: str):
        self.s["notes"].append(text)
        self.save()

    def fail(self, msg: str):
        self.s.update(state="failed", error=msg, ended=time.time())
        self.save()

    def finish(self, **extra):
        if self.s["stage"] and self.s["stage"] not in self.s["done"]:
            self.s["done"].append(self.s["stage"])
        self.s.update(state="done", stage="", ended=time.time(), **extra)
        self.save()


def ssh_cmd(c: dict) -> list[str]:
    s = c.get("ssh") or {}
    if not s.get("host"):
        raise Refused("ai doesn't know how to reach ai cloud (the cloud setting has no ssh host).")
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15"]
    if s.get("key"):
        cmd += ["-i", os.path.expanduser(s["key"])]
    if s.get("known_hosts"):
        cmd += ["-o", "UserKnownHostsFile=" + os.path.expanduser(s["known_hosts"])]
    return cmd + [s["host"]]


def on_box(c: dict, command: str, stdin: str | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(ssh_cmd(c) + [command], input=stdin, capture_output=True, text=True, timeout=timeout)


def box_json(c: dict, command: str, stdin: str | None = None, timeout: float = 120) -> dict:
    """A cloudmove.py command on the box, its last line read as JSON."""
    r = on_box(c, f"cd ~/claude-agent && .venv/bin/python cloudmove.py {command}", stdin=stdin, timeout=timeout)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "msg": "ai cloud answered oddly: " + ((r.stderr or r.stdout).strip()[-300:] or "nothing")}


def scp_to(c: dict, local: Path, remote: str, timeout: float = 600) -> None:
    s = c["ssh"]
    cmd = ["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    if s.get("key"):
        cmd += ["-i", os.path.expanduser(s["key"])]
    if s.get("known_hosts"):
        cmd += ["-o", "UserKnownHostsFile=" + os.path.expanduser(s["known_hosts"])]
    r = subprocess.run(cmd + [str(local), f"{s['host']}:{remote}"], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise Refused(f"Couldn't send the chat to ai cloud: {(r.stderr or r.stdout).strip()[-200:]}")


def git_ssh(c: dict) -> dict:
    return {"GIT_SSH_COMMAND": " ".join(shlex.quote(a) for a in ssh_cmd(c)[:-1])}


def wait_for_box(c: dict, cloudbox, config: dict, m: Moving) -> None:
    st = cloudbox.status(config, fresh=True)
    if st.get("state") == "unknown":
        raise Refused(f"Couldn't ask AWS about ai cloud: {st.get('error') or 'no answer'}.")
    if st.get("state") != "running":
        if st.get("state") == "stopping":
            for _ in range(40):
                time.sleep(3)
                if cloudbox.status(config, fresh=True).get("state") == "stopped":
                    break
        if cloudbox.status(config, fresh=True).get("state") != "pending":
            cloudbox.act(config, "start")
        m.note("ai cloud was off: started it")
    for _ in range(60):  # running at AWS
        if cloudbox.status(config, fresh=True).get("state") == "running":
            break
        time.sleep(3)
    else:
        raise Refused("ai cloud didn't start within 3 minutes.")
    for _ in range(45):  # reachable over Tailscale, with ai's page up (after its boot-time sync)
        try:
            r = on_box(c, "systemctl is-active ai-server; systemctl is-active ai-sync", timeout=20)
            words = r.stdout.split()
            if r.returncode in (0, 3) and words[:1] == ["active"] and "activating" not in words:
                break
        except subprocess.TimeoutExpired:
            pass
        time.sleep(4)
    else:
        raise Refused("ai cloud is on but can't be reached over Tailscale (or its page didn't start).")
    upd = on_box(c, "cd ~/claude-agent && git pull -q --ff-only 2>&1; test -f cloudmove.py && grep -q fetch_back cloudmove.py",
                 timeout=60)
    if upd.returncode:
        raise Refused("ai cloud's copy of ai is too old for this and couldn't update itself from GitHub.")


def notify(ai, title: str, body: str, link: str | None = None) -> None:
    """His phone hears how a move ended (he may have walked off once it started); never in a test run."""
    if os.environ.get("AI_QUIET"):
        return
    try:
        import remote
        import urllib.request
        topic = remote.ntfy_topic(ai.CONFIG)
        if not topic or not ai.CONFIG.get("phone_remote"):
            return
        message = {"topic": topic, "title": title, "message": body, "priority": 4, "tags": ["cloud"]}
        if link:
            message["click"] = link
        req = urllib.request.Request((ai.CONFIG.get("ntfy_server") or "https://ntfy.sh").rstrip("/"),
                                     data=json.dumps(message).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as exc:
        print(f"phone notification failed: {exc}", file=sys.stderr)


def stop_here(ai, folder: Path, chat_id: str) -> bool:
    """Stop the chat's step on this side, if it's working; True if it was."""
    lane = ai.running_lane_of_chat(folder, chat_id)
    if lane is None:
        return False
    try:
        ai.stop(lane, his=False)  # moving, not his Stop (its wake-ups go anyway: the chat is on ai cloud now)
    except SystemExit:  # it ended by itself meanwhile
        pass
    for _ in range(60):
        if not ai.running(ai.read_job(lane)):
            return True
        time.sleep(1)
    raise Refused("Its current step didn't stop within a minute.")


def ensure_box_copy(c: dict, folder: Path, target: str, m: Moving) -> None:
    """A project the box has no copy of: cloned there from GitHub (only the newest work then travels from the Mac), or
    made empty when it has no GitHub copy. Its ignored local.properties gets the box's Android SDK."""
    q = shlex.quote(target)
    if on_box(c, f"test -d {q}/.git", timeout=30).returncode == 0:
        return
    url = git(folder, "remote", "get-url", "origin").stdout.strip()
    made = on_box(c, (f"git clone -q {shlex.quote(url)} {q}" if url else f"git init -q {q}") + " 2>&1", timeout=900)
    if made.returncode:
        raise Refused(f"ai cloud has no copy of {folder.name} and couldn't make one: {made.stdout.strip()[-200:]}")
    if (folder / "local.properties").exists():
        on_box(c, f"cd {q} && test -f local.properties || {{ s=$(grep -h '^sdk.dir=' ~/projects/*/local.properties "
                  f"2>/dev/null | head -1); [ -n \"$s\" ] && echo \"$s\" > local.properties; }}", timeout=30)
    m.note(f"ai cloud had no copy of {folder.name}: made one{' from GitHub' if url else ''}")


def send(chat_id: str) -> int:
    """Move a chat to ai cloud; progress in runs/moves/<chat>.json. 0 when it moved."""
    import ai
    import cloudbox
    import codex_agent
    from chats import CODEX_CHATS
    m = Moving(ai.RUNS, chat_id, "move")
    try:
        c = cloudbox.settings(ai.CONFIG)
        if not c:
            raise Refused("ai cloud isn't set up on this Mac.")
        record = ai.chats.load(ai.RUNS, chat_id)
        view = ai.find_view(chat_id)
        if not view or not record or view.get("kind") != "ai":
            raise Refused("Only ai's own chats can move (not Claude app chats).")
        if record.get("moved"):
            raise Refused("This chat is on ai cloud already.")
        if record.get("test"):  # a test run's chat: no notifications, here or on the box
            os.environ["AI_QUIET"] = "1"
        folder = Path(record["folder"])
        target = box_folder(folder)
        if not target:
            raise Refused(f"{folder} isn't a project in AndroidStudioProjects, so ai cloud can't have a copy of it.")
        m.stage("stop")
        was_running = stop_here(ai, folder, chat_id)
        if not was_running:
            m.skip("stop")
        record = ai.chats.load(ai.RUNS, chat_id) or record  # its conversation's id is saved as the step ends
        if not record.get("session"):
            if was_running:
                raise Refused("The stopped step left no saved conversation to carry on (it had barely started).")
            raise Refused("This chat has no saved conversation yet.")
        if [e for e in record.get("unmerged") or [] if isinstance(e, dict)]:
            raise Refused("Some of this chat's changes are still waiting in its separate copy (Changes waiting): sort "
                          "those out first, so they aren't left behind.")
        m.stage("work")
        pulled = ai.pull_first(folder)  # commits ai cloud pushed that the Mac hasn't taken in yet
        if pulled:
            m.note(pulled)
        others = [lane for lane in ai.lanes(folder) if ai.running(ai.read_job(lane))]
        if others:
            m.note(f"Another chat is working in {folder.name} on the Mac: its changes from now on stay on the Mac")
        snap = snapshot(folder)
        git(folder, "update-ref", f"refs/ai-move/{chat_id}", snap["commit"])  # kept for the way back
        m.s["work"] = {"branch": snap["branch"], "files": len(snap["changed"]), "ignored": snap["ignored_skipped"]}
        codex_home = Path(os.environ.get("AI_CODEX_HOME") or codex_agent.CODEX_HOME)
        sides = side_entries(ai.RUNS, chat_id)
        partners = list(((sides.get("team-sessions.json") or {}) or {}).values())
        convo = conversation_files([record["session"], *partners], target, to_box, codex_home, CODEX_CHATS,
                                   required=record["session"])
        m.stage("box")
        wait_for_box(c, cloudbox, ai.CONFIG, m)
        m.stage("send")
        ensure_box_copy(c, folder, target, m)
        push = git(folder, "push", "-q", "-f", f"{c['ssh']['host']}:{target}", f"{snap['commit']}:refs/ai-move/{chat_id}",
                   env=git_ssh(c), timeout=900)
        if push.returncode:
            raise Refused(f"Couldn't send the work to ai cloud: {(push.stderr or push.stdout).strip()[-300:]}")
        keep = {k: v for k, v in record.items() if k not in ("lane", "unmerged", "moved", "remind_at", "came_back")}
        bundle = {"chat": chat_id, "mac_root": str(MAC_ROOT), "folder": target,
                  "record": {**keep, "folder": target, "updated": time.time(), "archived": False,
                             "moved_from": {"at": time.time()}, "moved_back": None},
                  **{k: snap[k] for k in ("branch", "head", "commit")}, "files": convo, "sides": sides,
                  "carry_on": was_running, "test": bool(record.get("test")),
                  "opts": {"model": view.get("model") or ai.DEFAULTS["model"], "effort": view.get("effort"),
                           "budget": ai.DEFAULTS["budget"], "mode": ai.DEFAULTS["mode"]}}
        m.stage("open")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(bundle, f)
        remote = f".config/claude-agent/runs/moves/{chat_id}.in"
        try:
            on_box(c, "mkdir -p ~/.config/claude-agent/runs/moves && rm -f ~/" + remote + ".out", timeout=30)
            scp_to(c, Path(f.name), remote)
        finally:
            os.unlink(f.name)
        on_box(c, f"cd ~/claude-agent && setsid nohup .venv/bin/python cloudmove.py receive-file ~/{remote} "
                  ">/dev/null 2>&1 < /dev/null &", timeout=30)
        got = wait_box_result(c, remote)
        if not got.get("ok"):
            raise Refused(got.get("msg") or "ai cloud couldn't take the chat.")
        return finish_move(ai, c, m, chat_id, snap, bool(got.get("running")))
    except Refused as exc:
        m.fail(str(exc))
    except Exception as exc:  # anything else: said, never a silent stop
        m.fail(f"Something went wrong: {type(exc).__name__}: {str(exc)[:200]}")
    notify(ai, "☁ Didn't move to ai cloud", f"{m.s.get('error')} Don't close the Mac expecting it to carry on.")
    return 1


def wait_box_result(c: dict, remote: str, wait: float = 240) -> dict:
    t0 = time.time()
    while time.time() - t0 < wait:
        r = on_box(c, f"cat ~/{remote}.out 2>/dev/null", timeout=30)
        if r.stdout.strip():
            try:
                return json.loads(r.stdout.strip().splitlines()[-1])
            except ValueError:
                pass
        time.sleep(2)
    return {"ok": False, "msg": "ai cloud didn't confirm within 4 minutes."}


def finish_move(ai, c: dict, m: Moving, chat_id: str, snap: dict, running: bool) -> int:
    url = (c.get("page") or "").rstrip("/") + f"/c/{chat_id}"
    ai.chats.update(ai.RUNS, chat_id, moved={"at": time.time(), "url": url, "running": running,
                                              **{k: snap[k] for k in ("branch", "head", "commit", "tree")}},
                    came_back=None)
    ai._views_changed()
    m.finish(url=url, running=running)
    name = ai.job_name(ai.find_view(chat_id) or {"title": chat_id})
    notify(ai, "☁ Safe to close your Mac", f"“{name}” is on ai cloud now" + (": it's carrying on there." if running
                                                                             else "."), url)
    return 0


def check(chat_id: str) -> int:
    """After a move was cut off: did ai cloud take the chat? If so, the Mac marks it moved as the move would have."""
    import ai
    import cloudbox
    m = Moving(ai.RUNS, chat_id, "move")
    m.s.update(done=["work"], skipped=["stop", "send"], checking=True)  # only what a check itself does is shown
    try:
        c = cloudbox.settings(ai.CONFIG)
        record = ai.chats.load(ai.RUNS, chat_id) or {}
        ref = git(Path(record.get("folder") or "."), "rev-parse", "-q", "--verify", f"refs/ai-move/{chat_id}").stdout.strip()
        if not c or not ref:
            raise Refused("The move hadn't got as far as ai cloud: move it again.")
        m.stage("box")
        wait_for_box(c, cloudbox, ai.CONFIG, m)
        m.stage("open")
        got = wait_box_result(c, f".config/claude-agent/runs/moves/{chat_id}.in", wait=20)
        if not got.get("ok"):
            raise Refused("ai cloud didn't take the chat" + (f": {got['msg']}" if got.get("msg") and "4 minutes" not in got["msg"]
                                                             else "") + ". It's still on the Mac: move it again.")
        folder = Path(record["folder"])
        snap = {"commit": ref, "head": git(folder, "rev-parse", f"{ref}^").stdout.strip(), "branch": git(folder, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip(),
                "tree": git(folder, "rev-parse", f"{ref}^{{tree}}").stdout.strip()}
        return finish_move(ai, c, m, chat_id, snap, bool(got.get("running")))
    except Refused as exc:
        m.fail(str(exc))
    except Exception as exc:
        m.fail(f"Something went wrong: {type(exc).__name__}: {str(exc)[:200]}")
    return 1


def fetch_back(chat_id: str) -> int:
    """Bring a moved chat back from ai cloud to the Mac; progress in runs/moves/<chat>.json. 0 when it's back."""
    import ai
    import cloudbox
    m = Moving(ai.RUNS, chat_id, "back")
    try:
        c = cloudbox.settings(ai.CONFIG)
        record = ai.chats.load(ai.RUNS, chat_id) or {}
        moved = record.get("moved")
        if not c or not moved:
            raise Refused("This chat isn't on ai cloud.")
        if record.get("test"):
            os.environ["AI_QUIET"] = "1"
        folder = Path(record["folder"])
        expect = {"head": moved.get("head"), "commit": moved.get("commit")}
        if not expect["head"] or not expect["commit"]:
            raise Refused("This chat moved before ai could bring chats back; open it on ai cloud instead.")
        if not folder.is_dir():
            raise Refused(f"{folder} isn't on the Mac any more.")
        if git(folder, "rev-parse", "HEAD").stdout.strip() != expect["head"] or files_tree(folder) != moved.get("tree"):
            raise Refused(changed_note(folder, expect))
        m.stage("box")
        wait_for_box(c, cloudbox, ai.CONFIG, m)
        m.stage("stop")
        given = box_json(c, f"give {shlex.quote(chat_id)} {shlex.quote(str(MAC_ROOT))}", timeout=180)
        if not given.get("ok"):
            raise Refused(given.get("msg") or "ai cloud couldn't hand the chat over.")
        if not given.get("was_running"):
            m.skip("stop")
        m.stage("work")
        target = box_folder(folder)
        fetched = git(folder, "fetch", "-q", f"{c['ssh']['host']}:{target}", f"refs/ai-back/{chat_id}",
                      env=git_ssh(c), timeout=900)
        if fetched.returncode:
            raise Refused(f"Couldn't fetch the work from ai cloud: {(fetched.stderr or fetched.stdout).strip()[-300:]}")
        r = subprocess.run(ssh_cmd(c)[:-1] + [c["ssh"]["host"], f"cat ~/{given['bundle']}"], capture_output=True,
                           timeout=600)
        try:
            bundle = json.loads(r.stdout)
        except ValueError:
            raise Refused("The conversation didn't arrive from ai cloud.")
        why = apply_work(folder, {"chat": chat_id, **{k: given[k] for k in ("branch", "head", "commit")}}, expect=expect)
        if why == "changed":
            raise Refused(changed_note(folder, expect))
        if why:
            raise Refused(f"{why} (the chat is still on ai cloud, stopped: carry it on there or try again)")
        m.stage("convo")
        old = ai.RUNS / "moves" / "old"
        write_files(bundle.get("files") or [], old)
        put_side_entries(ai.RUNS, chat_id, bundle.get("sides") or {})
        box_rec = bundle.get("record") or {}
        carried = {k: v for k, v in box_rec.items() if k not in ("id", "folder", "lane", "moved_from", "moved_back",
                                                                  "archived", "unmerged", "moved", "test")}
        ai.chats.update(ai.RUNS, chat_id, **carried, moved=None, came_back={"at": time.time()})
        for sid in [box_rec.get("session"), *((bundle.get("sides") or {}).get("team-sessions.json") or {}).values()]:
            ai.chats.forget_session_path(sid or "")
        git(folder, "update-ref", "-d", f"refs/ai-move/{chat_id}")
        m.stage("open")
        settled = box_json(c, f"settle-back {shlex.quote(chat_id)} {shlex.quote(given['tree'])}", timeout=120)
        if not settled.get("ok"):
            m.note(f"ai cloud's copy wasn't tidied: {settled.get('msg')}")
        running = False
        if given.get("was_running"):
            opts = {"model": given.get("model") or ai.DEFAULTS["model"], "effort": given.get("effort"),
                    "budget": ai.DEFAULTS["budget"], "mode": ai.DEFAULTS["mode"]}
            if opts["model"] not in ai.models():
                opts["model"] = ai.DEFAULTS["model"]
            ai.start(folder, BACK_NOTE, True, opts, False, chat=chat_id)
            running = True
        ai._views_changed()
        m.finish(running=running, files=len(given.get("changed") or []))
        notify(ai, "↩ Back on your Mac", f"“{ai.job_name(ai.find_view(chat_id) or {'title': chat_id})}” is back from ai cloud"
               + (": it's carrying on." if running else "."))
        return 0
    except Refused as exc:
        m.fail(str(exc))
    except Exception as exc:
        m.fail(f"Something went wrong: {type(exc).__name__}: {str(exc)[:200]}")
    notify(ai, "↩ Didn't come back from ai cloud", str(m.s.get("error")))
    return 1


def changed_note(folder: Path, expect: dict) -> str:
    """Why the Mac's copy can't take the chat back: what changed on the Mac since it left."""
    head = git(folder, "rev-parse", "HEAD").stdout.strip()
    with tempfile.TemporaryDirectory() as d:
        env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
        git(folder, "read-tree", "HEAD", env=env)
        git(folder, "add", "-A", env=env, timeout=300)
        files = [l for l in git(folder, "diff-index", "--cached", "--name-only", expect["commit"], env=env).stdout.splitlines() if l]
    what = (f"new commits ({head[:7]})" if head != expect["head"] else "") + \
           ((", " if head != expect["head"] else "") + "files changed: " + ", ".join(files[:5]) + (" …" if len(files) > 5 else "")
            if files else "")
    return (f"{folder.name} on the Mac has changed since the chat moved ({what or 'its state differs'}), so bringing "
            "it back would overwrite that. Nothing was changed on either side; the chat is still on ai cloud.")


def start_job(runs: Path, chat_id: str, action: str) -> bool:
    """From the page: send / fetch_back / check in a process of its own (it outlives a server restart). False if one
    is already going."""
    st = read_status(runs, chat_id)
    if st and st.get("state") == "moving":
        return False
    status_file(runs, chat_id).parent.mkdir(parents=True, exist_ok=True)
    status_file(runs, chat_id).write_text(json.dumps({"chat": chat_id, "kind": "back" if action == "fetch_back" else "move",
                                                      "state": "moving", "stage": "", "done": [], "skipped": [],
                                                      "notes": [], "started": time.time()}))
    # through a shell that exits at once: the move's parent is then the system, which reaps it, so a move that dies is
    # seen as gone (as a child of the server it stayed a zombie and read as still moving; real run 2026-11-15)
    cmd = " ".join(shlex.quote(a) for a in (sys.executable, str(Path(__file__).resolve()), action, chat_id))
    err = shlex.quote(str(runs / "moves" / f"{chat_id}.err"))
    subprocess.Popen(["/bin/sh", "-c", f"{cmd} </dev/null >/dev/null 2>{err} &"], cwd=str(Path(__file__).parent),
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL).wait()
    return True


def _alive(pid) -> bool:
    """A move's process still there (not a zombie, not another process that got its number after a restart)."""
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    r = subprocess.run(["ps", "-o", "stat=,command=", "-p", str(int(pid))], capture_output=True, text=True)
    out = r.stdout.strip()
    return bool(out) and not out.startswith("Z") and "cloudmove" in out


# ---------------------------------------------------------------- the box's side

def receive(bundle: dict) -> dict:
    folder = Path(bundle["folder"])
    why = apply_work(folder, bundle)
    if why:
        return {"ok": False, "msg": why.replace("The copy of", "ai cloud's copy of").replace(" there ", " ")
                .replace("this side", "your Mac").replace("Look at it there first", "Look at it on ai cloud first")}
    write_files(bundle.get("files") or [], Path.home() / ".config/claude-agent/runs/moves/old")
    if bundle.get("test"):
        os.environ["AI_QUIET"] = "1"
    import ai
    import chats
    rec = bundle["record"]
    chats.save(ai.RUNS, rec)
    put_side_entries(ai.RUNS, bundle["chat"], bundle.get("sides") or {})
    for sid in [rec.get("session"), *((bundle.get("sides") or {}).get("team-sessions.json") or {}).values()]:
        chats.forget_session_path(sid or "")
    running = False
    if bundle.get("carry_on"):
        opts = dict(bundle["opts"])
        if opts.get("model") not in ai.models():
            opts["model"] = ai.DEFAULTS["model"]
        ai.start(folder, MOVE_NOTE, True, opts, False, chat=bundle["chat"])
        running = True
    return {"ok": True, "running": running}


def give(chat_id: str, mac_root: str) -> dict:
    """The way back, on the box: stop the chat's step, pack the box's copy and the conversation for the Mac."""
    import ai
    import chats
    import codex_agent
    from chats import CODEX_CHATS
    rec = chats.load(ai.RUNS, chat_id)
    if not rec:
        return {"ok": False, "msg": "ai cloud doesn't have this chat (it may have been moved again, or deleted there)."}
    if rec.get("moved_back"):
        return {"ok": False, "msg": "This chat went back to the Mac already."}
    folder = Path(rec["folder"])
    view = ai.find_view(chat_id) or {}
    try:
        was_running = stop_here(ai, folder, chat_id)
    except Refused as exc:
        return {"ok": False, "msg": str(exc)}
    rec = chats.load(ai.RUNS, chat_id) or rec
    try:
        snap = snapshot(folder, "ai: unfinished work brought back from ai cloud")
    except Refused as exc:
        return {"ok": False, "msg": str(exc)}
    git(folder, "update-ref", f"refs/ai-back/{chat_id}", snap["commit"])
    sides = side_entries(ai.RUNS, chat_id)
    partners = list((sides.get("team-sessions.json") or {}).values())
    mac_folder = f"{mac_root}/{folder.name}"
    files = conversation_files([rec.get("session"), *partners], mac_folder, lambda t: to_mac(t, mac_root),
                               codex_agent.CODEX_HOME, CODEX_CHATS)
    out = ai.RUNS / "moves" / f"{chat_id}.back.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"files": files, "sides": sides, "record": rec}))
    return {"ok": True, "was_running": was_running, "bundle": str(out.relative_to(Path.home())),
            "model": view.get("model"), "effort": view.get("effort"),
            **{k: snap[k] for k in ("branch", "head", "commit", "tree", "changed")}}


def settle_back(chat_id: str, tree: str) -> dict:
    """The Mac has the chat back: the box's copy goes back to its last commit (its unfinished work kept in a ref, and
    only if nothing changed since it was packed); the cloud chat is marked as gone back and archived."""
    import ai
    import chats
    rec = chats.load(ai.RUNS, chat_id) or {}
    msg = ""
    folder = Path(rec.get("folder") or "")
    if rec and (folder / ".git").exists():
        packed = git(folder, "rev-parse", "-q", "--verify", f"refs/ai-back/{chat_id}").stdout.strip()
        if packed and files_tree(folder) == tree:
            git(folder, "update-ref", f"refs/ai-back-kept/{chat_id}", packed)
            git(folder, "reset", "-q", "--hard", "HEAD")
            git(folder, "clean", "-q", "-fd")
        else:
            msg = "its files changed after they were packed, so they were left as they are"
        git(folder, "update-ref", "-d", f"refs/ai-back/{chat_id}")
    if rec:
        chats.update(ai.RUNS, chat_id, moved_back={"at": time.time()}, archived=True)
        ai._views_changed()
    (ai.RUNS / "moves" / f"{chat_id}.back.json").unlink(missing_ok=True)
    return {"ok": not msg, "msg": msg}


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd in ("send", "fetch_back", "check") and len(argv) == 3:
        return {"send": send, "fetch_back": fetch_back, "check": check}[cmd](argv[2])
    try:
        if cmd == "receive-file" and len(argv) == 3:  # detached on the box: the answer goes to <file>.out
            src = Path(argv[2])
            try:
                out = receive(json.loads(src.read_text()))
            except SystemExit as exc:  # ai.start refusing (a lane busy, a sign-in)
                out = {"ok": False, "msg": f"ai cloud couldn't start the chat: {exc}"}
            except Exception as exc:
                out = {"ok": False, "msg": f"ai cloud: {type(exc).__name__}: {str(exc)[:200]}"}
            tmp = Path(str(src) + ".out.tmp")
            tmp.write_text(json.dumps(out))
            tmp.replace(Path(str(src) + ".out"))
            src.unlink(missing_ok=True)
            return 0
        if cmd == "give" and len(argv) == 4:
            out = give(argv[2], argv[3])
        elif cmd == "settle-back" and len(argv) == 4:
            out = settle_back(argv[2], argv[3])
        else:
            print("usage: cloudmove.py send|fetch_back|check <chat> (Mac) · receive-file <file> | give <chat> <mac root> "
                  "| settle-back <chat> <tree> (box)", file=sys.stderr)
            return 2
    except Exception as exc:
        out = {"ok": False, "msg": f"ai cloud: {type(exc).__name__}: {str(exc)[:200]}"}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
