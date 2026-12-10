#!/bin/bash
# Installs Claude Agent (the `ai` command) for this Mac user. Safe to run again to update:
# your settings and API key are kept.
#
#   ./install.sh
#
# Puts the files in ~/.local/share/claude-agent, makes its own Python environment there,
# adds `ai` and `claude-agent` to ~/.local/bin, and asks for your settings and API key.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="$HOME/.local/share/claude-agent"
bin="$HOME/.local/bin"
state="$HOME/.config/claude-agent"
bold=$'\e[1m'; dim=$'\e[2m'; cyan=$'\e[36m'; red=$'\e[31m'; off=$'\e[0m'

say() { printf '%s\n' "$*"; }
fail() { printf '%s✗ %s%s\n' "$red" "$*" "$off" >&2; exit 1; }
ask() {  # ask "question" "default" -> REPLY
    local prompt="$1" default="${2-}"
    if [[ -n "$default" ]]; then printf '%s %s[%s]%s ' "$prompt" "$dim" "$default" "$off"; else printf '%s ' "$prompt"; fi
    IFS= read -r REPLY || REPLY=""
    [[ -z "$REPLY" ]] && REPLY="$default"
    return 0
}

say "${bold}Claude Agent${off} ${dim}· the ai command${off}"
say ""

# 1. Python 3.10 or newer (the Claude Agent SDK needs it).
python=""
for candidate in /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        python="$(command -v "$candidate")"; break
    fi
done
[[ -n "$python" ]] || fail "Python 3.10 or newer is needed. Install it with:  brew install python   then run this again."
say "${dim}Python:${off} $("$python" --version) ${dim}($python)${off}"

# 2. Files and their own Python environment.
mkdir -p "$dest" "$bin" "$state/runs"
mkdir -p "$dest/menubar"; cp "$here/menubar/AiMenu.swift" "$dest/menubar/AiMenu.swift" 2>/dev/null || true
mkdir -p "$dest/web"; cp "$here/web/"*.png "$dest/web/" 2>/dev/null || true
cp "$here/web/sw.js" "$dest/web/sw.js" 2>/dev/null || true  # ai's own notifications (webpush.py)
cp "$here/web/emoji.json" "$dest/web/emoji.json" || fail "web/emoji.json is missing next to install.sh. Unzip the whole download and run it from there."
cp "$here/web/app.html" "$dest/web/app.html" || fail "web/app.html is missing next to install.sh. Unzip the whole download and run it from there."
mkdir -p "$dest/bin"; cp "$here/bin/adb" "$dest/bin/adb" 2>/dev/null && chmod +x "$dest/bin/adb" || true  # jobs' hands-off adb (handsoff.py)
cp "$here/bin/ai-device-wait" "$dest/bin/ai-device-wait" 2>/dev/null && chmod +x "$dest/bin/ai-device-wait" || true  # a job waits for him in his phone queue
for f in agent.py signin.py codex_agent.py team.py aside.py helpers.py workers.py payoff.py board.py court.py cloudbox.py cloudmove.py joblogs.py memimport.py usage.py apicredits.py consolecredits.py icons.py peers.py copies.py ai.py blocks.py allowask.py debug_builds.py settings.py honesty.py report.py undo.py remote.py images.py themes.py digest.py sessions.py sidebar.py search.py loops.py lessons.py history.py gdocs.py gwork.py ledger.py safefile.py revive.py safetynet.py procs.py handsoff.py phonequeue.py webpush.py agy_server.py alarmy.py rulefile.py projectsheet.py devices.py phoneshots.py previews.py running.py previewtool.py shipstate.py seenbefore.py openlist.py turnnotes.py catchup.py drafts.py finishbar.py reportgate.py chats.py webapp.py plan.py plan_resets.py planauth.py explain.py voice.py voice_worker.py requirements.txt README.md limitwait.py wakeups.py prompts.py recap.py idlewatch.py; do
    [[ -f "$here/$f" ]] || fail "$f is missing next to install.sh. Unzip the whole download and run it from there."
    cp "$here/$f" "$dest/$f"
done
say "${dim}Setting up its Python environment (a minute the first time)…${off}"
[[ -x "$dest/.venv/bin/python" ]] || "$python" -m venv "$dest/.venv"
"$dest/.venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$dest/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$dest/requirements.txt"

cat > "$bin/ai" <<EOF
#!/bin/bash
exec "$dest/.venv/bin/python" -I "$dest/ai.py" "\$@"
EOF
cat > "$bin/claude-agent" <<EOF
#!/bin/bash
exec "$dest/.venv/bin/python" -I "$dest/agent.py" "\$@"
EOF
chmod +x "$bin/ai" "$bin/claude-agent"
say "${dim}Installed:${off} $bin/ai"

# The watchdog that shuts down emulators and iPhone simulators left idle for 30 minutes (idlewatch.py), every 5 minutes.
if [[ "$(uname)" == "Darwin" ]]; then
    cat > "$bin/emulator-watchdog" <<EOF
#!/bin/bash
# Shuts down emulators and iPhone simulators left idle (see $dest/idlewatch.py). Run by launchd every 5 minutes.
exec "$dest/.venv/bin/python" -I "$dest/idlewatch.py" "\$@"
EOF
    chmod +x "$bin/emulator-watchdog"
    watch_plist="$HOME/Library/LaunchAgents/com.rohitvarma.emulator-watchdog.plist"
    if [[ ! -f "$watch_plist" ]]; then
        mkdir -p "$HOME/Library/LaunchAgents"
        cat > "$watch_plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.rohitvarma.emulator-watchdog</string>
    <key>ProgramArguments</key><array><string>/bin/bash</string><string>$bin/emulator-watchdog</string></array>
    <key>StartInterval</key><integer>300</integer>
    <key>RunAtLoad</key><true/>
    <key>LowPriorityIO</key><true/>
    <key>ProcessType</key><string>Background</string>
    <key>StandardErrorPath</key><string>$HOME/Library/Logs/emulator-watchdog.log</string>
</dict>
</plist>
EOF
        launchctl bootstrap "gui/$(id -u)" "$watch_plist" 2>/dev/null || true
    fi
fi

# 3. Settings (kept if you already have them).
config="$state/config.json"
if [[ -f "$config" ]]; then
    say "${dim}Settings kept:${off} $config"
else
    say ""
    say "${bold}A few settings${off} ${dim}(Enter keeps the suggestion; change them later in $config)${off}"
    default_projects="$HOME/AndroidStudioProjects"
    [[ -d "$default_projects" ]] || default_projects="$HOME/Projects"
    ask "Folder your projects are in?" "${default_projects/#$HOME/~}"; projects="$REPLY"
    first_name="$(id -F 2>/dev/null | awk '{print $1}')"; [[ -n "$first_name" ]] || first_name="$USER"
    ask "What should the agent call you?" "$first_name"; name="$REPLY"
    phone=""
    if command -v adb >/dev/null 2>&1; then
        devices="$(adb devices 2>/dev/null | awk 'NR>1 && $2=="device" {print $1}')"
        if [[ -n "$devices" ]]; then
            say "${dim}Connected adb devices:${off}"; printf '  %s\n' $devices
            ask "Your phone's adb serial or address (empty for none)?" "$(printf '%s\n' $devices | head -1)"; phone="$REPLY"
        else
            ask "Your phone's adb serial or address, if you test on one (empty for none)?" ""; phone="$REPLY"
        fi
    fi
    "$dest/.venv/bin/python" -I - "$config" "$name" "$phone" "$projects" <<'PY'
import json, sys
path, name, phone, projects = sys.argv[1:]
open(path, "w").write(json.dumps({"name": name, "phone": phone, "projects": projects}, indent=2) + "\n")
PY
    say "${dim}Saved:${off} $config"
fi

# 4. API key (kept if you already have one). It stays in this file, readable only by you,
#    and never goes in your shell's environment, so Claude Code keeps using your plan.
keyfile="$state/api-key"
if [[ -s "$keyfile" ]]; then
    say "${dim}API key kept:${off} $keyfile"
else
    say ""
    say "${bold}Your API key${off}"
    say "  1. On claude.ai: Settings › Billing › API credits, link a Claude Console organization (Max plans)."
    say "  2. On platform.claude.com: Settings › API keys, create a key in that organization."
    printf 'Paste the key, then Enter %s(nothing shows as you paste)%s: ' "$dim" "$off"
    IFS= read -rs key || key=""; printf '\n'
    key="$(printf '%s' "$key" | tr -d '[:space:]')"
    [[ "$key" == sk-ant-* ]] || fail "That doesn't look like an Anthropic API key (they start with sk-ant-). Run ./install.sh again."
    (umask 077; printf '%s\n' "$key" > "$keyfile")
    chmod 600 "$keyfile"; unset key
    say "${dim}Saved:${off} $keyfile ${dim}(only you can read it)${off}"
fi

# 5. Done.
say ""
case ":$PATH:" in
    *":$bin:"*) ;;
    *) say "${bold}One more step:${off} $bin isn't on your PATH. Add this line to ~/.zshrc, then open a new terminal:"
       say "  ${cyan}export PATH=\"\$HOME/.local/bin:\$PATH\"${off}"; say "" ;;
esac
say "${bold}Ready.${off} Try:  ${cyan}ai help${off}"
