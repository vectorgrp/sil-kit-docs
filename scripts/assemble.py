#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Vector Informatik GmbH
#
# SPDX-License-Identifier: MIT

"""Assemble the Pages site from the docs/* branches.

Each branch holds one version's HTML at its top level:

    docs/main     ->  main/
    docs/vX.Y.Z   ->  vX.Y.Z/
    docs/pr-N     ->  pr-N/

The newest release is copied to the site root as well, so links from before
the versioned site keep working. Until the first release branch exists, the
root is the single-version docs folder on main (--legacy-root).

Every version folder, and the root, gets a versions.json for the version
drop-down: which version the folder is, where the site root is relative to
it, and the releases and main to offer. Pages of main and of PRs get a
noindex, so search engines stick to releases.
"""

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

RELEASE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
PREVIEW = re.compile(r"^pr-(\d+)$")
HEAD_TAG = re.compile(r"<head(\s[^>]*)?>", re.IGNORECASE)
NOINDEX = '<meta name="robots" content="noindex">'

# Published sites may be no larger than 1 GB.
PAGES_LIMIT = 1024 * 1024 * 1024
WARN_AT = PAGES_LIMIT * 9 // 10


class AssembleError(Exception):
    pass


def git(repo, *args, binary=False):
    result = subprocess.run(["git", "-C", repo, *args], capture_output=True, check=False)
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise AssembleError(f"git {' '.join(args)}: {message}")
    if binary:
        return result.stdout
    return result.stdout.decode()


def list_branches(repo, ref_prefix):
    output = git(repo, "for-each-ref", "--format=%(refname)", ref_prefix)
    names = []
    for refname in output.splitlines():
        names.append(refname[len(ref_prefix):])
    return names


def classify(name):
    """Returns ("release", version tuple), ("main", None), ("preview",
    number) or None for a name the site doesn't publish."""
    if name == "main":
        return ("main", None)
    release = RELEASE.match(name)
    if release:
        version = tuple(int(part) for part in release.groups())
        return ("release", version)
    preview = PREVIEW.match(name)
    if preview:
        return ("preview", int(preview.group(1)))
    return None


def extract(repo, ref, destination):
    archive = git(repo, "archive", "--format=tar", ref, binary=True)
    os.makedirs(destination)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        tar.extractall(destination, filter="data")


def add_noindex(folder):
    for directory, _, files in os.walk(folder):
        for name in files:
            if not name.endswith(".html"):
                continue
            path = os.path.join(directory, name)
            with open(path, encoding="utf-8") as f:
                html = f.read()
            if NOINDEX in html:
                continue
            marked = HEAD_TAG.sub(lambda m: m.group(0) + "\n" + NOINDEX, html, count=1)
            with open(path, "w", encoding="utf-8") as f:
                f.write(marked)


def write_versions(folder, current, root, latest, offered):
    data = {
        "current": current,
        "root": root,
        "latest": latest,
        "versions": offered,
    }
    with open(os.path.join(folder, "versions.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def copy_to_root(source, out, folder_names):
    for entry in os.listdir(source):
        if entry in folder_names:
            raise AssembleError(f"{source} has a top-level {entry!r}, which is also a version folder")
    shutil.copytree(source, out, dirs_exist_ok=True)


def write_redirect(out, target):
    page = (
        "<!doctype html>\n"
        '<meta charset="utf-8">\n'
        f'<meta http-equiv="refresh" content="0; url={target}">\n'
        f'<link rel="canonical" href="{target}">\n'
        f'<a href="{target}">{target}</a>\n'
    )
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)


def tree_size(folder):
    total = 0
    for directory, _, files in os.walk(folder):
        for name in files:
            total += os.path.getsize(os.path.join(directory, name))
    return total


def assemble(repo, ref_prefix, out, legacy_root=None, log=print):
    if os.path.exists(out) and os.listdir(out):
        raise AssembleError(f"{out} isn't empty")
    os.makedirs(out, exist_ok=True)

    releases = []
    has_main = False
    previews = []
    for name in list_branches(repo, ref_prefix):
        kind = classify(name)
        if kind is None:
            log(f"skipping {ref_prefix}{name}: not main, vX.Y.Z or pr-N")
            continue
        if kind[0] == "release":
            releases.append((kind[1], name))
        elif kind[0] == "main":
            has_main = True
        else:
            previews.append(name)

    releases.sort(reverse=True)
    release_names = [name for _, name in releases]
    latest = release_names[0] if release_names else None

    offered = []
    for name in release_names:
        offered.append({"name": name, "path": name + "/"})
    if has_main:
        offered.append({"name": "main", "path": "main/"})

    folder_names = list(release_names) + previews
    if has_main:
        folder_names.append("main")

    for name in folder_names:
        folder = os.path.join(out, name)
        extract(repo, ref_prefix + name, folder)
        if name == "main" or name in previews:
            add_noindex(folder)
        write_versions(folder, name, "../", latest, offered)
        log(f"{name}/: {tree_size(folder) / 1048576:.1f} MB")

    if latest is not None:
        copy_to_root(os.path.join(out, latest), out, folder_names)
        write_versions(out, latest, "", latest, offered)
        log(f"root: {latest}")
    elif legacy_root and os.path.isdir(legacy_root):
        copy_to_root(legacy_root, out, folder_names)
        write_versions(out, None, "", latest, offered)
        log(f"root: {legacy_root} (no release branch yet)")
    elif has_main:
        write_redirect(out, "main/")
        write_versions(out, None, "", latest, offered)
        log("root: redirect to main/ (no release branch, no legacy docs)")
    else:
        raise AssembleError("nothing to publish: no docs/* branch and no legacy docs")

    size = tree_size(out)
    log(f"site: {size / 1048576:.1f} MB")
    if size > WARN_AT:
        log(f"::warning::the site is {size / 1048576:.0f} MB; Pages refuses more than 1024 MB")
    return size


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="where to write the site; must be empty")
    parser.add_argument("--repo", default=".", help="the sil-kit-docs clone (default: .)")
    parser.add_argument("--refs", default="refs/remotes/origin/docs/",
                        help="where the docs branches are (default: refs/remotes/origin/docs/)")
    parser.add_argument("--legacy-root", help="the root until the first release branch exists")
    args = parser.parse_args(argv)
    try:
        assemble(args.repo, args.refs, args.out, args.legacy_root)
    except AssembleError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
