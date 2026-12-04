<h1 align="center">Oy</h1>

<p align="center">
<b>One network for end-to-end encrypted apps, on the Signal protocol.<br>A protocol, a meshable server and a client core: any number of servers, several apps, one network.</b><br><br>
<i>Yo is the first app on it.</i>
</p>

<p align="center"><a href="protocol/SPEC.md">OyIP spec</a> · <a href="OPERATING.md">Operating</a> · <a href="https://github.com/chriopter/Oy/releases">Releases</a> · <a href="https://github.com/chriopter/murmur">Murmur</a> · <a href="https://github.com/YoAgain/yo">Yo</a></p>

## What is Oy?

Oy is what an encrypted messaging app needs besides its UI, in three parts:

- 📜 **Protocol:** [OyIP v1](protocol/SPEC.md), crate `oyip`: what only devices read, end to end (`seal/`), and what
  clients and servers exchange (`net/`). It verifies, never signs, and does no I/O.
- 🖥️ **Server:** the hub, binary `oy`: mailboxes, prekeys, sender certificates, groups (zkgroup), blobs and push, on
  SQLite. Any number of hubs form one network through [Murmur](https://github.com/chriopter/murmur).
- 📱 **Client core:** crate `oy-client`, linked by every app on iOS, Android and the command line: accounts, sessions,
  groups, inbox, media and the local store. It knows delivery, never what a message means.

The hubs see sealed envelopes, keys and blobs only; what a message holds is up to the app. One network serves
several apps, each with its own accounts, told apart by configuration, never by code.

<p align="center"><img src="dev/img/layers.svg?v=1" width="946" alt="On a device: the app (Yo, a bot, the demo) on the client core oy-client on OyIP's seal part. It talks HTTPS with OHTTP to a server: the hub oy on OyIP's net part on Murmur, which links over mutual TLS to the other hubs."></p>

Built on ★ [libsignal](https://github.com/signalapp/libsignal) (PQXDH, Double Ratchet, sealed sender, zkgroup),
★ [axum](https://github.com/tokio-rs/axum) (HTTP), ★ [rusqlite](https://github.com/rusqlite/rusqlite) (storage),
[Murmur](https://github.com/chriopter/murmur) (the mesh) and ★ [UniFFI](https://github.com/mozilla/uniffi-rs)
(Swift and Kotlin) (★ = existing, maintained library).

## A message's path

<p align="center"><img src="dev/img/path.svg?v=1" width="946" alt="A message's path. 1: the sender's app seals it and wraps the request in OHTTP. 2: the Cloudflare edge sees IP, time and padded size only. 3: through the Cloudflare Tunnel to the nearest hub, which unwraps and checks it. 4: Murmur stores the sealed envelope at that hub, the recipient's inbox hub and its home hub. 5: the recipient's long poll or push wakes, its app fetches and decrypts."></p>

- 🔒 **End to end:** libsignal sessions (PQXDH with Kyber-1024, Double Ratchet with SPQR), sealed sender, groups with
  zkgroup ([SPEC §3](protocol/SPEC.md#3-session)).
- 🧅 **Oblivious HTTP:** every request is wrapped to the hub's pinned OHTTP key and padded to fixed sizes, so the TLS
  proxy in front sees IP, time and size, not what a request is ([§4.1](protocol/SPEC.md#41-transport)).
- 📍 **Near the people:** a hub takes an envelope at its own pace and Murmur copies it to where the recipient fetches;
  only synced writes (sign-up, names, prekeys) wait for the mesh's leader.

## The mesh

<p align="center"><img src="dev/img/mesh.svg?v=1" width="946" alt="Yo's network: three hubs, hub-5 in Chicago, hub-1 in Falkenstein and hub-4 in Tokyo, linked by Murmur. Round trips: Chicago to Falkenstein 100 ms, Falkenstein to Tokyo 245 ms, Chicago to Tokyo 150 ms. Apps reach the nearest hub through Cloudflare."></p>

The hubs of one network are one [Murmur](https://github.com/chriopter/murmur) mesh. Each table picks its mode in
[server/murmur.toml](server/murmur.toml):

- 👑 **Synced** on every hub, agreed through the leader: accounts, devices, names, prekeys, groups, backups.
- 🕊️ **Stray**, written where it arrives, copied to at least 2 hubs in 2 zones: envelopes, blobs, reports.
- 🏠 **Local** to one hub: counters, statistics, diagnostics.

Hubs speak TLS 1.3 with ML-KEM-1024 only, each known by its own ML-DSA-87 node key. A hub joins only with an
authorization for its key, signed by an operator key every hub pins. A key that was ever a member never joins again:
a lost or restored hub comes back with a new key and an empty data dir. [OPERATING.md](OPERATING.md) has the rules.

## Run a hub

One hub on your machine, serving the app `demo` of the reference client:

```sh
cargo build -p oy-hub --bin oy -p oy-cli --bin oy-client   # protoc must be installed
export PATH="$PWD/target/debug:$PATH"
mkdir -p /tmp/oy-hub/demo && cp server/murmur.toml /tmp/oy-hub && cd /tmp/oy-hub   # a mesh of one
oy trust-root new root.key                      # the network's trust root (offline in production)
oy hub-key new hub.key
oy trust-root server root.key 1 demo/server.cert
oy zk new demo/zk.params
printf 'listen = "127.0.0.1:8080"\n[mail]\nenabled = true\n[apps.demo]\n' > oy.toml
YO_MURMUR_NEW_MESH=1 oy --config oy.toml & sleep 3   # the first hub of a new mesh
oy-client --hub http://127.0.0.1:8080 --state alice register ALICEALICE   # the reference client, app demo
oy-client --hub http://127.0.0.1:8080 --state bob register BOBBYBOBBY
oy-client --hub http://127.0.0.1:8080 --state alice send BOBBYBOBBY 'Oy!'
oy-client --hub http://127.0.0.1:8080 --state bob sync 5
oy status --json --config oy.toml               # role, members, lag, apps
```

## Run a network

`oy-deploy` ([ops/deploy](ops/deploy)) runs the network from the operator's machine over SSH: `add` provisions a
bare Ubuntu server (or one at Vultr), joins it to the mesh with a signed authorization and puts it behind the
Cloudflare Tunnel; `status` shows every hub; `apps push`, `admin` and `backup` do the rest. A Textual TUI on a
terminal, `--plain` for scripts, `--dry-run` prints every command and runs nothing.

```sh
uv tool install ./ops/deploy                    # or the wheel of a release
cp ops/deploy/oy-deploy.example.toml oy-deploy.toml   # your servers; ignored by git
oy operator-key new op.key                      # once: prints the pin for operator_keys; the key goes to a password manager
oy-deploy status
oy-deploy add hub-4                             # a [[node]] of the config, provisioned and joined
oy-deploy apps push                             # every app's section and keys onto every hub, then oy reload
```

[OPERATING.md](OPERATING.md) is the operator's guide: every step of `add`, the mesh's trust, updates, the admin page
([ops/admin](ops/admin)), hourly encrypted backups and restores.

## Configuration

| File | What |
|---|---|
| `oy.toml` ([example](server/oy.example.toml)) | the hub: `listen`, `[limits]`, modules, and one `[apps.NAME]` per app; `oy reload` (or SIGHUP) reads the apps again, the rest takes a restart |
| `murmur.toml` ([tables](server/murmur.toml)) | the mesh: `[node]` (id, zone, listen, data dir, key), `[cluster]` (mesh name, operator pins, voters, seeds) and every table's mode |
| `hub.key`, `NAME/server.cert`, `NAME/zk.params`, `ohttp.key` | the hub key (signed answers), each app's server certificate under the one trust root and zkgroup params, the OHTTP key; made by `oy hub-key`, `oy trust-root`, `oy zk`, `oy ohttp` |
| environment | `YO_CONFIG` / `--config`, `MURMUR_CONFIG`, `YO_MURMUR_NEW_MESH=1` (found a mesh), `YO_MURMUR_JOIN` (join once); the full list heads [server/src/main.rs](server/src/main.rs) |
| `oy-deploy.toml` ([example](ops/deploy/oy-deploy.example.toml)) | the operator's: nodes, mesh, operator pins, ingress, backups, apps. No secret ever goes in it |

### Apps

Every account belongs to one app; a username is unique within its app; clients name their app in
`Yo-App: APP/PLATFORM/BUILD`. An app's section holds its name rules, limits and quotas, totals, retention, push
credentials and texts, attestation and minimum builds. A new app is a new section, its keys and `oy reload`. Shared by
all apps: the OHTTP keys, the trust root, the hub key and the mesh; never shared: an app's certificate key id and zk
params. Yo's section lives in Yo's repository ([oy-app.yo.toml](https://github.com/YoAgain/yo/blob/main/oy-app.yo.toml)).
See [SPEC §4.4](protocol/SPEC.md#44-apps).

## Secrets

Every secret an Oy network needs; no value is ever in git or in `oy-deploy.toml`, which names only the command that
reads it from a password manager. oy-deploy copies a node's files to a new node through memory. `NAME` is an app.
Planned: what [YoAgain/yo#20](https://github.com/YoAgain/yo/issues/20) changes (one service seed and a spare seed
derive the OHTTP key, trust root, server certificates and zkgroup params).

| Secret | For | Lives | Read by | Rotate | Planned |
|---|---|---|---|---|---|
| Operator key | signs join authorizations and roles | password manager, never on a node | oy-deploy, `oy authorize` | new key; its pin into every node's `operator_keys`; restart each | stays |
| Node key | a hub's identity in the mesh, mTLS | each node, `node.key` in the data dir; never copied | oy (Murmur) | remove the node, join with a new key | stays; replaces the admin token |
| Trust root (+ spare) | signs each app's server certificate; pinned in the apps | password manager, never on a node | `oy trust-root` | to the pinned spare; a new spare by app update | #20: from the seed |
| Server key and certificate | per app: signs sender certificates | each node, `/etc/yo/NAME/server.cert` | oy | `oy trust-root server`, `oy-deploy apps push` | #20: from the seed |
| zkgroup params | per app: group credentials; pinned | each node, `/etc/yo/NAME/zk.params` | oy | only with an app update | #20: from the seed |
| OHTTP key (+ spare) | unwraps requests; pinned | each node, `ohttp.key`; the spare offline | oy | new key id; to the pinned spare | #20: from the seed, ML-KEM-1024 |
| Hub key (+ spare) | signs answers that carry keys; pinned | each node, `hub.key`; the spare offline | oy | to the pinned spare | #20: dropped |
| Admin token | the hub's `/v1/admin/*` routes | each node, `oy.env`; admin node, `admin.env` | oy, admin page | new value in both, restart | #20: dropped (node key) |
| APNs key, FCM account | push, per app | each node, `/etc/yo/NAME/` | oy | at Apple / Google, `oy-deploy apps push` | stays |
| Play Integrity keys | attestation, per app | each node, `/etc/yo/NAME/` | oy | Play Console, `oy-deploy apps push` | #20: dropped |
| Tunnel token | the Cloudflare Tunnel | password manager; ingress nodes, `/etc/cloudflared/` (root) | cloudflared | new token at Cloudflare, `oy-deploy add NAME` | stays |
| Tailscale auth key | a new node joins the tailnet | password manager; on the node for one step | oy-deploy | Tailscale console | stays |
| Vultr API token | creates and deletes servers | password manager | oy-deploy | Vultr console | stays |
| Backup identity (age) | decrypts backups; nodes hold only its public key | operator's machine and an offline copy, never on a node | oy-deploy `backup pull`, `fetch` | new pair, `backup install`; old backups keep the old key | stays |
| Off-site rclone.conf | R2 / S3 upload of backups | password manager; each node, `/etc/yo/rclone.conf` (root) | oy-backup (rclone) | new bucket token, `backup install` | stays |
| Admin login, session key, Access | the admin page | admin node, `/etc/yo/admin.env` | admin page | edit, restart `yo-admin` | stays |
| SSH keys | the operator's access to nodes | operator's machine | oy-deploy | new key on every node | stays |

## Client core

An app gives its content type (`AppContent`, [client/src/app.rs](client/src/app.rs)): OyIP's control messages (name,
receipt, group change, profile key, probe, sync) are the core's, alike for every app; everything else is the app's,
and the core asks only whether a person sent it, the media it names and how it is encoded. Its serde form is what the
core saves, so an app keeps it stable. `Client<C>`, `Event<C>`, `Message<C>`, `state::State<C>`.

- **Demo:** [client/src/demo.rs](client/src/demo.rs), app id `demo`: the content of the reference client `oy-client`
  ([client/reference](client/reference)) and of the tests.
- **Swift and Kotlin:** feature `ffi`, UniFFI namespace `oy` ([client/src/bindings](client/src/bindings)): the HTTP
  transport the app implements, the synced keychain item, recovery key, install id. An app builds one library from its
  own bindings crate plus this one, so the core is linked once (Yo: libyo, namespaces `oy` and `yo`).
- **Tests:** feature `test-support`: a test trust root, saved states in memory, clock skew.

Wire names stay as they were (`Yo-*` headers, HKDF and AAD labels, type numbers): they are protocol facts.

## Layout

| | |
|---|---|
| [`protocol/`](protocol) | crate `oyip`: [SPEC.md](protocol/SPEC.md), `net/` (client and hub), `seal/` (end to end) |
| [`server/`](server) | crate `oy-hub`, binary `oy`: the hub, its Murmur tables, systemd units ([`server/systemd`](server/systemd)), name rules |
| [`client/`](client) | crate `oy-client`: the client core; [`client/reference`](client/reference): the reference client `oy-client`, app `demo` |
| [`ops/deploy`](ops/deploy) | `oy-deploy`: provisions, joins, updates, backs up and watches hubs over SSH |
| [`ops/admin`](ops/admin) | the admin page: a viewer of the network, with support and reserved names |
| [`dev/`](dev) | end-to-end tests ([`dev/tests`](dev/tests)), backup and go-live rehearsals, the LOC chart, commit maps |

## Build and test

```sh
cargo test --workspace --locked          # protoc must be installed (libsignal and Murmur build protobufs)
(cd ops/deploy && uv run --with pytest --with textual pytest)
(cd ops/admin && python3 -m unittest discover -p 'test_*.py')
```

- **End to end** ([dev/tests](dev/tests), crate `oy-tests`): the reference client against a real hub over HTTP and
  OHTTP: registration, sealed messages both ways, a group, two apps on one hub that never see each other.
- **Server** ([server/tests](server/tests)): Murmur meshes, rolling restarts, the migration, apps, the version;
  [dev/tests/latency-mesh.sh](dev/tests/latency-mesh.sh) runs three hubs with the live round trips between them.
- **No app inside:** [dev/tests/no-yo.sh](dev/tests/no-yo.sh): nothing in Oy depends on Yo.
- **CI** on every push: rustfmt, clippy (also with `ffi`), all tests, oy-deploy and admin.

Murmur and libsignal come by git; [Cargo.toml](Cargo.toml) pins them and Cargo.lock their commits.

## Releases

Every tag is signed.

- **`vX.Y.Z`:** a [release](https://github.com/chriopter/Oy/releases) of everything: `oy` (static x86_64 musl,
  runs on any Linux), the oy-deploy wheel, `oy-deploy.tar.gz` (ops and `server/murmur.toml`), `VERSION`,
  `SHA256SUMS`. `oy --version` names its commit and Murmur's. Apps pin these tags in their Cargo.toml (Yo: `oyip`,
  `oy-client`).
- **`client-vX.Y.Z`:** a version of the client core alone.
- **`release-N`:** what runs on Yo's network, with the SHA-256 of the binary and of oy-deploy.

## Security

- **Threat model:** who sees what, from the network observer to a malicious hub: [SPEC §1.2](protocol/SPEC.md#12-threat-model);
  what is stored and for how long: [§1.1](protocol/SPEC.md#11-goals); known limits: [§5.1](protocol/SPEC.md#51-known-limits).
- **Keys:** every key the hub holds, which the apps pin, and how OHTTP keys rotate: [§4.1](protocol/SPEC.md#41-transport).
- **Mesh:** node keys, the operator key and why a lost hub never returns: [OPERATING.md](OPERATING.md#the-meshs-trust-node-keys-and-the-operator-key).
- **Report** a vulnerability privately: [Yo's private reporting](https://github.com/YoAgain/yo/security/advisories/new)
  (part, version, steps), not a public issue.

## History

The code came from [YoAgain/yo](https://github.com/YoAgain/yo) with its history (tag `import/yo-2e56caf`);
[dev/yo-commit-map.txt](dev/yo-commit-map.txt) maps its commits to the ones here. The client core followed from
Yo's `app/core`; [dev/yo-client-commit-map.txt](dev/yo-client-commit-map.txt) maps those.

## Development

<details>
<summary><b>Lines of code</b></summary>

<!-- loc -->
![Lines of code: per day and by part](dev/loc-chart.png)
<!-- /loc -->

Shaded: the history imported from Yo (protocol, server, deploy), up to Oy's own first commit; the client core's
history joins with its import from Yo. Redraw: `python3 -I dev/loc-chart.py`

</details>

## License

[AGPL-3.0-only](LICENSE.md). Oy links [libsignal](https://github.com/signalapp/libsignal) (AGPL-3.0);
[Murmur](https://github.com/chriopter/murmur) is MIT.
