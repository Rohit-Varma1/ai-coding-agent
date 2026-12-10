"""ai theme: pick a Ghostty theme without editing its config. Moving through the list previews each
theme live in this terminal (colour escape codes); Enter saves it to Ghostty's config and reloads every
Ghostty window (Ghostty's own AppleScript "perform action reload_config"); Esc puts your colours back."""

import json
import os
import re
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

CONFIG = Path.home() / ".config" / "ghostty" / "config"
MINE = Path.home() / ".config" / "ghostty" / "themes"
BUILT_IN = Path("/Applications/Ghostty.app/Contents/Resources/ghostty/themes")
FAVOURITES = Path.home() / ".config" / "claude-agent" / "theme-favourites.json"  # shared by the window, phone and terminal


_FAV_LOCK = threading.Lock()  # the web server answers on several threads; the file lock covers other processes


def _saved_favourites() -> list[str]:
    """Every name in the file, missing themes included (a theme gone for a moment is not dropped for good).
    A file that is there but unreadable raises, so a star never writes over it with a list of one."""
    try:
        text = FAVOURITES.read_text()
    except FileNotFoundError:
        return []
    names = json.loads(text)  # ValueError if it's damaged
    if not isinstance(names, list):
        raise ValueError("theme-favourites.json isn't a list")
    return list(dict.fromkeys(n for n in names if isinstance(n, str)))


def favourites() -> list[str]:
    """The themes you starred, in the order you starred them (those that exist now)."""
    try:
        names = _saved_favourites()
    except (OSError, ValueError):
        return []
    known = {n for n, _ in all_themes()}
    return [n for n in names if n in known]


def set_favourite(name: str, on: bool) -> list[str]:
    """Star or unstar a theme; returns the favourites after. One writer at a time, written whole or not at all."""
    import fcntl
    import tempfile
    if name not in {n for n, _ in all_themes()}:
        raise ValueError(f"There's no theme called {name}.")
    FAVOURITES.parent.mkdir(parents=True, exist_ok=True)
    with _FAV_LOCK, open(FAVOURITES.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            saved = _saved_favourites()
        except ValueError as exc:
            raise ValueError(f"Your favourites file is damaged, so it wasn't changed ({FAVOURITES}): {exc}") from None
        favs = [n for n in saved if n != name] + ([name] if on else [])
        with tempfile.NamedTemporaryFile("w", dir=FAVOURITES.parent, prefix=".theme-favourites.", delete=False) as tmp:
            tmp.write(json.dumps(favs, indent=1))
        os.replace(tmp.name, FAVOURITES)
    return favourites()


def theme_dirs() -> list[Path]:
    dirs = [MINE]
    resources = os.environ.get("GHOSTTY_RESOURCES_DIR")
    dirs.append(Path(resources) / "themes" if resources else BUILT_IN)
    return [d for d in dirs if d.is_dir()]


def all_themes() -> list[tuple[str, bool]]:
    """(name, is_mine): your own themes first, then the built-in ones, each alphabetical."""
    seen, out = set(), []
    for d in theme_dirs():
        for f in sorted(d.iterdir(), key=lambda p: p.name.lower()):
            if f.is_file() and not f.name.startswith(".") and f.name not in seen:
                seen.add(f.name)
                out.append((f.name, d == MINE))
    return out


def read_theme(name: str) -> dict:
    for d in theme_dirs():
        f = d / name
        if f.is_file():
            data = {"palette": {}}
            for line in f.read_text(errors="replace").splitlines():
                m = re.match(r"\s*([a-z-]+)\s*=\s*(.+?)\s*$", line)
                if not m:
                    continue
                key, value = m.groups()
                if key == "palette" and "=" in value:
                    i, colour = value.split("=", 1)
                    data["palette"][int(i)] = colour.strip()
                else:
                    data[key] = value
            return data
    return {}


def hexed(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        return value if value.startswith("#") else "#" + value
    return None


def preview_codes(theme: dict) -> str:
    """Escape codes that recolour this terminal now (opacity and blur only change when saved)."""
    codes = []
    for key, osc in (("foreground", 10), ("background", 11), ("cursor-color", 12)):
        if hexed(theme.get(key)):
            codes.append(f"\x1b]{osc};{hexed(theme[key])}\x07")
    for i, colour in theme.get("palette", {}).items():
        if hexed(colour):
            codes.append(f"\x1b]4;{i};{hexed(colour)}\x07")
    return "".join(codes)


RESET = "\x1b]104\x07\x1b]110\x07\x1b]111\x07\x1b]112\x07"  # back to the colours from the config
LOG = Path.home() / ".config" / "claude-agent" / "runs" / "theme.log"


def log(**fields) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M:%S"), **fields}) + "\n")
    except OSError:
        pass


def effects(name: str) -> str:
    """What a preview can't show: "glass" (see-through), "shader", or both."""
    t = read_theme(name)
    bits = []
    try:
        if float(t.get("background-opacity", "1")) < 1:
            bits.append("glass")
    except ValueError:
        pass
    if t.get("custom-shader"):
        bits.append("shader")
    return " + ".join(bits)


def terminal_background() -> str | None:
    """Ask this terminal what background it shows (OSC 11), e.g. "#2a1e2b"; None if it can't say."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        os.write(sys.stdout.fileno(), b"\x1b]11;?\x07")
        buf, end = b"", time.time() + 1.5
        while time.time() < end:
            ready, _, _ = select.select([fd], [], [], 0.05)
            if ready:
                buf += os.read(fd, 256)
                if buf.endswith(b"\x07") or buf.endswith(b"\x1b\\"):
                    break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    m = re.search(rb"rgb:([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})[0-9a-fA-F]*/([0-9a-fA-F]{2})", buf)
    return "#" + b"".join(m.groups()).decode().lower() if m else None


def current() -> str | None:
    try:
        for line in CONFIG.read_text().splitlines():
            m = re.match(r"\s*theme\s*=\s*(.+?)\s*$", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return None


def save(name: str) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    text = CONFIG.read_text() if CONFIG.exists() else ""
    if re.search(r"(?m)^\s*theme\s*=", text):
        text = re.sub(r"(?m)^\s*theme\s*=.*$", f"theme = {name}", text, count=1)
    else:
        text = text.rstrip("\n") + ("\n" if text else "") + f"theme = {name}\n"
    CONFIG.write_text(text)


def reload_ghostty() -> bool:
    """Ghostty's own scripting: reload_config applies the saved theme to every window."""
    if os.environ.get("AI_NO_GHOSTTY_RELOAD"):  # tests
        return False
    try:
        t0 = time.time()
        r = subprocess.run(["osascript", "-e", 'tell application "Ghostty" to perform action "reload_config" on terminal 1'],
                           capture_output=True, text=True, timeout=20)
        ok = r.returncode == 0 and "true" in r.stdout.lower()
        log(event="reload", ok=ok, rc=r.returncode, out=r.stdout.strip(), err=r.stderr.strip()[:200],
            seconds=round(time.time() - t0, 2))
        return ok
    except Exception as exc:
        log(event="reload", ok=False, err=str(exc)[:200])
        return False


def validate() -> str:
    try:
        r = subprocess.run(["/Applications/Ghostty.app/Contents/MacOS/ghostty", "+validate-config"],
                           capture_output=True, text=True, timeout=15)
        return (r.stdout + r.stderr).strip()
    except Exception:
        return ""


def switch(name: str, con) -> None:
    names = {n.lower(): n for n, _ in all_themes()}
    real = names.get(name.lower())
    if not real:
        close = [n for n in names.values() if name.lower() in n.lower()][:6]
        sys.exit(f"No Ghostty theme called '{name}'." + (f" Did you mean: {', '.join(close)}?" if close else ""))
    before = current()
    save(real)
    problem = validate()
    if problem:
        if before:
            save(before)
        sys.exit(f"Ghostty didn't accept '{real}', so your theme stays {before}:\n{problem[:400]}")
    want = hexed(read_theme(real).get("background"))
    log(event="switch", theme=real, before=before, want_bg=want)
    applied = False
    # Ghostty applies a reload a moment later (a new theme's shader is compiled first; it has taken over
    # 1.5 s), and reloading again meanwhile can start that over. So reload once and watch this window's
    # background for up to 6 s; only if it still hasn't changed, reload one more time and watch 4 s more.
    for attempt, wait in ((1, 6.0), (2, 4.0)):
        if not reload_ghostty():
            break
        t0, seen = time.time(), None
        while time.time() - t0 < wait:
            time.sleep(0.3)
            seen = terminal_background()
            if seen is None or want is None or seen == want.lower():
                break
        log(event="check", attempt=attempt, seen_bg=seen, want_bg=want, after=round(time.time() - t0, 2))
        if seen is None or want is None:  # reloaded, but this window can't tell us what it shows
            applied = "unconfirmed"
            break
        if seen == want.lower():
            applied = True
            break
    extra = effects(real)
    extra = f" [dim]({extra} included)[/]" if extra else ""
    if applied == "unconfirmed":
        con.print(f"[bold]🎨 {real}[/] is saved and Ghostty reloaded{extra}. [dim]This window couldn't confirm it: "
                  "if it still looks the same, press ⌘⇧, in Ghostty.[/]")
    elif applied:
        con.print(f"[bold]🎨 {real}[/] is on, in every Ghostty window.{extra}")
    else:
        con.print(f"[bold]🎨 {real}[/] is saved, but Ghostty didn't apply it. Press [bold]⌘⇧,[/] in Ghostty "
                  "[dim](if macOS asks to let Ghostty control Ghostty, allow it: then it's automatic)[/]  "
                  f"[dim]details: {LOG}[/]")


def pick(con) -> None:
    """The picker: ↑↓ preview live, type to filter, Enter keeps, Esc cancels."""
    from prompt_toolkit import Application
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl

    favs = favourites()
    everything = all_themes()
    rank = {n: i for i, n in enumerate(favs)}
    themes = sorted(everything, key=lambda t: (t[0] not in rank, rank.get(t[0], 0)))  # favourites first, then as before
    now = current()
    tags = {n: effects(n) for n, mine in themes if mine}  # glass / shader: things a preview can't show
    now_tag = effects(now) if now else ""
    state = {"sel": next((i for i, (n, _) in enumerate(themes) if n == now), 0), "shown": None, "list": themes}
    search = Buffer(multiline=False)

    def filtered():
        q = search.text.strip().lower()
        return [t for t in themes if q in t[0].lower()] if q else themes

    def show(app):
        items = state["list"]
        if not items:
            return
        name = items[state["sel"]][0]
        if name != state["shown"]:
            state["shown"] = name
            app.output.write_raw(RESET + preview_codes(read_theme(name)))  # clean slate, then its colours
            app.output.flush()

    def lines():
        items = filtered()
        if items is not state["list"]:
            state["list"] = items
            state["sel"] = min(state["sel"], max(0, len(items) - 1))
        rows = max(6, app.output.get_size().rows - 6)
        top = max(0, min(state["sel"] - rows // 2, len(items) - rows))
        out = [("bold", " Ghostty theme  "), ("ansibrightblack", f"{len(items)} shown · now: {now}\n")]
        note = state.get("error") or "The preview shows colours only: glass and shader effects appear after Enter."
        if now_tag:
            note += f" Your current {now}'s {now_tag} stays on while you browse."
        out += [("ansiyellow", f" {note}\n\n")]
        for i, (name, mine) in enumerate(items[top:top + rows], start=top):
            chosen = i == state["sel"]
            star = "★" if name in favs else " "
            out.append(("reverse bold" if chosen else "", f" {'›' if chosen else ' '} {star} {name:<30}"))
            label = ("yours" + (f" · {tags.get(name)}" if tags.get(name) else "")) if mine else ""
            out.append(("ansicyan" if mine else "ansibrightblack", f" {label}" if label else ""))
            out.append(("", "\n"))
        if not items:
            out.append(("ansiyellow", "  nothing matches\n"))
        out.append(("", "\n"))
        out.append(("ansibrightblack", " ↑↓ preview live · type to search · Ctrl+F star it · Enter keep it · Esc cancel\n"))
        return out

    keys = KeyBindings()

    @keys.add("up")
    def _(event):
        state["sel"] = max(0, state["sel"] - 1)

    @keys.add("down")
    def _(event):
        state["sel"] = min(len(state["list"]) - 1, state["sel"] + 1)

    @keys.add("pageup")
    def _(event):
        state["sel"] = max(0, state["sel"] - 10)

    @keys.add("pagedown")
    def _(event):
        state["sel"] = min(len(state["list"]) - 1, state["sel"] + 10)

    @keys.add("c-f")
    def _(event):  # star or unstar the highlighted theme (it stays where it is until the picker opens again)
        items = state["list"]
        if items:
            name = items[state["sel"]][0]
            try:
                favs[:] = set_favourite(name, name not in favs)
            except (OSError, ValueError) as exc:  # say so in the list; never end the picker with its preview colours on
                state["error"] = str(exc)

    @keys.add("enter")
    def _(event):
        items = state["list"]
        event.app.exit(result=items[state["sel"]][0] if items else None)

    @keys.add("escape", eager=True)
    @keys.add("c-c")
    def _(event):
        event.app.exit(result=None)

    search_line = Window(BufferControl(search), height=1, get_line_prefix=lambda n, w: [("ansicyan bold", " search › ")])
    app = Application(layout=Layout(HSplit([Window(FormattedTextControl(lines)), search_line]), focused_element=search_line),
                      key_bindings=keys, full_screen=True, refresh_interval=0.2)
    app.after_render += show  # recolour once the frame is on screen, never in the middle of drawing it
    chosen = app.run()
    sys.stdout.write(RESET)  # the preview ends; the saved theme (or your old one) comes from the config
    sys.stdout.flush()
    if chosen:
        switch(chosen, con)
    else:
        con.print(f"[dim]No change: still {now}.[/]")
