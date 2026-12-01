# SPDX-License-Identifier: GPL-2.0-only
import copy
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import duk  # noqa: E402

BASE = {
    "ts": 1.0, "ok": True, "problem": None, "mode": "charging", "cfg": {"enabled": True, "pause": 90, "resume": 85, "hold": None},
    "applied": {"enabled": True, "pause": 90, "resume": 85}, "pending": False, "hold": None, "cap": 62, "online": True,
    "src": {"mv": 15028, "ma": 292, "neg_mv": 15000, "neg_ma": 3000}, "steam": {"pct": 68, "ok": True},
    "bat": {"status": "Charging", "mv": 8022, "ma": 2652, "w": 21.3, "temp_c": 32.3, "health": "Good", "cycles": 42, "to_full_s": 5158, "to_empty_s": 0},
    "chg": {"status": "Charging", "type": "Standard", "pause": 0, "enable": 1},
    "log": ["2026-12-01T10:15:03-0500 capacity 90% >= 90%: paused charging (pause=1)"], "limiter": "0.1.0",
}


def make_state(**kw):
    s = copy.deepcopy(BASE)
    for k, v in kw.items():
        s[k] = v
    return s


@unittest.skipUnless(duk.available(), "Duktape library not available")
class UI(unittest.TestCase):
    def setUp(self):
        self.js = duk.Duk()
        with open(os.path.join(HERE, "harness.js")) as f:
            self.js.eval(f.read())
        with open(os.path.join(ROOT, "main.js")) as f:
            self.js.eval("{" + f.read() + "\n}")
        self.js.eval("__handlers.set = {ok: true}; __handlers.hold = {ok: true};")

    def tearDown(self):
        self.js.close()

    def setUp_fresh(self):
        self.js.close()
        self.setUp()

    def show(self, state):
        self.js.eval("__handlers.state = " + json.dumps(state) + ";")
        if self.js.eval("typeof root") == "undefined":
            self.js.eval("var root = new FakeNode('div'); Framey.plugins[0].render(root);")
        else:
            self.js.eval("__advance(4000);")

    def text(self, k=None):
        return self.js.eval("(%s).textContent" % ("__find(root,'%s')" % k if k else "root"))

    def click(self, k):
        self.js.eval("__click(root,'%s')" % k)

    def calls(self, method=None):
        return self.js.json("__calls" if method is None else "__callsOf('%s')" % method)

    def clear(self):
        self.js.eval("__calls.length = 0; __toasts.length = 0;")

    def advance(self, ms):
        self.js.eval("__advance(%d)" % ms)

    def toasts(self):
        return self.js.json("__toasts")

    # --- what it shows
    def test_registers_one_tab(self):
        self.assertEqual(self.js.json("Framey.plugins.length"), 1)
        self.assertEqual(self.js.eval("Framey.plugins[0].short"), "Battery")

    def test_charging_view(self):
        self.show(make_state())
        t = self.text()
        for want in ("62%", "Charging. Pauses at 90%", "Plugged in  15.03 V  0.29 A", "+21.3 W", "full in 1h 25m", "32.3 C", "Good", "42"):
            self.assertIn(want, t)
        self.assertEqual(self.text("pause-val"), "90%"); self.assertEqual(self.text("resume-val"), "85%")
        self.assertEqual(self.text("toggle"), "Charging - tap to pause")
        self.assertEqual(self.text("enabled"), "Limiter ON - tap to turn off")

    def test_steams_value_sits_next_to_the_big_number_in_brackets(self):
        self.show(make_state(cap=87, steam={"pct": 96, "ok": True}))
        self.assertEqual(self.text("steam"), "(Steam 96%)")
        self.assertIn("87%", self.text())
        self.show(make_state(cap=89, steam={"pct": 98, "ok": True})); self.assertEqual(self.text("steam"), "(Steam 98%)")
        self.show(make_state(cap=95, steam={"pct": 100, "ok": True})); self.assertEqual(self.text("steam"), "(Steam 100%)")

    def test_each_level_shows_what_steam_would_show_at_that_level(self):
        self.show(make_state())                                   # levels 90 / 85
        self.assertEqual((self.text("pause-steam"), self.text("resume-steam")), ("(Steam 100%)", "(Steam 94%)"))
        self.click("resume-down"); self.click("pause-down")        # lower resume first (80), then pause can follow (85)
        self.assertEqual((self.text("pause-val"), self.text("resume-val")), ("85%", "80%"))
        self.assertEqual((self.text("pause-steam"), self.text("resume-steam")), ("(Steam 94%)", "(Steam 88%)"))
        self.click("pause-up"); self.click("pause-up")
        self.assertEqual((self.text("pause-val"), self.text("pause-steam")), ("95%", "(Steam 100%)"))

    def test_equivalents_are_hidden_when_the_formula_no_longer_matches_but_the_real_number_stays(self):
        self.show(make_state(steam={"pct": 90, "ok": False}))
        self.assertEqual(self.text("steam"), "(Steam 90%)")
        self.assertEqual((self.text("pause-steam"), self.text("resume-steam")), ("", ""))

    def test_nothing_about_steam_is_shown_when_its_number_is_unavailable(self):
        self.show(make_state(steam=None))
        self.assertEqual((self.text("steam"), self.text("pause-steam"), self.text("resume-steam")), ("", "", ""))

    def test_the_details_note_explains_the_difference(self):
        self.show(make_state())
        n = self.text("note")
        self.assertIn("battery's own reading", n); self.assertIn("Steam rescales it", n); self.assertIn("90% and up all show as 100%", n)
        self.assertEqual(self.js.json("__find(root,'detail').children.indexOf(__find(root,'note')) === 0"), True, "the note comes first in Details")
        self.assertEqual(self.js.eval("__find(root,'detail').style.display"), "none", "and stays hidden until Details is opened")

    def test_the_pages_copy_of_the_formula_matches_the_backends_for_every_value(self):
        import importlib.util, re
        with open(os.path.join(ROOT, "main.js")) as f:
            src = f.read()
        fn = re.search(r"function steamOf\(g\) \{[^}]*\}", src).group(0)
        spec = importlib.util.spec_from_file_location("fb_b2", os.path.join(ROOT, "backend.py")); b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
        js = duk.Duk()
        try:
            js.eval(fn)
            for g in range(0, 101):
                self.assertEqual(int(js.eval("steamOf(%d)" % g)), b.steam_of(g), g)
        finally:
            js.close()

    def test_health_and_cycles_share_one_row_and_the_level_labels_are_short(self):
        self.show(make_state())
        self.assertEqual(self.text("health"), "Good, 42 cycles")
        t = self.text()
        self.assertIn("Pause at", t); self.assertIn("Resume at", t)
        self.assertNotIn("Pause charging at", t); self.assertNotIn("Cycles", t)
        self.show(make_state(bat=dict(BASE["bat"], cycles=None, health="Fair")))
        self.assertEqual(self.text("health"), "Fair")
        self.show(make_state(bat=dict(BASE["bat"], cycles=None, health=None)))
        self.assertEqual(self.text("health"), "--")

    def test_volts_and_amps_are_the_measured_input_with_two_decimals(self):
        self.show(make_state(src={"mv": 14800, "ma": 2750, "neg_mv": 15000, "neg_ma": 3000}))
        self.assertIn("Plugged in  14.80 V  2.75 A", self.text())
        self.show(make_state(src={"mv": 9000, "ma": 2000, "neg_mv": 9000, "neg_ma": 3000}))
        self.assertIn("Plugged in  9.00 V  2.00 A", self.text())
        self.assertNotIn("3.00 A  ", self.text().split("Details")[0], "the contract is not shown as if it were live")

    def test_the_agreed_contract_and_input_power_are_under_details(self):
        self.show(make_state())
        d = self.text("detail")
        self.assertIn("Adapter agreed 15.00 V up to 3.00 A", d)
        self.assertIn("Input 15.03 V, 0.29 A = 4.4 W", d)
        self.assertIn("Charger Charging, Standard", d); self.assertIn("Flags pause 0, enable 1", d)
        lines = self.text("raw").split("\n")
        self.assertEqual(len(lines), 6, lines)
        self.assertLessEqual(max(len(x) for x in lines), 40, "a raw line this long would wrap onto a lone word: %r" % lines)

    def test_without_a_measurement_only_plugged_in_is_shown(self):
        self.show(make_state(src={"mv": None, "ma": None, "neg_mv": 15000, "neg_ma": 3000}))
        self.assertIn("Plugged in", self.text()); self.assertNotIn(" V  ", self.text().split("Details")[0])
        self.assertIn("Adapter agreed 15.00 V up to 3.00 A", self.text("detail")); self.assertNotIn("Input ", self.text("detail"))
        self.show(make_state(src=None))
        self.assertIn("Adapter: not negotiated", self.text("detail"))

    def test_the_layout_puts_the_controls_first_and_the_details_last(self):
        self.show(make_state())
        order = self.js.json("(function(){var o=[];(function w(n){if(n.dataset&&n.dataset.k)o.push(n.dataset.k);for(var i=0;i<n.children.length;i++)w(n.children[i]);})(root);return o;})()")
        names = ["toggle", "enabled", "pause-down", "resume-down", "info", "details", "detail"]
        idx = [order.index(n) for n in names]
        self.assertEqual(idx, sorted(idx), order)

    def test_recent_activity_and_raw_values_live_under_details(self):
        self.show(make_state())
        self.assertEqual(self.js.eval("__find(root,'detail').style.display"), "none")
        self.assertIn("Recent activity", self.text("detail"))
        self.assertIn("paused charging (pause=1)", self.text("log")); self.assertNotIn("2026-12-01T", self.text("log"))
        self.assertIn("10:15:03", self.text("log"))
        self.assertEqual(self.js.json("__find(root,'detail').children.indexOf(__find(root,'log')) >= 0"), True)
        self.assertEqual(self.js.json("root.children.indexOf(__find(root,'log')) >= 0"), False, "the log is not a direct part of the page")
        self.click("details")
        self.assertEqual(self.js.eval("__find(root,'detail').style.display"), "block")
        self.assertEqual(self.text("details"), "Hide details")
        self.assertIn("Battery 8022 mV, 2652 mA", self.text("detail"))
        self.click("details")
        self.assertEqual(self.js.eval("__find(root,'detail').style.display"), "none")

    def test_paused_by_the_limiter_offers_a_manual_hold(self):
        self.show(make_state(mode="paused", cap=88, chg={"status": "Not charging", "type": "Standard", "pause": 1, "enable": 1}))
        self.assertIn("Paused. Resumes at 85%", self.text())
        self.assertEqual(self.text("toggle"), "Limiter paused - tap to hold")
        self.clear(); self.click("toggle")
        self.assertEqual([c["arg"] for c in self.calls("hold")], ["pause"])

    def test_paused_by_the_device_is_left_alone(self):
        self.show(make_state(mode="device_paused", cap=60, chg={"status": "Not charging", "type": "Standard", "pause": 1, "enable": 1}))
        self.assertIn("Paused by the device. Left alone.", self.text())
        self.assertEqual(self.text("toggle"), "Paused by the device")
        self.clear(); self.click("toggle")
        self.assertEqual(self.calls(), [])

    def test_unplugged_view_disables_the_toggle(self):
        self.show(make_state(mode="unplugged", online=False, src=None, bat=dict(BASE["bat"], w=-12.3, to_empty_s=7200)))
        t = self.text()
        self.assertIn("Not plugged in. Limiter idle.", t); self.assertIn("On battery", t)
        self.assertIn("-12.3 W", t); self.assertIn("empty in 2h 00m", t)
        self.assertEqual(self.text("toggle"), "Unplugged")
        self.clear(); self.click("toggle")
        self.assertEqual(self.calls("hold"), [])

    def test_power_is_a_signed_number(self):
        for w, expect in ((21.3, "+21.3 W"), (-12.3, "-12.3 W"), (0.0, "0.0 W"), (-0.01, "0.0 W"), (0.04, "0.0 W"), (0.1, "+0.1 W"), (-0.1, "-0.1 W")):
            self.setUp_fresh(); self.show(make_state(bat=dict(BASE["bat"], w=w)))
            self.assertEqual(self.text("power"), expect, w)
        self.assertNotIn(" in", self.text("power")); self.assertNotIn("out", self.text("power"))

    def test_nonsense_times_are_hidden(self):
        # the gauge reports about 102 hours while charging is paused; that must not be shown
        self.show(make_state(mode="paused", bat=dict(BASE["bat"], w=-0.1, to_full_s=368634, to_empty_s=368634)))
        self.assertNotIn("102h", self.text()); self.assertNotIn("full in", self.text())
        self.show(make_state(mode="charging", bat=dict(BASE["bat"], to_full_s=400000)))
        self.assertIn("full in --", self.text())

    def test_hold_view_shows_countdown_and_how_to_end_it(self):
        self.show(make_state(mode="hold_pause", hold={"mode": "pause", "release_in_s": 332}))
        self.assertIn("Held: charging paused", self.text()); self.assertIn("hold ends in 5:32", self.text())
        self.assertEqual(self.text("toggle"), "Pause held - tap to release")
        self.show(make_state(mode="hold_pause", hold={"mode": "pause", "release_in_s": None}))
        self.assertNotIn("hold ends", self.text())

    def test_off_view_still_offers_the_manual_pause(self):
        self.show(make_state(mode="off", cfg={"enabled": False, "pause": 90, "resume": 85, "hold": None}))
        self.assertIn("Limiter off. Normal charging.", self.text())
        self.assertEqual(self.text("enabled"), "Limiter OFF - tap to turn on")
        self.assertEqual(self.text("toggle"), "Charging - tap to pause")
        self.clear(); self.click("toggle")
        self.assertEqual([c["arg"] for c in self.calls("hold")], ["pause"])

    def test_limiter_down_banner(self):
        self.show(make_state(ok=False, problem="Limiter not running (no status file)", pending=True))
        self.assertIn("Limiter not running (no status file)", self.text())
        self.assertNotIn("applying", self.text())

    def test_an_out_of_date_limiter_notice_is_shown_while_the_page_still_works(self):
        self.show(make_state(problem="Limiter 0.1.0 is out of date (this page needs 0.2.0). Run sudo ./install.sh"))
        self.assertIn("out of date", self.text())
        self.assertEqual(self.js.eval("__find(root,'toggle').onclick === null"), "false")
        self.show(make_state())
        self.assertNotIn("out of date", self.text())

    def test_every_button_label_fits_on_one_line(self):
        for mode in ("charging", "paused", "device_paused", "hold_pause", "off", "unplugged", "error"):
            self.setUp_fresh(); self.show(make_state(mode=mode))
            self.assertLessEqual(len(self.text("toggle")), 30, "%s: %r" % (mode, self.text("toggle")))
        for enabled in (True, False):
            self.setUp_fresh(); self.show(make_state(cfg={"enabled": enabled, "pause": 90, "resume": 85, "hold": None}))
            self.assertLessEqual(len(self.text("enabled")), 30, self.text("enabled"))

    def test_every_status_sentence_fits_on_one_line(self):
        for mode in ("charging", "paused", "device_paused", "hold_pause", "off", "unplugged", "error"):
            for pause in (90, 100):
                self.setUp_fresh(); self.show(make_state(mode=mode, cfg={"enabled": True, "pause": pause, "resume": 85, "hold": None},
                                                         applied={"enabled": True, "pause": pause, "resume": 85}))
                line = self.text("sentence")
                self.assertLessEqual(len(line), 36, "%s: %r" % (mode, line))

    def test_applying_marker(self):
        self.show(make_state(pending=True))
        self.assertIn("applying...", self.text())

    # --- the arrows: snap to multiples of 5, keep a gap of 5, and there is no typed entry
    def cfg(self, pause, resume):
        return make_state(cfg={"enabled": True, "pause": pause, "resume": resume, "hold": None}, applied={"enabled": True, "pause": pause, "resume": resume})

    def arrow_arg(self):
        self.advance(700)
        calls = self.calls("set")
        return calls[-1]["arg"] if calls else None

    def test_arrows_step_to_the_next_multiple_of_5_and_send_once_after_a_pause(self):
        self.show(make_state()); self.clear()
        self.click("pause-up")
        self.assertEqual(self.text("pause-val"), "95%")
        self.click("pause-up")
        self.assertEqual(self.text("pause-val"), "100%")
        self.assertEqual(self.calls("set"), [], "nothing sent while still tapping")
        self.advance(700)
        self.assertEqual(self.calls("set"), [{"plugin": "battery", "method": "set", "arg": {"pause": 100, "resume": 85}}])

    def test_arrows_snap_values_that_are_not_multiples_of_5(self):
        for pause, resume, key, expect in ((92, 80, "pause-up", 95), (92, 80, "pause-down", 90), (95, 87, "resume-up", 90),
                                           (95, 87, "resume-down", 85), (100, 76, "resume-up", 80), (100, 76, "resume-down", 75)):
            self.setUp_fresh()
            self.show(self.cfg(pause, resume)); self.clear(); self.click(key)
            self.assertEqual(self.text(key.split("-")[0] + "-val"), "%d%%" % expect, "%d/%d %s" % (pause, resume, key))

    def test_the_gap_between_the_levels_is_at_least_5(self):
        self.show(make_state()); self.clear()                       # 90 / 85: touching, so these two arrows are blocked
        self.click("resume-up"); self.click("pause-down")
        self.assertEqual((self.text("resume-val"), self.text("pause-val")), ("85%", "90%"))
        self.assertEqual(self.js.eval("__find(root,'resume-up').style.opacity"), "0.35")
        self.assertEqual(self.js.eval("__find(root,'pause-down').style.opacity"), "0.35")
        self.advance(1000); self.assertEqual(self.calls("set"), [])
        self.click("resume-down"); self.click("pause-down")         # lower resume first, then pause can follow
        self.assertEqual((self.text("resume-val"), self.text("pause-val")), ("80%", "85%"))
        self.advance(700)
        self.assertEqual(self.calls("set")[-1]["arg"], {"pause": 85, "resume": 80})

    def test_the_ends_of_the_range(self):
        self.show(self.cfg(100, 95)); self.clear(); self.click("pause-up"); self.click("resume-up")
        self.assertEqual((self.text("pause-val"), self.text("resume-val")), ("100%", "95%"))
        self.setUp_fresh(); self.show(self.cfg(50, 45)); self.clear(); self.click("pause-down")
        self.assertEqual(self.text("pause-val"), "50%")
        for _ in range(3):
            self.click("resume-down")
        self.assertEqual(self.text("resume-val"), "40%")
        self.advance(700); self.assertEqual(self.calls("set")[-1]["arg"], {"pause": 50, "resume": 40})

    def test_every_value_the_arrows_can_send_is_valid_for_the_backend_rules(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("fb_b", os.path.join(ROOT, "backend.py")); b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
        seen = 0
        for pause, resume in ((90, 85), (100, 95), (50, 45), (75, 60), (92, 80), (95, 87)):
            for key in ("pause-up", "pause-down", "resume-up", "resume-down"):
                self.setUp_fresh(); self.show(self.cfg(pause, resume)); self.clear(); self.click(key)
                arg = self.arrow_arg()
                if arg:
                    seen += 1
                    self.assertIsNone(b.validate(arg)[1], "%d/%d %s -> %r" % (pause, resume, key, arg))
        self.assertGreater(seen, 10)

    def test_the_numbers_are_not_tappable_and_there_is_no_text_entry(self):
        self.show(make_state())
        for k in ("pause-val", "resume-val"):
            self.assertEqual(self.js.eval("String(__find(root,'%s').onclick)" % k), "null")
        with open(os.path.join(ROOT, "main.js")) as f:
            src = f.read()
        for gone in ("createElement", "input", "keydown", "blur", "parseInt"):
            self.assertNotIn(gone, src, gone)

    def test_backend_error_is_shown_and_the_server_values_return(self):
        self.show(make_state()); self.clear()
        self.js.eval("__handlers.set = {error: 'pause level must be a whole number from 50 to 100'};")
        self.click("pause-up"); self.advance(700)
        self.assertEqual(self.toasts(), ["pause level must be a whole number from 50 to 100"])
        self.assertEqual(self.text("pause-val"), "90%")

    # --- the buttons
    def test_toggle_starts_and_ends_a_pause_hold_and_nothing_else(self):
        for mode in ("charging", "off", "paused"):
            self.setUp_fresh(); self.show(make_state(mode=mode)); self.clear(); self.click("toggle")
            self.assertEqual([c["arg"] for c in self.calls("hold")], ["pause"], mode)
        self.setUp_fresh(); self.show(make_state(mode="hold_pause", hold={"mode": "pause", "release_in_s": None})); self.clear(); self.click("toggle")
        self.assertEqual([c["arg"] for c in self.calls("hold")], ["auto"])
        for mode in ("device_paused", "unplugged", "error"):
            self.setUp_fresh(); self.show(make_state(mode=mode)); self.clear(); self.click("toggle")
            self.assertEqual(self.calls("hold"), [], mode)

    def test_the_page_can_never_ask_for_a_charge_hold(self):
        with open(os.path.join(ROOT, "main.js")) as f:
            src = f.read()
        self.assertNotIn('"charge"', src)
        self.assertNotIn("Back to auto", src)

    def test_limiter_switch(self):
        self.show(make_state()); self.clear(); self.click("enabled")
        self.assertEqual(self.calls("set")[0]["arg"], {"enabled": False})
        self.show(make_state(mode="off", cfg={"enabled": False, "pause": 90, "resume": 85, "hold": None})); self.clear(); self.click("enabled")
        self.assertEqual(self.calls("set")[0]["arg"], {"enabled": True})

    def test_a_newer_tap_during_a_slow_save_is_not_lost(self):
        self.show(make_state()); self.clear()
        self.js.eval("__defer = true;")
        self.click("pause-up"); self.advance(700)                      # first save is now in flight, reply not delivered
        self.assertEqual([c["arg"] for c in self.calls("set")], [{"pause": 95, "resume": 85}])
        self.click("pause-up")                                          # tap again while the first is still pending
        self.assertEqual(self.text("pause-val"), "100%")
        self.js.eval("__flush();")                                      # the first reply arrives (and the refresh after it)
        self.assertEqual(self.text("pause-val"), "100%", "the newer tap survives the late reply")
        self.advance(700); self.js.eval("__flush();")
        self.assertEqual([c["arg"] for c in self.calls("set")], [{"pause": 95, "resume": 85}, {"pause": 100, "resume": 85}])

    # --- polling
    def test_polls_every_4_seconds_while_visible(self):
        self.show(make_state()); self.clear()
        self.advance(12000)
        self.assertEqual(len(self.calls("state")), 3)

    def test_polling_stops_when_the_page_is_removed(self):
        self.show(make_state()); self.js.eval("root.isConnected = false;"); self.clear()
        self.advance(20000)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.js.json("__timers.length"), 0, "the timer cleans itself up")

    def test_polling_pauses_while_the_panel_is_hidden(self):
        self.show(make_state()); self.js.eval("root.offsetParent = null;"); self.clear()
        self.advance(20000)
        self.assertEqual(self.calls(), [])
        self.js.eval("root.offsetParent = {};"); self.advance(4000)
        self.assertEqual(len(self.calls("state")), 1)

    def test_unreadable_reply_is_reported_not_thrown(self):
        self.show(make_state())
        self.js.eval("__handlers.state = {error: 'boom'};"); self.advance(4000)
        self.assertEqual(self.toasts(), ["Battery: boom"])
        self.assertIn("62%", self.text(), "keeps showing the last good data")

    def test_main_js_is_es5(self):
        # Duktape only parses ES5: loading succeeded in setUp, so no arrow functions, let/const or template strings crept in.
        with open(os.path.join(ROOT, "main.js")) as f:
            src = f.read()
        for bad in ("=>", "`", "let ", "const ", "async ", "await "):
            self.assertNotIn(bad, src.replace("let's", ""), bad)


if __name__ == "__main__":
    unittest.main()
