#!/usr/bin/env python3
"""The pins Dependabot cannot follow, against their upstream: python3 -I dev/watch-pins.py [--apply] [--only NAME |
--skip NAME]

Prints one line per pin: `ok`, `auto` (behind; --apply rewrites it) or `manual` (behind; a person bumps it, the
workflow opens an issue). Run hourly by .github/workflows/watch-pins.yml, which turns `auto` into a pull request:
Murmur's own (its newest release tag; merges itself once Test passes), and one for the others. `--only Murmur` /
`--skip Murmur` take one pin (by the first word of its name) or leave it out. Standard library only.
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
    ("Murmur (release)", "Cargo.toml", r'murmur = \{ git = "https://github.com/chriopter/murmur", tag = "(v[0-9.]+)"',
     lambda: newest_tag("https://github.com/chriopter/murmur"), True),
    ("libsignal", "Cargo.toml", r'git = "https://github.com/signalapp/libsignal", tag = "(v[0-9.]+)"',
     lambda: newest_tag("https://github.com/signalapp/libsignal"), True),
    ("Rust", "rust-toolchain.toml", r'channel = "([0-9.]+)"', rust_stable, True),
]


MURMUR = "https://github.com/chriopter/murmur"


def lock_murmur():
    """Cargo.lock's murmur entry to the tag Cargo.toml names: its commit and its crate version, nothing else (a full
    `cargo update -p murmur` re-resolves unrelated packages). The workflow checks the lock after (`cargo metadata
    --locked`) and updates Murmur's dependencies only if they changed."""
    tag = re.search(r'murmur = \{ git = "https://github.com/chriopter/murmur", tag = "(v[0-9.]+)"',
                    (ROOT / "Cargo.toml").read_text()).group(1)
    refs = dict((ref, sha) for sha, ref in remote(MURMUR, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"))
    commit = refs.get(f"refs/tags/{tag}^{{}}") or refs[f"refs/tags/{tag}"]
    version = re.search(r'^version = "([^"]+)"', get(f"https://raw.githubusercontent.com/chriopter/murmur/{commit}/Cargo.toml"),
                        re.M).group(1)
    lock = ROOT / "Cargo.lock"
    text = lock.read_text()
    block = re.compile(r'(\[\[package\]\]\nname = "murmur"\nversion = ")[^"]+("\nsource = "git\+https://github\.com/chriopter/murmur)'
                       r'\?[^"]+(")')
    new, n = block.subn(lambda m: f"{m.group(1)}{version}{m.group(2)}?tag={tag}#{commit}{m.group(3)}", text)
    if n != 1:
        sys.exit("watch-pins: no murmur entry in Cargo.lock")
    lock.write_text(new)
    print(f"Cargo.lock: murmur {version} {tag} {commit}")


def chosen(name):
    args = sys.argv[1:]
    first = name.split()[0]
    if "--only" in args:
        return first == args[args.index("--only") + 1]
    if "--skip" in args:
        return first != args[args.index("--skip") + 1]
    return True


def main():
    apply = "--apply" in sys.argv
    behind = False
    for name, file, pattern, newest, auto in PINS:
        if not chosen(name):
            continue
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
    lock_murmur() if "--lock-murmur" in sys.argv else main()
