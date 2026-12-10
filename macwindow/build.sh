#!/bin/bash
# Builds ~/Applications/AI Window.app: the ai chat window as a Mac app (AiWindow.swift), with ai's icon.
# Run again after changing AiWindow.swift; the window's place and the page's own settings are kept.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
app="${AI_WINDOW_APP:-$HOME/Applications/AI Window.app}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

swiftc -O "$here/AiWindow.swift" -o "$work/AiWindow"

# the icon: ai's own (web/icon-rounded.png), at every size macOS asks for
mkdir -p "$work/ai.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$here/../web/icon-rounded.png" --out "$work/ai.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s * 2)) $((s * 2)) "$here/../web/icon-rounded.png" --out "$work/ai.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$work/ai.iconset" -o "$work/ai.icns"

rm -rf "$app.new"
mkdir -p "$app.new/Contents/MacOS" "$app.new/Contents/Resources"
cp "$work/AiWindow" "$app.new/Contents/MacOS/AiWindow"
cp "$work/ai.icns" "$app.new/Contents/Resources/ai.icns"
cat > "$app.new/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.rohitvarma.ai-window</string>
  <key>CFBundleName</key><string>ai</string>
  <key>CFBundleDisplayName</key><string>ai</string>
  <key>CFBundleExecutable</key><string>AiWindow</string>
  <key>CFBundleIconFile</key><string>ai</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>The voice button in the ai window records what you say.</string>
  <key>NSAppTransportSecurity</key><dict>
    <key>NSAllowsLocalNetworking</key><true/>
    <key>NSAllowsArbitraryLoadsInWebContent</key><true/>
  </dict>
</dict></plist>
PLIST
codesign --force --deep --sign - "$app.new" >/dev/null 2>&1
rm -rf "$app"
mv "$app.new" "$app"
echo "Built $app"
