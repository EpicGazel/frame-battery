# SPDX-License-Identifier: GPL-2.0-only
import contextlib
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from fakehw import FakeHW  # noqa: E402

LIMITER = os.path.join(ROOT, "root", "limiter.py")
spec = importlib.util.spec_from_file_location("limiter", LIMITER)
limiter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(limiter)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hw = FakeHW(self.tmp.name)
        self.t = [1000.0]

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, boot=None, write=True):
        return limiter.Limiter(self.hw.config, self.hw.sysfs, self.hw.run, self.hw.log, boot or self.hw.boot_id,
                               write=write, clock=lambda: self.t[0], wall=lambda: 1.7e9 + self.t[0])

    def hold(self, mode, hid="h1", boot=None):
        return {"mode": mode, "id": hid, "boot": boot or self.hw.boot_id}

    def log_text(self):
        try:
            with open(self.hw.log) as f:
                return f.read()
        except FileNotFoundError:
            return ""


class Hysteresis(Base):
    def test_default_levels_are_85_90(self):
        self.assertEqual((limiter.DEFAULTS["resume"], limiter.DEFAULTS["pause"]), (85, 90))

    def test_pause_and_resume_with_hysteresis(self):
        lim = self.make()
        for cap, expect in [(80, 0), (89, 0), (90, 1), (95, 1), (88, 1), (86, 1), (85, 0), (87, 0), (89, 0), (90, 1)]:
            self.hw.set(cap=cap)
            lim.once()
            self.assertEqual(self.hw.pause, expect, "cap %d" % cap)

    def test_custom_levels(self):
        self.hw.write_config({"pause": 70, "resume": 60})
        lim = self.make()
        self.hw.set(cap=70); lim.once(); self.assertEqual(self.hw.pause, 1)
        self.hw.set(cap=61); lim.once(); self.assertEqual(self.hw.pause, 1)
        self.hw.set(cap=60); lim.once(); self.assertEqual(self.hw.pause, 0)

    def test_unplugging_releases_our_pause_and_the_limiter_is_idle(self):
        lim = self.make()
        self.hw.set(cap=95); lim.once(); self.assertEqual(self.hw.pause, 1)
        self.hw.set(online=0)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (0, "unplugged"))

    def test_limiter_off_releases_our_pause_and_never_pauses(self):
        lim = self.make()
        self.hw.set(cap=99); lim.once(); self.assertEqual(self.hw.pause, 1)
        self.hw.write_config({"enabled": False})
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (0, "off"))
        self.hw.set(cap=100); lim.once()
        self.assertEqual(self.hw.pause, 0)

    def test_writes_only_on_change(self):
        lim = self.make()
        self.hw.set(cap=88)
        lim.once(); lim.once()
        self.assertNotIn("pause=", self.log_text())

    def test_unreadable_hardware_writes_nothing(self):
        lim = self.make()
        os.remove(os.path.join(self.hw.sysfs, "max1720x_bat_7-36", "capacity"))
        self.hw.set(pause=1)
        st = lim.once()
        self.assertEqual((st["mode"], self.hw.pause), ("error", 1))

    def test_battery_discovery_fallback(self):
        os.rename(os.path.join(self.hw.sysfs, "max1720x_bat_7-36"), os.path.join(self.hw.sysfs, "max1720x_bat_7-76"))
        lim = self.make()
        self.hw.put("max1720x_bat_7-76", "capacity", 91)
        lim.once()
        self.assertEqual(self.hw.pause, 1)


class LimiterSwitch(Base):
    """Off turns the automatic levels off. A manual pause hold is separate and still works."""

    def test_off_releases_our_automatic_pause_and_stops_pausing(self):
        lim = self.make(); self.hw.set(cap=99); lim.once()
        self.assertEqual(self.hw.pause, 1)
        self.hw.write_config({"enabled": False})
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (0, "off"))
        self.hw.set(cap=100); lim.once()
        self.assertEqual(self.hw.pause, 0)

    def test_a_manual_pause_hold_works_while_the_limiter_is_off(self):
        self.hw.write_config({"enabled": False, "hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"], st["owns_pause"]), (1, "hold_pause", True))
        self.hw.write_config({"enabled": False}); os.utime(self.hw.config, (5, 5))     # released again
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (0, "off"))

    def test_the_hold_survives_switching_the_limiter_off_and_on(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60); lim.once()
        for enabled, stamp in ((False, 5), (True, 6)):
            self.hw.write_config({"enabled": enabled, "hold": self.hold("pause")}); os.utime(self.hw.config, (stamp, stamp))
            st = lim.once()
            self.assertEqual((self.hw.pause, st["mode"]), (1, "hold_pause"), "enabled=%s" % enabled)

    def test_while_off_nothing_automatic_is_written_at_any_level(self):
        self.hw.write_config({"enabled": False})
        lim = self.make()
        for cap in (20, 80, 89, 90, 99, 100):
            self.hw.set(cap=cap); lim.once()
            self.assertEqual(self.hw.pause, 0, cap)
        self.assertNotIn("pause=", self.log_text())

    def test_off_never_touches_a_device_pause(self):
        self.hw.write_config({"enabled": False})
        lim = self.make(); self.hw.set(cap=50, pause=1)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (1, "device_paused"))

    def test_switching_on_again_applies_the_levels(self):
        self.hw.write_config({"enabled": False})
        lim = self.make(); self.hw.set(cap=95); lim.once(); self.assertEqual(self.hw.pause, 0)
        self.hw.write_config({"enabled": True}); os.utime(self.hw.config, (7, 7))
        lim.once()
        self.assertEqual(self.hw.pause, 1)


class RaisingTheLevel(Base):
    """Raising the pause level resumes charging at once if the battery is now below it, instead of waiting for the resume level."""

    def paused_at(self, cap, levels):
        self.hw.write_config(levels)
        lim = self.make(); self.hw.set(cap=cap); lim.once()
        return lim

    def change(self, lim, levels, stamp):
        self.hw.write_config(levels); os.utime(self.hw.config, (stamp, stamp))
        return lim.once()

    def test_raising_the_pause_level_resumes_charging_straight_away(self):
        lim = self.paused_at(87, {"pause": 80, "resume": 75})
        self.assertEqual(self.hw.pause, 1)
        st = self.change(lim, {"pause": 90, "resume": 75}, 5)
        self.assertEqual((self.hw.pause, st["mode"], st["owns_pause"]), (0, "charging", False))
        self.assertIn("pause level raised to 90%: resumed charging at 87%", self.log_text())

    def test_it_still_pauses_at_the_new_level(self):
        lim = self.paused_at(87, {"pause": 80, "resume": 75})
        self.change(lim, {"pause": 90, "resume": 75}, 5)
        self.hw.set(cap=90); lim.once()
        self.assertEqual(self.hw.pause, 1)

    def test_a_raise_that_is_still_at_or_below_the_battery_keeps_it_paused(self):
        lim = self.paused_at(87, {"pause": 80, "resume": 75})
        st = self.change(lim, {"pause": 85, "resume": 75}, 5)
        self.assertEqual((self.hw.pause, st["mode"]), (1, "paused"))

    def test_lowering_or_leaving_the_level_does_not_release(self):
        lim = self.paused_at(92, {"pause": 90, "resume": 80})
        for levels, stamp in (({"pause": 85, "resume": 80}, 5), ({"pause": 85, "resume": 70}, 6), ({"pause": 85, "resume": 70, "enabled": True}, 7)):
            st = self.change(lim, levels, stamp)
            self.assertEqual((self.hw.pause, st["mode"]), (1, "paused"), levels)

    def test_the_battery_between_the_levels_stays_paused_without_a_change(self):
        lim = self.paused_at(92, {"pause": 90, "resume": 80})
        self.hw.set(cap=85)                      # drained into the band: hysteresis keeps it paused
        for _ in range(3):
            self.assertEqual(lim.once()["mode"], "paused")

    def test_the_check_happens_once_not_on_every_pass(self):
        lim = self.paused_at(87, {"pause": 80, "resume": 75})
        self.change(lim, {"pause": 90, "resume": 75}, 5)       # resumed
        self.hw.set(cap=92); lim.once(); self.assertEqual(self.hw.pause, 1)
        self.hw.set(cap=88); lim.once()                         # back in the band, no new raise: stays paused
        self.assertEqual(self.hw.pause, 1)

    def test_a_raise_does_not_touch_a_pause_hold_or_a_device_pause(self):
        self.hw.write_config({"pause": 80, "resume": 75, "hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=87); lim.once()
        st = self.change(lim, {"pause": 90, "resume": 75, "hold": self.hold("pause")}, 5)
        self.assertEqual((self.hw.pause, st["mode"]), (1, "hold_pause"))
        self.setUp()
        lim = self.paused_at(50, {"pause": 80, "resume": 75}); self.hw.set(pause=1)       # a pause we did not set
        st = self.change(lim, {"pause": 90, "resume": 75}, 5)
        self.assertEqual((self.hw.pause, st["mode"]), (1, "device_paused"))

    def test_raising_the_resume_level_above_the_battery_also_resumes(self):
        lim = self.paused_at(92, {"pause": 90, "resume": 80})
        self.hw.set(cap=87); lim.once()                                     # drained into the band: still paused
        st = self.change(lim, {"pause": 90, "resume": 85}, 5)
        self.assertEqual((self.hw.pause, st["mode"]), (1, "paused"), "87 is above resume 85: still waiting")
        st = self.change(lim, {"pause": 95, "resume": 90}, 6)
        self.assertEqual((self.hw.pause, st["mode"]), (0, "charging"), "87 is now at or below resume 90")


class Ownership(Base):
    """The limiter only undoes a pause it set itself; it never forces charging on."""

    def test_a_pause_we_did_not_set_is_left_alone_even_far_below_the_resume_level(self):
        lim = self.make(); self.hw.set(cap=50, pause=1)
        st = lim.once(); lim.once()
        self.assertEqual((self.hw.pause, st["mode"], st["owns_pause"]), (1, "device_paused", False))
        self.assertNotIn("resumed", self.log_text())

    def test_a_device_pause_is_left_alone_when_unplugged_or_when_the_limiter_is_off(self):
        lim = self.make(); self.hw.set(cap=50, pause=1, online=0)
        self.assertEqual((lim.once()["mode"], self.hw.pause), ("unplugged", 1))
        self.hw.set(online=1); self.hw.write_config({"enabled": False})
        self.assertEqual((lim.once()["mode"], self.hw.pause), ("device_paused", 1))

    def test_never_writes_a_zero_it_does_not_own(self):
        lim = self.make()
        for cap in (30, 60, 85, 87, 90, 99):
            self.hw.set(cap=cap, pause=1); lim.once()
            self.assertEqual(self.hw.pause, 1, "cap %d" % cap)
        self.assertNotIn("resumed", self.log_text())

    def test_we_own_the_pause_we_set_and_release_it(self):
        lim = self.make(); self.hw.set(cap=92)
        self.assertTrue(lim.once()["owns_pause"])
        self.hw.set(cap=84)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"], st["owns_pause"]), (0, "charging", False))

    def test_a_pause_cleared_by_the_device_is_noticed(self):
        lim = self.make(); self.hw.set(cap=92); lim.once()
        self.hw.set(pause=0)
        st = lim.once()                                   # still at 92%: we pause again, and own it again
        self.assertEqual((self.hw.pause, st["owns_pause"]), (1, True))
        self.assertIn("cleared by the device", self.log_text())
        self.hw.set(pause=0, cap=88)
        st = lim.once()                                   # between the levels: nothing to do, nothing owned
        self.assertEqual((self.hw.pause, st["owns_pause"]), (0, False))

    def test_the_charger_clearing_the_flag_on_unplug_is_not_fought(self):
        lim = self.make(); self.hw.set(cap=92); lim.once()
        self.hw.set(online=0, pause=0)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["owns_pause"]), (0, False))

    def test_release_on_stop_only_touches_our_pause(self):
        lim = self.make(); self.hw.set(cap=50, pause=1); lim.once()
        lim.release(); self.assertEqual(self.hw.pause, 1, "a device pause survives the service stopping")
        lim2 = self.make(); self.hw.set(cap=95, pause=0); lim2.once(); self.assertEqual(self.hw.pause, 1)
        lim2.release(); self.assertEqual(self.hw.pause, 0)

    def test_adopt_takes_over_an_existing_pause_once(self):
        lim = self.make(); self.hw.set(cap=80, pause=1)
        self.assertTrue(lim.adopt())
        lim.once()
        self.assertEqual(self.hw.pause, 0, "an adopted pause is released like our own")
        self.assertFalse(self.make().adopt(), "nothing to adopt when charging is not paused")

    def test_ownership_survives_a_service_restart_but_not_a_reboot(self):
        lim = self.make(); self.hw.set(cap=95); lim.once()
        self.hw.set(cap=80)
        self.make().once()
        self.assertEqual(self.hw.pause, 0, "same boot: still ours, so it is released")
        self.hw.set(cap=95); self.make().once(); self.assertEqual(self.hw.pause, 1)
        self.hw.set(cap=80)
        st = self.make(boot="another-boot").once()
        self.assertEqual((self.hw.pause, st["mode"]), (1, "device_paused"), "after a reboot nothing is assumed to be ours")

    def test_a_hold_over_a_device_pause_does_not_take_ownership(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=50, pause=1)
        self.assertFalse(lim.once()["owns_pause"])
        self.hw.write_config({}); os.utime(self.hw.config, (3, 3))
        lim.once()
        self.assertEqual(self.hw.pause, 1, "releasing the hold does not release the device's pause")


class Holds(Base):
    def test_pause_hold_pauses_at_low_capacity(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=40)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"], st["hold"]["state"], st["owns_pause"]), (1, "hold_pause", "active", True))

    def test_back_to_auto_releases_our_hold_pause(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60); lim.once()
        self.hw.write_config({}); os.utime(self.hw.config, (1, 1))
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (0, "charging"))

    def test_back_to_auto_above_the_resume_level_keeps_the_limiters_pause(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=88); lim.once()
        self.hw.write_config({}); os.utime(self.hw.config, (1, 1))
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (1, "paused"))

    def test_hold_from_another_boot_is_ignored(self):
        self.hw.write_config({"hold": self.hold("pause", boot="deadbeef")})
        lim = self.make(); self.hw.set(cap=40)
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"], st["hold"]), (0, "charging", None))

    def test_pause_hold_survives_unplug_for_exactly_7_minutes(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60, online=1); lim.once()
        self.hw.set(online=0); lim.once()
        self.assertEqual(self.hw.pause, 1)
        self.t[0] += 419
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"], st["hold"]["release_in_s"]), (1, "hold_pause", 1))
        self.t[0] += 1
        st = lim.once()
        self.assertEqual((self.hw.pause, st["mode"]), (0, "unplugged"))
        self.assertEqual(st["hold"]["state"], "released")
        self.assertIn("hold released after 7 min unplugged", self.log_text())

    def test_released_hold_stays_released_after_replug(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60, online=0); lim.once()
        self.t[0] += 500; lim.once()
        self.hw.set(online=1); lim.once()
        self.assertEqual(self.hw.pause, 0)

    def test_replug_within_7_minutes_keeps_the_hold(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60, online=0); lim.once()
        self.t[0] += 300; self.hw.set(online=1); lim.once()
        self.t[0] += 400; self.hw.set(online=0); lim.once()
        self.t[0] += 300
        self.assertEqual(lim.once()["mode"], "hold_pause")

    def test_new_hold_after_release_works(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60, online=0); lim.once(); self.t[0] += 500; lim.once()
        self.hw.write_config({"hold": self.hold("pause", hid="h2")}); os.utime(self.hw.config, (2, 2))
        self.hw.set(online=1); lim.once()
        self.assertEqual(self.hw.pause, 1)

    def test_unplug_timer_survives_a_service_restart_but_not_a_reboot(self):
        self.hw.write_config({"hold": self.hold("pause")})
        lim = self.make(); self.hw.set(cap=60, online=0); lim.once()
        self.t[0] += 400
        lim2 = self.make(); lim2.once()
        self.t[0] += 30
        self.assertEqual(lim2.once()["mode"], "unplugged")
        lim3 = self.make(boot="another-boot"); self.assertIsNone(lim3.state["unplug_since"])


class HostileSettings(Base):
    def run_with(self, content, make_link=False):
        lim = self.make()
        self.hw.set(cap=88, pause=0)
        if make_link:
            target = os.path.join(self.tmp.name, "target.json")
            with open(target, "w") as f:
                f.write(json.dumps({"pause": 100, "resume": 50}))
            os.symlink(target, self.hw.config)
        else:
            self.hw.write_config(content)
        lim.once()
        return lim

    def test_last_good_settings_are_kept_when_the_file_goes_bad(self):
        self.hw.write_config({"pause": 70, "resume": 60})
        lim = self.make(); self.hw.set(cap=75, pause=0); lim.once()
        self.assertEqual(self.hw.pause, 1)
        self.hw.write_config("{not json"); lim.once(); lim.once()
        self.assertEqual(lim.cfg["pause"], 70)
        self.assertEqual(self.log_text().count("settings rejected"), 1)
        self.assertIsNotNone(lim.last_status["cfg_error"])

    def test_bad_values_are_rejected(self):
        bad = [{"pause": 49}, {"pause": 101}, {"pause": 90, "resume": 88}, {"pause": 90, "resume": 86}, {"pause": 100, "resume": 96}, {"pause": 90, "resume": 39}, {"pause": True},
               {"pause": 90.0}, {"pause": "90"}, {"enabled": 1}, {"enabled": "yes"}, [], "x", 5,
               {"hold": "pause"}, {"hold": {"mode": "x", "id": "a", "boot": "b"}}, {"hold": {"mode": "charge", "id": "a", "boot": "ab"}},
               {"hold": {"mode": "pause", "id": "../etc", "boot": "ab"}}, {"hold": {"mode": "pause", "id": "a", "boot": "zz!"}},
               {"hold": {"mode": "pause", "id": "a" * 41, "boot": "ab"}}]
        for obj in bad:
            self.assertIsNotNone(limiter.validate(obj)[1], repr(obj))

    def test_valid_extremes_are_accepted(self):
        for obj in ({}, {"pause": 50, "resume": 40}, {"pause": 100, "resume": 95}, {"pause": 90, "resume": 85}, {"enabled": False, "extra": 1}):
            self.assertIsNone(limiter.validate(obj)[1], repr(obj))

    def test_symlinked_settings_are_refused(self):
        lim = self.run_with(None, make_link=True)
        self.assertEqual(lim.cfg["pause"], 90)
        self.assertIn("symlink", lim.cfg_error)

    def test_oversized_settings_are_refused(self):
        lim = self.run_with({"pad": "x" * 5000})
        self.assertEqual(lim.cfg_error, "settings file is too large")

    def test_directory_as_settings_is_refused(self):
        os.makedirs(self.hw.config)
        lim = self.make(); lim.once()
        self.assertIsNotNone(lim.cfg_error)

    def test_hostile_settings_cannot_pause_below_the_floor(self):
        lim = self.run_with({"pause": 1, "resume": 0})
        self.hw.set(cap=45, pause=0); lim.once()
        self.assertEqual(self.hw.pause, 0)

    def test_a_charge_hold_is_refused(self):
        lim = self.run_with({"hold": {"mode": "charge", "id": "x", "boot": self.hw.boot_id}})
        self.assertIn("hold mode", lim.cfg_error)


class Misc(Base):
    def test_status_file_contents(self):
        lim = self.make(); self.hw.set(cap=88, pause=0); lim.once()
        with open(os.path.join(self.hw.run, "status.json")) as f:
            st = json.load(f)
        self.assertEqual((st["mode"], st["cap"], st["online"], st["pause"], st["owns_pause"]), ("charging", 88, True, 0, False))
        self.assertEqual(st["applied"], {"enabled": True, "pause": 90, "resume": 85})
        self.assertEqual(st["boot"], self.hw.boot_id)
        self.assertEqual(oct(os.stat(os.path.join(self.hw.run, "status.json")).st_mode & 0o777), "0o644")
        self.hw.set(online=0); lim.once()
        self.assertEqual(oct(os.stat(os.path.join(self.hw.run, "state.json")).st_mode & 0o777), "0o600")

    def test_no_write_mode_touches_nothing(self):
        lim = self.make(write=False); self.hw.set(cap=95, pause=0)
        with contextlib.redirect_stderr(io.StringIO()):
            st = lim.once()
        self.assertEqual(self.hw.pause, 0, "hardware untouched")
        self.assertEqual(st["mode"], "paused", "reports the state it would set")
        self.assertEqual(os.listdir(self.hw.run), [])
        self.assertFalse(os.path.exists(self.hw.log))

    def test_write_failure_is_logged_not_raised(self):
        lim = self.make(); self.hw.set(cap=95)
        p = os.path.join(self.hw.sysfs, "pm8550b-charger", "charging_pause")
        os.remove(p); os.makedirs(p)
        lim.once()
        self.assertIn("battery or charger not readable", self.log_text())

    def test_log_rotation(self):
        lim = self.make()
        with open(self.hw.log, "w") as f:
            f.write(("x" * 99 + "\n") * 3000)
        lim.log("new line")
        self.assertLess(os.path.getsize(self.hw.log), limiter.LOG_KEEP + 200)
        self.assertTrue(self.log_text().rstrip().endswith("new line"))

    def test_release_with_nothing_to_release_does_nothing(self):
        lim = self.make(); lim.release()
        self.assertEqual(self.hw.pause, 0)
        self.assertFalse(os.path.exists(self.hw.log))


class Process(Base):
    def spawn(self, extra=()):
        return subprocess.Popen([sys.executable, LIMITER, "--config", self.hw.config, "--sysfs", self.hw.sysfs, "--run", self.hw.run,
                                 "--log", self.hw.log, "--boot-id", self.hw.boot_id, "--tick", "0.05", "--interval", "0.3", *extra],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_for(self, fn, secs=5):
        end = time.time() + secs
        while time.time() < end:
            if fn():
                return True
            time.sleep(0.05)
        return False

    def test_loop_reacts_to_capacity_and_settings_then_releases_on_sigterm(self):
        self.hw.set(cap=92, pause=0)
        p = self.spawn()
        try:
            self.assertTrue(self.wait_for(lambda: self.hw.pause == 1), "paused at 92%")
            self.hw.write_config({"pause": 100, "resume": 95})
            self.assertTrue(self.wait_for(lambda: self.hw.pause == 0), "resumed after the settings changed")
            self.hw.write_config({"hold": {"mode": "pause", "id": "x1", "boot": self.hw.boot_id}})
            self.assertTrue(self.wait_for(lambda: self.hw.pause == 1), "hold pause applied")
            self.assertTrue(os.path.exists(os.path.join(self.hw.run, "status.json")))
        finally:
            p.send_signal(signal.SIGTERM)
            p.wait(timeout=5)
        self.assertEqual(self.hw.pause, 0, "pause released when the service stops")
        self.assertIn("stopped", self.log_text())

    def test_loop_survives_a_failing_pass(self):
        p = self.spawn()
        try:
            self.assertTrue(self.wait_for(lambda: os.path.exists(os.path.join(self.hw.run, "status.json"))))
            os.remove(os.path.join(self.hw.sysfs, "max1720x_bat_7-36", "capacity"))
            time.sleep(0.8)
            self.assertIsNone(p.poll(), "process still alive")
            self.hw.put("max1720x_bat_7-36", "capacity", 95)
            self.assertTrue(self.wait_for(lambda: self.hw.pause == 1))
        finally:
            p.send_signal(signal.SIGTERM); p.wait(timeout=5)

    def cli(self, *args):
        return subprocess.run([sys.executable, LIMITER, *args, "--config", self.hw.config, "--sysfs", self.hw.sysfs, "--run", self.hw.run,
                               "--log", self.hw.log, "--boot-id", self.hw.boot_id], capture_output=True, text=True)

    def test_cli_adopt_release_and_print(self):
        self.hw.set(pause=1)
        r = self.cli("--release")
        self.assertEqual((r.returncode, self.hw.pause), (0, 1), "a pause that is not ours is not released")
        r = self.cli("--adopt")
        self.assertIn("adopted", r.stdout)
        r = self.cli("--release")
        self.assertEqual((r.returncode, self.hw.pause), (0, 0), "an adopted pause is ours")
        self.assertIn("nothing to adopt", self.cli("--adopt").stdout)
        self.hw.set(cap=95, pause=0)
        r = subprocess.run([sys.executable, LIMITER, "--once", "--no-write", "--print", "--config", self.hw.config, "--sysfs", self.hw.sysfs,
                            "--run", self.hw.run, "--boot-id", self.hw.boot_id], capture_output=True)
        self.assertEqual(self.hw.pause, 0)
        self.assertEqual(json.loads(r.stdout)["cap"], 95)


if __name__ == "__main__":
    unittest.main()
