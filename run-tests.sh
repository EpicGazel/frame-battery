#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Run every test. No root, no hardware and no browser needed: the limiter runs against a fake sysfs, the page runs in Duktape
# against a fake DOM (skipped if libduktape is not installed), and the install scripts run in a throwaway root with a stub systemctl.
# If a git-ignored local/tests folder exists, those tests run too.
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" || exit 1
python3 -m unittest discover -s tests "$@" || exit 1
if [ -d local/tests ]; then python3 -m unittest discover -s local/tests "$@"; fi
