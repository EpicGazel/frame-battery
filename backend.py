# SPDX-License-Identifier: GPL-2.0-only
"""Backend of the Framey "Battery Limit" plugin. Runs as the user inside Framey's loader.

It never needs root: it reads the battery and charger from sysfs, reads the limiter's status file, and writes the user's
settings file (~/.config/frame-battery/limit.json). The root limiter (root/limiter.py) picks that file up and applies it.

Everything here is quick and non-blocking, as Framey requires of backends. The validation rules are the same as the
limiter's; tests/test_backend.py checks that the two agree.
"""
import json
import os
import pathlib
import re
import time
import uuid

LIMITER_VERSION = "0.3.0"
PAUSE_MIN, PAUSE_MAX = 50, 100
RESUME_MIN = 40
GAP = 5
STALE_S = 90
HOLD_MODES = ("pause",)
LOG_LINES = 6
MAX_CONFIG_BYTES = 4096
DEFAULTS = {"enabled": True, "pause": 90, "resume": 85}
ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
BOOT_RE = re.compile(r"^[0-9a-fA-F-]{1,64}$")


def install_command():
    """The command that installs or updates the limiter, with this plugin's real folder (a zip install, a link, or a clone).
    A zip install does not keep the executable bit, so it is run through bash."""
    here = os.path.dirname(os.path.realpath(__file__))
    home = str(pathlib.Path.home())
    if here == home or here.startswith(home + os.sep):
        here = "~" + here[len(home):]
    return "sudo bash %s/install.sh" % here


def paths():
    e = os.environ.get
    return {
        "sysfs": e("FB_SYSFS", "/sys/class/power_supply"),
        "run": e("FB_RUN", "/run/frame-battery"),
        "config": e("FB_CONFIG", str(pathlib.Path.home() / ".config/frame-battery/limit.json")),
        "log": e("FB_LOG", "/var/log/frame-battery.log"),
        "boot": e("FB_BOOT_ID", "/proc/sys/kernel/random/boot_id"),
        "typec": e("FB_TYPEC", "/run/deckardcharger/typec_contract"),
        "iio": e("FB_IIO", "/sys/bus/iio/devices"),
        "steam": e("FB_STEAM", "/run/deckardcharger/battery_percent"),
    }


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate(raw):
    """Return (settings, None) or (None, reason). Same rules as root/limiter.py."""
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


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def num(path):
    v = read(path)
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def battery_dir(sysfs):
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


def boot_id(p):
    v = read(p["boot"])
    return v if v else "unknown"


def load_settings(p):
    """The user's settings file. Returns (settings, error). A missing file means the defaults."""
    try:
        size = os.stat(p["config"]).st_size
        if size > MAX_CONFIG_BYTES:
            return None, "settings file is too large"
        with open(p["config"]) as f:
            raw = json.load(f)
    except FileNotFoundError:
        return dict(DEFAULTS, hold=None), None
    except (OSError, ValueError):
        return None, "settings file is not readable or not valid JSON"
    return validate(raw)


def write_settings(p, cfg):
    d = os.path.dirname(p["config"])
    os.makedirs(d, exist_ok=True)
    tmp = p["config"] + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f)
    os.replace(tmp, p["config"])


def limiter_status(p):
    """(status dict or None, problem or None). Problem is set when the limiter looks down."""
    raw = read(os.path.join(p["run"], "status.json"))
    if raw is None:
        return None, "Limiter not running (no status file). Run: " + install_command()
    try:
        st = json.loads(raw)
    except ValueError:
        return None, "Limiter status unreadable"
    age = time.time() - float(st.get("ts", 0))
    if st.get("boot") != boot_id(p):
        return st, "Limiter status is from before the last reboot"
    if age > STALE_S:
        return st, "Limiter has not reported for %d s" % age
    if st.get("cfg_error"):
        return st, "Settings rejected: " + st["cfg_error"]
    return st, None


def steam_of(gauge):
    """The percentage Steam shows for a gauge reading: the charger daemon's integer maths for the internal battery
    (read from its code on OS 0.4.5): gauge * 100 / 90, rounded down, and anything from 91 up is 100."""
    t = gauge * 100
    return 100 if t > 9089 else t // 90


def steam_percent(p, cap):
    """The charger daemon's own battery percentage (what Steam shows), and whether our copy of its formula agrees with it.
    The equivalents the page shows for the levels are only trusted while ok is true (a small tolerance covers the daemon updating a moment later)."""
    raw = read(p["steam"])
    try:
        pct = int(round(float(raw)))
    except (TypeError, ValueError):
        return None
    if not 0 <= pct <= 100:
        return None
    return {"pct": pct, "ok": cap is not None and abs(pct - steam_of(cap)) <= 2}


def iio_value(p, name):
    """A measured value from the PMIC's IIO channels (already in micro-units), or None. The device number is not fixed."""
    try:
        for d in sorted(os.listdir(p["iio"])):
            v = num(os.path.join(p["iio"], d, name))
            if v is not None:
                return v
    except OSError:
        pass
    return None


def source(p):
    """The power source: what is flowing in now (measured) and what the adapter agreed to give (negotiated USB-PD contract)."""
    m = re.search(r"Valid=(\d+), Voltage=(\d+)mV, Current=(\d+)mA", read(p["typec"]) or "")
    neg = {"mv": int(m.group(2)), "ma": int(m.group(3))} if m and m.group(1) == "1" else None
    v = iio_value(p, "in_voltage_pm8550b_usb_sns_v_div_16_input")
    i = iio_value(p, "in_current_pm8550b_iin_fb_input")
    if neg is None and v is None and i is None:
        return None
    return {"mv": None if v is None else round(v / 1000), "ma": None if i is None else round(i / 1000),
            "neg_mv": neg and neg["mv"], "neg_ma": neg and neg["ma"]}


def log_tail(p):
    try:
        with open(p["log"], "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [ln for ln in data.splitlines() if ln.strip()][-LOG_LINES:]


def pending(cfg, st):
    if not st or not st.get("applied"):
        return True
    a = st["applied"]
    if (cfg["enabled"], cfg["pause"], cfg["resume"]) != (a.get("enabled"), a.get("pause"), a.get("resume")):
        return True
    h = cfg.get("hold")
    sh = st.get("hold")
    if h and h["boot"] == st.get("boot"):
        return not sh or sh.get("id") != h["id"]
    return bool(sh and sh.get("state") == "active")


def state():
    p = paths()
    bat = battery_dir(p["sysfs"])
    chg = os.path.join(p["sysfs"], "pm8550b-charger")
    cfg, cfg_err = load_settings(p)
    st, problem = limiter_status(p)
    online = read(os.path.join(chg, "online")) == "1"
    pause = num(os.path.join(chg, "charging_pause"))
    health_ok = bool(st) and problem is None
    notice = None
    if health_ok and st.get("version") != LIMITER_VERSION:
        notice = "Limiter %s is out of date (this page needs %s). Run: %s" % (st.get("version"), LIMITER_VERSION, install_command())
    if health_ok and st.get("mode"):
        mode = st["mode"]
    else:
        mode = "unplugged" if not online else ("paused" if pause == 1 else "charging")
    hold = None
    if st and st.get("hold") and st["hold"].get("state") == "active" and health_ok:
        hold = {"mode": st["hold"]["mode"], "release_in_s": st["hold"].get("release_in_s")}
    v, i = num(os.path.join(bat, "voltage_now")), num(os.path.join(bat, "current_now"))
    temp = num(os.path.join(bat, "temp"))
    return {
        "ts": time.time(),
        "ok": health_ok,
        "problem": "; ".join(x for x in (problem, cfg_err, notice) if x) or None,
        "mode": mode,
        "cfg": cfg or dict(DEFAULTS, hold=None),
        "applied": st.get("applied") if st else None,
        "pending": bool(cfg) and pending(cfg, st if health_ok else None),
        "hold": hold,
        "cap": num(os.path.join(bat, "capacity")),
        "steam": steam_percent(p, num(os.path.join(bat, "capacity"))),
        "online": online,
        "src": source(p) if online else None,
        "bat": {
            "status": read(os.path.join(bat, "status")),
            "mv": None if v is None else v // 1000,
            "ma": None if i is None else i // 1000,
            "w": None if v is None or i is None else round(v * i / 1e12, 1),
            "temp_c": None if temp is None else temp / 10,
            "health": read(os.path.join(bat, "health")),
            "cycles": num(os.path.join(bat, "cycle_count")),
            "to_full_s": num(os.path.join(bat, "time_to_full_now")),
            "to_empty_s": num(os.path.join(bat, "time_to_empty_now")),
        },
        "chg": {
            "status": read(os.path.join(chg, "status")),
            "type": read(os.path.join(chg, "charge_type")),
            "pause": pause,
            "enable": num(os.path.join(chg, "charging_enable")),
        },
        "log": log_tail(p),
        "limiter": st.get("version") if st else None,
    }


def set_levels(arg):
    p = paths()
    cfg, err = load_settings(p)
    if cfg is None:
        cfg = dict(DEFAULTS, hold=None)
    if not isinstance(arg, dict):
        return {"error": "bad request"}
    new = dict(cfg)
    for k in ("enabled", "pause", "resume"):
        if k in arg:
            new[k] = arg[k]
    new, err = validate(new)
    if err:
        return {"error": err}
    write_settings(p, new)
    return {"ok": True, "cfg": new}


def set_hold(arg):
    p = paths()
    cfg, err = load_settings(p)
    if cfg is None:
        cfg = dict(DEFAULTS, hold=None)
    if arg == "auto":
        cfg["hold"] = None
    elif arg in HOLD_MODES:
        cfg["hold"] = {"mode": arg, "id": uuid.uuid4().hex[:16], "boot": boot_id(p)}
    else:
        return {"error": "unknown hold"}
    cfg, err = validate(cfg)
    if err:
        return {"error": err}
    write_settings(p, cfg)
    return {"ok": True, "cfg": cfg}


async def call(method, arg):
    if method == "state":
        return state()
    if method == "set":
        return set_levels(arg)
    if method == "hold":
        return set_hold(arg)
    return {"error": "unknown method"}
