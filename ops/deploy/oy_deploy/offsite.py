"""The off-site copy ([backup] offsite): its credentials (from the operator's command, kept in memory or in a private
temporary file for rclone here) and `backup fetch --offsite`: a db archive and the photos its snapshot names, put back
together into the layout `oy backup export` reads (snapshot/blobs/<slot>)."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .config import Backup


class Failed(Exception):
    pass


def conf(b: Backup) -> str:
    """The off-site remote's rclone.conf, as the operator's command prints it (never written by oy-deploy)."""
    if not b.offsite_conf_command:
        raise Failed("[backup] offsite_conf_command: the command that prints the off-site rclone.conf is not set")
    r = subprocess.run(b.offsite_conf_command, capture_output=True, text=True, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        raise Failed(f"offsite_conf_command failed (exit {r.returncode}): {r.stderr.strip()[-200:]}")
    return r.stdout if r.stdout.endswith("\n") else r.stdout + "\n"


@contextmanager
def rclone_env(b: Backup):
    """An environment for rclone here with the off-site credentials in a 0600 file of a 0700 temporary directory,
    deleted on the way out."""
    with tempfile.TemporaryDirectory(prefix="oy-offsite-") as d:
        path = Path(d) / "rclone.conf"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(conf(b))
        yield {**os.environ, "RCLONE_CONFIG": str(path)}


def rclone(env, *args) -> str:
    r = subprocess.run(["rclone", *args], env=env, capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise Failed(f"rclone {args[0]}: exit {r.returncode}: {r.stderr.strip()[-300:]}")
    return r.stdout


def decrypt(identity: str, src: Path, dst: Path) -> None:
    with open(dst, "wb") as out:
        r = subprocess.run(["age", "-d", "-i", identity, str(src)], stdout=out, stderr=subprocess.PIPE, check=False)
    if r.returncode != 0:
        raise Failed(f"{src.name}: does not decrypt: {r.stderr.decode(errors='replace').strip()[-200:]}")


def fetch(b: Backup, node: str, dest: Path, name: str | None = None, say=print) -> dict:
    """The newest (or `name`) db archive of `node` and its photos, decrypted into dest: etc/, snapshot/ with blobs/."""
    identity = str(Path(b.identity).expanduser())
    off = f"{b.offsite.rstrip('/')}/{node}"
    with rclone_env(b) as env:
        if not name:
            names = sorted(rclone(env, "lsf", "--files-only", "--include", f"oy-{node}-*.tar.zst.age",
                                  f"{off}/db").split())
            if not names:
                raise Failed(f"no db archive in {off}/db")
            name = names[-1]
        rclone(env, "copyto", f"{off}/db/{name}", str(dest / name))
        with subprocess.Popen(["age", "-d", "-i", identity, str(dest / name)], stdout=subprocess.PIPE) as dec, \
                subprocess.Popen(["zstd", "-d", "-q"], stdin=dec.stdout, stdout=subprocess.PIPE) as unz:
            dec.stdout.close()
            subprocess.run(["tar", "-x", "-C", str(dest)], stdin=unz.stdout, check=True)
        if dec.returncode or unz.returncode:
            raise Failed(f"{name}: could not decrypt (age {dec.returncode}, zstd {unz.returncode})")
        snap = dest / "snapshot"
        db = sqlite3.connect(f"file:{snap / 'stray.db'}?mode=ro", uri=True)
        want = db.execute(
            "SELECT r.slot, lower(hex(r.digest)) FROM message_blob b JOIN records r "
            "ON r.id = 'message_blob' || char(0) || b.id WHERE r.blob = 1 AND r.deleted IS NULL "
            "AND r.digest IS NOT NULL").fetchall()
        db.close()
        enc = dest / ".blobs"
        enc.mkdir(mode=0o700)
        listing = enc / "want.txt"
        listing.write_text("".join(f"{d}.age\n" for d in sorted({d for _, d in want})))
        if want:
            rclone(env, "copy", "--transfers", "8", "--files-from", str(listing), f"{off}/blobs", str(enc))
    (snap / "blobs").mkdir(exist_ok=True)
    missing, bad = [], []
    for slot, digest in want:
        src = enc / f"{digest}.age"
        if not src.is_file():
            missing.append(digest)
            continue
        out = snap / "blobs" / str(slot)
        decrypt(identity, src, out)
        if hashlib.sha256(out.read_bytes()).hexdigest() != digest:
            bad.append(digest)
    for p in enc.iterdir():
        p.unlink()
    enc.rmdir()
    (dest / name).unlink()
    if bad:
        raise Failed(f"{len(bad)} photos do not match their SHA-256")
    say(f"{name} -> {dest}/etc, {dest}/snapshot; photos: {len(want) - len(missing)} of {len(want)}"
        + (f" ({len(missing)} not off site: fetched or expired before their upload)" if missing else ""))
    return {"name": name, "photos": len(want), "missing": len(missing)}
