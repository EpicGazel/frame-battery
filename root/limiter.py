#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""frame-battery limiter: the root half of the Framey "Battery Limit" plugin.

Runs as a long-lived systemd service. Every PASS_S seconds (and at once when the settings file changes) it reads the
battery and charger and may write the charger's charging_pause flag.

The one rule that matters: this service only ever UNDOES a pause that it set itself. It never forces charging on. If the
flag reads "paused" and this service did not set it (the device did, or another tool), it leaves it alone and reports
"device_paused". Ownership is remembered in the runtime directory, so it ends at reboot.

  unplugged            -> release our pause (limiter idle); a "pause" hold is kept for up to HOLD_RELEASE_S after unplug
  hold "pause"         -> pause (and keep paused), whether or not the limiter is switched on
  limiter switched off -> the automatic levels do nothing and our pause is released (a manual "pause" hold still works)
  otherwise            -> pause at capacity >= pause level; release our pause at capacity <= resume level (hysteresis).
                          Raising the pause level releases our pause at once if capacity is now below the new level.

The only user-writable input is the settings file (JSON). It is opened without following symlinks, must be a regular
file of at most MAX_CONFIG_BYTES, and every value is range-checked. A bad file is ignored and the last good settings stay
in force. Nothing outside the sysfs charging_pause file, the log, and the runtime directory is ever written.

Usage (normally started by frame-battery.service):
  limiter.py --config FILE            run the loop
  limiter.py --once --no-write --print   read the real hardware, print what it would do, write nothing
  limiter.py --release                release our pause, if we hold one (used when the service stops)
  limiter.py --adopt                  record that an existing pause is ours (used once, by install.sh --adopt, when replacing another limiter)
"""
import argparse
import errno
import json
import os
import re
import signal
import stat
import sys
import time

VERSION = "0.3.0"
DEFAULTS = {"enabled": True, "pause": 90, "resume": 85}
PAUSE_MIN, PAUSE_MAX = 50, 100
RESUME_MIN = 40
GAP = 5
HOLD_RELEASE_S = 420
TICK_S = 2
PASS_S = 30
MAX_CONFIG_BYTES = 4096
LOG_MAX = 256 * 1024
LOG_KEEP = 100 * 1024
HOLD_MODES = ("pause",)
ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
BOOT_RE = re.compile(r"^[0-9a-fA-F-]{1,64}$")


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate(raw):
    """Return (settings, None) or (None, reason). Missing keys take the defaults. Unknown keys are ignored."""
    if not isinstance(raw, dict):
        return None, "settings are not a JSON object"
    enabled = raw.get("enabled", DEFAULTS["enabled"])
    pause = raw.get("pause", DEFAULTS["pause"])
    resume = raw.get("resume", DEFAULTS["resume"])
    if not isinstance(enabled, bool):
        return None, "enabled must be true or false"
    if not _int(pause) or not PAUSE_MIN <= pause <= PAUSE_MAX:
        return None, "pause level must be a whole number from %d to %d" % (PAUSE_MIN, PAUSE_MAX)
    if not _int(resume) or not RESUME_MIN <= resume <= pause - GAP:
        return None, "resume level must be a whole number from %d to %d (pause level minus %d)" % (RESUME_MIN, pause - GAP, GAP)
    hold = raw.get("hold")
    if hold is not None:
        if not isinstance(hold, dict):
            return None, "hold must be an object"
        if hold.get("mode") not in HOLD_MODES:
            return None, "hold mode must be pause"
        if not isinstance(hold.get("id"), str) or not ID_RE.match(hold["id"]):
            return None, "hold id is invalid"
        if not isinstance(hold.get("boot"), str) or not BOOT_RE.match(hold["boot"]):
            return None, "hold boot id is invalid"
        hold = {"mode": hold["mode"], "id": hold["id"], "boot": hold["boot"]}
    return {"enabled": enabled, "pause": pause, "resume": resume, "hold": hold}, None


def load_config(path):
    """Return (settings, error, present). Never follows a symlink; never reads more than MAX_CONFIG_BYTES."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return None, None, False
    except OSError as e:
        why = "is a symlink" if e.errno == errno.ELOOP else e.strerror
        return None, "settings file not readable: %s" % why, True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "settings file is not a regular file", True
        if st.st_size > MAX_CONFIG_BYTES:
            return None, "settings file is too large", True
        data = os.read(fd, MAX_CONFIG_BYTES + 1)
    finally:
        os.close(fd)
    try:
        raw = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "settings file is not valid JSON", True
    cfg, err = validate(raw)
    return cfg, err, True


def rd(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def rd_int(path):
    v = rd(path)
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def find_battery(sysfs):
    """The fuel gauge directory: max1720x_bat_7-36 if present, otherwise the first max1720x_bat_* with a capacity."""
    pref = os.path.join(sysfs, "max1720x_bat_7-36")
    if os.path.exists(os.path.join(pref, "capacity")):
        return pref
    try:
        for name in sorted(os.listdir(sysfs)):
            if name.startswith("max1720x_bat_") and os.path.exists(os.path.join(sysfs, name, "capacity")):
                return os.path.join(sysfs, name)
    except OSError:
        pass
    return pref


def boot_clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def atomic_write(path, text, mode=0o644):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


class Limiter:
    def __init__(self, config, sysfs, run, log, boot_id, write=True, clock=boot_clock, wall=time.time):
        self.config_path = config
        self.bat = find_battery(sysfs)
        self.chg = os.path.join(sysfs, "pm8550b-charger")
        self.run_dir = run
        self.log_path = log
        self.boot_id = boot_id
        self.write = write
        self.clock = clock
        self.wall = wall
        self.cfg = dict(DEFAULTS, hold=None)
        self.cfg_error = None
        self.cfg_sig = None
        self.applied = None
        self.state = {"boot": boot_id, "unplug_since": None, "released": None, "we_paused": False}
        self.hold_seen = None
        self.last_log = None
        self.last_status = None
        self.stop = False
        self.recheck = False
        self._load_state()

    def log(self, msg):
        if msg == self.last_log:
            return
        self.last_log = msg
        line = "%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.wall())), msg)
        if not self.write:
            sys.stderr.write(line)
            return
        try:
            try:
                if os.stat(self.log_path).st_size > LOG_MAX:
                    with open(self.log_path, "rb") as f:
                        f.seek(-LOG_KEEP, os.SEEK_END)
                        tail = f.read()
                    tail = tail[tail.find(b"\n") + 1:]
                    with open(self.log_path, "wb") as f:
                        f.write(tail)
            except FileNotFoundError:
                pass
            with open(self.log_path, "a") as f:
                f.write(line)
        except OSError:
            pass

    def _state_path(self):
        return os.path.join(self.run_dir, "state.json")

    def _load_state(self):
        try:
            with open(self._state_path()) as f:
                s = json.load(f)
            if isinstance(s, dict) and s.get("boot") == self.boot_id:
                self.state = {"boot": self.boot_id, "unplug_since": s.get("unplug_since"), "released": s.get("released"), "we_paused": s.get("we_paused") is True}
        except (OSError, ValueError):
            pass

    def _save_state(self):
        if self.write:
            try:
                atomic_write(self._state_path(), json.dumps(self.state), 0o600)
            except OSError:
                pass

    def refresh_config(self, force=False):
        try:
            st = os.lstat(self.config_path)
            sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_mode)
        except OSError:
            sig = None
        if sig == self.cfg_sig and not force:
            return
        self.cfg_sig = sig
        cfg, err, present = load_config(self.config_path)
        if err:
            if err != self.cfg_error:
                self.log("settings rejected, keeping the last good ones: " + err)
            self.cfg_error = err
            return
        self.cfg_error = None
        if not present:
            cfg = dict(DEFAULTS, hold=None)
        if cfg != self.cfg:
            keep = (cfg["enabled"], cfg["pause"], cfg["resume"])
            if keep != (self.cfg["enabled"], self.cfg["pause"], self.cfg["resume"]) or self.applied is None:
                self.log("settings: limiter %s, pause at %d%%, resume at %d%%" % ("on" if cfg["enabled"] else "off", cfg["pause"], cfg["resume"]))
        if cfg["pause"] > self.cfg["pause"]:
            self.recheck = True          # the pause level was raised: charging that was waiting for it may resume now
        self.cfg = cfg

    def set_pause(self, value, why):
        path = os.path.join(self.chg, "charging_pause")
        if not self.write:
            self.log("would write charging_pause=%d (%s)" % (value, why))
            return value
        try:
            with open(path, "w") as f:
                f.write(str(value))
        except OSError as e:
            self.log("cannot write charging_pause: %s" % e.strerror)
            return rd_int(path)
        got = rd_int(path)
        if got == value:
            self.log("%s (pause=%d)" % (why, value))
        else:
            self.log("%s, but charging_pause reads %s" % (why, got))
        return got

    def set_ours(self, value):
        self.state["we_paused"] = value
        self._save_state()

    def adopt(self):
        """Record that an existing pause is ours. Used once, by install.sh --adopt, when taking over from another limiter."""
        if rd_int(os.path.join(self.chg, "charging_pause")) == 1:
            self.set_ours(True)
            self.log("adopted the existing pause")
            return True
        return False

    def active_hold(self, online, now):
        """The hold to honour now, or None. Releases a hold 7 minutes after unplug."""
        hold = self.cfg.get("hold")
        if not hold or hold["boot"] != self.boot_id or hold["id"] == self.state["released"]:
            return None
        if hold["id"] != self.hold_seen:
            self.hold_seen = hold["id"]
            self.log("hold: %s requested" % hold["mode"])
        since = self.state["unplug_since"]
        if not online and since is not None and now - since >= HOLD_RELEASE_S:
            self.state["released"] = hold["id"]
            self._save_state()
            self.log("hold released after %d min unplugged" % (HOLD_RELEASE_S // 60))
            return None
        return hold

    def once(self):
        self.refresh_config()
        now = self.clock()
        cap = rd_int(os.path.join(self.bat, "capacity"))
        online = rd(os.path.join(self.chg, "online"))
        pause_now = rd_int(os.path.join(self.chg, "charging_pause"))
        if cap is None or online not in ("0", "1") or pause_now is None:
            self.log("battery or charger not readable (capacity=%s online=%s charging_pause=%s)" % (cap, online, pause_now))
            return self.publish({"mode": "error", "error": "battery or charger not readable", "cap": cap, "online": None, "pause": pause_now})
        online = online == "1"
        if online and self.state["unplug_since"] is not None:
            self.state["unplug_since"] = None
            self._save_state()
        elif not online and self.state["unplug_since"] is None:
            self.state["unplug_since"] = now
            self._save_state()
        hold = self.active_hold(online, now)
        cfg = self.cfg
        ours = self.state["we_paused"]
        if pause_now == 0 and ours:
            self.set_ours(False)
            self.log("charging_pause was cleared by the device")
            ours = False
        # want: 1 = pause, 0 = release a pause of ours, None = leave it alone
        if hold:
            want, why, mode = 1, ("hold: paused charging" if online else "unplugged: pause hold kept"), "hold_pause"
        elif not online:
            want, why, mode = 0, "unplugged: released our pause", "unplugged"
        elif not cfg["enabled"]:
            want, why, mode = 0, "limiter off: released our pause", "off"
        elif cap >= cfg["pause"]:
            want, why, mode = 1, "capacity %d%% >= %d%%: paused charging" % (cap, cfg["pause"]), None
        elif cap <= cfg["resume"]:
            want, why, mode = 0, "capacity %d%% <= %d%%: resumed charging" % (cap, cfg["resume"]), None
        elif self.recheck and cap < cfg["pause"]:
            want, why, mode = 0, "pause level raised to %d%%: resumed charging at %d%%" % (cfg["pause"], cap), None
        else:
            want, why, mode = None, None, None
        self.recheck = False
        if want == 1 and pause_now == 0:
            pause_now = self.set_pause(1, why)
            if pause_now == 1:
                self.set_ours(True)
                ours = True
        elif want == 0 and pause_now == 1 and ours:
            pause_now = self.set_pause(0, why)
            if pause_now == 0:
                self.set_ours(False)
                ours = False
        if mode is None:
            mode = "charging" if pause_now != 1 else "paused" if ours else "device_paused"
        elif mode == "off" and pause_now == 1 and not ours:
            mode = "device_paused"
        self.applied = {"enabled": cfg["enabled"], "pause": cfg["pause"], "resume": cfg["resume"]}
        return self.publish({"mode": mode, "cap": cap, "online": online, "pause": pause_now, "hold": hold, "now": now})

    def publish(self, d):
        hold = d.pop("hold", None)
        now = d.pop("now", None)
        since = self.state["unplug_since"]
        h = self.cfg.get("hold")
        hold_state = None
        if h and h["boot"] == self.boot_id:
            released = h["id"] == self.state["released"]
            hold_state = {"id": h["id"], "mode": h["mode"], "state": "released" if released else "active"}
            if hold and since is not None and now is not None:
                hold_state["release_in_s"] = max(0, int(HOLD_RELEASE_S - (now - since)))
        status = dict(d, version=VERSION, ts=self.wall(), boot=self.boot_id, applied=self.applied, hold=hold_state, owns_pause=self.state["we_paused"],
                      cfg_error=self.cfg_error, unplugged_s=None if since is None or now is None else int(now - since))
        self.last_status = status
        if self.write:
            try:
                atomic_write(os.path.join(self.run_dir, "status.json"), json.dumps(status), 0o644)
            except OSError as e:
                self.log("cannot write status: %s" % e.strerror)
        return status

    def release(self):
        """Release a pause that we set. A pause we did not set is never touched."""
        if self.state["we_paused"] and rd_int(os.path.join(self.chg, "charging_pause")) == 1:
            if self.set_pause(0, "limiter stopped: released our pause") == 0:
                self.set_ours(False)

    def run(self, tick=TICK_S, interval=PASS_S):
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: setattr(self, "stop", True))
        self.log("started %s" % VERSION)
        next_pass = 0.0
        sig = None
        while not self.stop:
            t = self.clock()
            try:
                st = os.lstat(self.config_path)
                cur = (st.st_mtime_ns, st.st_size, st.st_ino)
            except OSError:
                cur = None
            if t >= next_pass or cur != sig:
                sig = cur
                next_pass = t + interval
                try:
                    self.once()
                except Exception as e:  # keep running whatever happens
                    self.log("pass failed: %s: %s" % (type(e).__name__, e))
            time.sleep(tick)
        self.release()
        self.log("stopped")


def read_boot_id():
    return rd("/proc/sys/kernel/random/boot_id") or "unknown"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default="/home/steamos/.config/frame-battery/limit.json")
    ap.add_argument("--sysfs", default="/sys/class/power_supply")
    ap.add_argument("--run", default="/run/frame-battery")
    ap.add_argument("--log", default="/var/log/frame-battery.log")
    ap.add_argument("--boot-id", default=None)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--print", action="store_true", dest="show")
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--adopt", action="store_true")
    ap.add_argument("--tick", type=float, default=TICK_S)
    ap.add_argument("--interval", type=float, default=PASS_S)
    a = ap.parse_args(argv)
    if not a.no_write:
        os.makedirs(a.run, mode=0o755, exist_ok=True)
    lim = Limiter(a.config, a.sysfs, a.run, a.log, a.boot_id or read_boot_id(), write=not a.no_write)
    if a.release:
        lim.release()
        return 0
    if a.adopt:
        print("adopted: the existing pause is now ours" if lim.adopt() else "nothing to adopt: charging is not paused")
        return 0
    if a.once:
        st = lim.once()
        if a.show:
            print(json.dumps(st, indent=1, sort_keys=True))
        return 0
    lim.run(a.tick, a.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
