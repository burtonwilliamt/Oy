<h1 align="center">Oy</h1>

<p align="center">
<b>Oy runs end-to-end encrypted apps on the Signal protocol.<br>One network of servers. Many apps on it. The servers never read a message.</b><br><br>
<i>Yo is the first app on Oy.</i>
</p>

<p align="center"><a href="protocol/SPEC.md">Spec</a> · <a href="OPERATING.md">Operating</a> · <a href="https://github.com/chriopter/Oy/releases">Releases</a> · <a href="https://github.com/chriopter/murmur">Murmur</a> · <a href="https://github.com/YoAgain/yo">Yo</a></p>

## What is Oy?

Oy is everything a messaging app needs except its UI. It has three parts:

- 📜 **Protocol:** OyIP, the rules for what apps and servers send each other. See [SPEC.md](protocol/SPEC.md).
- 🖥️ **Hub:** the server, one binary called `oy`. It keeps messages until the recipient fetches them.
- 📱 **Client core:** a Rust library inside every app. It handles accounts, encryption and delivery.

Each app brings its own UI and decides what a message means. Oy only moves sealed envelopes: encrypted messages
that also hide who sent them. Many hubs form one network, and one network serves many apps. Each app has its own
accounts.

<p align="center"><img src="dev/img/layers.svg?v=2" width="946" alt="On a device: the app (Yo, a bot, the demo) on the client core oy-client on OyIP's seal part. It talks HTTPS with OHTTP to a server: the hub oy on OyIP's net part on Murmur, which links over mutual TLS to the other hubs."></p>

Built on ★ [libsignal](https://github.com/signalapp/libsignal), ★ [axum](https://github.com/tokio-rs/axum),
★ [rusqlite](https://github.com/rusqlite/rusqlite), ★ [UniFFI](https://github.com/mozilla/uniffi-rs) and
[Murmur](https://github.com/chriopter/murmur) (★ = existing, maintained Rust library).

## A message's path

Only the sender and the recipient can read a message. Everyone in between sees as little as possible.

<p align="center"><img src="dev/img/path.svg?v=2" width="946" alt="A message's path. 1: the sender's app seals it and wraps the request in OHTTP. 2: the Cloudflare edge sees IP, time and padded size only. 3: through the Cloudflare Tunnel to the nearest hub, which unwraps and checks it. 4: Murmur stores the sealed envelope at that hub, the recipient's inbox hub and its home hub. 5: the recipient's long poll or push wakes, its app fetches and decrypts."></p>

- 🔒 **End to end:** libsignal encrypts every message, as in Signal. Groups use zkgroup, so the hub does not learn
  who is in a group.
- 🧅 **Oblivious HTTP:** the app encrypts each request to the hub. Cloudflare forwards it but sees only the IP,
  the time and a padded size.
- 📍 **Nearby:** the nearest hub takes the message. Murmur copies it to the hub where the recipient fetches.

## The mesh

All hubs of a network share one database. [Murmur](https://github.com/chriopter/murmur) syncs it: SQLite, meshed
across servers.

<p align="center"><img src="dev/img/mesh.svg?v=2" width="946" alt="Yo's network: three hubs, hub-5 in Chicago, hub-1 in Falkenstein and hub-4 in Tokyo, linked by Murmur. Round trips: Chicago to Falkenstein 100 ms, Falkenstein to Tokyo 245 ms, Chicago to Tokyo 150 ms. Apps reach the nearest hub through Cloudflare."></p>

Each table picks how it spreads ([server/murmur.toml](server/murmur.toml)):

- 👑 **Synced:** accounts, names, keys and groups. Every hub has them.
- 🕊️ **Stray:** messages and files. At least two hubs in two zones keep each one.
- 🏠 **Local:** counters and statistics. They stay on one hub.

Hubs talk over one port with post-quantum TLS. A new hub joins only with an authorization signed by the operator's
key. A lost hub never comes back as itself: it joins again with a new key and an empty disk.

## Quick start

Run one hub on your machine and send a message. You need Rust and `protoc`.

```sh
cargo build -p oy-hub --bin oy -p oy-cli --bin oy-client
export PATH="$PWD/target/debug:$PATH"
mkdir -p /tmp/oy-hub/demo && cp server/murmur.toml /tmp/oy-hub && cd /tmp/oy-hub
oy trust-root new root.key                      # keys for a test network
oy hub-key new hub.key
oy trust-root server root.key 1 demo/server.cert
oy zk new demo/zk.params
printf 'listen = "127.0.0.1:8080"\n[mail]\nenabled = true\n[apps.demo]\n' > oy.toml
YO_MURMUR_NEW_MESH=1 oy --config oy.toml & sleep 3   # start the hub
oy-client --hub http://127.0.0.1:8080 --state alice register ALICEALICE
oy-client --hub http://127.0.0.1:8080 --state bob register BOBBYBOBBY
oy-client --hub http://127.0.0.1:8080 --state alice send BOBBYBOBBY 'Oy!'
oy-client --hub http://127.0.0.1:8080 --state bob sync 5   # Bob gets "Oy!"
```

`oy-client` is the reference client: the smallest app on Oy. Its app is called `demo`.

## Run a network

`oy-deploy` sets up and runs hubs from your machine over SSH. One command turns a bare Ubuntu server into a hub
in the mesh.

```sh
uv tool install ./ops/deploy
mkdir -p ~/.config/oy-deploy && cp ops/deploy/oy-deploy.example.toml ~/.config/oy-deploy/config.toml
oy operator-key new op.key        # once; keep the key in a password manager
oy-deploy status                  # every hub, its role and lag
oy-deploy add hub-4               # set up a hub from the config and join it
oy-deploy apps push               # send every app's settings and keys to every hub
```

[OPERATING.md](OPERATING.md) explains every step: updates, the admin page, backups and restores.

## Security

- **Threat model:** who can see what, from a network observer to a malicious hub: [SPEC §1.2](protocol/SPEC.md#12-threat-model).
- **Stored data:** what the hub keeps and for how long: [§1.1](protocol/SPEC.md#11-goals). Known limits: [§5.1](protocol/SPEC.md#51-known-limits).
- **Report** vulnerabilities privately through [Yo's form](https://github.com/YoAgain/yo/security/advisories/new), not in a public issue.

## Under the hood

<details>
<summary><b>Configuration</b></summary>

A hub reads two files and a few key files from one directory.

| File | Holds |
|---|---|
| `oy.toml` ([example](server/oy.example.toml)) | the hub's address, limits, and one `[apps.NAME]` section per app |
| `murmur.toml` ([example](server/murmur.toml)) | this hub in the mesh: id, zone, ports, the operator key's pin, every table |
| `hub.key`, `ohttp.key` | the network's keys, see Secrets |
| `NAME/server.cert`, `NAME/zk.params` | each app's keys, see Secrets |
| `oy-deploy.toml` ([example](ops/deploy/oy-deploy.example.toml)) | yours, not the hub's: your servers, backups and apps |

`oy reload` reads the app sections again. Everything else needs a restart. Environment variables are listed at the
top of [server/src/main.rs](server/src/main.rs).

**Apps.** Every account belongs to one app. A username is unique within its app. Each app sets its own name rules,
limits, retention, push and minimum app version. To add an app, add a section and its keys, then run `oy reload`.
All apps share the mesh, the hub key and the OHTTP key. Yo's section lives in Yo's repo:
[oy-app.yo.toml](https://github.com/YoAgain/yo/blob/main/oy-app.yo.toml). Details: [SPEC §4.4](protocol/SPEC.md#44-apps).

</details>

<details>
<summary><b>Secrets</b></summary>

Every secret a network needs. No value is ever in git. Config files name only the command that reads a secret from
your password manager. "Pinned" means the apps ship with its public half.
[YoAgain/yo#20](https://github.com/YoAgain/yo/issues/20) plans one service seed (plus a spare) in the password
manager. 🌱 = will come from that seed (#20). ✂️ = will be removed (#20).

| Secret | Purpose | Lives in | Rotate |
|---|---|---|---|
| **Mesh** | | | |
| Operator key | signs each new hub's join | password manager | new key, new pin on every hub |
| Node key | a hub's identity in the mesh | its hub (`node.key`), never copied | remove the hub, join again |
| **Service keys** | | | |
| Trust root + spare 🌱 | signs server certificates; pinned | password manager | switch to the spare |
| Server certificate 🌱 | signs sender certificates, per app | each hub, `/etc/yo/APP/` | issue a new one |
| zkgroup params 🌱 | group credentials, per app; pinned | each hub, `/etc/yo/APP/` | only with an app update |
| OHTTP key + spare 🌱 | decrypts requests; pinned | each hub; spare offline | switch to the spare |
| Hub key + spare ✂️ | signs answers with keys; pinned | each hub; spare offline | switch to the spare |
| Admin token ✂️ | the hub's admin routes | each hub, admin page | new value, restart |
| **Push and vendors** | | | |
| APNs key, FCM account | push, per app | each hub, `/etc/yo/APP/` | at Apple / Google |
| Play Integrity keys ✂️ | Android attestation, per app | each hub, `/etc/yo/APP/` | in the Play Console |
| Cloudflare tunnel token | connects hubs to Cloudflare | password manager, hubs with ingress | at Cloudflare |
| Tailscale auth key | adds a server to the private network | password manager | in Tailscale |
| Vultr API token | creates servers | password manager | at Vultr |
| **Operations** | | | |
| Backup key (age) | decrypts backups | your machine and offline, never a hub | new pair, `backup install` |
| Off-site storage keys | uploads backups to R2 / S3 | password manager, each hub | new token, `backup install` |
| Admin page login | login, session key, Cloudflare Access | admin hub, `admin.env` | edit, restart |
| SSH keys | your access to the hubs | your machine | new key on every hub |

</details>

<details>
<summary><b>Client core</b></summary>

Every app links `oy-client`. The app gives it one type for its content (`AppContent`,
[client/src/app.rs](client/src/app.rs)). The core handles control messages itself: names, receipts, group changes.
Everything else belongs to the app.

- **Demo:** [client/src/demo.rs](client/src/demo.rs) is the content of the reference client and the tests.
- **Swift and Kotlin:** feature `ffi` builds bindings with UniFFI ([client/src/bindings](client/src/bindings)).
  The app implements HTTP and the keychain.
- **Wire names:** headers still start with `Yo-`. They are part of the protocol, so they stay.

</details>

<details>
<summary><b>Layout</b></summary>

| | |
|---|---|
| [`protocol/`](protocol) | the protocol: [SPEC.md](protocol/SPEC.md) and the crate `oyip` |
| [`server/`](server) | the hub: crate `oy-hub`, binary `oy`, systemd units, name rules |
| [`client/`](client) | the client core `oy-client`, and the reference client in [`client/reference`](client/reference) |
| [`ops/deploy`](ops/deploy) | `oy-deploy`: sets up, joins, backs up and watches hubs |
| [`ops/admin`](ops/admin) | the admin page |
| [`dev/`](dev) | end-to-end tests, rehearsals, the diagrams and the LOC chart |

</details>

<details>
<summary><b>Build and test</b></summary>

```sh
cargo test --workspace --locked
(cd ops/deploy && uv run --with pytest --with textual pytest)
(cd ops/admin && python3 -m unittest discover -p 'test_*.py')
```

- **End to end** ([dev/tests](dev/tests)): the reference client talks to a real hub, with and without OHTTP.
- **Hub** ([server/tests](server/tests)): meshes, rolling restarts, migration, apps.
- **Latency:** [dev/tests/latency-mesh.sh](dev/tests/latency-mesh.sh) runs three hubs with the live network's delays.
- **No app inside:** [dev/tests/no-yo.sh](dev/tests/no-yo.sh) checks that Oy does not depend on Yo.

CI runs all of this, plus rustfmt and clippy, on every push.

</details>

<details>
<summary><b>Releases</b></summary>

Every tag is signed.

- **`vX.Y.Z`:** a [release](https://github.com/chriopter/Oy/releases) with the `oy` binary (static, any x86_64
  Linux), oy-deploy and `SHA256SUMS`. Apps pin these tags; Yo builds on them.
- **`client-vX.Y.Z`:** a version of the client core alone.
- **`release-N`:** what runs on Yo's network, with the binary's SHA-256.

`oy --version` prints its commit and Murmur's.

</details>

## Development

<details>
<summary><b>Lines of code</b></summary>

<!-- loc -->
![Lines of code: per day and by part](dev/loc-chart.png)
<!-- /loc -->

Shaded: the history imported from Yo. Redraw: `python3 -I dev/loc-chart.py`

</details>

<details>
<summary><b>History</b></summary>

Oy's code came from [YoAgain/yo](https://github.com/YoAgain/yo) with its history (tag `import/yo-2e56caf`).
[dev/yo-commit-map.txt](dev/yo-commit-map.txt) and [dev/yo-client-commit-map.txt](dev/yo-client-commit-map.txt)
map Yo's commits to the ones here.

</details>

## License

[AGPL-3.0-only](LICENSE.md). Oy links [libsignal](https://github.com/signalapp/libsignal) (AGPL-3.0).
[Murmur](https://github.com/chriopter/murmur) is MIT.
