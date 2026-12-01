# frame-battery

A battery charge limiter for the Valve Steam Frame, with a page for it in the [Framey](https://github.com/chaosfox26/framey) plugin panel (the page you open from Steam's bottom bar in the headset). Unofficial, and not affiliated with Valve or the Framey project.

> AI-assisted code. Read the install scripts before running them as root. Charging limits touch a battery: see "Status" for what has and has not been tested.

## What it does

While the headset is plugged in, it pauses charging at a chosen level and resumes at a lower one (default: pause at 90%, resume at 85%). While paused, the battery holds its level.

On the page:
- the battery percentage with Steam's own number in brackets, for example "87% (Steam 96%)", and one plain sentence ("Charging. Pauses at 90%"). The two differ because Steam rescales the battery's reading; each level also shows its Steam equivalent. See "Two percentages" in docs/design.md.
- a **Pause button** (at the top): tap to hold charging paused, tap again to release. It works whenever you are plugged in, including with the limiter off. A hold ends 7 minutes after you unplug, or at a reboot.
- a **Limiter ON/OFF switch**: the levels only apply while it is on. Off means the automatic levels do nothing (a pause it set is released, and charging is left to the headset); a manual hold still works.
- **big up and down arrows** for the pause and resume levels. Each tap snaps to the next multiple of 5, and the two levels stay at least 5 apart. Raising the pause level resumes charging at once if the battery is below the new level (it does not wait for the resume level).
- the **measured** input volts and amps (two decimals, they move with the load), battery power as a signed number (+ charging, - discharging), time to full or empty, temperature, health, cycle count
- a **Details** button that opens the adapter's agreed contract (for example 15 V up to 3 A), the input power, the raw battery and charger values, and the last few lines of the log
- a banner if the limiter is not running or rejected the settings

While unplugged the limiter does nothing and releases any pause it set.

**It never forces charging on.** The battery or charger may have a limiter of its own, so this service only undoes pauses that it set itself. If charging is paused by something else, the page says "Paused by the device" and the service leaves it alone. There is no "charge to full" button.

## Install

Needs a Steam Frame with developer mode, and [Framey](https://github.com/chaosfox26/framey) for the page. The limiter works without Framey.

**One line**, in a terminal on the headset, as your normal user (it asks for your sudo password for the root part):

```
curl -fsSL https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh | bash
```

It shows what it is about to do and asks before changing anything. It downloads the repository over https, keeps only the files meant for the headset (the same set `./make-zip.py` builds), puts them in `~/framey/plugins/battery`, and runs `sudo bash install.sh`, which installs and starts the limiter. Then open Framey's Settings tab and tap **Reload modules**.

- **Update:** run the same line again. It replaces the plugin folder and restarts the limiter so the new code runs.
- **Pin a version:** add `--ref v0.3.1` after `bash -s --`, for example `curl -fsSL <url> | bash -s -- --ref v0.3.1`. `--yes` skips the question, `--dry-run` shows the plan and changes nothing, and anything after a second `--` goes to `install.sh` (for example `--adopt`).
- **Read it first:** `curl -fsSLo get.sh https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh`, open it, then `bash get.sh`. Piping a script into bash runs code you have not read.
- **Remove:** `curl -fsSL https://raw.githubusercontent.com/EpicGazel/frame-battery/main/get.sh | bash -s -- --uninstall`.

**From a clone**, for development or if you prefer to do it by hand:

```
sudo ./install.sh
```

This installs the limiter service, restarts it, waits until the new version reports in, and links the page into Framey for your user. If anything fails it removes what it added. To update after changing the code, run it again: it is safe to repeat, and it restarts the service so the new code runs.

- `sudo ./install.sh --dry-run` shows every step and changes nothing (no root needed).
- `--no-link` skips the Framey page. `./link-plugin.sh` adds it later.
- **Replacing another charge limiter?** Stop it first. If it left charging paused, add `--adopt` so this one can release that pause. Without it, an existing pause is assumed to belong to the device and is left alone.
- `--user NAME` and `--home DIR` choose whose settings and Framey to use (default: the user who ran `sudo`).

## Installing the page through Framey (optional)

Framey's Settings tab can install a plugin from an https link to a zip. That needs typing the link, which does not work in the headset at the moment (the VR keyboard does not open), so this is here for when text entry works.

- `./make-zip.py` builds `dist/frame-battery-<version>.zip`. It is reproducible and is checked against Framey's own install rules. Attach it to a GitHub release and paste its https link into Framey.
- GitHub's automatic archive works as well, because Framey accepts a zip with a single top folder: `https://github.com/EpicGazel/frame-battery/archive/refs/heads/main.zip`. It also contains the tests, which is harmless.
- **A zip installs only the page.** The limiter still needs root. Framey unpacks files without the executable bit, so run `sudo bash ~/framey/plugins/battery/install.sh`. The page shows that exact command in its banner while the limiter is not running or is out of date.
- If you linked the page with `link-plugin.sh` before, Framey refuses to overwrite a link: run `./link-plugin.sh --unlink` first.
- **No typing needed:** put this folder at `~/framey/store/battery/` and use Install in Framey's Store tab. Framey documents this; it has not been tried here.

## Remove

`sudo ./uninstall.sh` (or the one-line form above) stops the service (releasing a pause it set), removes its files and the Framey link. Your settings in `~/.config/frame-battery/` and the log are kept; `--purge-log` deletes the log.

## Survives OS updates

SteamOS resets `/etc` on an update and keeps only a list of paths. This project needs no keep-list entry: the script lives in `/var/lib/frame-battery/` (which persists), and the unit is a `*.service` file plus a `*.wants` link, both of which the OS keeps by default. See [docs/design.md](docs/design.md).

## Tests

`./run-tests.sh` (no root or hardware needed). They cover the limiter against a fake sysfs (including a real subprocess loop and the stop-time release), the backend, the page running in Duktape against a fake DOM, and the install and uninstall scripts in a throwaway root with a stub `systemctl`. Mutation checks (deliberate bugs, including each ownership rule) confirmed the tests fail when they should.

## Status

Tested on **one Steam Frame running SteamOS 0.4.5**. The limiter relies on this headset's power-supply names (`pm8550b-charger`, `max1720x_bat_7-36`) and on files the charger daemon publishes, so other hardware or OS versions may differ. The installer refuses to run if the charger is not found.

| | |
|---|---|
| Limiter logic, settings validation, hold release, stop-time release | Tested against a fake sysfs |
| Reading the real battery and charger | Checked on a headset |
| Page logic: arrows, toggle, polling, the two percentages | Tested in a fake DOM; the arrows, toggle and limiter switch have been used in the headset |
| Install, rollback, uninstall scripts | Tested in a throwaway root; the install has been run on a headset |
| The zip | Checked against Framey's real `install_zip` code on a headset (it installs, loads the backend and injects the page). **Not yet tried through a real link:** the repo is not published, and typing a link in the headset is not possible. |
| **Not yet tested on a headset** | That polling stops while the panel is hidden; surviving a real OS update; holding a pause for hours; the installer's Framey-link step when run under real `sudo` (the tests run unprivileged, so they cover only the non-root branch) |

## Licence

GNU General Public License, version 2 only (GPL-2.0-only). The full text is in [LICENSE](LICENSE), and every source file carries an SPDX line. This matches [Framey](https://github.com/chaosfox26/framey) and its Fan Control plugin, which use the same licence. No code from them is used here, only Framey's documented plugin interface.
