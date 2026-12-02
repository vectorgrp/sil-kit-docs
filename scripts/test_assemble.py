# SPDX-FileCopyrightText: 2026 Vector Informatik GmbH
#
# SPDX-License-Identifier: MIT

import json
import os
import subprocess
import tempfile
import unittest

import assemble

PAGE = "<!doctype html>\n<html>\n<head>\n<title>{}</title>\n</head>\n<body>{}</body>\n</html>\n"


def run_git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)


def write(folder, relative, content):
    path = os.path.join(folder, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def read(folder, relative):
    with open(os.path.join(folder, relative), encoding="utf-8") as f:
        return f.read()


class Site(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        self.out = os.path.join(self.tmp.name, "site")
        os.makedirs(self.repo)
        run_git(self.repo, "init", "--quiet", "--initial-branch=main")
        run_git(self.repo, "config", "user.name", "test")
        run_git(self.repo, "config", "user.email", "test@example.com")
        run_git(self.repo, "config", "commit.gpgsign", "false")
        write(self.repo, "README.md", "readme\n")
        run_git(self.repo, "add", "-A")
        run_git(self.repo, "commit", "--quiet", "-m", "main")
        self.log = []

    def branch(self, name, files=None):
        """A docs/<name> branch with no history, holding one version's pages."""
        if files is None:
            files = {"index.html": PAGE.format(name, name), "api/can.html": PAGE.format("CAN", name)}
        run_git(self.repo, "switch", "--quiet", "--orphan", "docs/" + name)
        for relative, content in files.items():
            write(self.repo, relative, content)
        run_git(self.repo, "add", "-A")
        run_git(self.repo, "commit", "--quiet", "-m", name)
        run_git(self.repo, "switch", "--quiet", "main")

    def assemble(self, legacy_root=None):
        return assemble.assemble(self.repo, "refs/heads/docs/", self.out, legacy_root, log=self.log.append)

    def versions(self, folder=""):
        return json.loads(read(self.out, os.path.join(folder, "versions.json")))

    def test_every_branch_gets_its_folder(self):
        for name in ["main", "v5.0.8", "v5.0.10", "pr-12"]:
            self.branch(name)
        self.assemble()

        for name in ["main", "v5.0.8", "v5.0.10", "pr-12"]:
            self.assertIn(f"<body>{name}</body>", read(self.out, f"{name}/api/can.html"))

    def test_root_is_the_newest_release_by_number(self):
        for name in ["main", "v5.0.9", "v5.0.10", "v4.0.56"]:
            self.branch(name)
        self.assemble()

        self.assertIn("<body>v5.0.10</body>", read(self.out, "index.html"))
        self.assertIn("<body>v5.0.10</body>", read(self.out, "api/can.html"))

    def test_versions_json(self):
        for name in ["main", "v5.0.8", "v5.0.10", "pr-12"]:
            self.branch(name)
        self.assemble()

        offered = [
            {"name": "v5.0.10", "path": "v5.0.10/"},
            {"name": "v5.0.8", "path": "v5.0.8/"},
            {"name": "main", "path": "main/"},
        ]
        self.assertEqual(self.versions(), {"current": "v5.0.10", "root": "", "latest": "v5.0.10", "versions": offered})
        self.assertEqual(self.versions("v5.0.8"), {"current": "v5.0.8", "root": "../", "latest": "v5.0.10", "versions": offered})
        self.assertEqual(self.versions("pr-12")["current"], "pr-12")
        self.assertEqual(self.versions("pr-12")["versions"], offered)

    def test_only_main_and_previews_are_noindex(self):
        for name in ["main", "v5.0.8", "pr-12"]:
            self.branch(name)
        self.assemble()

        for page in ["main/index.html", "main/api/can.html", "pr-12/api/can.html"]:
            html = read(self.out, page)
            self.assertIn("<head>\n" + assemble.NOINDEX, html, page)
            self.assertEqual(html.count(assemble.NOINDEX), 1, page)
        for page in ["v5.0.8/index.html", "index.html"]:
            self.assertNotIn(assemble.NOINDEX, read(self.out, page), page)

    def test_unknown_names_are_skipped(self):
        for name in ["main", "v5.0.9-rc1", "feature"]:
            self.branch(name)
        self.assemble()

        self.assertFalse(os.path.exists(os.path.join(self.out, "v5.0.9-rc1")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "feature")))
        self.assertEqual(len([line for line in self.log if line.startswith("skipping")]), 2)

    def test_legacy_root_until_the_first_release(self):
        self.branch("main")
        legacy = os.path.join(self.tmp.name, "legacy")
        write(legacy, "index.html", PAGE.format("legacy", "5.0.8"))
        write(legacy, "changelog/overview.html", PAGE.format("changelog", "5.0.8"))
        self.assemble(legacy_root=legacy)

        self.assertIn("<body>5.0.8</body>", read(self.out, "changelog/overview.html"))
        self.assertIn("<body>main</body>", read(self.out, "main/index.html"))
        self.assertEqual(self.versions(), {"current": None, "root": "", "latest": None,
                                           "versions": [{"name": "main", "path": "main/"}]})

    def test_no_branches_yet_publishes_the_legacy_root(self):
        legacy = os.path.join(self.tmp.name, "legacy")
        write(legacy, "index.html", PAGE.format("legacy", "5.0.8"))
        self.assemble(legacy_root=legacy)

        self.assertEqual(sorted(os.listdir(self.out)), ["index.html", "versions.json"])
        self.assertEqual(self.versions(), {"current": None, "root": "", "latest": None, "versions": []})

    def test_a_release_replaces_the_legacy_root(self):
        self.branch("v5.0.9")
        legacy = os.path.join(self.tmp.name, "legacy")
        write(legacy, "index.html", PAGE.format("legacy", "5.0.8"))
        self.assemble(legacy_root=legacy)

        self.assertIn("<body>v5.0.9</body>", read(self.out, "index.html"))

    def test_only_main_redirects_the_root(self):
        self.branch("main")
        self.assemble()

        self.assertIn('url=main/"', read(self.out, "index.html"))

    def test_nothing_to_publish(self):
        with self.assertRaisesRegex(assemble.AssembleError, "nothing to publish"):
            self.assemble()

    def test_a_root_entry_that_is_a_version_folder(self):
        self.branch("main")
        self.branch("v5.0.9", {"index.html": PAGE.format("x", "x"), "main/index.html": PAGE.format("x", "x")})
        with self.assertRaisesRegex(assemble.AssembleError, "top-level 'main'"):
            self.assemble()

    def test_refuses_an_output_folder_with_content(self):
        self.branch("main")
        write(self.out, "keep.txt", "mine")
        with self.assertRaisesRegex(assemble.AssembleError, "isn't empty"):
            self.assemble()
        self.assertEqual(read(self.out, "keep.txt"), "mine")


class Classify(unittest.TestCase):
    def test_names(self):
        self.assertEqual(assemble.classify("main"), ("main", None))
        self.assertEqual(assemble.classify("v5.0.10"), ("release", (5, 0, 10)))
        self.assertEqual(assemble.classify("pr-464"), ("preview", 464))
        for name in ["v5.0", "v5.0.7-rc1", "5.0.8", "pr-", "pr-12a", "Main"]:
            self.assertIsNone(assemble.classify(name), name)


if __name__ == "__main__":
    unittest.main()
