#!/bin/bash
# ai cloud: keep the moving themes the same on the Mac and the cloud box (they live in ~/.config/ghostty, not in git).
# Run on the Mac every 10 minutes by launchd (com.rohitvarma.ai-cloud-themes); does nothing while the box is off.
# Newer wins in each direction; nothing is deleted. The box links /Users/you/.config/ghostty to its own, so
# a theme's Mac path to its shader works there too; a theme made on the box (with a /home/ubuntu path) is given the
# Mac path when it arrives here.
KEY="$HOME/.ssh/ai-remote-trial.pem"
SSH="ssh -i $KEY -o UserKnownHostsFile=$HOME/.ssh/ai-remote-trial.known -o BatchMode=yes -o ConnectTimeout=5"
BOX="ubuntu@100.64.0.14"
G="$HOME/.config/ghostty"
$SSH "$BOX" true 2>/dev/null || exit 0
for d in themes shaders; do
  rsync -au -e "$SSH" "$BOX:.config/ghostty/$d/" "$G/$d/"
done
grep -l "/home/ubuntu/" "$G"/themes/* 2>/dev/null | while read -r f; do
  sed -i '' "s#/home/ubuntu/#$HOME/#g" "$f"
done
for d in themes shaders; do
  rsync -au -e "$SSH" "$G/$d/" "$BOX:.config/ghostty/$d/"
done
echo "$(date '+%F %T') themes in sync: $(ls "$G/themes" | wc -l | tr -d ' ') themes"
