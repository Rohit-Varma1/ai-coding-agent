#!/usr/bin/env bash
# Builds ai's macOS release zip from a commit: every file install.sh copies, worked out from install.sh itself, so a
# file added to the installer can't be left out of the zip (0.3.35 left out web/sw.js and bin/adb: hand-made lists).
# Usage: scripts/release-zip.sh <commit> <out-dir>   →  <out-dir>/ClaudeAgent-v<version>.<hash>-macOS.zip
set -euo pipefail
cd "$(dirname "$0")/.."
commit=${1:?commit}; out=${2:?out dir}
hash=$(git rev-parse --short=7 "$commit")
version=$(git show "$commit:ai.py" | sed -n 's/^VERSION = "\(.*\)"$/\1/p')
[ -n "$version" ] || { echo "no VERSION in ai.py at $commit" >&2; exit 1; }
inst=$(git show "$commit:install.sh")
files=$(printf '%s\n' "$inst" | grep -o 'for f in [^;]*; do' | head -1 | sed 's/for f in //; s/; do//')
files="install.sh $files"
for p in $(printf '%s\n' "$inst" | grep -o '"\$here/[^"$]*"' | tr -d '"' | sed 's|^\$here/||' | sort -u); do
  case "$p" in
    */) files="$files $(git ls-tree -r --name-only "$commit" -- "$p" | grep -E '\.png$' | tr '\n' ' ')" ;;  # web/*.png
    *) files="$files $p" ;;
  esac
done
files="$files macwindow/AiWindow.swift macwindow/build.sh $(git ls-tree -r --name-only "$commit" -- cloud | tr '\n' ' ')"
missing=""
for f in $files; do git cat-file -e "$commit:$f" 2>/dev/null || missing="$missing $f"; done
[ -z "$missing" ] || { echo "not in $commit:$missing" >&2; exit 1; }
v="$version.$hash"; mkdir -p "$out"
zip="$out/ClaudeAgent-v$v-macOS.zip"
# shellcheck disable=SC2086
git archive --format=zip --prefix="ClaudeAgent-v$v/" -o "$zip" "$commit" $files
echo "$zip"
