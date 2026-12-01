#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Remove frame-battery: the limiter service, its files, and the Framey page link.
#
# Run with sudo:  sudo ./uninstall.sh [--purge-log] [--user NAME] [--home DIR] [--dry-run]
#   --purge-log   also delete /var/log/frame-battery.log
#   --user NAME   whose Framey link to remove (default: $SUDO_USER, else steamos)
#   --home DIR    that user's home directory (default: from the passwd database)
#   --dry-run     print every step and change nothing (works without root)
#   --root DIR    treat DIR as the filesystem root and skip real systemctl (for tests; set SYSTEMCTL to a stub)
#
# If the limiter paused charging, stopping it releases that pause. A pause it did not set is never touched. The settings file in
# ~/.config/frame-battery/ is left alone. The Framey link is removed only if it points at this folder.
set -euo pipefail
here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
root=""; dry=0; purge=0; user="${SUDO_USER:-steamos}"; home=""
while [ $# -gt 0 ]; do
  case "$1" in
    --purge-log) purge=1 ;;
    --user) user="${2:?--user needs a name}"; shift ;;
    --home) home="${2:?--home needs a directory}"; shift ;;
    --dry-run) dry=1 ;;
    --root) root="${2:?--root needs a directory}"; shift ;;
    -h|--help) sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
sysd="$root/etc/systemd/system"
say() { echo "==> $*"; }
act() { if [ "$dry" -eq 1 ]; then echo "    would: $*"; else "$@"; fi; }
sc() { if [ -n "$root" ] && [ "$SYSTEMCTL" = systemctl ]; then echo "    (--root given: skipping systemctl $*)"; return 0; fi
       if [ "$dry" -eq 1 ]; then echo "    would: systemctl $*"; return 0; fi; "$SYSTEMCTL" "$@"; }
if [ "$dry" -eq 0 ] && [ -z "$root" ] && [ "$(id -u)" -ne 0 ]; then echo "needs root: run with sudo (or use --dry-run)" >&2; exit 1; fi
if [ -z "$home" ]; then home="$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)"; fi

say "stopping the limiter"
sc disable --now frame-battery.service 2>/dev/null || true
if [ -z "$root" ] && [ "$dry" -eq 0 ] && [ -f /var/lib/frame-battery/limiter.py ]; then
  python3 /var/lib/frame-battery/limiter.py --release || true
fi

say "removing files"
for f in "$sysd/frame-battery.service" "$sysd/multi-user.target.wants/frame-battery.service"; do
  if [ -e "$f" ] || [ -L "$f" ]; then act rm -f "$f"; echo "    removed $f"; fi
done
for d in "$root/var/lib/frame-battery" "$root/run/frame-battery"; do
  if [ -e "$d" ]; then act rm -rf "$d"; echo "    removed $d"; fi
done
if [ "$purge" -eq 1 ]; then act rm -f "$root/var/log/frame-battery.log"; fi
sc daemon-reload

say "Framey page"
link="$home/framey/plugins/battery"
if [ -n "$home" ] && [ -L "$link" ] && [ "$(readlink -f "$link")" = "$here" ]; then
  act rm -f "$link"; echo "    removed $link"
else
  echo "    no link to this folder at ${link:-?}"
fi
echo "Done."
