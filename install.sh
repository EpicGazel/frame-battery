#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Install frame-battery on a Steam Frame: the limiter service (root) and the Framey page (your user).
#
# Run with sudo from this folder:  sudo ./install.sh [--adopt] [--no-link] [--user NAME] [--home DIR] [--dry-run]
#
# What it does:
#   1. installs /var/lib/frame-battery/limiter.py (root-owned; /var survives OS updates)
#   2. installs /etc/systemd/system/frame-battery.service as a regular file (the OS keeps *.service files and *.wants links)
#   3. enables the service and (re)starts it, then waits up to 20 s for it to report THIS version (so an older copy that is
#      still running is never mistaken for the new one)
#   4. links the page into Framey as your user: ~/framey/plugins/battery -> this folder (skipped if Framey is not installed)
#   If anything fails after step 1 starts, everything this script added is removed again.
#
# Afterwards, open Framey's Settings tab and tap "Reload modules" to see the Battery page.
#
#   --adopt       if charging is paused right now, treat that pause as the limiter's, so it can release it. Use this when
#                 you are replacing another charge limiter that left charging paused. Without it, a pause the limiter
#                 did not set is left alone (it is assumed to belong to the device).
#   --no-link     do not link the page into Framey (you can run ./link-plugin.sh later)
#   --user NAME   whose ~/.config/frame-battery/limit.json holds the settings, and whose Framey gets the page
#                 (default: $SUDO_USER, else steamos)
#   --home DIR    that user's home directory (default: from the passwd database)
#   --dry-run     print every step and change nothing (works without root)
#   --root DIR    treat DIR as the filesystem root and skip real systemctl (for tests; set SYSTEMCTL to a stub)
set -euo pipefail

here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
root=""; dry=0; user="${SUDO_USER:-steamos}"; home=""; adopt=0; nolink=0
while [ $# -gt 0 ]; do
  case "$1" in
    --adopt) adopt=1 ;;
    --no-link) nolink=1 ;;
    --user) user="${2:?--user needs a name}"; shift ;;
    --home) home="${2:?--home needs a directory}"; shift ;;
    --root) root="${2:?--root needs a directory}"; shift ;;
    --dry-run) dry=1 ;;
    -h|--help) sed -n '2,24p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

SYSTEMCTL="${SYSTEMCTL:-systemctl}"
sysd="$root/etc/systemd/system"
dest="$root/var/lib/frame-battery"
unit="$sysd/frame-battery.service"
run="$root/run/frame-battery"
sysfs="$root/sys/class/power_supply"
say() { echo "==> $*"; }
act() { if [ "$dry" -eq 1 ]; then echo "    would: $*"; else "$@"; fi; }
sc() { if [ -n "$root" ] && [ "$SYSTEMCTL" = systemctl ]; then echo "    (--root given: skipping systemctl $*)"; return 0; fi
       if [ "$dry" -eq 1 ]; then echo "    would: systemctl $*"; return 0; fi; "$SYSTEMCTL" "$@"; }

if [ "$dry" -eq 0 ] && [ -z "$root" ] && [ "$(id -u)" -ne 0 ]; then echo "needs root: run with sudo (or use --dry-run)" >&2; exit 1; fi
id "$user" >/dev/null 2>&1 || { echo "no such user: $user" >&2; exit 1; }
[ -n "$home" ] || home="$(getent passwd "$user" | cut -d: -f6)"
config="$home/.config/frame-battery/limit.json"
[[ "$config" =~ ^/[A-Za-z0-9_./-]+$ ]] || { echo "unsupported characters in the settings path: $config" >&2; exit 1; }

say "checking"
[ -f "$here/root/limiter.py" ] && [ -f "$here/root/frame-battery.service" ] || { echo "run this from the project folder (root/limiter.py missing)" >&2; exit 1; }
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$here/root/limiter.py" || { echo "limiter.py does not parse" >&2; exit 1; }
if [ -z "$root" ] || [ -d "$sysfs" ]; then
  [ -e "$sysfs/pm8550b-charger/charging_pause" ] || { echo "charging_pause not found: is this a Steam Frame?" >&2; exit 1; }
fi
pause_now="$(cat "$sysfs/pm8550b-charger/charging_pause" 2>/dev/null || echo '?')"
echo "    settings file: $config"
echo "    battery $(cat "$sysfs/max1720x_bat_7-36/capacity" 2>/dev/null || echo '?')%, charging_pause=$pause_now"
if [ "$pause_now" = 1 ] && [ "$adopt" -eq 0 ]; then
  echo "    note: charging is paused right now. Without --adopt the limiter will treat that pause as the device's and leave it alone."
fi
had_unit=0; [ -e "$unit" ] && had_unit=1
had_dest=0; [ -e "$dest" ] && had_dest=1

if [ "$dry" -eq 0 ]; then
  mkdir -p "$(dirname "$run")"; exec 9>"$run.install.lock"; flock -w 30 9 || { echo "another install is running" >&2; exit 1; }
fi

touched=0; rolled=0; finished=0
rollback() {
  rolled=1
  echo "!! install failed: removing what this script added" >&2
  sc disable --now frame-battery.service 2>/dev/null || true
  [ "$had_unit" -eq 0 ] && rm -f "$unit"
  [ "$had_dest" -eq 0 ] && rm -rf "$dest"
  sc daemon-reload || true
}
on_exit() {
  set +e
  if [ "$dry" -eq 0 ] && [ "$touched" -eq 1 ] && [ "$finished" -eq 0 ] && [ "$rolled" -eq 0 ]; then rollback; fi
}
trap on_exit EXIT

say "installing files"
own=(); [ "$(id -u)" -eq 0 ] && own=(-o root -g root)
touched=1
act install -D -m 755 "${own[@]}" "$here/root/limiter.py" "$dest/limiter.py"
if [ "$dry" -eq 1 ]; then echo "    would: write $unit (settings path $config)"; else
  tmp="$(mktemp)"; sed "s|@CONFIG@|$config|g" "$here/root/frame-battery.service" > "$tmp"
  install -D -m 644 "${own[@]}" "$tmp" "$unit"; rm -f "$tmp"; echo "    wrote $unit"
fi
sc daemon-reload

if [ "$adopt" -eq 1 ]; then
  say "adopting an existing pause as the limiter's"
  act python3 "$dest/limiter.py" --adopt --sysfs "$sysfs" --run "$run" --log "$root/var/log/frame-battery.log" \
    || echo "    warning: could not record the adoption; a leftover pause would stay until charging resumes by itself"
fi

say "starting the limiter"
if [ "$dry" -eq 1 ]; then
  echo "    would: enable and restart frame-battery.service, then wait up to 20 s for it to report this version in $run/status.json"
else
  mkdir -p "$run"; marker="$(mktemp)"
  want_ver="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$here/root/limiter.py" | head -1)"
  sc enable frame-battery.service
  sc restart frame-battery.service
  ok=0
  for _ in $(seq "${FB_WAIT_TRIES:-40}"); do
    if [ -s "$run/status.json" ] && [ "$run/status.json" -nt "$marker" ] && grep -Eq "\"version\": ?\"$want_ver\"" "$run/status.json"; then ok=1; break; fi
    sleep 0.5
  done
  rm -f "$marker"
  if [ "$ok" -eq 1 ] && { [ -z "$root" ] || [ "$SYSTEMCTL" != systemctl ]; }; then "$SYSTEMCTL" is-active --quiet frame-battery.service || ok=0; fi
  [ "$ok" -eq 1 ] || { echo "!! the service did not report version $want_ver within 20 s (an older copy may still be running)" >&2; exit 1; }
  echo "    running:"; sed 's/^/    /' "$run/status.json"; echo
fi
finished=1

say "Framey page"
if [ "$nolink" -eq 1 ]; then
  echo "    skipped (--no-link)"
elif [ ! -d "$home/framey" ]; then
  echo "    Framey is not installed for $user ($home/framey is missing): skipped. Run ./link-plugin.sh after installing it."
elif [ "$dry" -eq 1 ]; then
  echo "    would: link $home/framey/plugins/battery -> $here (as $user)"
else
  if [ "$(id -u)" -eq 0 ] && [ "$user" != root ]; then
    runuser -u "$user" -- env HOME="$home" bash "$here/link-plugin.sh" || echo "    warning: linking failed; run ./link-plugin.sh as $user"
  else
    env HOME="$home" bash "$here/link-plugin.sh" || echo "    warning: linking failed; run ./link-plugin.sh as $user"
  fi
fi

cat <<MSG

Done. The limiter is active (defaults: pause at 90%, resume at 85%).
  - Open Framey's Settings tab and tap "Reload modules" to see the Battery page.
  - Log: /var/log/frame-battery.log     Status: $run/status.json
  - Remove everything with:  sudo ./uninstall.sh
MSG
