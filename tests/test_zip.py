# SPDX-License-Identifier: GPL-2.0-only
import hashlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from sandbox import ME, ROOT, Sandbox  # noqa: E402

spec = importlib.util.spec_from_file_location("make_zip", os.path.join(ROOT, "make-zip.py"))
mz = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mz)


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


GOOD = {"plugin.json": json.dumps({"id": "battery", "name": "Battery", "version": "1"}), "main.js": "x", "backend.py": "y"}


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path, self.data = mz.build(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_framey_would_accept_it(self):
        info = mz.check(self.data)
        self.assertEqual((info["id"], info["base"]), ("battery", ""))
        with open(os.path.join(ROOT, "plugin.json")) as f:
            self.assertEqual(info["version"], json.load(f)["version"])
        self.assertTrue(self.path.endswith("frame-battery-%s.zip" % info["version"]))

    def test_it_holds_what_is_needed_and_nothing_local(self):
        names = set(zipfile.ZipFile(io.BytesIO(self.data)).namelist())
        self.assertEqual(names, {n for n, _ in mz.FILES})
        for need in ("plugin.json", "main.js", "backend.py", "install.sh", "uninstall.sh", "link-plugin.sh", "root/limiter.py", "root/frame-battery.service"):
            self.assertIn(need, names)
        for n in names:
            self.assertFalse(n.startswith(("tests/", "local/", ".git", "dist/")), n)

    def test_every_file_is_byte_identical_to_the_repo(self):
        z = zipfile.ZipFile(io.BytesIO(self.data))
        for n in z.namelist():
            with open(os.path.join(ROOT, n), "rb") as f:
                self.assertEqual(z.read(n), f.read(), n)

    def test_it_is_reproducible(self):
        with tempfile.TemporaryDirectory() as d:
            _, again = mz.build(d)
        self.assertEqual(hashlib.sha256(again).hexdigest(), hashlib.sha256(self.data).hexdigest())
        for i in zipfile.ZipFile(io.BytesIO(self.data)).infolist():
            self.assertEqual(i.date_time, (1980, 1, 1, 0, 0, 0), "%s carries a real timestamp, so two builds would differ across seconds" % i.filename)
        self.assertEqual([i.filename for i in zipfile.ZipFile(io.BytesIO(self.data)).infolist()], sorted(n for n, _ in mz.FILES), "entries in a fixed order")

    def test_scripts_carry_the_executable_bit_for_people_who_unzip_by_hand(self):
        for i in zipfile.ZipFile(io.BytesIO(self.data)).infolist():
            mode = (i.external_attr >> 16) & 0o777
            self.assertEqual(bool(mode & 0o100), i.filename.endswith((".sh", "limiter.py")), i.filename)

    def test_it_is_small(self):
        self.assertLess(len(self.data), 500_000)

    def test_the_command_line_builds_and_checks(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([os.path.join(ROOT, "make-zip.py"), "--out", d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Framey would accept it", r.stdout)
            z = os.path.join(d, os.listdir(d)[0])
            self.assertEqual(subprocess.run([os.path.join(ROOT, "make-zip.py"), "--check", z], capture_output=True).returncode, 0)
            with open(os.path.join(d, "bad.zip"), "wb") as f:
                f.write(b"not a zip")
            r = subprocess.run([os.path.join(ROOT, "make-zip.py"), "--check", os.path.join(d, "bad.zip")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1); self.assertIn("not a zip", r.stderr)

    def test_a_github_style_archive_is_accepted_too(self):
        out = subprocess.run(["git", "archive", "--format=zip", "--prefix=frame-battery-main/", "HEAD"], capture_output=True, cwd=ROOT)
        if out.returncode:
            self.skipTest("not a git checkout")
        info = mz.check(out.stdout)
        self.assertEqual((info["id"], info["base"]), ("battery", "frame-battery-main/"))


class FrameysRules(unittest.TestCase):
    """The checker must refuse what Framey refuses (rules copied from its install_zip)."""

    def refuses(self, data, why):
        with self.assertRaises(ValueError) as c:
            mz.check(data)
        self.assertIn(why, str(c.exception))

    def test_good(self):
        self.assertEqual(mz.check(make_zip(GOOD))["id"], "battery")

    def test_not_a_zip_and_too_big(self):
        self.refuses(b"hello", "not a zip")
        self.refuses(b"x" * 5_000_001, "over 5 MB")

    def test_unsafe_paths_and_too_many_files(self):
        for bad in ("../evil", "a/../b", "/abs", "a\\b", "a/b/c/d/e/f/g/h/i.txt"):
            self.refuses(make_zip(dict(GOOD, **{bad: "x"})), "unsafe paths")
        self.refuses(make_zip(dict(GOOD, **{"f%d" % i: "x" for i in range(500)})), "too many files")

    def test_plugin_json_rules(self):
        self.refuses(make_zip({"main.js": "x", "backend.py": "y"}), "no plugin.json")
        self.refuses(make_zip({"a/plugin.json": "{}", "b/main.js": "x"}), "no plugin.json")
        for meta in ({"id": "Battery"}, {"id": "_core"}, {"id": "a" * 33}, {"id": 5}, {"name": "x"}, {"id": "ok", "name": 5}, {"id": "ok", "version": 1}):
            self.refuses(make_zip(dict(GOOD, **{"plugin.json": json.dumps(meta)})), "bad plugin id")
        self.refuses(make_zip(dict(GOOD, **{"plugin.json": "{not json"})), "bad plugin id")

    def test_a_single_top_folder_is_fine_two_are_not(self):
        top = {"frame-battery-main/" + k: v for k, v in GOOD.items()}
        self.assertEqual(mz.check(make_zip(top))["base"], "frame-battery-main/")
        self.refuses(make_zip(dict(top, **{"other/readme": "x"})), "no plugin.json")

    def test_the_page_and_backend_must_be_there(self):
        self.refuses(make_zip({"plugin.json": GOOD["plugin.json"], "backend.py": "y"}), "missing main.js")
        self.refuses(make_zip({"plugin.json": GOOD["plugin.json"], "main.js": "x"}), "missing backend.py")


class InstalledFromAZip(Sandbox):
    """What Framey does to a zip: unpack without the executable bit. The install must still work, and must not mind that the
    folder it runs from already is the Framey plugin folder."""

    def unpack_like_framey(self):
        _, data = mz.build(os.path.join(self.tmp.name, "dist"))
        dest = os.path.join(self.home, "framey", "plugins", "battery")
        for i in zipfile.ZipFile(io.BytesIO(data)).infolist():
            target = os.path.join(dest, i.filename)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:                      # plain open(): mode 0644, like Framey
                f.write(zipfile.ZipFile(io.BytesIO(data)).read(i))
        return dest

    def run_from(self, folder, *args):
        return subprocess.run(["bash", os.path.join(folder, "install.sh"), "--root", self.root, "--home", self.home, "--user", ME, *args],
                              capture_output=True, text=True, env=self.env, cwd=folder)

    def test_no_script_is_executable_after_a_zip_install(self):
        dest = self.unpack_like_framey()
        for n in ("install.sh", "uninstall.sh", "link-plugin.sh", "root/limiter.py"):
            self.assertFalse(os.stat(os.path.join(dest, n)).st_mode & stat.S_IXUSR, n)

    def test_install_works_from_the_unpacked_folder_and_calls_it_already_in_place(self):
        dest = self.unpack_like_framey()
        r = self.run_from(dest)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already in place", r.stdout)
        self.assertNotIn("warning", r.stdout)
        self.assertTrue(os.path.isdir(dest) and not os.path.islink(dest), "the plugin folder is left as Framey made it")
        self.assertTrue(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))
        self.assertTrue(os.path.exists(self.path("var/lib/frame-battery/limiter.py")))

    def test_uninstall_from_the_unpacked_folder_leaves_the_plugin_folder_alone(self):
        dest = self.unpack_like_framey(); self.run_from(dest)
        r = subprocess.run(["bash", os.path.join(dest, "uninstall.sh"), "--root", self.root, "--home", self.home, "--user", ME], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isdir(dest), "removing the limiter does not delete the page")

    def test_the_plain_link_script_agrees_it_is_already_there(self):
        dest = self.unpack_like_framey()
        env = dict(self.env, HOME=self.home, FRAMEY_PLUGINS=os.path.join(self.home, "framey", "plugins"))
        r = subprocess.run(["bash", os.path.join(dest, "link-plugin.sh")], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("already in place", r.stdout)


if __name__ == "__main__":
    unittest.main()
