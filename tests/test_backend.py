# SPDX-License-Identifier: GPL-2.0-only
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from fakehw import FakeHW  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


backend = load("fb_backend", os.path.join(ROOT, "backend.py"))
limiter = load("fb_limiter", os.path.join(ROOT, "root", "limiter.py"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hw = FakeHW(self.tmp.name)
        self.saved = dict(os.environ)
        os.environ.update({"FB_SYSFS": self.hw.sysfs, "FB_RUN": self.hw.run, "FB_CONFIG": self.hw.config,
                           "FB_LOG": self.hw.log, "FB_BOOT_ID": self.hw.boot, "FB_TYPEC": self.hw.typec, "FB_IIO": self.hw.iio, "FB_STEAM": self.hw.steam})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def status(self, **kw):
        st = {"mode": "charging", "cap": 50, "online": True, "pause": 0, "version": backend.LIMITER_VERSION, "ts": time.time(), "boot": self.hw.boot_id,
              "applied": {"enabled": True, "pause": 90, "resume": 85}, "hold": None, "cfg_error": None, "unplugged_s": None}
        st.update(kw)
        with open(os.path.join(self.hw.run, "status.json"), "w") as f:
            json.dump(st, f)

    def cfg(self):
        with open(self.hw.config) as f:
            return json.load(f)


class State(Base):
    def test_limiter_down_when_no_status_file(self):
        s = backend.state()
        self.assertFalse(s["ok"])
        self.assertIn("not running", s["problem"])
        self.assertEqual(s["mode"], "charging")

    def test_mode_falls_back_to_sysfs_flags_when_the_limiter_is_down(self):
        self.hw.set(pause=1); self.assertEqual(backend.state()["mode"], "paused")
        self.hw.set(online=0); self.assertEqual(backend.state()["mode"], "unplugged")

    def test_healthy_state(self):
        self.status(mode="paused")
        s = backend.state()
        self.assertTrue(s["ok"])
        self.assertEqual((s["mode"], s["cap"], s["online"]), ("paused", 50, True))
        self.assertEqual(s["src"], {"mv": 15028, "ma": 292, "neg_mv": 15000, "neg_ma": 3000})
        self.assertEqual(s["bat"]["w"], 21.3)
        self.assertEqual((s["bat"]["temp_c"], s["bat"]["cycles"], s["bat"]["health"]), (32.3, 42, "Good"))
        self.assertEqual(s["cfg"], {"enabled": True, "pause": 90, "resume": 85, "hold": None})

    def test_device_paused_mode_passes_through(self):
        self.status(mode="device_paused", owns_pause=False)
        self.assertEqual(backend.state()["mode"], "device_paused")

    def test_an_out_of_date_limiter_is_flagged_but_still_shown(self):
        self.status(version="0.1.0", mode="paused")
        s = backend.state()
        self.assertTrue(s["ok"], "its status is still usable")
        self.assertEqual(s["mode"], "paused")
        self.assertIn("out of date", s["problem"]); self.assertIn("0.1.0", s["problem"]); self.assertIn("install.sh", s["problem"])
        self.status()
        self.assertIsNone(backend.state()["problem"])

    def test_the_banner_says_exactly_what_to_run(self):
        self.assertIn("sudo bash ", backend.state()["problem"])          # limiter not running
        self.assertIn("/install.sh", backend.state()["problem"])
        self.status(version="0.1.0")
        self.assertIn("sudo bash ", backend.state()["problem"])          # out of date
        self.assertIn("out of date", backend.state()["problem"])

    def test_the_command_names_the_real_plugin_folder_and_shortens_the_home(self):
        here = os.path.dirname(os.path.realpath(backend.__file__))
        os.environ["HOME"] = os.path.dirname(here)
        self.assertEqual(backend.install_command(), "sudo bash ~/%s/install.sh" % os.path.basename(here))
        os.environ["HOME"] = "/somewhere/else"
        self.assertEqual(backend.install_command(), "sudo bash %s/install.sh" % here)

    def test_stale_status_is_a_problem(self):
        self.status(ts=time.time() - 200)
        s = backend.state()
        self.assertFalse(s["ok"]); self.assertIn("not reported", s["problem"])

    def test_status_from_another_boot_is_a_problem(self):
        self.status(boot="other")
        self.assertIn("reboot", backend.state()["problem"])

    def test_rejected_settings_are_reported(self):
        self.status(cfg_error="settings file is not valid JSON")
        s = backend.state()
        self.assertFalse(s["ok"]); self.assertIn("Settings rejected", s["problem"])

    def test_garbage_status_file(self):
        with open(os.path.join(self.hw.run, "status.json"), "w") as f:
            f.write("{")
        self.assertFalse(backend.state()["ok"])

    def test_the_source_shows_what_is_measured_not_just_what_was_negotiated(self):
        self.hw.set_input(14612345, 1760000)
        s = backend.state()["src"]
        self.assertEqual((s["mv"], s["ma"]), (14612, 1760), "live input follows the measurement")
        self.assertEqual((s["neg_mv"], s["neg_ma"]), (15000, 3000), "the agreed contract is reported separately")
        self.hw.set_input(15000000, 90000)
        self.assertEqual(backend.state()["src"]["ma"], 90)

    def test_source_when_a_part_is_missing(self):
        self.hw.set_input(None, None)
        s = backend.state()["src"]
        self.assertEqual((s["mv"], s["ma"], s["neg_mv"]), (None, None, 15000), "no measurement: the contract still shows")
        os.remove(self.hw.typec)
        self.assertIsNone(backend.state()["src"])
        self.hw.set_input(15000000, 100000)
        s = backend.state()["src"]
        self.assertEqual((s["mv"], s["ma"], s["neg_mv"], s["neg_ma"]), (15000, 100, None, None))

    def test_steams_number_is_reported_next_to_the_gauges(self):
        self.hw.set(cap=87)
        s = backend.state()
        self.assertEqual((s["cap"], s["steam"]), (87, {"pct": 96, "ok": True}))

    def test_the_mapping_is_exactly_the_daemons_integer_maths(self):
        known = {30: 33, 40: 44, 42: 46, 46: 51, 50: 55, 70: 77, 80: 88, 85: 94, 87: 96, 89: 98, 90: 100, 91: 100, 99: 100, 100: 100}
        for g, want in known.items():
            self.assertEqual(backend.steam_of(g), want, g)
        self.assertEqual([g for g in range(101) if backend.steam_of(g) == 100][0], 90, "Steam reaches 100% at gauge 90")
        self.assertEqual(len({backend.steam_of(g) for g in range(90, 101)}), 1, "the last ten points are squashed into one value")

    def test_a_formula_that_stops_matching_the_live_number_turns_the_equivalents_off(self):
        self.hw.set(cap=87)
        self.hw.set_steam(87, raw="96.0\n"); self.assertTrue(backend.state()["steam"]["ok"])
        self.hw.set_steam(87, raw="95.0\n"); self.assertTrue(backend.state()["steam"]["ok"], "one step of lag is tolerated")
        self.hw.set_steam(87, raw="94.0\n"); self.assertTrue(backend.state()["steam"]["ok"], "two steps too")
        self.hw.set_steam(87, raw="90.0\n")
        s = backend.state()["steam"]
        self.assertEqual((s["pct"], s["ok"]), (90, False), "the real number still shows, the equivalents are not trusted")

    def test_steam_number_missing_or_garbage(self):
        os.remove(self.hw.steam); self.assertIsNone(backend.state()["steam"])
        for raw in ("", "abc\n", "-5\n", "250\n"):
            self.hw.set_steam(50, raw=raw); self.assertIsNone(backend.state()["steam"], repr(raw))

    def test_the_device_number_of_the_measurement_does_not_matter(self):
        os.rename(os.path.join(self.hw.iio, "iio:device0"), os.path.join(self.hw.iio, "iio:device7"))
        self.assertEqual(backend.state()["src"]["mv"], 15028)

    def test_unplugged_has_no_source(self):
        self.hw.set(online=0); self.status(mode="unplugged", online=False)
        self.assertIsNone(backend.state()["src"])

    def test_missing_sensors_give_none_not_errors(self):
        os.remove(os.path.join(self.hw.sysfs, "max1720x_bat_7-36", "temp"))
        os.remove(os.path.join(self.hw.sysfs, "max1720x_bat_7-36", "voltage_now"))
        s = backend.state()
        self.assertIsNone(s["bat"]["temp_c"]); self.assertIsNone(s["bat"]["w"])

    def test_log_tail(self):
        with open(self.hw.log, "w") as f:
            f.write("".join("2026-12-01T10:00:%02d-0500 line %d\n" % (i, i) for i in range(20)))
        t = backend.state()["log"]
        self.assertEqual(len(t), 6); self.assertTrue(t[-1].endswith("line 19"))

    def test_hold_is_reported_only_while_active(self):
        self.status(mode="hold_pause", hold={"id": "a", "mode": "pause", "state": "active", "release_in_s": 300})
        self.assertEqual(backend.state()["hold"], {"mode": "pause", "release_in_s": 300})
        self.status(mode="unplugged", hold={"id": "a", "mode": "pause", "state": "released"})
        self.assertIsNone(backend.state()["hold"])

    def test_pending_until_the_limiter_applies_the_change(self):
        self.status()
        self.assertFalse(backend.state()["pending"])
        backend.set_levels({"pause": 95})
        self.assertTrue(backend.state()["pending"])
        self.status(applied={"enabled": True, "pause": 95, "resume": 85})
        self.assertFalse(backend.state()["pending"])
        hold = backend.set_hold("pause")["cfg"]["hold"]
        self.assertTrue(backend.state()["pending"])
        self.status(applied={"enabled": True, "pause": 95, "resume": 85}, hold={"id": hold["id"], "mode": "pause", "state": "active"})
        self.assertFalse(backend.state()["pending"])
        backend.set_hold("auto")
        self.assertTrue(backend.state()["pending"], "releasing a hold is pending until the limiter notices")


class Settings(Base):
    def test_set_levels_writes_a_valid_file_atomically(self):
        r = backend.set_levels({"pause": 95, "resume": 80})
        self.assertTrue(r["ok"])
        self.assertEqual(self.cfg(), {"enabled": True, "pause": 95, "resume": 80, "hold": None})
        self.assertEqual(os.listdir(os.path.dirname(self.hw.config)), ["limit.json"])

    def test_partial_updates_merge_and_keep_the_hold(self):
        backend.set_levels({"pause": 95, "resume": 80})
        hold = backend.set_hold("pause")["cfg"]["hold"]
        backend.set_levels({"enabled": False})
        c = self.cfg()
        self.assertEqual((c["enabled"], c["pause"], c["resume"], c["hold"]), (False, 95, 80, hold))

    def test_invalid_requests_change_nothing(self):
        backend.set_levels({"pause": 95, "resume": 80})
        before = self.cfg()
        for bad in ({"pause": 45}, {"pause": 101}, {"resume": 93}, {"pause": True}, {"enabled": "no"}, {"pause": "90"}, {"pause": 90.5}, "x", None):
            r = backend.set_levels(bad)
            self.assertIn("error", r, repr(bad))
            self.assertEqual(self.cfg(), before)

    def test_the_gap_is_at_least_5(self):
        self.assertEqual(backend.GAP, 5)
        self.assertTrue(backend.set_levels({"pause": 90, "resume": 85})["ok"])
        for bad in ({"pause": 90, "resume": 86}, {"pause": 90, "resume": 88}, {"pause": 90, "resume": 90}):
            self.assertIn("error", backend.set_levels(bad), repr(bad))
        self.assertEqual(self.cfg()["resume"], 85)

    def test_order_matters_pause_cannot_drop_below_resume_plus_5(self):
        self.assertIn("error", backend.set_levels({"pause": 85}))
        self.assertTrue(backend.set_levels({"pause": 85, "resume": 80})["ok"])

    def test_hold_modes(self):
        h = backend.set_hold("pause")["cfg"]["hold"]
        self.assertEqual((h["mode"], h["boot"]), ("pause", self.hw.boot_id))
        h2 = backend.set_hold("pause")["cfg"]["hold"]
        self.assertNotEqual(h["id"], h2["id"], "every tap is a new hold")
        self.assertIsNone(backend.set_hold("auto")["cfg"]["hold"])
        for bad in ("charge", "bogus", None, 5):
            self.assertIn("error", backend.set_hold(bad), repr(bad))
        self.assertIsNone(self.cfg()["hold"], "a refused hold changes nothing")

    def test_corrupt_settings_file_is_replaced_on_the_next_change(self):
        self.hw.write_config("{broken")
        s = backend.state()
        self.assertIn("settings file", s["problem"])
        self.assertTrue(backend.set_levels({"pause": 95})["ok"])
        self.assertEqual(self.cfg()["pause"], 95)

    def test_call_dispatch(self):
        run = asyncio.run
        self.assertIn("cap", run(backend.call("state", None)))
        self.assertTrue(run(backend.call("set", {"pause": 92}))["ok"])
        self.assertTrue(run(backend.call("hold", "pause"))["ok"])
        self.assertEqual(run(backend.call("nope", None)), {"error": "unknown method"})

    def test_everything_returned_is_json_serialisable(self):
        self.status()
        json.dumps(backend.state())


class Parity(unittest.TestCase):
    CASES = [{}, {"pause": 50, "resume": 40}, {"pause": 49}, {"pause": 100, "resume": 97}, {"pause": 100, "resume": 98}, {"pause": 90, "resume": 88},
             {"pause": 90, "resume": 87}, {"pause": 90, "resume": 39}, {"pause": True}, {"resume": True}, {"pause": 90.0}, {"enabled": 0}, {"enabled": False},
             [], "x", None, 3, {"hold": None}, {"hold": {}}, {"hold": {"mode": "pause", "id": "abc", "boot": "ab-12"}},
             {"hold": {"mode": "charge", "id": "a.b_c-d", "boot": "ABCDEF"}}, {"hold": {"mode": "pause", "id": "a.b_c-d", "boot": "ABCDEF"}}, {"hold": {"mode": "pause", "id": "bad id", "boot": "ab"}},
             {"hold": {"mode": "pause", "id": "x" * 40, "boot": "a" * 64}}, {"hold": {"mode": "pause", "id": "x" * 41, "boot": "a"}},
             {"hold": {"mode": "pause", "id": "x", "boot": "a" * 65}}, {"hold": {"mode": "pause", "id": "x", "boot": 5}}, {"pause": 90, "resume": 85, "junk": [1]}]

    def test_backend_and_limiter_agree(self):
        for c in self.CASES:
            self.assertEqual(backend.validate(c), limiter.validate(c), repr(c))

    def test_constants_agree(self):
        for n in ("PAUSE_MIN", "PAUSE_MAX", "RESUME_MIN", "GAP", "DEFAULTS", "HOLD_MODES", "MAX_CONFIG_BYTES"):
            self.assertEqual(getattr(backend, n), getattr(limiter, n), n)
        self.assertEqual(backend.LIMITER_VERSION, limiter.VERSION, "bump both together")
        self.assertEqual(backend.ID_RE.pattern, limiter.ID_RE.pattern)
        self.assertEqual(backend.BOOT_RE.pattern, limiter.BOOT_RE.pattern)

    def test_backend_output_is_accepted_by_the_limiter(self):
        with tempfile.TemporaryDirectory() as d:
            hw = FakeHW(d)
            os.environ.update({"FB_CONFIG": hw.config, "FB_BOOT_ID": hw.boot})
            try:
                backend.set_levels({"pause": 95, "resume": 70, "enabled": False})
                backend.set_hold("pause")
                cfg, err, present = limiter.load_config(hw.config)
            finally:
                for k in ("FB_CONFIG", "FB_BOOT_ID"):
                    os.environ.pop(k, None)
            self.assertEqual((err, present), (None, True))
            self.assertEqual((cfg["pause"], cfg["resume"], cfg["enabled"], cfg["hold"]["mode"]), (95, 70, False, "pause"))


if __name__ == "__main__":
    unittest.main()
