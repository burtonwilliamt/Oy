"""`backup pull`: the nodes' backups (remote = "local": each node keeps its newest few) copied to this machine over SSH,
each one checked before it counts (its size, and that it decrypts with the operator's key into a whole archive with the
snapshot's databases), then retention here: every copy of the last `keep_hours` hours, the newest of each day for
`keep_days` days. Run hourly by a systemd --user timer (OPERATING.md, Backups)."""

from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
from pathlib import Path

from . import steps
from .config import Backup, Node

NAME = re.compile(r"^oy-(?P<node>.+)-(?P<at>\d{8}T\d{6}Z)\.tar\.zst\.age$")
# What a backup must hold to count: the snapshot's databases and manifest, and the node's configuration.
MUST = {"snapshot/app.db", "snapshot/stray.db", "snapshot/local.db", "snapshot/manifest.json"}
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]  # the user's ssh config: its control master too


class Failed(Exception):
    pass


def when(name: str) -> datetime.datetime | None:
    m = NAME.match(name)
    if not m:
        return None
    return datetime.datetime.strptime(m["at"], "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.UTC)


def expired(names: list[str], now: datetime.datetime, keep_hours: int, keep_days: int) -> list[str]:
    """The backups retention deletes: kept are all of the last keep_hours hours, then the newest of each day (UTC) for
    keep_days days (a day with a recent one keeps only that). Names that are not backups are never touched."""
    days, gone = set(), []
    for name in sorted((n for n in names if when(n)), reverse=True):
        age = now - when(name)
        day = name.rsplit("-", 1)[1][:8]
        if age < datetime.timedelta(hours=keep_hours) or (age < datetime.timedelta(days=keep_days) and day not in days):
            days.add(day)
        else:
            gone.append(name)
    return gone


def remote(n: Node, script: str) -> list[str]:
    """A script on the node: over the user's own ssh (its config and control master), or here for a local node."""
    if n.ssh == "local":
        return ["bash", "-c", script]
    return [*SSH, n.ssh, ("sudo -n " if n.sudo else "") + "bash -c " + shlex.quote(script)]


def listing(n: Node, out: str) -> list[tuple[int, str]]:
    r = subprocess.run(remote(n, steps.backup_list_script(n, out)), capture_output=True, text=True, timeout=120,
                       check=False)
    if r.returncode != 0:
        raise Failed(f"{n.id}: listing {out}: exit {r.returncode}: {r.stderr.strip()[-300:]}")
    found = []
    for line in r.stdout.splitlines():
        size, _, name = line.partition(" ")
        if NAME.match(name):
            found.append((int(size), name))
    return found


def copy(n: Node, out: str, name: str, to: Path) -> None:
    """rsync over SSH (resumable: a partial copy stays in .partial and goes on next time)."""
    src = f"{out}/{name}" if n.ssh == "local" else f"{n.ssh}:{out}/{name}"
    cmd = ["rsync", "-t", "--partial-dir=.partial", "-e", " ".join(SSH)]
    if n.sudo:
        cmd.append("--rsync-path=sudo -n rsync")
    r = subprocess.run([*cmd, src, str(to)], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise Failed(f"{n.id}: copying {name}: rsync exit {r.returncode}: {r.stderr.strip()[-300:]}")


def verify(path: Path, identity: str) -> dict:
    """Decrypts the whole backup as a stream (nothing written): age, zstd, then every tar member read to its end. Returns
    the snapshot's manifest; raises Failed if anything does not decrypt, decompress or is missing."""
    with subprocess.Popen(["age", "-d", "-i", identity, str(path)], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as dec, \
            subprocess.Popen(["zstd", "-d", "-q", "-c"], stdin=dec.stdout, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE) as unz:
        dec.stdout.close()
        seen, manifest = set(), None
        try:
            with tarfile.open(fileobj=unz.stdout, mode="r|") as tar:
                for m in tar:
                    seen.add(m.name)
                    f = tar.extractfile(m) if m.isfile() else None
                    if f is None:
                        continue
                    if m.name == "snapshot/manifest.json":
                        manifest = json.loads(f.read())
                    else:
                        while f.read(1 << 20):
                            pass
        except (tarfile.TarError, OSError, json.JSONDecodeError) as e:
            unz.kill()
            if dec.wait() != 0:
                err = dec.stderr.read().decode(errors="replace").strip()
                raise Failed(f"{path.name}: does not decrypt (age {dec.returncode}: {err[-200:]})") from None
            raise Failed(f"{path.name}: not a whole archive: {e}") from None
        err = dec.stderr.read().decode(errors="replace").strip()
    if dec.returncode or unz.returncode:
        raise Failed(f"{path.name}: does not decrypt (age {dec.returncode}: {err[-200:]}, zstd {unz.returncode})")
    missing = MUST - seen
    if missing or not any(x.startswith("etc/") for x in seen) or manifest is None:
        raise Failed(f"{path.name}: incomplete: missing {sorted(missing) or 'etc/'}")
    return manifest


def private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def pull_node(b: Backup, n: Node, now: datetime.datetime | None = None, say=print, dry_run: bool = False) -> dict:
    now = now or datetime.datetime.now(datetime.UTC)
    if not b.identity:
        raise Failed("[backup] identity (the age private key) is needed to check what is pulled")
    if dry_run:
        return plan_node(b, n, now, say)
    identity = str(Path(b.identity).expanduser())
    dest = b.pulled(n)
    private_dir(dest.parent)
    private_dir(dest)
    incoming = dest / ".incoming"
    private_dir(incoming)
    out = b.out(n)
    pulled = []
    for size, name in listing(n, out):
        if (dest / name).is_file() and (dest / name).stat().st_size == size:
            continue
        if name in expired([name], now, b.keep_hours, b.keep_days):
            continue  # older than what is kept here anyway
        free = shutil.disk_usage(dest).free
        if free - size < b.min_free_gb << 30:
            raise Failed(f"{n.id}: {name} ({size >> 20} MiB) would leave less than {b.min_free_gb} GiB free in {dest}")
        copy(n, out, name, incoming)
        got = incoming / name
        if got.stat().st_size != size:
            got.unlink()
            raise Failed(f"{n.id}: {name}: {got.stat().st_size} bytes here, {size} on the node")
        try:
            manifest = verify(got, identity)
        except Failed:
            got.unlink()
            raise
        os.chmod(got, 0o600)
        os.replace(got, dest / name)
        pulled.append(name)
        say(f"{n.id}: {name} pulled, {size >> 20} MiB, decrypts: {manifest.get('accounts')} accounts, "
            f"{manifest.get('messages')} envelopes, {manifest.get('blobs')} photos")
    for name in expired([p.name for p in dest.iterdir()], now, b.keep_hours, b.keep_days):
        (dest / name).unlink()
        say(f"{n.id}: {name} deleted here (retention)")
    have = sorted(p.name for p in dest.iterdir() if when(p.name))
    state = {"node": n.id, "at": now.strftime("%Y%m%dT%H%M%SZ"), "pulled": pulled, "newest": have[-1] if have else None,
             "copies": len(have), "bytes": sum((dest / x).stat().st_size for x in have)}
    (dest / "last-pull.json").write_text(json.dumps(state) + "\n")
    return state


def plan_node(b: Backup, n: Node, now: datetime.datetime, say=print) -> dict:
    """--dry-run: what a pull would copy and delete, said and returned; the node is only listed (read only), nothing
    here is created, copied, deleted or written."""
    dest = b.pulled(n)
    have = {p.name: p.stat().st_size for p in dest.iterdir()} if dest.is_dir() else {}
    would_pull = []
    for size, name in listing(n, b.out(n)):
        if have.get(name) == size or name in expired([name], now, b.keep_hours, b.keep_days):
            continue
        would_pull.append(name)
        say(f"{n.id}: {name} would be pulled ({size >> 20} MiB) (dry run)")
    would_delete = expired(list(have), now, b.keep_hours, b.keep_days)
    for name in would_delete:
        say(f"{n.id}: {name} would be deleted here (retention) (dry run)")
    if not would_pull and not would_delete:
        say(f"{n.id}: nothing to pull or delete (dry run)")
    return {"node": n.id, "dry_run": True, "pull": would_pull, "delete": would_delete}


def local_state(b: Backup, n: Node, now: datetime.datetime | None = None) -> dict:
    """The newest checked copy here and its age (hours), for `backup status`."""
    now = now or datetime.datetime.now(datetime.UTC)
    dest = b.pulled(n)
    have = sorted(p.name for p in dest.iterdir() if when(p.name)) if dest.is_dir() else []
    newest = have[-1] if have else None
    age = (now - when(newest)).total_seconds() / 3600 if newest else None
    return {"newest": newest, "hours_ago": None if age is None else round(age, 1), "copies": len(have),
            "bytes": sum((dest / x).stat().st_size for x in have), "dir": str(dest)}
