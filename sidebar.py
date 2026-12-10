"""The jobs list as its own Ghostty split, beside a normal `ai` window (Ctrl+B in the window).

Both panes are real terminals, so the window keeps everything native: screenshots, drag-select,
copy and paste, Cmd+F, scrollback. The two talk through two small files in runs/:

  pair-<pid>.main.json   written by the window: which job it shows, and "close" to shut the list
  pair-<pid>.side.json   written by the list: which job to switch to (with a counter)

<pid> is the window's process. The list closes itself when the window's process ends."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

WIDTH = 34  # columns the list asks for


def files(runs: Path, pid: int) -> tuple[Path, Path]:
    return runs / f"pair-{pid}.main.json", runs / f"pair-{pid}.side.json"


def read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)  # never half-written


def heartbeat(runs: Path, pid: int) -> Path:
    return runs / f"pair-{pid}.alive"


def list_alive(runs: Path, pid: int) -> bool:
    """Is the jobs list beside window <pid> open? (It touches its heartbeat file twice a second.)"""
    try:
        return time.time() - heartbeat(runs, pid).stat().st_mtime < 3
    except OSError:
        return False


def cleanup(runs: Path) -> None:
    """Remove pairing files left by windows that have closed."""
    for f in runs.glob("pair-*.*"):
        try:
            pid = int(f.name.split("-")[1].split(".")[0])
        except (IndexError, ValueError):
            continue
        if not alive(pid):
            f.unlink(missing_ok=True)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:  # it exists (a sandbox can't signal it)
        return True
    except OSError:
        return False


def osa(script: str, timeout: float = 10) -> tuple[bool, str]:
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout.strip() or r.stderr.strip())
    except Exception as exc:
        return False, str(exc)


def quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


FINDING = threading.Event()  # set while open_split looks for its pane by title: the window holds its own title back


def find_own_terminal(set_title, known_id: str | None = None) -> str | None:
    """This window's Ghostty terminal id. Ghostty's scripting knows a terminal only by id, title and folder, so the
    tab is given a unique title for a moment and looked up by it (up to three tries; the window doesn't touch its
    title meanwhile). A pane found before is checked by its id first."""
    if known_id:
        ok, out = osa(f'tell application "Ghostty" to return id of (first terminal whose id is {quote(known_id)})')
        if ok and out == known_id:
            return known_id
    FINDING.set()
    try:
        for attempt in range(3):
            mark = f"ai-find-{os.getpid()}-{int(time.time() * 1000)}"
            try:  # straight to the terminal: a window's own output is buffered and would arrive too late
                with open("/dev/tty", "w") as tty:
                    tty.write(f"\x1b]2;{mark}\x07")
            except OSError:
                set_title(mark)
            time.sleep(0.25 * (attempt + 1))  # let Ghostty take the title
            ok, out = osa(f'''
tell application "Ghostty"
  repeat with t in terminals
    if name of t is {quote(mark)} then return (id of t)
  end repeat
  return "not found"
end tell''')
            if ok and out and out != "not found":
                return out
        return None
    finally:
        FINDING.clear()


def open_split(runs: Path, command: list[str], set_title, known_id: str | None = None) -> tuple[bool, str]:
    """Split this window's Ghostty terminal and run the list in the new left pane, sized and with the cursor kept in
    the window, in one step."""
    if os.environ.get("TERM_PROGRAM", "").lower() != "ghostty":
        return False, "The chats list opens as a Ghostty split, so it needs Ghostty."
    found_id = find_own_terminal(set_title, known_id)
    if not found_id:
        return False, ("Ghostty didn't open the split: this window's pane wasn't found"
                       " (if macOS asked to let Ghostty control Ghostty, allow it and press Ctrl+B again)")
    import shlex
    cmd = shlex.join(command)
    # Narrow the new pane to WIDTH columns in the same step: a split starts at half the window, and Ghostty's resize
    # step is in points (half a pixel on a Retina screen). The list measures itself after and corrects any rest.
    cols, px = cell_width()
    narrow = int(max(0, cols / 2 - WIDTH) * (px / 2 if px else 4.0))
    home = os.environ.get("HOME", "")
    script = f'''
tell application "Ghostty"
  set found to (first terminal whose id is {quote(found_id)})
  set cfg to new surface configuration
  set command of cfg to {quote(cmd)}
  set wait after command of cfg to false
  set environment variables of cfg to {{{quote("HOME=" + home)}, {quote("TERM_PROGRAM=ghostty")}}}
  set side to split found direction left with configuration cfg
  if {narrow} > 0 then perform action "resize_split:left,{narrow}" on side
  focus found
  return (id of side) & "|" & {quote(found_id)}
end tell'''
    ok, out = osa(script)
    if not ok or "|" not in out:
        return False, "Ghostty didn't open the split" + (f": {out}" if out else "")
    return True, out  # "<list pane id>|<window pane id>"


def focus(terminal_id: str) -> None:
    osa(f'tell application "Ghostty" to focus (first terminal whose id is {quote(terminal_id)})')


def resize(terminal_id: str) -> int:
    """Bring this pane (the new left split) to WIDTH columns. A split starts at half the window, and Ghostty's
    resize step is in points, not columns, so: resize, measure, correct (up to four times). Returns the width."""
    cols, px = cell_width()
    unit = (px / 2) if px else 4.0  # points per column on a Retina screen, corrected below from what happens
    for _ in range(4):
        cols, _px = cell_width()
        off = cols - WIDTH
        if abs(off) <= 1:
            break
        amount = max(1, int(abs(off) * unit))
        direction = "left" if off > 0 else "right"
        osa(f'''
tell application "Ghostty"
  repeat with t in terminals
    if id of t is {quote(terminal_id)} then perform action "resize_split:{direction},{amount}" on t
  end repeat
end tell''')
        time.sleep(0.35)
        after, _px = cell_width()
        moved = abs(cols - after)
        if moved:
            unit = amount / moved  # what one column really costs
    return cell_width()[0]


def cell_width() -> tuple[int, float]:
    """(columns, pixels per column) of this terminal, from the kernel's window size."""
    import fcntl
    import struct
    import termios
    try:
        rows, cols, xpix, ypix = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
        return cols, (xpix / cols if cols and xpix else 0.0)
    except OSError:
        return 0, 0.0


def run(ai, window_pid: int) -> None:
    """The list itself: ai _sidebar <window pid> <runs folder>. "＋ new" (or n) picks a project and starts a fresh
    conversation in the window."""
    from prompt_toolkit import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.mouse_events import MouseEventType

    main_file, side_file = files(ai.RUNS, window_pid)
    state = {"sel": 0, "key": None, "order": [], "rows": [], "seq": read(side_file).get("seq", 0), "first": True, "sized": False,
             "born": time.time(), "mode": None, "filter": "", "psel": 0, "title": ""}

    def window_terminal() -> str | None:
        return read(main_file).get("window_terminal")

    def size_once():  # the window writes our terminal id just after the split; narrow us once we have it
        if state["sized"] or time.time() - state["born"] > 6:
            return
        me = read(main_file).get("side_terminal")
        if me:
            state["sized"] = True
            import threading
            back = window_terminal()

            def size_then_hand_back():
                state["width"] = resize(me)
                if back:  # Ghostty moves the cursor into this pane (and resizing keeps it here): give it back
                    focus(back)
                state["handed_back"] = back or "no window id"
            threading.Thread(target=size_then_hand_back, daemon=True).start()

    def current() -> str | None:
        return read(main_file).get("current")

    def current_chat() -> str | None:
        return read(main_file).get("current_chat")

    def choose(folder: str, chat: str | None = None, new: bool = False):
        """Ask the window to show this chat (new: a fresh conversation in that project), then hand it the cursor."""
        state["seq"] += 1
        write(side_file, {"open": folder, "chat": chat, "new": new, "seq": state["seq"], "at": time.time()})
        back = window_terminal()
        if back:
            import threading
            threading.Thread(target=focus, args=(back,), daemon=True).start()

    def project_matches() -> list:
        words = state["filter"].lower().split()
        jobs = {j["folder"]: j for j in ai.all_jobs()}
        found = [p for p in ai.projects() if all(w in p.name.lower() for w in words)]
        # projects you've used first (newest first), then the rest by name
        when = lambda p: (jobs.get(str(p)) or {}).get("ended") or (jobs.get(str(p)) or {}).get("started") or 0
        return sorted(found, key=lambda p: (-when(p), p.name.lower()))

    def keep_title():  # the tab shows the focused pane's title: show the window's chat, not "chats"
        here, chat = current(), current_chat()
        view = ai.find_view(chat) if chat else None
        name = (view.get("title") or view.get("topic")) if view else None
        title = f"ai · {ai.one_line(name or Path(here).name, 40)}" if here else "ai"
        if title != state["title"]:
            state["title"] = title
            app.output.write_raw(f"\x1b]2;{title}\x07")

    def pick_lines(width: int) -> list:
        out = [("bold", " new chat in…\n"), ("ansicyan bold", f" › {state['filter']}"), ("reverse", " "), ("", "\n\n")]
        state["rows"] = []
        found = project_matches()
        state["psel"] = max(0, min(state["psel"], len(found) - 1)) if found else 0
        row = 3
        rows_room = max(3, app.output.get_size().rows - 7)
        top = max(0, state["psel"] - rows_room + 1)
        for i, p in enumerate(found[top:top + rows_room], start=top):
            sel = i == state["psel"]
            out.append(("reverse" if sel else "", f" {ai.one_line(p.name, width - 2):<{width - 1}}\n"))
            state["rows"].append((row, "project", str(p)))
            row += 1
        if not found:
            out.append(("ansibrightblack", " no project matches\n"))
        out.append(("ansibrightblack", "\n type to filter · Enter start\n Esc back\n"))
        return out

    def lines():
        if state.get("leaving"):
            return []
        if not alive(window_pid) or read(main_file).get("close"):
            state["leaving"] = True
            app.exit()
            return []
        if ai.code_changed():  # ai was updated: start this list again on the new code, in the same pane
            state["leaving"] = state["reload"] = True
            app.exit()
            return []
        size_once()
        keep_title()
        heartbeat(ai.RUNS, window_pid).write_text(json.dumps({"columns": app.output.get_size().columns,
                                                              "handed_back": state.get("handed_back"),
                                                              "mode": state["mode"]}))
        width = max(16, app.output.get_size().columns)
        if state["mode"] == "pick":
            return pick_lines(width)
        groups = ai.arranged_chats()
        views = [v for _, vs in groups for v in vs]
        here, here_chat = current(), current_chat()
        keys_now = [v["chat"] for v in views]
        if state["first"] and here:  # start on the chat the window shows
            state["key"] = here_chat if here_chat in keys_now else next(
                (v["chat"] for v in views if v["folder"] == here and v.get("live")), None)
            state["first"] = False
        if state.get("key") in keys_now:  # the selection follows its chat when it changes group
            state["sel"] = keys_now.index(state["key"])
        state["sel"] = max(0, min(state["sel"], len(views) - 1)) if views else 0
        state["key"] = keys_now[state["sel"]] if views else None
        out, state["rows"] = [], []
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        spin = frames[int(time.time() * 4) % len(frames)]
        need = sum(1 for v in views if v["_group"] == "Needs you")
        busy = sum(1 for v in views if v["_state"] == "running")
        # the header: what's going on at a glance, kept at the top however far the list is scrolled
        out.append(("bold", " chats"))
        if busy:
            out.append(("ansicyan bold", f"  {spin} {busy} running"))
        if need:
            out.append(("ansimagenta bold", f"  ● {need} need{'s' if need == 1 else ''} you"))
        out.append(("", "\n"))
        out.append(("ansigreen bold", f" ＋ new chat{'':<{max(0, width - 12)}}\n"))
        state["rows"].append((1, "new", None))
        out.append(("ansicyan", " " + "━" * max(4, width - 2) + "\n"))  # a firm line under the header, unlike the dotted ones between chats
        body = []  # (lines, chat id or None, selected)
        for group, vs in groups:
            body.append(([(ai.GROUP_STYLE[group], f"\n {group.upper()}"),
                          ("ansibrightblack", f"  {len(vs)}\n")], None, False))
            for i, v in enumerate(vs):
                if i:
                    body.append(([("ansibrightblack", " " + "┈" * max(4, width - 2) + "\n")], None, False))
                sel = v["chat"] == state["key"]
                is_here = v["chat"] == here_chat or (not here_chat and v.get("live") and v["folder"] == here)
                body.append((ai.chat_block(v, width, sel, is_here, spin), v["chat"], sel))
        if not views:
            body.append(([("ansibrightblack", "\n no chats yet\n")], None, False))
        # keep the chosen chat in view: drop blocks from the top until it fits
        rows_room = max(6, app.output.get_size().rows - 3 - 3)
        height = lambda lines: sum(t.count("\n") for _, t in lines)
        first = 0
        idx = next((i for i, (_, _, s_) in enumerate(body) if s_), 0)
        while first < idx and sum(height(l) for l, _, _ in body[first:idx + 1]) > rows_room:
            first += 1
        if state.get("scroll_first") is not None:  # scrolled with the wheel: show from there instead
            last_first = len(body) - 1
            while last_first > 0 and sum(height(l) for l, _, _ in body[last_first - 1:]) <= rows_room:
                last_first -= 1  # no scrolling past the point where the end of the list is on screen
            state["scroll_first"] = first = max(0, min(state["scroll_first"], last_first))
        state["dividers"] = {i for i, (lines_, chat_, _) in enumerate(body)
                             if chat_ is None and any("┈" in t for _, t in lines_)}
        state["first"] = first
        row = 3
        state["order"] = [c for _, c, _ in body if c]
        for lines_, chat, _ in body[first:]:
            n = height(lines_)
            if chat:
                for k in range(n):
                    state["rows"].append((row + k, "chat", chat))
            out.extend(lines_)
            row += n
        out.append(("ansibrightblack", "\n click or ↑↓ Enter: open it\n wheel scrolls · Ctrl+B in the window closes\n"))
        return out

    def start_pick():
        state.update(mode="pick", filter="", psel=0)

    control = FormattedTextControl(lines)

    def on_mouse(event):
        if event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            d = -1 if event.event_type == MouseEventType.SCROLL_UP else 1
            if state["mode"] == "pick":
                state["psel"] = max(0, state["psel"] + d)
            else:  # the view moves by one chat (two blocks: a chat and its divider) a notch; the selection stays
                target = (state.get("first") or 0) + 2 * d
                if target in state.get("dividers", ()):
                    target += d  # never start the view on a divider line
                state["scroll_first"] = max(0, target)
            app.invalidate()
            return None
        if event.event_type != MouseEventType.MOUSE_UP:
            return NotImplemented
        y = event.position.y
        for r, kind, value in state["rows"]:
            if r == y:
                if kind == "new":
                    start_pick()
                elif kind == "chat":
                    state["key"] = value
                    open_chat(value)
                elif kind == "project":
                    state["mode"] = None
                    choose(value, new=True)
                return None
        return NotImplemented

    control.mouse_handler = on_mouse
    keys = KeyBindings()
    from prompt_toolkit.filters import Condition
    listing = Condition(lambda: state["mode"] is None)
    picking = Condition(lambda: state["mode"] == "pick")

    def open_chat(chat_id: str):
        view = ai.find_view(chat_id)
        if view:
            choose(view["folder"], chat_id)

    def step(d: int):
        order = state.get("order") or []
        if order:
            at = order.index(state["key"]) if state.get("key") in order else 0
            state["key"] = order[max(0, min(len(order) - 1, at + d))]

    # Only arrows, Enter and clicks act here: with the pane under the mouse active (focus-follows-mouse), typing
    # meant for the window can land in this list, and a stray letter must change nothing.
    @keys.add("up", filter=listing)
    def _(event):
        state["scroll_first"] = None  # back to following the selection
        step(-1)

    @keys.add("down", filter=listing)
    def _(event):
        state["scroll_first"] = None
        step(1)

    @keys.add("enter", filter=listing)
    def _(event):
        if state.get("key"):
            open_chat(state["key"])

    @keys.add("up", filter=picking)
    def _(event):
        state["psel"] = max(0, state["psel"] - 1)

    @keys.add("down", filter=picking)
    def _(event):
        state["psel"] += 1

    @keys.add("enter", filter=picking)
    def _(event):
        found = project_matches()
        if found:
            state["mode"] = None
            choose(str(found[min(state["psel"], len(found) - 1)]), new=True)

    @keys.add("escape", filter=picking, eager=True)
    def _(event):
        state["mode"] = None

    @keys.add("backspace", filter=picking)
    def _(event):
        state["filter"] = state["filter"][:-1]
        state["psel"] = 0

    from prompt_toolkit.keys import Keys

    @keys.add(Keys.BracketedPaste, filter=picking)
    def _(event):  # a pasted name works too
        state["filter"] += "".join(ch for ch in event.data if ch.isprintable())
        state["psel"] = 0

    @keys.add("<any>", filter=picking)
    def _(event):
        ch = event.data
        if ch and ch.isprintable() and len(ch) == 1:
            state["filter"] += ch
            state["psel"] = 0

    app = Application(layout=Layout(HSplit([Window(control, wrap_lines=False)])), key_bindings=keys,
                      full_screen=True, mouse_support=True, refresh_interval=0.5)
    try:
        app.run()
    finally:
        if state.get("reload"):
            os.execv(sys.executable, [sys.executable, "-I", str(Path(ai.__file__).resolve()), "_sidebar",
                                      str(window_pid), str(ai.RUNS)])
        side_file.unlink(missing_ok=True)
        heartbeat(ai.RUNS, window_pid).unlink(missing_ok=True)
        me = read(main_file).get("side_terminal")
        if me:  # Ghostty keeps a pane on screen after its program ends: close ours, so the window takes the room back
            osa(f'tell application "Ghostty" to close (first terminal whose id is {quote(me)})')
