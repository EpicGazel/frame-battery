#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Replace the placeholder repository name (OWNER/frame-battery) in README.md and get.sh with the real one, or check that none is left.
#
#   ./set-repo.sh yourname/frame-battery     rewrite the placeholders
#   ./set-repo.sh --check                    list placeholders still present (exit 1 if there are any): run before publishing
set -euo pipefail
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
FILES=(README.md get.sh)
PLACEHOLDER="OWNER/frame-battery"

if [ "${1:-}" = "--check" ]; then
  if grep -n "$PLACEHOLDER" "${FILES[@]}"; then echo "placeholders remain: run ./set-repo.sh owner/name" >&2; exit 1; fi
  echo "no placeholder left"; exit 0
fi
slug="${1:?usage: ./set-repo.sh OWNER/NAME   (or --check)}"
[[ "$slug" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || { echo "not a valid OWNER/NAME: $slug" >&2; exit 2; }
[ "$slug" != "OWNER/frame-battery" ] || { echo "that is the placeholder itself" >&2; exit 2; }
n=0
for f in "${FILES[@]}"; do
  c="$(grep -c "$PLACEHOLDER" "$f" || true)"
  if [ "$c" -gt 0 ]; then sed -i "s|$PLACEHOLDER|$slug|g" "$f"; echo "$f: replaced $c line(s)"; n=$((n + c)); fi
done
[ "$n" -gt 0 ] || { echo "no placeholder found (already set?)"; exit 1; }
echo "now run ./run-tests.sh, review with git diff, and commit"
