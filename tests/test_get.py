# SPDX-License-Identifier: GPL-2.0-only
import io
import json
import os
import stat
import subprocess
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sandbox import ME, ROOT, Sandbox  # noqa: E402

GET = os.path.join(ROOT, "get.sh")


def read(path):
    with open(path) as f:
        return f.read()


def github_style_archive(prefix="frame-battery-main/"):
    """What GitHub's archive of the repository looks like: every file under one top folder. Built from the working tree."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], capture_output=True, text=True, cwd=ROOT)
    names = out.stdout.split() if out.returncode == 0 else []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            p = os.path.join(ROOT, n)
            if os.path.isfile(p):
                z.write(p, prefix + n)
    return buf.getvalue()


class GetBase(Sandbox):
    def setUp(self):
        super().setUp()
        self.archive = os.path.join(self.tmp.name, "archive.zip")
        with open(self.archive, "wb") as f:
            f.write(github_style_archive())
        self.dest = os.path.join(self.home, "framey", "plugins", "battery")
        os.makedirs(os.path.dirname(self.dest))
        self.env.update(HOME=self.home, FB_SUDO="env")

    def get(self, *args, extra=None, env=None, notty=True, archive=None):
        cmd = ["bash", GET, "--archive-url", "file://" + (archive or self.archive), "--dest", self.dest, *args]
        cmd += ["--", "--root", self.root, "--user", ME, *(extra or [])]
        return subprocess.run(cmd, capture_output=True, text=True, env=dict(self.env, **(env or {})), stdin=subprocess.DEVNULL, start_new_session=notty)


class OneLine(GetBase):
    def test_installs_the_plugin_and_the_limiter(self):
        r = self.get("--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isdir(self.dest) and not os.path.islink(self.dest))
        names = set(os.listdir(self.dest))
        self.assertTrue({"plugin.json", "main.js", "backend.py", "install.sh", "uninstall.sh", "link-plugin.sh", "root", "LICENSE"} <= names, names)
        for leak in ("tests", "get.sh", "make-zip.py", ".git", "local", "dist", "set-repo.sh", "run-tests.sh"):
            self.assertNotIn(leak, names)
        self.assertTrue(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))
        self.assertTrue(os.path.exists(self.path("var/lib/frame-battery/limiter.py")))
        self.assertIn("Reload modules", r.stdout)
        self.assertIn("already in place", r.stdout)
        self.assertNotIn("warning", r.stdout)

    def test_the_kept_files_are_exactly_the_zip_the_builder_makes(self):
        self.get("--yes")
        import importlib.util
        spec = importlib.util.spec_from_file_location("mz", os.path.join(ROOT, "make-zip.py")); mz = importlib.util.module_from_spec(spec); spec.loader.exec_module(mz)
        kept = sorted(os.path.relpath(os.path.join(d, f), self.dest) for d, _, fs in os.walk(self.dest) for f in fs)
        self.assertEqual(kept, sorted([n for n, _ in mz.FILES] + [".frame-battery-get"]))

    def test_scripts_are_executable_for_people_who_run_them_by_hand(self):
        self.get("--yes")
        for n in ("install.sh", "uninstall.sh", "link-plugin.sh", "root/limiter.py"):
            self.assertTrue(os.stat(os.path.join(self.dest, n)).st_mode & stat.S_IXUSR, n)

    def test_the_marker_records_where_it_came_from(self):
        self.get("--yes", "--repo", "alice/frame-battery", "--ref", "v1")
        with open(os.path.join(self.dest, ".frame-battery-get")) as f:
            m = json.load(f)
        self.assertEqual((m["repo"], m["ref"]), ("alice/frame-battery", "v1"))
        self.assertTrue(m["url"].startswith("file://"))

    def test_running_it_again_updates_and_leaves_no_debris(self):
        self.assertEqual(self.get("--yes").returncode, 0)
        with open(os.path.join(self.dest, "main.js"), "w") as f:
            f.write("old")
        self.assertEqual(self.get("--yes").returncode, 0)
        self.assertNotEqual(read(os.path.join(self.dest, "main.js")), "old")
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.dest)) if n != "battery"], [], "no stage or .old folders left behind")
        self.assertEqual(self.calls().count("restart frame-battery.service"), 2, "the service is restarted so new code runs")

    def test_extra_arguments_reach_the_installer(self):
        self.set_pause(1)
        r = self.get("--yes", extra=["--adopt"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.path("run/frame-battery/state.json")) as f:
            self.assertTrue(json.load(f)["we_paused"])


class Prompt(GetBase):
    def ask(self, answer):
        """Run get.sh on a real pseudo-terminal, as a person would, and return (screen text, exit code)."""
        import pty
        import select
        import time
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe("bash", ["bash", GET, "--archive-url", "file://" + self.archive, "--dest", self.dest, "--", "--root", self.root, "--user", ME], dict(self.env))
        out = b""
        end = time.time() + 20
        while time.time() < end and b"[y/N]" not in out:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    out += os.read(fd, 4096)
                except OSError:
                    break
        os.write(fd, answer + b"\n")
        while time.time() < end:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
        return out.decode(errors="replace"), os.waitpid(pid, 0)[1]

    def test_the_question_is_visible_on_a_terminal(self):
        screen, _ = self.ask(b"n")
        self.assertIn("Install frame-battery", screen); self.assertIn("[y/N]", screen)
        self.assertNotIn(".zip", screen.replace(self.archive, ""))
        self.assertIn("cancelled", screen)
        self.assertFalse(os.path.exists(self.dest), "answering no changes nothing")

    def test_answering_yes_installs(self):
        screen, status = self.ask(b"y")
        self.assertEqual(os.waitstatus_to_exitcode(status), 0, screen)
        self.assertTrue(os.path.exists(os.path.join(self.dest, "plugin.json")))
        self.assertNotIn("Framey would accept", screen)
        self.assertNotIn(".zip", screen.replace(self.archive, ""))


class Refusals(GetBase):
    def test_it_asks_first_and_without_a_terminal_it_stops(self):
        r = self.get()
        self.assertNotEqual(r.returncode, 0); self.assertIn("--yes", r.stderr)
        self.assertFalse(os.path.exists(self.dest), "nothing was downloaded or installed")

    def test_a_link_at_the_destination_is_never_replaced(self):
        target = os.path.join(self.tmp.name, "project"); os.makedirs(target)
        os.symlink(target, self.dest)
        r = self.get("--yes")
        self.assertNotEqual(r.returncode, 0); self.assertIn("is a link", r.stderr)
        self.assertTrue(os.path.islink(self.dest))

    def test_bad_archives_change_nothing(self):
        cases = {"not a zip": b"hello"}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("frame-battery-main/readme.txt", "x")
        cases["wrong project"] = buf.getvalue()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a/../../evil", "x"); z.writestr("frame-battery-main/plugin.json", "{}")
        cases["path traversal"] = buf.getvalue()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("one/plugin.json", "{}"); z.writestr("two/plugin.json", "{}")
        cases["two top folders"] = buf.getvalue()
        sneaky = io.BytesIO()                                    # a complete, valid archive with one extra entry that climbs out
        with zipfile.ZipFile(io.BytesIO(github_style_archive())) as good, zipfile.ZipFile(sneaky, "w") as z:
            for i in good.infolist():
                z.writestr(i, good.read(i))
            z.writestr("frame-battery-main/../outside.txt", "x")
        cases["valid but with a path that climbs out"] = sneaky.getvalue()
        for label, data in cases.items():
            bad = os.path.join(self.tmp.name, "bad.zip")
            with open(bad, "wb") as f:
                f.write(data)
            r = self.get("--yes", archive=bad)
            self.assertNotEqual(r.returncode, 0, label)
            self.assertFalse(os.path.exists(self.dest), label)
            self.assertFalse(os.path.exists(self.path("etc/systemd/system/frame-battery.service")), label)

    def test_a_bad_archive_leaves_an_existing_install_alone(self):
        self.assertEqual(self.get("--yes").returncode, 0)
        before = read(os.path.join(self.dest, "main.js"))
        bad = os.path.join(self.tmp.name, "bad.zip")
        with open(bad, "wb") as f:
            f.write(b"hello")
        self.assertNotEqual(self.get("--yes", archive=bad).returncode, 0)
        self.assertEqual(read(os.path.join(self.dest, "main.js")), before)

    def test_a_missing_download_is_reported(self):
        r = self.get("--yes", archive=os.path.join(self.tmp.name, "nope.zip"))
        self.assertNotEqual(r.returncode, 0); self.assertIn("download failed", r.stderr)

    def test_the_limiter_install_failing_is_reported_with_how_to_retry(self):
        r = self.get("--yes", env={"STUB_NEW_WORKS": "0"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sudo bash", r.stderr); self.assertIn("install.sh", r.stderr)
        self.assertTrue(os.path.isdir(self.dest), "the plugin files stay so the install can be retried")

    def test_it_will_not_run_as_root(self):
        if os.getuid() != 0:
            self.skipTest("only meaningful as root")
        self.assertIn("not root", self.get("--yes").stderr)


class PlanAndRepo(GetBase):
    def run_plain(self, *args):
        return subprocess.run(["bash", GET, *args], capture_output=True, text=True, env=dict(self.env), stdin=subprocess.DEVNULL, start_new_session=True)

    def test_dry_run_shows_the_plan_and_touches_nothing(self):
        r = self.run_plain("--dry-run", "--repo", "alice/frame-battery", "--ref", "v0.3.1", "--dest", self.dest)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("alice/frame-battery, v0.3.1", r.stdout); self.assertNotIn(".zip", r.stdout)
        self.assertIn(self.dest, r.stdout); self.assertIn("dry run", r.stdout)
        self.assertFalse(os.path.exists(self.dest)); self.assertEqual(self.calls(), [])

    def test_the_placeholder_repository_name_is_refused_until_it_is_set(self):
        r = self.run_plain("--dry-run", "--dest", self.dest)
        if "OWNER/frame-battery" in read(GET):
            self.assertNotEqual(r.returncode, 0); self.assertIn("placeholder", r.stderr)
        else:
            self.assertEqual(r.returncode, 0)

    def test_odd_repositories_refs_and_destinations_are_refused(self):
        for args in (["--repo", "not a repo"], ["--repo", "a/b/c"], ["--repo", "a/b", "--ref", "x y"], ["--repo", "a/b", "--ref", "../x"], ["--repo", "a/b", "--dest", "/tmp/a b;rm"]):
            r = self.run_plain("--dry-run", *args)
            self.assertNotEqual(r.returncode, 0, args)

    def test_unknown_option(self):
        self.assertNotEqual(self.run_plain("--bogus").returncode, 0)

    def test_help_works_even_when_piped(self):
        r = subprocess.run(["bash", "-s", "--", "--help"], input=read(GET), capture_output=True, text=True, env=self.env)   # as `curl | bash -s -- --help`
        self.assertEqual(r.returncode, 0); self.assertIn("one-line installer", r.stdout)

    def test_a_download_cut_short_does_nothing(self):
        text = read(GET)
        half = text[: len(text) // 2]
        r = subprocess.run(["bash", "-s", "--", "--yes", "--dest", self.dest], input=half, capture_output=True, text=True, env=self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.dest)); self.assertEqual(self.calls(), [])
        self.assertTrue(text.rstrip().endswith('main "$@"'), "the work only starts on the last line")


class Uninstall(GetBase):
    def test_removes_the_limiter_and_the_folder_it_installed(self):
        self.get("--yes")
        r = self.get("--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.dest))
        self.assertFalse(os.path.exists(self.path("etc/systemd/system/frame-battery.service")))
        self.assertIn("disable --now frame-battery.service", self.calls())

    def test_keeps_a_folder_it_did_not_install(self):
        os.makedirs(self.dest)
        for n in ("uninstall.sh",):
            with open(os.path.join(self.dest, n), "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
        r = self.get("--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isdir(self.dest)); self.assertIn("left", r.stdout)

    def test_nothing_installed(self):
        r = self.get("--uninstall")
        self.assertNotEqual(r.returncode, 0); self.assertIn("nothing installed", r.stderr)

    def test_dry_run_uninstall(self):
        self.get("--yes"); open(self.stublog, "w").close()
        r = self.get("--uninstall", "--dry-run")
        self.assertEqual(r.returncode, 0); self.assertTrue(os.path.isdir(self.dest)); self.assertEqual(self.calls(), [])


class SetRepo(Sandbox):
    def copy_tree(self):
        d = os.path.join(self.tmp.name, "proj"); os.makedirs(d)
        for n in ("README.md", "get.sh", "set-repo.sh"):
            with open(os.path.join(ROOT, n)) as f, open(os.path.join(d, n), "w") as g:
                g.write(f.read())
        return d

    def run_in(self, d, *args):
        return subprocess.run(["bash", os.path.join(d, "set-repo.sh"), *args], capture_output=True, text=True, cwd=d)

    def test_replaces_every_placeholder_and_the_check_agrees(self):
        d = self.copy_tree()
        before = sum(read(os.path.join(d, n)).count("OWNER/frame-battery") for n in ("README.md", "get.sh"))
        if before == 0:
            self.skipTest("the repository name is already set in this checkout")
        self.assertEqual(self.run_in(d, "--check").returncode, 1)
        r = self.run_in(d, "alice/frame-battery")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = "".join(read(os.path.join(d, n)) for n in ("README.md", "get.sh"))
        self.assertNotIn("OWNER/frame-battery", text)
        self.assertEqual(text.count("alice/frame-battery"), before)
        self.assertEqual(self.run_in(d, "--check").returncode, 0)
        self.assertEqual(self.run_in(d, "alice/frame-battery").returncode, 1, "nothing left to replace")

    def test_refuses_bad_names(self):
        d = self.copy_tree()
        for bad in ("nope", "a/b/c", "a b/c", "OWNER/frame-battery", "a/b;rm"):
            self.assertNotEqual(self.run_in(d, bad).returncode, 0, bad)

    def test_the_result_still_works(self):
        d = self.copy_tree()
        if "OWNER/frame-battery" not in read(os.path.join(d, "get.sh")):
            self.skipTest("the repository name is already set in this checkout")
        self.run_in(d, "alice/frame-battery")
        r = subprocess.run(["bash", os.path.join(d, "get.sh"), "--dry-run", "--dest", os.path.join(self.tmp.name, "x", "battery")], capture_output=True, text=True, env=dict(self.env, HOME=self.home), stdin=subprocess.DEVNULL, start_new_session=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("alice/frame-battery, main", r.stdout)
