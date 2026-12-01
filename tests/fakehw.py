# SPDX-License-Identifier: GPL-2.0-only
"""A fake /sys/class/power_supply tree for the tests."""
import os

BAT = "max1720x_bat_7-36"
CHG = "pm8550b-charger"


class FakeHW:
    def __init__(self, root, cap=50, online=1, pause=0):
        self.root = str(root)
        self.sysfs = os.path.join(self.root, "sys")
        self.run = os.path.join(self.root, "run")
        self.config = os.path.join(self.root, "home", "limit.json")
        self.log = os.path.join(self.root, "frame-battery.log")
        self.typec = os.path.join(self.root, "typec_contract")
        self.iio = os.path.join(self.root, "iio")
        self.steam = os.path.join(self.root, "battery_percent")
        self.boot = os.path.join(self.root, "boot_id")
        for d in (os.path.join(self.sysfs, BAT), os.path.join(self.sysfs, CHG), self.run, os.path.dirname(self.config)):
            os.makedirs(d, exist_ok=True)
        self.put(BAT, "capacity", cap)
        self.put(BAT, "voltage_now", 8022500)
        self.put(BAT, "current_now", 2652500)
        self.put(BAT, "temp", 323)
        self.put(BAT, "status", "Charging")
        self.put(BAT, "health", "Good")
        self.put(BAT, "cycle_count", 42)
        self.put(BAT, "time_to_full_now", 5158)
        self.put(BAT, "time_to_empty_now", 0)
        self.put(CHG, "online", online)
        self.put(CHG, "charging_pause", pause)
        self.put(CHG, "status", "Charging")
        self.put(CHG, "charge_type", "Standard")
        self.put(CHG, "charging_enable", 1)
        self.set_input(15028016, 292359)
        self.set_steam(cap)
        with open(self.typec, "w") as f:
            f.write("Valid=1, Voltage=15000mV, Current=3000mA")
        with open(self.boot, "w") as f:
            f.write("11111111-2222-3333-4444-555555555555\n")

    def set_input(self, uv, ua):
        """The measured USB input (micro-volts, micro-amps), as two IIO channels on a device whose number is not fixed."""
        d = os.path.join(self.iio, "iio:device0")
        os.makedirs(d, exist_ok=True)
        for name, v in (("in_voltage_pm8550b_usb_sns_v_div_16_input", uv), ("in_current_pm8550b_iin_fb_input", ua)):
            if v is None:
                if os.path.exists(os.path.join(d, name)):
                    os.remove(os.path.join(d, name))
            else:
                with open(os.path.join(d, name), "w") as f:
                    f.write("%d\n" % v)

    def put(self, dev, name, value):
        with open(os.path.join(self.sysfs, dev, name), "w") as f:
            f.write(str(value) + "\n")

    def get(self, dev, name):
        with open(os.path.join(self.sysfs, dev, name)) as f:
            return f.read().strip()

    @property
    def pause(self):
        return int(self.get(CHG, "charging_pause"))

    def set_steam(self, cap, raw=None):
        """The charger daemon's own percentage file, which follows the gauge by its integer formula unless raw text is given."""
        t = cap * 100
        with open(self.steam, "w") as f:
            f.write(raw if raw is not None else "%.1f\n" % (100 if t > 9089 else t // 90))

    def set(self, cap=None, online=None, pause=None):
        if cap is not None:
            self.put(BAT, "capacity", cap)
            self.set_steam(cap)
        if online is not None:
            self.put(CHG, "online", online)
        if pause is not None:
            self.put(CHG, "charging_pause", pause)

    def write_config(self, obj):
        import json
        with open(self.config, "w") as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))

    @property
    def boot_id(self):
        with open(self.boot) as f:
            return f.read().strip()
