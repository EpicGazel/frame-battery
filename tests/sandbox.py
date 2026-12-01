# SPDX-License-Identifier: GPL-2.0-only
"""Shared helpers: a throwaway root with a fake sysfs and a stub systemctl, for testing the install scripts."""
import getpass
import os
import re
import stat
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ME = getpass.getuser()
with open(os.path.join(ROOT, "root", "limiter.py")) as _f:
    LIMITER_VERSION = re.search(r'^VERSION = "(.*)"', _f.read(), re.M).group(1)

STUB = r'''#!/bin/bash
# stub systemctl: logs every call and simulates the services
echo "$*" >> "$STUB_LOG"
case "$1" in
  is-enabled) [ "${STUB_OLD_ENABLED:-0}" = 1 ] ;;
  is-active)  [ "${STUB_NEW_ACTIVE:-1}" = 1 ] ;;
  enable)
    [ "${STUB_ENABLE_FAILS:-0}" = 1 ] && [[ "$*" == *frame-battery.service* ]] && exit 1
    exit 0 ;;
  restart)
    if [[ "$*" == *frame-battery.service* ]] && [ "${STUB_NEW_WORKS:-1}" = 1 ]; then
      mkdir -p "$STUB_RUN"; echo "{\"mode\": \"charging\", \"version\": \"$STUB_VERSION\"}" > "$STUB_RUN/status.json"
    fi
    exit 0 ;;
  *) exit 0 ;;
esac
'''


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.root = os.path.join(t, "root")
        self.home = os.path.join(t, "home")
        self.stublog = os.path.join(t, "stub.log")
        self.stub = os.path.join(t, "systemctl")
        with open(self.stub, "w") as f:
            f.write(STUB)
        os.chmod(self.stub, 0o755)
        ps = os.path.join(self.root, "sys/class/power_supply")
        for d in ("pm8550b-charger", "max1720x_bat_7-36"):
            os.makedirs(os.path.join(ps, d))
        for p, v in (("pm8550b-charger/charging_pause", "0"), ("max1720x_bat_7-36/capacity", "55")):
            with open(os.path.join(ps, p), "w") as f:
                f.write(v + "\n")
        os.makedirs(os.path.join(self.root, "etc/systemd/system"))
        os.makedirs(self.home)
        self.env = dict(os.environ, SYSTEMCTL=self.stub, STUB_LOG=self.stublog, STUB_RUN=os.path.join(self.root, "run/frame-battery"), STUB_VERSION=LIMITER_VERSION, FB_WAIT_TRIES="3")

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, rel, *args, env=None):
        return subprocess.run([os.path.join(ROOT, rel), *args], capture_output=True, text=True, env=dict(self.env, **(env or {})), cwd=ROOT)

    def install(self, *args, env=None):
        return self.run_script("install.sh", "--root", self.root, "--home", self.home, "--user", ME, *args, env=env)

    def uninstall(self, *args, env=None):
        return self.run_script("uninstall.sh", "--root", self.root, "--home", self.home, "--user", ME, *args, env=env)

    def calls(self):
        try:
            with open(self.stublog) as f:
                return [ln.strip() for ln in f]
        except FileNotFoundError:
            return []

    def path(self, rel):
        return os.path.join(self.root, rel)

    def mode(self, rel):
        return stat.S_IMODE(os.stat(self.path(rel)).st_mode)

    def set_pause(self, v):
        with open(self.path("sys/class/power_supply/pm8550b-charger/charging_pause"), "w") as f:
            f.write("%s\n" % v)

    def framey(self):
        os.makedirs(os.path.join(self.home, "framey"))
