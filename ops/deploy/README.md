# oy-deploy

The one ops tool for Oy servers: `add` provisions a bare Ubuntu server end to end and joins it to the
Murmur mesh, `update` rolls a new hub binary over the nodes, `status` shows them all. A Textual TUI on a
terminal; `--plain` for scripts; `--dry-run` prints every command and runs nothing.

```sh
cd deploy && uv tool install .          # or: pip install .
cp oy-deploy.example.toml oy-deploy.toml            # your servers; the file is ignored by git
oy-deploy status
oy-deploy add --from hub-1 --ssh root@NEW-ADDRESS --id hub-4 --zone us --binary ../target/release/oy
oy-deploy update --all --dry-run                 # blocked without --dry-run
```

## Config

`--config`, else `$OY_DEPLOY_CONFIG`, `./oy-deploy.toml`, `~/.config/oy-deploy/config.toml`. It holds the nodes
(id, zone, SSH login, mesh address), the hub's `[limits]` and module switches; see
[oy-deploy.example.toml](oy-deploy.example.toml). Hostnames, addresses and tailnet names live there only, never in
the repo. Secrets live nowhere: the Tailscale auth key comes from `OY_DEPLOY_TS_AUTHKEY` / `TS_AUTHKEY` or is typed
into the TUI and goes to the server over SSH stdin; the hub's keys go from the existing node to the new one
through memory; the operator key never leaves this machine (below).

### The mesh's trust: node keys and the operator key

Murmur's nodes speak TLS 1.3 with ML-KEM-1024 only and know each other by ML-DSA-87 node keys; nobody joins
without a join authorization signed by an operator key the nodes pin. The config says:

| Key | What |
|---|---|
| `mesh_name` | the mesh's name (`[cluster] mesh`); an authorization is for this mesh only |
| `operator_keys` | SHA-256 pins (hex) of the operator keys whose authorizations the nodes take (`[cluster] operator_keys`); a second pin is how a new operator key comes in (rotation: pins in the config, every node's `murmur.toml` again, a restart each) |
| `operator_key_command` | a command that prints the operator key (its seed, hex), e.g. `["op", "read", "op://Private/oy-operator-key/password"]`; else `$OY_DEPLOY_OPERATOR_KEY`, else a prompt (or the TUI's field) |
| `local_binary` | an `oy` that runs on this machine, to sign (default: `binary`) |
| `authorization_valid` | how long an authorization admits its node (default `1h`) |

The operator key is made once, on the operator's machine: `oy operator-key new op.key` prints its pin; put the file's
one line (the seed) into the password manager, delete the file, and the pin into `operator_keys`. It is held in
memory only to sign, never written to disk, never sent to a server. A node's key is made on that node
(`oy node-key new`) and never leaves it.

SSH logins are key-based (`ssh` with `BatchMode`, one shared connection per host). A login other than root runs
every step with `sudo -n`.

## add

| Phase | On | What |
|---|---|---|
| base | new | packages, user `yo`, SSH by key only, ufw (all in on `tailscale0`, SSH public unless `public_ssh = false`), unattended-upgrades for every origin with a reboot time per node (staggered 20 min, so two nodes never reboot together) |
| tailscale | new | install, `tailscale up --auth-key=file:…` (a file in `/run`, removed at once), hostname = node id |
| node | new | `/opt/yo/oy`, `/etc/yo/hub.toml` (Oy: listen, `[limits]`, modules), `/etc/yo/murmur.toml` (`[node]`, `[cluster]` mesh, operator keys, voters and the other nodes as seeds, the tables of [`server/murmur.toml`](../server/murmur.toml)), the keys (`hub.key`, `server.cert`, `zk.params`, `ohttp.key`, copied from the existing node), `oy.service` |
| join | new | `oy node-key new` as user `yo` (a key there from a try before is kept): its key id |
| join | existing | its mesh address and key id (`oy status --json`: `key_id`) |
| join | here | `oy authorize` with the operator key on stdin: this key may join this mesh as this node id, through the existing node, for `authorization_valid`; refused unless the key is one of `operator_keys` |
| join | new | the authorization into `/run/oy-deploy/join.env` (`YO_MURMUR_JOIN`) over SSH stdin, start |
| online | new | wait until the hub answers and has a Raft role; drop the used authorization |
| sync | new | wait for the main sync |
| media | new | the countdown until media distribution starts (always after the main sync), then its progress |

Every step is an idempotent shell snippet: after a failure, fix the cause and run the same command again.
Once done, oy-deploy prints the `[[node]]` entry to add to your config.

## A lost or restored node never comes back

A node's Murmur state (its data dir, `node.key` in it) is its own and is never restored, copied or reused:

- **No data dir is ever restored.** Neither oy-deploy nor oy restores a data dir from a backup or a snapshot, and
  `add` never copies one from another node (`steps.copies_no_data_dir` refuses such a plan). A restored copy has
  forgotten votes and log entries the mesh counted; Murmur refuses most of them itself, but not every one (a copy of
  the founder's single-node image, a copy younger than its last mark). The backups (below) hold no identity: they
  restore only into a NEW first node, through `oy migrate`.
- **A lost or restored node is removed and joins anew**: `oy remove NAME` on another node, then delete the
  node's whole data dir (`node.key` included) and `oy-deploy add` it again: a NEW key, an EMPTY data dir, a new
  authorization. A key that was ever a member never joins again: Murmur's leader refuses it ("was a member").
- **The hub refuses at start (exit 78, not restarted)** a data dir marked `restored-from-backup` (in it or beside
  it: put that file there if you ever restored one by hand), a data dir older than the runs it recorded beside
  itself (`<data dir>.last-run`, written at start and every minute), and a `node.key` without its data on a start
  that does not join (a lost disk with the key kept). The join step refuses the marker before it makes a key; a join
  with a kept key of a member is refused by the mesh (exit 78, "was a member").
- **Not caught** by those checks: a whole-machine or whole-volume snapshot (the data dir and its ledger restored
  together) and a copy younger than the ledger's last write (at most a minute). The rule covers them: never restore.

## Operating rules (Murmur's pilot rules, for the operator)

These keep the mesh inside what Murmur guarantees; each avoids a known gap (Murmur's SPEC, "Pilot operating rules").

- **A removed or lost node rejoins with a new key and an empty data dir**, never from an old data dir (a backup, a VM
  snapshot, a removed node's): see above.
- **One membership change at a time:** one `add` (join), `oy leave` or `oy remove`, and wait for its result
  before the next. After an unknown outcome ("the outcome is unknown", Murmur's TimedOut) look at `oy-deploy status` /
  `oy status --json` first, and repeat a removal only by `--id` and `--generation`, as the message says.
- **No name reuse during recovery:** a replacement node gets a new id (`--id hub-5`, not the lost node's `hub-3`)
  until the old member's removal is done.
- **Clocks on NTP** on every node (Ubuntu's systemd-timesyncd is on by default; keep it on). A large correction
  (minutes or more) is an incident: note the time, check every node's clock, and check that deletes and removals still
  behave.
- **Updates stop every node:** all at once, and only when no node joined in the last 5 minutes. Then update all of them
  and start them again. There are no rolling updates (`oy-deploy update` stays blocked).
- **Limits:** an election takes about 6 s (synced writes and reads wait for it), up to about 100 nodes, clock skew well
  under 25 hours, and a lost or restored disk never returns.

## update

**Blocked:** only `--dry-run` works. `leave` is final, so `--all` could take every hub out of the mesh.

First, per node, the hub must say the mesh is safe to update (`upgrade.safe` in its status, Murmur's upgrade
blockers: a retired member, a removal within 23 h, a join within 5 minutes, a handover under way; "cannot tell" when
the leader does not answer); else the plan stops with the reasons. Then, per node, one after the other: upload the
binary beside the old one, swap it in, `oy leave` (hands over
leadership and stray copies), restart, wait until healthy and caught up. `--skip-leave` for a node that is down.

A `oy leave` that cannot finish (a voter whose last count of the voters fails while the leader does not call it
removed) is an error: the plan stops there, and the node keeps running, still counted and perhaps already retired
(it answers 503). Run `oy leave` again once the other voters and the leader answer, or `oy remove NAME` on
another node. Never restart it as if it had left.

## apps

`oy-deploy apps push [NODE ...] [--dry-run]`: the apps of the config onto every node, one after the other: each
app's key files (`server.cert`, `zk.params` and the files its section names) from its local `keys` directory to
`/etc/yo/NAME/` over SSH stdin, `hub.toml` with an `[apps.NAME]` per app (its `section` file, kept in the app's
repo without secrets), each staged as `FILE.new`, then into place and `oy reload` in one step. A section that does
not check is refused on the node, which keeps the apps it had, and its files go back to what they were (the next
start reads what the node serves, never the refused files); a node that does not know an app yet answers its requests "later" meanwhile. Each app's certificate is made
where the trust root is (`oy trust-root server ROOT KEY_ID NAME/server.cert`, a key id per app), its zk params
with `oy zk new NAME/zk.params`.

## admin

`oy-deploy admin NODE [--dry-run]`: the admin page ([`server/admin`](../server/admin)) on that node, reading its Oy
instead of a legacy hub's `yo-hub.sqlite`. Needs the operator's `/etc/yo/admin.env` on the node (login, session key,
Cloudflare Access, `YO_ADMIN_TOKEN`; refused without, never written by oy-deploy). It installs:

| What | Where |
|---|---|
| the page's files (`admin.py`, `users.py`, `oy_status.py`, HTML, JS, CSS) | `/opt/yo/admin` (the previous kept as `/opt/yo/admin.old`) |
| its units as they are in the repo | `yo-admin.service`, `yo-admin-users.{service,timer,path}` |
| drop-ins `oy.conf` | the page and the collector read `ETC/admin-oy.env` after `admin.env`; the collector runs as the hub's user (with read access to everything, as root had) and may write in `DATA/murmur` (SQLite's `-shm` of a reader stays the hub's) |
| `ETC/admin-oy.env` (no secrets) | `YO_HUB_DB=DATA/murmur` (a directory: the collector reads Murmur's `app.db`, `stray.db`, `local.db` read only, as Oy itself does), `YO_HUB_ENV_FILE=ETC/oy.env`, `YO_HUB_UNIT=oy.service`, the status files below |
| `oy-admin-status.service` | `oy status --json` every 3 s as the hub's user into `/run/oy-admin-status/status.json` (the Mesh card: the members by zone, up when reachable from this node; no round trips) and `version` (the footer) |

What the page shows from an Oy node: accounts, devices, names, backups, groups and attestation from the mesh's synced
tables; last seen per device as this node saw it; waiting envelopes, photos and reports as the copies this node holds
(all of them on a mesh of one; two nodes hold each on a larger mesh); counts, support threads and diagnostics as this
node's own (local tables, as Oy keeps them). Support, reserved names, diagnostics and the live strip go to Oy's
`/v1/admin/*` routes as before.

Back to the legacy hub's database (a rollback to yo-hub): `rm /etc/systemd/system/yo-admin*.service.d/oy.conf`,
`systemctl daemon-reload`, `systemctl restart yo-admin`, `systemctl stop oy-admin-status`. The page's files work with
either.

## backup, restore

Hourly, per node: a consistent snapshot of the node's databases and photos plus `/etc/yo`, `zstd`, `age` to the
operator's public key, `rclone` to `[backup] remote`, retention 24 hours hourly then 14 days daily. `add` installs it
when the config has `[backup]`. A backup restores only into a NEW first node (`oy backup export` + `oy migrate`).
See [backup/README.md](backup/README.md).

```sh
oy-deploy backup install [NODE ...]  |  backup now NODE  |  backup status  |  backup fetch NODE --to DIR
oy-deploy restore --backup DIR --ssh root@NEW --id hub-N --zone eu --binary target/release/oy
```

## status

Per node: ping from here, reachable over SSH, hub healthy (HTTP), Raft role, lag, sync progress. Exit status 1
if any node is unreachable or down. `--json` for scripts, `--watch` for the TUI.

## What the hub must provide

oy-deploy talks to the running hub as user `yo` with `YO_CONFIG` and `MURMUR_CONFIG` set:

- `oy node-key new|public`: makes this node's key in its data dir (never over one) / prints its key id
- `oy leave`: hands over, then the hub stops
- `oy remove NAME` (on another node): removes the member of that name by its member id and generation and names
  both; after an unknown outcome check `oy status --json`, then repeat only with
  `oy remove --id ID --generation G`, never by name (the name may be another node's by then)
- `oy status --json`: one line, e.g.
  `{"role":"leader","lag":0,"sync":{"done":120,"total":120},"media":{"starts_in":0,"done":7,"total":9}}`
  (also `member_id`, `generation`, `leaving`, `leader_heard_ms`, `read_barrier_failed` (Murmur's reason and how long
  ago), `upgrade` (`safe` and its `blockers`), `handover_pending`: rows a leaving or removed node still hands over, null
  if none, `key_id` and `addr`: this node's key id and the address the others dial, `trust`: `mesh` and
  `operator_keys` as its config has them);
  a missing field is shown as `?` and a wait without it falls back to `lag` (sync) or is skipped (media)
- `YO_MURMUR_JOIN=<authorization>` at start (or `YO_MURMUR_JOIN_FILE`); a hub that is a member already starts as
  that member with it still set
- on this machine: `oy authorize --operator-key - --node-pub KEYID --name NODE --mesh MESH --via HOST:PORT=KEYID
  [--valid 1h] [--pin PIN ...]` and `oy operator-key new|public`

## Try it locally

```sh
dev/murmur-local.sh start /tmp/yo-murm 3     # three loopback hubs
```
then a config with `ssh = "local"` nodes (`listen = "127.0.0.1:1800N"`, `etc = "/tmp/yo-murm/hub-N"`,
`bin = "…/target/debug/oy"`, `run_as = ""`) and `oy-deploy status`. Tests: `uv run --with pytest --with textual
python -m pytest`.
