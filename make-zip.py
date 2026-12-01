#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build a zip that Framey can install (Framey's Settings tab: paste an https link to a .zip and tap Install).

    ./make-zip.py            writes dist/frame-battery-<version>.zip and checks it the way Framey does
    ./make-zip.py --check F  only checks an existing zip (for example GitHub's auto-generated archive)

The zip holds the page, its backend, the root limiter and the install scripts, plus the README and design notes. It does not hold
tests or anything local. Framey only installs the page: the limiter still needs `sudo bash <plugin folder>/install.sh`, and the page
says so when the limiter is not running. The zip is deterministic (same files, same bytes), so a rebuild can be compared by hash.

Framey writes unpacked files without the executable bit, which is why the scripts are run through bash.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))

# (path in the zip, executable?)
FILES = [
    ("LICENSE", False),
    ("README.md", False),
    ("backend.py", False),
    ("docs/design.md", False),
    ("install.sh", True),
    ("link-plugin.sh", True),
    ("main.js", False),
    ("plugin.json", False),
    ("root/frame-battery.service", False),
    ("root/limiter.py", True),
    ("uninstall.sh", True),
]

# The limits and rules of Framey's install_zip (framey.py): copied here so a bad zip is caught before it is published.
ZIP_MAX, ENTRIES, ENTRY_MAX, TOTAL_MAX, DEPTH = 5_000_000, 500, 5_000_000, 20_000_000, 8
NAME = re.compile(r"[a-z0-9_-]{1,32}")


def check(data):
    """Raise ValueError with Framey's own wording if Framey would refuse this zip. Otherwise return what it would install."""
    if len(data) > ZIP_MAX:
        raise ValueError("zip over 5 MB")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("not a zip")
    infos = {i.filename: i for i in z.infolist() if not i.filename.endswith("/")}
    names = list(infos)
    if len(z.infolist()) > ENTRIES or any(n.startswith("/") or "\\" in n or ".." in n.split("/") or len(n.split("/")) > DEPTH for n in names):
        raise ValueError("zip has unsafe paths or too many files")
    if any(i.file_size > ENTRY_MAX for i in infos.values()) or sum(i.file_size for i in infos.values()) > TOTAL_MAX:
        raise ValueError("zip too large unpacked")
    base = ""
    if "plugin.json" not in names:
        tops = {n.split("/")[0] for n in names}
        if len(tops) != 1 or next(iter(tops)) + "/plugin.json" not in names:
            raise ValueError("no plugin.json")
        base = next(iter(tops)) + "/"
    try:
        meta = json.loads(z.read(base + "plugin.json"))
    except Exception:
        meta = None
    ok = isinstance(meta, dict) and all(isinstance(meta.get(k, ""), str) for k in ("name", "version", "short"))
    pid = meta.get("id") if ok else None
    if not (isinstance(pid, str) and NAME.fullmatch(pid) and pid != "_core"):
        raise ValueError("bad plugin id")
    for need in ("main.js", "backend.py"):
        if base + need not in names:
            raise ValueError("missing " + need)
    return {"id": pid, "version": meta.get("version", ""), "base": base, "entries": len(names), "unpacked": sum(i.file_size for i in infos.values())}


def build(out_dir=None):
    with open(os.path.join(ROOT, "plugin.json")) as f:
        version = json.load(f)["version"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, executable in sorted(FILES):
            with open(os.path.join(ROOT, name), "rb") as f:
                body = f.read()
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))     # fixed time: the same files give the same bytes
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            z.writestr(info, body)
    data = buf.getvalue()
    out_dir = out_dir or os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "frame-battery-%s.zip" % version)
    with open(path, "wb") as f:
        f.write(data)
    return path, data


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", metavar="ZIP", help="only check this zip")
    ap.add_argument("--out", metavar="DIR", help="output directory (default: dist/)")
    a = ap.parse_args(argv)
    try:
        if a.check:
            with open(a.check, "rb") as f:
                data = f.read()
            path = a.check
        else:
            path, data = build(a.out)
        info = check(data)
    except (ValueError, OSError) as e:
        print("not installable: %s" % e, file=sys.stderr)
        return 1
    print("%s" % path)
    print("  Framey would accept it: installs as %r version %s, %d files, %d bytes unpacked, zip %d bytes" % (info["id"], info["version"], info["entries"], info["unpacked"], len(data)))
    print("  sha256 %s" % hashlib.sha256(data).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
