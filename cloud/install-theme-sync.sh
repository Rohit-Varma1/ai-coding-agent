#!/bin/bash
# Runs cloud/sync-themes.sh every 10 minutes on this Mac (a login item, com.rohitvarma.ai-cloud-themes).
# Undo: launchctl bootout gui/$(id -u)/com.rohitvarma.ai-cloud-themes && rm ~/Library/LaunchAgents/com.rohitvarma.ai-cloud-themes.plist
set -euo pipefail
P="$HOME/Library/LaunchAgents/com.rohitvarma.ai-cloud-themes.plist"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cat > "$P" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.rohitvarma.ai-cloud-themes</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$HERE/sync-themes.sh</string></array>
  <key>StartInterval</key><integer>600</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$HOME/.config/claude-agent/runs/cloud-themes.log</string>
  <key>StandardErrorPath</key><string>$HOME/.config/claude-agent/runs/cloud-themes.log</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/com.rohitvarma.ai-cloud-themes" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$P"
sleep 4
tail -1 "$HOME/.config/claude-agent/runs/cloud-themes.log" 2>/dev/null || echo "first run pending"
echo "Theme sync with ai cloud is on (every 10 minutes)."
