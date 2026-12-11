#!/bin/bash
# touch-control setup for any Linux distribution. Every command is shown before it runs; safe to re-run.
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
command -v python3 >/dev/null || { echo "python3 is required"; exit 1; }

run() { echo "+ $*"; "$@"; }
run mkdir -p "$HOME/.local/share/applications" "$HOME/.config/autostart"
for f in touch-control touch-control-daemon; do
  dest="$HOME/.local/share/applications/$f.desktop"
  [ "$f" = touch-control-daemon ] && dest="$HOME/.config/autostart/$f.desktop"
  echo "+ install $f.desktop -> $dest"
  sed "s|@DIR@|$dir|g" "$dir/$f.desktop" > "$dest"
done

# Checks python-evdev, xdotool, xfconf, GTK bindings and device access; offers distro-specific fixes
# (apt, dnf, pacman, zypper, apk, xbps, Slackware), asking before each command.
PYTHONPATH="$dir" python3 -m touchctl doctor --fix || true
echo "Done. Open 'Touch Control' from the menu, or: PYTHONPATH=$dir python3 -m touchctl gui"
