# Design notes

## Design decisions

| Topic | Decision |
|---|---|
| Changing the levels | Big up/down arrows. Each tap **snaps to the next multiple of 5** in its direction, and the two levels are always **at least 5 apart**. No sliders (hard to use with a laser pointer) and **no typed entry**: tapping a number field does not bring up the VR keyboard (tried on a headset), so the numbers are display only. |
| Default levels | Resume at **85%**, pause at **90%**. |
| While unplugged | The limiter is idle and releases any pause. |
| Manual pause | **One toggle button**: tap to hold charging paused, tap again to release. It works in every plugged-in state: while charging, while the limiter has paused, and with the limiter switched off. (It is greyed only when unplugged, or when the device made the pause.) A hold is needed because without one the limiter would undo a manual pause at its next pass. |
| The limiter switch | A prominent ON/OFF button under the Pause button. **Off turns the automatic levels off**: the service releases a pause it set automatically and stops pausing at the levels, so charging is left to the device. A manual hold is separate and keeps working. |
| Forcing charging on | **Not offered, anywhere.** The battery or charger may have a limiter of its own, so this service never forces charging on. See "Ownership" below. |
| Hold release | **7 minutes after unplugging**, or on reboot. |
| Where the root pieces live | `/var/lib/frame-battery/`, so no keep-list entry is needed. |
| Logs | A plain text log, `/var/log/frame-battery.log`, with the last few lines shown on the page. |

Dropped on purpose: a "charge hold" (suspend the limiter and charge to full) and a one-off "top off". The first conflicts with the rule above; the second adds complication the first release does not need.

## Ownership: the service only undoes its own pauses

`charging_pause` is a device setting that other things can also change. The charger clears it on its own when the cable is pulled (observed on a Steam Frame: a pause disappeared at the moment the charger logged the USB voltage dropping to 0.5 V; inferred, not documented). The battery or charger may also have limiting of its own.

So the limiter keeps a flag, `we_paused`, in `/run/frame-battery/state.json`:

- it **writes 1** only when it decides to pause (the pause level is reached, or a pause hold), and then sets `we_paused`;
- it **writes 0** only to undo that pause, and only while `we_paused` is set;
- if the flag reads "paused" and `we_paused` is not set, it **leaves it alone** and reports `device_paused`, which the page shows as "Paused by the device";
- if the flag turns out to be 0 while `we_paused` is set, something else cleared it: it logs that and clears `we_paused`;
- when the service stops, it releases a pause only if it owns it;
- `/run` is wiped at reboot, so after a reboot nothing is assumed to be ours.

The one exception is `install.sh --adopt`: if you are replacing another charge limiter that left charging paused, it runs `limiter.py --adopt` once, before the service starts. That records the existing pause as ours, so it can be released normally. Without `--adopt`, a pause that is already there is assumed to belong to the device.

The page cannot force charging either: when the pause comes from the limiter or the device, the toggle is greyed out.

## How the pieces fit

```
 Framey page (main.js, in Steam's UI)
        |  Framey.call("battery", ...)
        v
 backend.py  (user, inside Framey's loader)  ---- reads sysfs, /run/frame-battery/status.json, the log ---->  the page
        |  writes ~/.config/frame-battery/limit.json  (the only thing the user side can change)
        v
 limiter.py  (root, frame-battery.service)   ---- validates the file, writes charging_pause, writes status.json
```

The limiter works without Framey. If Framey is stopped, the limiter keeps enforcing the last settings.

## Files and where they survive

| File | Owner | Why it survives an OS update |
|---|---|---|
| `/var/lib/frame-battery/limiter.py` | root | `/var` persists |
| `/etc/systemd/system/frame-battery.service` (a regular file) | root | the OS keeps `*.service` |
| `/etc/systemd/system/multi-user.target.wants/frame-battery.service` | root | the OS keeps `*.wants/**` |
| `~/.config/frame-battery/limit.json` | user | `/home` persists |
| `/run/frame-battery/status.json`, `state.json` | root | rebuilt at boot, by design |
| `/var/log/frame-battery.log` | root | `/var` persists; trimmed above 256 KB |

A `.timer` or `.path` unit file is not on the OS keep list, so this design uses a long-running service with its own loop instead of a timer.

## Decision table (one pass)

"Release" means: write 0, but only if we set the pause (see Ownership). "Pause" means: write 1 if it reads 0.

| Hold | Plugged in? | Limiter | Capacity | Action |
|---|---|---|---|---|
| pause (when unplugged: for under 7 min) | any | any | any | pause (kept) |
| none | no | any | any | release |
| none | yes | off | any | release |
| none | yes | on | at or above the pause level | pause |
| none | yes | on | at or below the resume level | release |
| none | yes | on | in between | nothing |

**Raising the pause level** is a special case: if the limiter had paused charging and the battery is now below the new, higher level, charging resumes at once instead of waiting for the resume level. This check happens once, when the level is raised. Lowering a level, or changing something else, never releases a pause by itself.

A pass runs every 30 s, and immediately when the settings file changes (the loop checks the file's stat every 2 s). At 2.65 A the battery gains about 1% per 105 s, so a 30 s gap overshoots by at most about 0.3%.

Modes reported to the page: `charging`, `paused` (ours), `device_paused`, `hold_pause`, `off`, `unplugged`, `error`.

A hold is honoured only if its `boot` field equals the current boot id (so it ends on reboot) and its `id` has not been released. Releasing is recorded in `/run/frame-battery/state.json`, so a released hold never comes back, and a new tap creates a new id.

When the service stops (SIGTERM handler, and `ExecStopPost` for crashes), it releases a pause it owns, so charging is not left paused by a service that is no longer running.

## Validation (identical in `root/limiter.py` and `backend.py`; `tests/test_backend.py` checks they agree)

- pause level: whole number 50 to 100
- resume level: whole number 40 up to *pause level minus 5*
- `enabled`: true or false
- `hold`: optional; mode `pause` (the only one), `id` of 1 to 40 characters from `A-Za-z0-9_.-`, `boot` a hex-and-dash string
- the file must be a regular file of at most 4096 bytes, opened without following symlinks

A rejected file is ignored. The last good settings stay in force, the reason goes to the log and to the page's banner.

## Trust boundary

The only user-writable input to the root process is `limit.json`, read as data and range-checked. Whatever it says, the worst outcome is that charging is paused at a level of 50% or higher, or not paused by this service. It can never make the service force charging on. The root script is copied to `/var/lib/frame-battery/` at install and runs from there, never from `~` (which the user and every plugin can write). The install and swap scripts are run by hand with `sudo`; read them first.

## What the charger does with `charging_pause`

The limiter writes only `charging_pause`. Writing `constant_charge_voltage` or `constant_charge_current` is undone by Valve's charger daemon within about 10 ms, so they cannot hold a limit (Valve's daemon manages the charger's current and voltage settings). `charging_pause` was observed not to be reverted during an 18-minute pause.

## Performance

One pass reads three small files: about 0.7 ms of CPU, so about 0.002% of a core at one pass per 30 s. The settings check is one `stat()` every 2 s. For comparison, a timer that starts a new shell script each time cost about 21 ms per run.

## Input volts and amps: measured, not negotiated

The charger daemon publishes the USB-PD **contract** (`/run/deckardcharger/typec_contract`, for example 15000 mV and 3000 mA). That is what the adapter agreed to offer, and it never changes while plugged in. The page shows the **measured** input instead, read from the PMIC's IIO channels (already in micro-units; the device number is not fixed, so the backend searches for the channel names):

| Channel | Meaning | Checked against the daemon's own measurement |
|---|---|---|
| `in_voltage_pm8550b_usb_sns_v_div_16_input` | USB input voltage | 15.03 V here, daemon 15.0 V |
| `in_current_pm8550b_iin_fb_input` | input current | 0.25 to 0.29 A here, daemon 0.28 A |

The contract is shown under Details ("Adapter agreed 15.00 V up to 3.00 A"). The input power under Details is measured volts times measured amps. A neighbouring channel, `iin_smb`, reads about 2.7 A at the same time and did not match the daemon's input current, so it is not used.

## Two percentages: the battery's own and Steam's

The levels and the big number on the page are the **battery's own reading** (the fuel gauge's `capacity`), which is the real state of charge and is stable across OS updates. Steam shows a different number: the charger daemon publishes its own `battery_percent` (`/run/deckardcharger/battery_percent`), and Steam, the status LED and the power monitor use that.

For the internal battery the daemon's number is exact integer maths, read from its code (OS 0.4.5, `deckard_charge_daemon`): `steam = gauge * 100 / 90`, rounded down, and any gauge reading of 91 or more is 100. In other words the gauge's **90% is Steam's 100%**:

| Gauge | 30 | 50 | 70 | 80 | 85 | 87 | 89 | 90 | 91 to 100 |
|---|---|---|---|---|---|---|---|---|---|
| Steam | 33 | 55 | 77 | 88 | 94 | 96 | 98 | 100 | 100 |

Consequences:
- The last ten gauge points are squashed into one Steam value, so Steam shows "100%" while the battery is still charging towards 100 (the gauge has been seen at 97 to 99 while plugged in).
- Steam's numbers are coarser: 49, 59, 69, 79, 89 and 99 never appear.
- A level set in Steam's units could never go above gauge 90, and "100" would not mean "no limit". That is why the levels stay in the battery's own units.

So the page shows Steam's number in brackets next to the big number, and each level's Steam equivalent under it, for example `Pause at 85%  (Steam 94%)`. The Details panel starts with a short note explaining the difference.

**Staying honest if the formula changes.** The page's copy of the formula is checked against the daemon's live number (`ok` in the backend's `steam` field, with a tolerance of 2 because the two files update a moment apart). If they disagree, for instance after an OS update changes the daemon, the level equivalents are hidden and only the daemon's real number is shown. If the daemon's number cannot be read, nothing about Steam is shown. The limiter itself never uses Steam's number.

## Packaging and Framey's zip installer

Framey can install a plugin from an https zip. Facts about its installer (read from `framey.py`) that shape this project:

- It writes unpacked files with a plain `open()`, so **nothing is executable** afterwards. The install scripts therefore never rely on the executable bit: they call each other through `bash`, and the documented command is `sudo bash <plugin folder>/install.sh`.
- It accepts `plugin.json` at the top of the zip or inside **one** top folder, so GitHub's automatic archive also installs. Limits: the zip at most 5 MB, at most 500 entries, 5 MB per file, 20 MB unpacked, paths at most 8 levels, no `..`, no absolute paths, no backslashes. The plugin id comes from `plugin.json` (`battery`).
- It refuses to replace a plugin that is a **symlink** ("remove the link first"), so someone who linked the page must `./link-plugin.sh --unlink` before a zip install.
- It installs only the page and backend. The root limiter is installed by `install.sh`. When the install script runs from inside Framey's plugin folder, the page folder is already in place, so linking is reported as "already in place".
- `make-zip.py` builds the zip from an explicit list of files (no tests, nothing local), with fixed timestamps and a fixed order so the same files give the same bytes, and checks the result with a copy of Framey's rules. A separate test (kept out of the repository because it needs a local Framey) runs Framey's real `install_zip` against the zip.

**The one-line installer (`get.sh`)** downloads GitHub's archive of a tag, branch or commit, runs the archive's own `make-zip.py` so exactly the allowlisted files are kept (and Framey's rules are checked), unpacks them into `~/framey/plugins/battery` by staging next to the destination and swapping, and runs `sudo bash install.sh`. It refuses to replace a symlinked plugin (as Framey does), refuses to run as root, asks before changing anything (on `/dev/tty`, so it works when piped; `--yes` skips), and does all its work inside one function called on the last line, so a truncated download does nothing. It rejects archives with unsafe paths, more than one top folder, or a missing project file, before touching anything. The repository name is a single placeholder, `OWNER/frame-battery`, in `get.sh` and the README; `./set-repo.sh owner/name` replaces it and `./set-repo.sh --check` reports any left.

The backend's banner names the real plugin folder, with `~` for the home folder, so it is right for a zip install, a link or a clone.

**Trust boundary.** The install scripts run as root from the plugin folder, which the user (and any other plugin running as the user) can write. Anything able to edit `install.sh` before you run it with `sudo` would run as root. The running limiter is not affected: it runs from a root-owned copy in `/var/lib/frame-battery/`. This is the same boundary Fan Control documents for its own install scripts; read the scripts before running them.
