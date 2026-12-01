# SPDX-License-Identifier: GPL-2.0-only
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = ("README.md", os.path.join("docs", "design.md"))


def read(rel):
    with open(os.path.join(ROOT, rel)) as f:
        return f.read()


class Docs(unittest.TestCase):
    def targets(self, rel):
        text = read(rel)
        found = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|href)="([^"]+)"', text)
        base = os.path.dirname(rel)
        for t in found:
            if re.match(r"^(https?:|mailto:|#)", t):
                continue
            yield t, os.path.normpath(os.path.join(base, t.split("#")[0]))

    def test_every_relative_link_and_image_in_the_docs_exists(self):
        seen = 0
        for rel in DOCS:
            for target, path in self.targets(rel):
                self.assertTrue(os.path.exists(os.path.join(ROOT, path)), "%s links to %s, which does not exist" % (rel, target))
                seen += 1
        self.assertGreater(seen, 4)

    def test_the_screenshots_are_real_webps_of_a_sensible_size(self):
        images = [p for _, p in self.targets("README.md") if p.startswith("docs/images/")]
        self.assertEqual(len(images), 3)
        for p in images:
            with open(os.path.join(ROOT, p), "rb") as f:
                head = f.read(12)
            self.assertEqual(head[:4], b"RIFF", p)
            self.assertEqual(head[8:12], b"WEBP", p)
            self.assertLess(os.path.getsize(os.path.join(ROOT, p)), 500_000, p)

    def test_every_image_has_alt_text(self):
        for tag in re.findall(r"<img [^>]*>", read("README.md")):
            self.assertRegex(tag, r'alt="[^"]{20,}"')

    def test_the_images_are_not_shipped_in_the_framey_zip(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mz", os.path.join(ROOT, "make-zip.py"))
        mz = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mz)
        self.assertFalse([n for n, _ in mz.FILES if n.startswith("docs/images")])


if __name__ == "__main__":
    unittest.main()
