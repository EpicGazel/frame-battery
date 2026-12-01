# frame-battery

A battery charge limiter for the Valve Steam Frame, with a page in the [Framey](https://github.com/chaosfox26/framey) plugin panel. Unofficial, not affiliated with Valve or the Framey project.

> AI-assisted code. Read the install scripts before running them as root. Charging limits touch a battery.

<p align="center"><img src="docs/images/page-charging.webp" width="260" alt="The Battery page while charging: 62% with Steam's 68% in brackets, a green 'Charging - tap to pause' button, the limiter switch, pause and resume levels with their Steam equivalents, and power, time, temperature and health."> <img src="docs/images/page-paused.webp" width="260" alt="The page when the limiter has paused charging at 90%: an orange 'Limiter paused - tap to hold' button."> <img src="docs/images/page-details.webp" width="156" alt="The page with Details open: a note on the two percentages, the adapter and input readings, charger flags, and recent activity."></p>

## Quick start

Needs a Steam Frame with developer mode and Framey for the page.

Install (run as your normal user; it asks for your sudo password):
```
curl -fsSL https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh | bash
```
Then open Framey's Settings tab and tap **Reload modules**.

Update: run the same line again.

Remove:
```
curl -fsSL https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh | bash -s -- --uninstall
```

From a clone: `sudo ./install.sh` to install, `sudo ./uninstall.sh` to remove.

## What it does

While plugged in, it pauses charging at a level you choose and resumes at a lower one (default 90% / 85%). While unplugged it does nothing and releases any pause it set. It never turns charging on; it only releases pauses it set itself.

## Install

**One line**, in a terminal on the headset, as your normal user:
```
curl -fsSL https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh | bash
```
It shows what it is about to do and asks before changing anything, then installs and starts the limiter. `--dry-run` shows the plan and changes nothing.

**From a clone:** `sudo ./install.sh` installs the service, restarts it, waits for the new version to report, and links the page. Safe to repeat. Options: `--dry-run`, `--no-link`, `--adopt`, `--user NAME`, `--home DIR`.

**Remove:** `sudo ./uninstall.sh` (or the one-line `--uninstall` form above) stops the service (releasing a pause it set), removes its files and the Framey link. Settings in `~/.config/frame-battery/` and the log are kept; `--purge-log` deletes the log.

## Survives OS updates

SteamOS resets `/etc` on an update and keeps only a list of paths. This project needs no keep-list entry: the script lives in `/var/lib/frame-battery/` (which persists), and the unit is a `*.service` file plus a `*.wants` link, both of which the OS keeps by default. See [docs/design.md](docs/design.md).

## Tests

`./run-tests.sh` (no root or hardware needed).

## Status

Tested on **one Steam Frame running SteamOS 0.4.5**. The limiter relies on this headset's power-supply names (`pm8550b-charger`, `max1720x_bat_7-36`) and on files the charger daemon publishes, so other hardware or OS versions may differ. The installer refuses to run if the charger is not found.

## Licence

GNU General Public License, version 2 only (GPL-2.0-only). The full text is in [LICENSE](LICENSE), and every source file carries an SPDX line. This matches [Framey](https://github.com/chaosfox26/framey) and its Fan Control plugin, which use the same licence. No code from them is used here, only Framey's documented plugin interface.