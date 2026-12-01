# SPDX-License-Identifier: GPL-2.0-only
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sandbox import ROOT, Sandbox  # noqa: E402


class Install(Sandbox):
    def test_installs_files_and_unit(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.mode("var/lib/frame-battery/limiter.py"), 0o755)
        self.assertEqual(self.mode("etc/systemd/system/frame-battery.service"), 0o644)
        with open(self.path("etc/systemd/system/frame-battery.service")) as f:
            unit = f.read()
        self.assertIn("--config %s/.config/frame-battery/limit.json" % self.home, unit)
        self.assertNotIn("@CONFIG@", unit)
        c = self.calls()
        self.assertLess(c.index("enable frame-battery.service"), c.index("restart frame-battery.service"))

    def test_touches_no_other_unit(self):
        self.install()
        for c in self.calls():
            self.assertTrue("frame-battery" in c or c.startswith(("daemon-reload", "is-active")), c)

    def test_reinstall_is_fine(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.install().returncode, 0)

    def test_a_reinstall_restarts_the_service_so_new_code_runs(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.calls().count("restart frame-battery.service"), 2)

    def test_an_older_copy_still_running_is_not_accepted_as_the_new_one(self):
        r = self.install(env={"STUB_VERSION": "0.0.1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did not report version", r.stderr)
        self.assertFalse(os.path.exists(self.path("var/lib/frame-battery")), "a fresh install is cleaned up")

    def test_rollback_when_the_service_never_reports(self):
        r = self.install(env={"STUB_NEW_WORKS": "0"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("removing what this script added", r.stderr)
        self.assertIn("disable --now frame-battery.service", self.calls())
        self.assertFalse(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))
        self.assertFalse(os.path.exists(self.path("var/lib/frame-battery")))

    def test_rollback_when_enable_itself_fails(self):
        r = self.install(env={"STUB_ENABLE_FAILS": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.path("var/lib/frame-battery")))

    def test_rollback_keeps_an_existing_good_install(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertNotEqual(self.install(env={"STUB_NEW_WORKS": "0"}).returncode, 0)
        self.assertTrue(os.path.exists(self.path("etc/systemd/system/frame-battery.service")), "did not delete a working install")

    def test_any_failure_after_files_are_written_is_cleaned_up(self):
        os.makedirs(self.path("run"))
        with open(self.path("run/frame-battery"), "w") as f:      # a plain file where the runtime directory belongs
            f.write("in the way")
        r = self.install()
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))
        self.assertFalse(os.path.exists(self.path("var/lib/frame-battery")))

    def test_refuses_without_a_charger(self):
        os.remove(self.path("sys/class/power_supply/pm8550b-charger/charging_pause"))
        r = self.install()
        self.assertNotEqual(r.returncode, 0); self.assertIn("charging_pause not found", r.stderr)
        self.assertFalse(os.path.exists(self.path("var/lib/frame-battery")))

    def test_refuses_a_settings_path_with_odd_characters(self):
        r = self.run_script("install.sh", "--root", self.root, "--home", "/home/a b;rm", "--user", "root")
        self.assertNotEqual(r.returncode, 0); self.assertIn("unsupported characters", r.stderr)

    def test_unknown_user_and_option(self):
        self.assertNotEqual(self.run_script("install.sh", "--root", self.root, "--user", "no-such-user-xyz").returncode, 0)
        self.assertEqual(self.run_script("install.sh", "--bogus").returncode, 2)

    def test_needs_root(self):
        if os.getuid() == 0:
            self.skipTest("running as root")
        r = self.run_script("install.sh")
        self.assertEqual(r.returncode, 1); self.assertIn("needs root", r.stderr)

    def test_dry_run_changes_nothing_and_needs_no_root(self):
        self.framey()
        r = self.install("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would:", r.stdout); self.assertIn("would: link", r.stdout)
        self.assertNotIn("removing what this script added", r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.path("var/lib/frame-battery")))
        self.assertFalse(os.path.lexists(os.path.join(self.home, "framey/plugins/battery")))
        self.assertEqual(self.calls(), [], "a dry run calls no systemctl")


class Adopt(Sandbox):
    def test_a_pause_is_left_alone_unless_adopted(self):
        self.set_pause(1)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("charging is paused right now", r.stdout)
        self.assertFalse(os.path.exists(self.path("run/frame-battery/state.json")))

    def test_adopt_records_the_pause_as_the_limiters(self):
        self.set_pause(1)
        r = self.install("--adopt")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("charging is paused right now", r.stdout)
        with open(self.path("run/frame-battery/state.json")) as f:
            self.assertTrue(json.load(f)["we_paused"])

    def test_adopt_with_no_pause_records_nothing(self):
        r = self.install("--adopt")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.path("run/frame-battery/state.json")))


class PageLink(Sandbox):
    def link(self):
        return os.path.join(self.home, "framey/plugins/battery")

    def test_the_page_is_linked_for_the_user(self):
        self.framey()
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.path.realpath(self.link()), ROOT)
        self.assertIn("Reload modules", r.stdout)

    def test_no_link_option(self):
        self.framey()
        r = self.install("--no-link")
        self.assertEqual(r.returncode, 0); self.assertFalse(os.path.lexists(self.link()))

    def test_without_framey_the_install_still_succeeds(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Framey is not installed", r.stdout)
        self.assertTrue(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))

    def test_a_clashing_link_is_a_warning_not_a_failure(self):
        self.framey(); os.makedirs(self.link())
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warning", r.stdout)
        self.assertTrue(os.path.exists(self.path("etc/systemd/system/frame-battery.service")), "the limiter is still installed")
        self.assertFalse(os.path.islink(self.link()), "the existing folder is not replaced")

    def test_a_failed_install_does_not_link(self):
        self.framey()
        self.assertNotEqual(self.install(env={"STUB_NEW_WORKS": "0"}).returncode, 0)
        self.assertFalse(os.path.lexists(self.link()))


class Uninstall(Sandbox):
    def test_removes_the_service_files_and_our_link(self):
        self.framey(); self.install(); open(self.stublog, "w").close()
        r = self.uninstall()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for rel in ("etc/systemd/system/frame-battery.service", "var/lib/frame-battery"):
            self.assertFalse(os.path.exists(self.path(rel)), rel)
        self.assertFalse(os.path.lexists(os.path.join(self.home, "framey/plugins/battery")))
        self.assertIn("disable --now frame-battery.service", self.calls())

    def test_leaves_a_link_that_is_not_ours(self):
        self.framey()
        other = os.path.join(self.home, "elsewhere"); os.makedirs(other)
        os.makedirs(os.path.join(self.home, "framey/plugins"))
        os.symlink(other, os.path.join(self.home, "framey/plugins/battery"))
        self.uninstall()
        self.assertTrue(os.path.islink(os.path.join(self.home, "framey/plugins/battery")))

    def test_purge_log_and_settings_are_handled(self):
        self.install()
        log = self.path("var/log/frame-battery.log"); os.makedirs(os.path.dirname(log))
        open(log, "w").close()
        cfg = os.path.join(self.home, ".config/frame-battery/limit.json"); os.makedirs(os.path.dirname(cfg))
        with open(cfg, "w") as f:
            f.write("{}")
        self.uninstall("--purge-log")
        self.assertFalse(os.path.exists(log)); self.assertTrue(os.path.exists(cfg), "user settings are never deleted")

    def test_log_is_kept_by_default(self):
        self.install()
        log = self.path("var/log/frame-battery.log"); os.makedirs(os.path.dirname(log))
        open(log, "w").close()
        self.uninstall()
        self.assertTrue(os.path.exists(log))

    def test_nothing_installed_is_fine(self):
        self.assertEqual(self.uninstall().returncode, 0)

    def test_dry_run_changes_nothing(self):
        self.framey(); self.install(); open(self.stublog, "w").close()
        r = self.uninstall("--dry-run")
        self.assertEqual(r.returncode, 0); self.assertIn("would:", r.stdout)
        self.assertTrue(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))
        self.assertTrue(os.path.islink(os.path.join(self.home, "framey/plugins/battery")))


class Link(Sandbox):
    def link(self, *args):
        env = dict(self.env, HOME=self.home, FRAMEY_PLUGINS=os.path.join(self.home, "framey/plugins"))
        return subprocess.run([os.path.join(ROOT, "link-plugin.sh"), *args], capture_output=True, text=True, env=env)

    def test_link_unlink(self):
        self.framey()
        r = self.link(); self.assertEqual(r.returncode, 0, r.stderr)
        l = os.path.join(self.home, "framey/plugins/battery")
        self.assertEqual(os.path.realpath(l), ROOT)
        self.assertIn("already in place", self.link().stdout)
        self.assertEqual(self.link("--unlink").returncode, 0); self.assertFalse(os.path.lexists(l))
        self.assertTrue(os.path.exists(os.path.join(ROOT, "plugin.json")), "unlink leaves the project alone")

    def test_refuses_to_replace_something_else(self):
        os.makedirs(os.path.join(self.home, "framey/plugins/battery"))
        r = self.link(); self.assertNotEqual(r.returncode, 0); self.assertIn("already exists", r.stderr)

    def test_requires_framey(self):
        r = self.link(); self.assertNotEqual(r.returncode, 0); self.assertIn("Framey is not installed", r.stderr)


if __name__ == "__main__":
    unittest.main()
