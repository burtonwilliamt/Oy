<h1 align="center">Oy</h1>

<p align="center">
<b>Oy is a server for the Signal protocol.<br>Run it on one machine, or on several as a mesh near your users.</b>
</p>

<p align="center"><a href="protocol/SPEC.md">Spec</a> · <a href="OPERATING.md">Operating</a> · <a href="https://github.com/chriopter/Oy/releases">Releases</a> · <a href="https://github.com/chriopter/murmur">Murmur</a> · <a href="https://github.com/YoAgain/yo">Yo</a></p>

Oy is a private messaging backend you run yourself. Your app gets the same encryption Signal uses through the Oy
client, a library for iOS, Android and the command line; a reference client lets you try it in minutes. Start with
one node, and add nodes around the world later without changing the app. [Yo](https://github.com/YoAgain/yo) runs
on Oy.

<p align="center"><img src="dev/img/layers.svg?v=3" width="800" alt="On the phone: the app on the Oy client. It talks to the Oy server, which runs on Murmur. There are many servers."></p>

- 🔒 **End-to-end encrypted** with libsignal, the library inside Signal. The servers store messages they cannot read.
- 🌍 **One node or a mesh:** nodes share one database through [Murmur](https://github.com/chriopter/murmur), so each
  user is served by a node nearby. One network can serve many apps.
- 🛡️ **Post-quantum:** key exchanges built to resist future quantum computers: libsignal's PQXDH between phones,
  ML-KEM-1024 between servers and, as apps move over, for every request.
- 🧅 **Hidden from the proxy:** each request is encrypted once more, to the server itself (Oblivious HTTP), so
  Cloudflare in front sees only the IP, the time and the size.

## How a message travels

<p align="center"><img src="dev/img/path.svg?v=3" width="800" alt="A message goes from the phone through Cloudflare to the nearest Oy node, which shares it with the other nodes of the mesh."></p>

The app encrypts the message and sends it through Cloudflare to the nearest node. That node stores it, and Murmur
copies it to the node where the recipient fetches it.

## Quick start

Run two Oy nodes on your machine, send a message through them, and watch the mesh grow.

**1. Build.** You need Rust and `protoc`.

```sh
cargo build -p oy-hub --bin oy -p oy-cli --bin oy-client
export OY="$PWD" PATH="$PWD/target/debug:$PATH"
```

**2. Start one node.** Make the keys, then the two config files: `murmur.toml` from the repo with the operator key's pin, and `oy.toml`.

```sh
mkdir -p /tmp/oy/node-1/demo && cd /tmp/oy/node-1
oy trust-root new ../root.key                        # the network's root
oy hub-key new hub.key                               # signs server answers
oy trust-root server ../root.key 1 demo/server.cert  # the app's certificate
oy zk new demo/zk.params                             # the app's group keys
PIN=$(oy operator-key new ../operator.key)           # admits new nodes
sed "s/operator_keys = \[\]/operator_keys = [\"$PIN\"]/" "$OY/server/murmur.toml" > murmur.toml
```

Save this as `oy.toml` in the same directory. It says where the node listens and which app it serves:

```toml
listen = "127.0.0.1:8080"

[mail]
enabled = true

[apps.demo]
```

```sh
YO_MURMUR_NEW_MESH=1 oy --config oy.toml & sleep 3  # the first node of a new mesh
```

**3. Two clients talk.** `oy-client` is the reference client, the smallest app on Oy.

```sh
oy-client --hub http://127.0.0.1:8080 --state /tmp/oy/alice register ALICEALICE
oy-client --hub http://127.0.0.1:8080 --state /tmp/oy/bob register BOBBYBOBBY
oy-client --hub http://127.0.0.1:8080 --state /tmp/oy/alice send BOBBYBOBBY 'Oy!'
oy-client --hub http://127.0.0.1:8080 --state /tmp/oy/bob sync 5      # Bob gets "Oy!"
```

**4. Add a second node.** It makes its own key, the operator key authorizes it, and it joins through node 1.

```sh
mkdir -p /tmp/oy/node-2 && cd /tmp/oy/node-2
cp -r ../node-1/hub.key ../node-1/demo .             # the network's keys
sed -e 's/hub-1/hub-2/' -e 's/:7400/:7401/' ../node-1/murmur.toml > murmur.toml
sed 's/:8080/:8081/' ../node-1/oy.toml > oy.toml
KEY=$(oy node-key new)                               # this node's own key
VIA=127.0.0.1:7400=$(cd ../node-1 && oy node-key public)
export YO_MURMUR_JOIN=$(oy authorize --operator-key ../operator.key \
  --node-pub $KEY --name hub-2 --mesh local --via $VIA)    # signed: hub-2 may join
oy --config oy.toml & sleep 3                        # joins the mesh
oy status --json --config oy.toml                    # "members": hub-1 and hub-2
oy-client --hub http://127.0.0.1:8081 --state /tmp/oy/carol register CAROLCAROL
oy-client --hub http://127.0.0.1:8081 --state /tmp/oy/carol send ALICEALICE 'Oy from node 2'
oy-client --hub http://127.0.0.1:8080 --state /tmp/oy/alice sync 5    # Alice gets it on node 1
```

To run a network of servers, use `oy-deploy` ([ops/deploy](ops/deploy)). [OPERATING.md](OPERATING.md) has every step.

## Run it safely

This is the setup `oy-deploy add` builds, and the one we recommend.

<p align="center"><img src="dev/img/safe.svg?v=1" width="800" alt="Apps reach Cloudflare. Each node opens an outbound tunnel to Cloudflare from cloudflared, which passes requests to oy on localhost. Nodes deny inbound connections; they sync with Murmur over Tailscale, and the operator reaches them by SSH over Tailscale."></p>

- **Exposed:** no port for apps. On each node with ingress, `cloudflared` dials out to Cloudflare, and `oy`
  listens on localhost only.
- **Firewall:** inbound is denied except Tailscale and SSH. SSH takes keys only and post-quantum key exchange only
  (ML-KEM or sntrup761). Set `public_ssh = false` to allow SSH over Tailscale only (recommended).
- **Cloudflare sees** each request's IP, time and size. Oblivious HTTP hides which account or inbox it is for.
- **Between nodes:** Murmur's port 7400 is open on Tailscale only, with mutual TLS 1.3 (ML-KEM-1024, ML-DSA-87 node
  keys) inside. A Tailscale ACL that lets only the nodes reach each other is recommended; oy-deploy does not set one.
- **Secrets** stay in your password manager. A node gets only the keys it uses (see Secrets below).

## Security

Threat model and known limits: [SPEC §1.2](protocol/SPEC.md#12-threat-model) and [§5.1](protocol/SPEC.md#51-known-limits).
Every route the server answers: [Endpoints](#endpoints).
Report vulnerabilities privately through [Yo's form](https://github.com/YoAgain/yo/security/advisories/new).

## More

<details>
<summary><b>What is in this repository</b></summary>

| | |
|---|---|
| [`protocol/`](protocol) | the protocol OyIP: [SPEC.md](protocol/SPEC.md) and the crate `oyip` |
| [`server/`](server) | the server: crate `oy-hub`, binary `oy` |
| [`client/`](client) | the Oy client every app links (`oy-client`, with Swift and Kotlin bindings) and the reference client in [`client/reference`](client/reference) |
| [`ops/`](ops) | `oy-deploy`, which sets up servers over SSH, and the admin page |
| [`dev/`](dev) | end-to-end tests, rehearsals, diagrams |

</details>

<details>
<summary><b>Configuration and apps</b></summary>

A server reads `oy.toml` ([example](server/oy.example.toml)), `murmur.toml` ([example](server/murmur.toml)) and its
key files from one directory. Environment variables are listed at the top of [server/src/main.rs](server/src/main.rs).

Each app gets an `[apps.NAME]` section with its own accounts, limits and push settings. Add a section and its keys,
then run `oy reload`. Details: [SPEC §4.4](protocol/SPEC.md#44-apps).

</details>

<details>
<summary><b>Secrets</b></summary>

No secret is ever in git. The model is [YoAgain/yo#20](https://github.com/YoAgain/yo/issues/20); details in
[OPERATING.md](OPERATING.md#the-service-seed-issue-20).

**Stored: 3 secrets**, in your password manager and nowhere else.

| Secret | Does | Rotate |
|---|---|---|
| Operator key | signs each new server's join (Murmur) | new key, its pin on every server |
| Service seed | derives the service keys below | switch to the spare seed |
| Spare seed | derives the spare keys the apps already pin | only used when the seed leaks |

**Derived from the seed, never stored:** the OHTTP key (ML-KEM-1024), the trust root (signs the server certificates,
then forgotten), and each app's server certificate and zkgroup params. The spare seed gives the spare OHTTP key and
trust root. Servers hold them as files; `oy service-keys hub` makes them again. Keys made before the seed stay valid
until you rotate them.

**Per server, never copied:** the node key (`node.key`), the server's identity in the mesh. Rotate: remove the server
and join it again.

**From vendors and operations**, rotated where they come from:

| Secret | For | Lives in |
|---|---|---|
| APNs key, FCM account | push, per app | each server, `/etc/yo/APP/` |
| Cloudflare tunnel token | connects servers to Cloudflare | password manager, servers with ingress |
| Tailscale auth key | adds a server to the private network | password manager |
| Backup storage keys | upload backups to R2 / S3 | password manager, each server |
| Backup key (age) | decrypts backups | your machine and offline, never a server |
| Vultr token, SSH keys, admin login | servers, access, the admin page | password manager, your machine |

**Going away (#20):** the X25519 OHTTP key (once all apps use ML-KEM), the hub key (with the direct routes), the
admin token (replaced by a local socket), and the Play Integrity keys.

</details>

<a id="endpoints"></a>
<details>
<summary><b>Endpoints</b></summary>

Every route the server answers ([server/src/lib.rs](server/src/lib.rs)). **OHTTP ✓**: also served inside
`/v1/ohttp`; after the cutoff (`YO_DIRECT_GONE=1`) only there. Without ✓: direct only. Bodies and answers:
[SPEC §4.1](protocol/SPEC.md#41-transport).

| Route | For | Auth | OHTTP |
|---|---|---|---|
| **Discovery** | | | |
| `GET /` | a landing page | none | |
| `GET /.well-known/yo-hub` | the app's features | none | |
| `GET /.well-known/yo-hub-key` | the hub key | none | |
| `GET /.well-known/yo-trust-root` | the trust root | none | |
| `GET /.well-known/yo-zk-params` | the app's zkgroup params | none | |
| `GET /.well-known/yo-ohttp` | the OHTTP key | none | |
| `GET /.well-known/apple-app-site-association` | passkeys on iOS | none | |
| `GET /.well-known/assetlinks.json` | passkeys on Android, if set | none | |
| **OHTTP** | | | |
| `POST /v1/ohttp` | one wrapped request | the inner request's | |
| `PUT` `GET /v1/blobs/t/{ticket}` | one photo or video | one-time ticket | |
| **Accounts** | | | |
| `POST /v1/register` | a new account | proof of the account key | ✓ |
| `GET /v1/username/{name}` | is the name free | none | ✓ |
| `POST /v1/lookup` | a user's keys | signed device | ✓ |
| `PUT /v1/prekeys` | upload prekeys | signed device | ✓ |
| `GET /v1/certificate` | a sender certificate | signed device | ✓ |
| `PUT /v1/push` | the push token | signed device | ✓ |
| `PUT /v1/access-key` | who may write to me | signed device | ✓ |
| `PUT /v1/bot` | mark as a bot | signed device | ✓ |
| `GET /v1/devices` | my devices | signed device | ✓ |
| `DELETE /v1/devices/{n}` | remove a device | signed device | ✓ |
| `DELETE /v1/account` | delete the account | signed device | ✓ |
| `POST /v1/link` | start linking a device | none | ✓ |
| `GET /v1/link/{id}` | wait for the link | link id | ✓ |
| `PUT /v1/link/{id}` | send the link | signed device | ✓ |
| **Messages** | | | |
| `POST /v1/inbox/{user}` | deliver an envelope | access key, or signed | ✓ |
| `GET /v1/inbox` | fetch, long poll | signed device | ✓ |
| `POST /v1/inbox/ack` | mark as received | signed device | ✓ |
| **Photos and videos** | | | |
| `PUT /v1/blobs/{id}` | upload, or ask for a ticket | signed device | ✓ |
| `GET /v1/blobs/{id}` | download, or ask for a ticket | blob id | ✓ |
| `DELETE /v1/blobs/{id}` | count a fetch | blob id | ✓ |
| **Groups** | | | |
| `GET /v1/group-auth` | a group credential | signed device | ✓ |
| `POST /v1/group-credential` | a profile key credential | none | ✓ |
| `PUT` `POST /v1/groups/{id}` | create, read or change a group | zkgroup proof | ✓ |
| **Backup and storage** | | | |
| `PUT /v1/backup` | store the backup | signed device | ✓ |
| `GET /v1/backup/{id}` | fetch the backup | door key | ✓ |
| `GET` `PUT /v1/storage` | the account's encrypted settings | signed device | ✓ |
| **Attestation** | | | |
| `GET /v1/attest/challenge` | a challenge | none or signed | ✓ |
| `POST /v1/attest` | App Attest or Play Integrity | signed device | ✓ |
| **Support**, if enabled (not OyIP) | | | |
| `GET` `POST /v1/help/messages` | talk to the operator | install id | |
| `POST /v1/help/read`, `/v1/help/report` | read mark, report a user | install id | |
| `POST /v1/help/crash`, `/v1/help/error` | crash and error reports | install id | |
| **Admin** | | | |
| `DELETE /v1/admin/users/{user}` | delete an account | admin token | |
| `/v1/admin/messages/…` | support threads | admin token | |
| `GET` `PUT /v1/admin/diagnostics` | diagnostics; `PUT` marks a group done or open: `{"id"}` this hub's own, `{"signature"}` the mesh's | admin token | |
| `/v1/admin/reserved/…`, `/v1/admin/names/…` | reserved names, name rules | admin token | |
| `GET /v1/admin/live` | the live stream | admin token | |

</details>

<details>
<summary><b>Build, test and release</b></summary>

```sh
cargo test --workspace --locked
(cd ops/deploy && uv run --with pytest --with textual pytest)
(cd ops/admin && python3 -m unittest discover -p 'test_*.py')
```

CI runs these on every push. Tags are signed: `vX.Y.Z` is a [release](https://github.com/chriopter/Oy/releases)
with the static `oy` binary, and apps pin it; `release-N` is what runs on Yo's network.

</details>

<details>
<summary><b>Dependencies and their watchers</b></summary>

Every pin has a watcher. [Dependabot](.github/dependabot.yml) opens weekly PRs (one per ecosystem for minor and patch
releases, one per major); [watch-pins.yml](.github/workflows/watch-pins.yml) runs
[dev/watch-pins.py](dev/watch-pins.py) every Monday (and by hand), opens one PR `pins/auto` for what moved and starts
Test on it. Merge with **Squash and merge**: main takes signed commits and a linear history only, and GitHub signs
the squash.

| Pin | Where | Watched by |
|---|---|---|
| crates.io crates (exact `=x.y.z`) | `Cargo.toml` of every crate, `Cargo.lock` | Dependabot `cargo` |
| Murmur (git, a commit of main) | `Cargo.toml` `murmur` | watch-pins: Murmur's main |
| libsignal (git tag: `libsignal-protocol`, `zkgroup`, `libsignal-core`, `libsignal-account-keys`) | `Cargo.toml` | watch-pins: newest `vX.Y.Z` tag |
| Rust | `rust-toolchain.toml` | watch-pins: newest stable |
| GitHub Actions (major tags) | `.github/workflows/*.yml` | Dependabot `github-actions` |

Held on purpose: `rand` stays 0.9 while libsignal takes rand 0.9 RNGs (Dependabot skips 0.10 and later). Not
pinned, newest at install: protoc (apt on the runner), oy-deploy's `textual` and `pytest`, cloudflared and Tailscale
on a node (their apt repositories, then unattended-upgrades).

</details>

<details>
<summary><b>Lines of code and history</b></summary>

<!-- loc -->
![Lines of code: per day and by part](dev/loc-chart.png)
<!-- /loc -->

Shaded: the history imported from Yo (tag `import/yo-2e56caf`). [dev/yo-commit-map.txt](dev/yo-commit-map.txt) and
[dev/yo-client-commit-map.txt](dev/yo-client-commit-map.txt) map Yo's commits to the ones here. Redraw:
`python3 -I dev/loc-chart.py`

</details>

## License

[AGPL-3.0-only](LICENSE.md). Oy links [libsignal](https://github.com/signalapp/libsignal) (AGPL-3.0).
[Murmur](https://github.com/chriopter/murmur) is MIT.
