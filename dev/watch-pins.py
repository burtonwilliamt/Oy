#!/usr/bin/env python3
"""The pins Dependabot cannot follow, against their upstream: python3 -I dev/watch-pins.py [--apply]

Prints one line per pin: `ok`, `auto` (behind; --apply rewrites it) or `manual` (behind; a person bumps it, the
workflow opens an issue). Run weekly by .github/workflows/watch-pins.yml, which turns `auto` into a pull request.
Standard library only.
"""

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "oy-watch-pins (github.com/chriopter/Oy)"}
SEMVER_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read().decode()


def remote(url, *refs):
    out = subprocess.run(["git", "ls-remote", url, *refs], capture_output=True, text=True, check=True).stdout
    return [line.split("\t") for line in out.splitlines()]


def newest_tag(url):
    tags = [ref.removeprefix("refs/tags/") for _, ref in remote(url, "refs/tags/v*")]
    tags = [t for t in tags if SEMVER_TAG.fullmatch(t)]
    return max(tags, key=lambda t: tuple(map(int, SEMVER_TAG.fullmatch(t).groups())))


def head(url, branch="main"):
    return remote(url, f"refs/heads/{branch}")[0][0]


def rust_stable():
    return re.search(r'\[pkg\.rustc\]\nversion = "([0-9.]+) ', get("https://static.rust-lang.org/dist/channel-rust-stable.toml")).group(1)


# (name, file, regex whose group 1 is the pinned value, newest(), auto)
PINS = [
    ("Murmur (main)", "Cargo.toml", r'murmur = \{ git = "https://github.com/chriopter/murmur", rev = "([0-9a-f]{40})"',
     lambda: head("https://github.com/chriopter/murmur"), True),
    ("libsignal", "Cargo.toml", r'git = "https://github.com/signalapp/libsignal", tag = "(v[0-9.]+)"',
     lambda: newest_tag("https://github.com/signalapp/libsignal"), True),
    ("Rust", "rust-toolchain.toml", r'channel = "([0-9.]+)"', rust_stable, True),
]


def main():
    apply = "--apply" in sys.argv
    behind = False
    for name, file, pattern, newest, auto in PINS:
        path = ROOT / file
        text = path.read_text()
        pinned = set(re.findall(pattern, text))
        if len(pinned) != 1:
            sys.exit(f"watch-pins: {name}: expected one pinned value in {file}, found {sorted(pinned)}")
        old, new = pinned.pop(), newest()
        if old == new:
            print(f"ok {name} {old}")
            continue
        behind = True
        print(f"{'auto' if auto else 'manual'} {name} {old} -> {new} ({file})")
        if auto and apply:
            path.write_text(re.sub(pattern, lambda m: m.group(0).replace(old, new), text))
    return behind


if __name__ == "__main__":
    main()
