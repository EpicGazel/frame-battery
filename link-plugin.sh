#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Add this folder to Framey as the "Battery" page (run as your normal user, not root).
#   ./link-plugin.sh            link ~/framey/plugins/battery -> this folder
#   ./link-plugin.sh --unlink   remove the link (the folder itself is untouched)
# Then open Framey's Settings tab and tap "Reload modules" (or: systemctl --user restart framey.service).
set -euo pipefail
here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
plugins="${FRAMEY_PLUGINS:-$HOME/framey/plugins}"
link="$plugins/battery"
[ "$(id -u)" -ne 0 ] || { echo "run this as your normal user, not root" >&2; exit 1; }
if [ "${1:-}" = "--unlink" ]; then
  if [ -L "$link" ]; then rm "$link"; echo "removed $link"; else echo "no link at $link"; fi
  exit 0
fi
[ -d "$HOME/framey" ] || { echo "Framey is not installed (no ~/framey)" >&2; exit 1; }
mkdir -p "$plugins"
if [ -e "$link" ] && [ "$(readlink -f "$link")" = "$here" ]; then echo "already in place: $link"; exit 0; fi
[ ! -e "$link" ] && [ ! -L "$link" ] || { echo "$link already exists and points elsewhere; not touching it" >&2; exit 1; }
ln -s "$here" "$link"
echo "linked $link -> $here"
echo "Now reload modules in Framey's Settings tab."
