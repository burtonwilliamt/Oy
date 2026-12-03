# Backups

Every node backs itself up every hour, off the server, encrypted to a key only the operator has. A backup restores
into a **new** first node (a new key, a new mesh) through `oy migrate`: never as the old node, never as a data dir.

## What a backup is

`oy-backup` (this directory; run by `oy-backup.timer`, installed by `oy-deploy backup install` and by `add`):

1. `oy backup snapshot`: `stray.db`, `local.db` and `app.db` copied by SQLite's `VACUUM INTO`, each in one read
   transaction of its own (SQLite's consistent copy, taken while the node runs; it never blocks a writer), in that order:
   an envelope or photo cannot name a device or account the copy of `app.db` lacks. Then the photo files the copy
   names (hard links, so a photo fetched meanwhile stays in the copy). Never `node.key`, never `synchronized.db` (the
   Raft log, votes and marks), and the copy carries the `restored-from-backup` marker: a node pointed at it refuses to
   start (exit 78).
2. That and `/etc/yo` (the hub's keys, credentials, `oy.env`, the apps' files: what a new node needs) in one tar,
   `zstd`, then `age` to the operator's public key(s). The server can write a backup, never read one.
3. `rclone` to `REMOTE/<node id>/oy-<node id>-<UTC time>.tar.zst.age`, the size checked on the far side, then
   retention there: every backup of the last 24 hours, the newest of each day for 14 days, nothing older (this node's
   directory and backup names only). The last one also stays in `/var/lib/yo/backup/` (encrypted), with `last.json`.

## Setup (once, on the operator's machine)

```sh
age-keygen -o ~/.config/oy-deploy/backup-key.txt        # the private key: keep it (and a copy offline), never on a node
age-keygen -y ~/.config/oy-deploy/backup-key.txt > ~/.config/oy-deploy/backup.age.pub
rclone config --config ~/.config/oy-deploy/rclone.conf   # or: rclone.vultr.conf.example, filled in
```

In `oy-deploy.toml`:

```toml
[backup]
remote = "vultr:BUCKET/oy"                              # rclone remote path; each node writes REMOTE/<node id>/
recipients = "~/.config/oy-deploy/backup.age.pub"        # sent to the nodes
rclone_conf = "~/.config/oy-deploy/rclone.conf"          # sent to the nodes (/etc/yo/rclone.conf, root 0600)
identity = "~/.config/oy-deploy/backup-key.txt"          # never sent: `backup fetch` decrypts with it here
# keep_hours = 24, keep_days = 14, calendar = "hourly"
```

### Vultr Object Storage

[rclone.vultr.conf.example](rclone.vultr.conf.example) is the remote: S3 (`provider = Other`), the subscription's
endpoint `https://<location>.vultrobjects.com`, its two keys filled in only in the copy outside the repo. Make the
bucket once, in the console or from the operator's machine (`no_check_bucket` keeps the nodes, and a plain
`rclone mkdir`, from creating one), then `remote = "vultr:BUCKET/oy"`:

```sh
rclone --config ~/.config/oy-deploy/rclone.conf --s3-no-check-bucket=false mkdir vultr:BUCKET   # once
rclone --config ~/.config/oy-deploy/rclone.conf lsd vultr:                                      # it is there
```

The round trip against the real remote (its objects deleted at the end):
`roundtrip.py … TOOLS_BIN vultr:BUCKET/roundtrip-test ~/.config/oy-deploy/rclone.conf`.

The keys a node holds can delete what they wrote (retention needs that). Against a compromised node deleting the
backups, keep a second copy elsewhere, e.g. now and then `rclone copy vultr:BUCKET/oy OTHER:oy` from the operator's
machine.

## Commands

```sh
oy-deploy backup install [NODE ...]    # age, zstd, rclone, the script, the key, the remote, the timer (enabled)
oy-deploy backup now NODE              # one backup now; prints last.json
oy-deploy backup status                # each node's last backup and its age; exit 1 if one is older than 2 h
oy-deploy backup fetch NODE --to DIR   # the latest (or --name FILE), decrypted here: DIR/etc, DIR/snapshot
oy-deploy restore --backup DIR --ssh root@NEW --id hub-N --zone eu --binary target/release/oy
```

On a node: `systemctl list-timers oy-backup.timer`, `journalctl -u oy-backup`, `cat /var/lib/yo/backup/last.json`.

## Restore: a new first node, through `oy migrate`

`oy-deploy restore` provisions a bare server as `found` does (base, its own `hub.toml` and `murmur.toml`: a **new**
id, no seeds), writes the backup's keys and credentials, uploads the snapshot, then on the server:

```sh
oy backup export /var/lib/yo/restore/snapshot /var/lib/yo/restore/export   # read only: a schema-12 store + blobs/
MURMUR_CONFIG=/etc/yo/murmur.toml oy migrate --from /var/lib/yo/restore/export/yo-hub.sqlite
systemctl start oy
```

**Why `oy migrate` and never the data dir.** A node's data dir is its identity in the mesh (`node.key`, its votes, its
Raft log, the marks the others remember). Murmur's rule: a restored data dir never comes back as that node; a copy of a
lone founder cannot even be detected and would run a second mesh beside the first. A backup therefore holds no
identity at all (no `node.key`, no Raft state, the refusal marker), and the way back is the import every network
started from: `oy migrate` builds a fresh data dir with a new key as the first node of a new mesh, with every account,
device, prekey, group, backup record, waiting envelope and photo of the backup (each device's home is the new node).
Further nodes then join it with `oy-deploy add`. The old nodes, if any still run, are another mesh: stop them and never
start them again; the apps follow the DNS name to the new node.

What the export takes: every synced table `oy migrate` knows, plus `account_slot_gone` and `grp_change`; the help
threads, diagnostics and counters (`local.db`); envelopes waiting (of devices still there) with their ids; photos not
yet fetched by all recipients (fetches left = recipients less fetches done), each checked against Murmur's SHA-256.
Not taken: what is the node's own (`node_app`, pending stray cleanups, the Raft state).

**Several nodes.** Each node backs itself up. The synced tables are on every node; envelopes and photos are where
Murmur put them (their home and parity copies). Restore from the node with the newest backup; with several nodes and
no parity, envelopes waiting on other nodes are not in it (they are mail in transit; the senders' apps keep theirs).

## Tested

`dev/backup/roundtrip.py`: a node under load (two senders, Yos, photos, group Yos) backed up three times while
writing and once after, by this script with real `age`, `zstd` and `rclone` (a local remote); retention over 20 days
of earlier backups; decrypt, export, `oy migrate` into a new node; every synced table and every envelope and photo
(file SHA-256 included) compared with the original as it stopped; the restored node used by Yo main's CLI (waiting
photos arrive, new Yos and photos both ways, a recovery-key sign-in); a node pointed at a snapshot refuses (exit 78);
every backup taken under load restores too.

```sh
cargo build -p oy-hub --bin oy
python3 -I dev/backup/roundtrip.py /tmp/oy-rt target/debug/oy ../yo-main/target/debug/yo server/murmur.toml \
  ops/deploy/backup/oy-backup DIR_WITH_AGE_AND_RCLONE
```
