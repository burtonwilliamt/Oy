<h1 align="center">Oy</h1>

<p align="center">
<b>Oy is a meshable server for the Signal protocol, with a reference client.<br>Its database spreads across servers worldwide with <a href="https://github.com/chriopter/murmur">Murmur</a>. <a href="https://github.com/YoAgain/yo">Yo</a> runs on it.</b>
</p>

<p align="center"><a href="protocol/SPEC.md">Spec</a> · <a href="OPERATING.md">Operating</a> · <a href="https://github.com/chriopter/Oy/releases">Releases</a> · <a href="https://github.com/chriopter/murmur">Murmur</a> · <a href="https://github.com/YoAgain/yo">Yo</a></p>

<p align="center"><img src="dev/img/layers.svg?v=3" width="800" alt="On the phone: the app on the Oy client. It talks to the Oy server, which runs on Murmur. There are many servers."></p>

Apps link the Oy client for accounts, encryption and delivery. The servers cannot read messages. They share
one database through Murmur. One network of servers can serve many apps.

## How a message travels

<p align="center"><img src="dev/img/path.svg?v=3" width="800" alt="A message goes from the phone through Cloudflare to the nearest Oy node, which shares it with the other nodes of the mesh."></p>

The app encrypts the message with libsignal, as Signal does, and wraps the request in Oblivious HTTP: Cloudflare
sees only the IP, the time and the size. The nearest node stores the message, and Murmur copies it to the node where
the recipient fetches it.

## Quick start

Run one server on your machine and send a message. You need Rust and `protoc`.

```sh
cargo build -p oy-hub --bin oy -p oy-cli --bin oy-client
export PATH="$PWD/target/debug:$PATH"
mkdir -p /tmp/oy-hub/demo && cp server/murmur.toml /tmp/oy-hub && cd /tmp/oy-hub
oy trust-root new root.key                      # keys for a test network
oy hub-key new hub.key
oy trust-root server root.key 1 demo/server.cert
oy zk new demo/zk.params
printf 'listen = "127.0.0.1:8080"\n[mail]\nenabled = true\n[apps.demo]\n' > oy.toml
YO_MURMUR_NEW_MESH=1 oy --config oy.toml & sleep 3   # start the server
oy-client --hub http://127.0.0.1:8080 --state alice register ALICEALICE
oy-client --hub http://127.0.0.1:8080 --state bob register BOBBYBOBBY
oy-client --hub http://127.0.0.1:8080 --state alice send BOBBYBOBBY 'Oy!'
oy-client --hub http://127.0.0.1:8080 --state bob sync 5   # Bob gets "Oy!"
```

To run a network of servers, use `oy-deploy` ([ops/deploy](ops/deploy)). [OPERATING.md](OPERATING.md) has every step.

## Security

Threat model and known limits: [SPEC §1.2](protocol/SPEC.md#12-threat-model) and [§5.1](protocol/SPEC.md#51-known-limits).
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

No secret is ever in git. Config files name only the command that reads a secret from your password manager.
"Pinned" means the apps ship with its public half. [YoAgain/yo#20](https://github.com/YoAgain/yo/issues/20) plans one
service seed (plus a spare): 🌱 = will come from that seed, ✂️ = will be removed.

| Secret | Purpose | Lives in | Rotate |
|---|---|---|---|
| **Mesh** | | | |
| Operator key | signs each new server's join | password manager | new key, new pin on every server |
| Node key | a server's identity in the mesh | its server (`node.key`), never copied | remove the server, join again |
| **Service keys** | | | |
| Trust root + spare 🌱 | signs server certificates; pinned | password manager | switch to the spare |
| Server certificate 🌱 | signs sender certificates, per app | each server, `/etc/yo/APP/` | issue a new one |
| zkgroup params 🌱 | group credentials, per app; pinned | each server, `/etc/yo/APP/` | only with an app update |
| OHTTP key + spare 🌱 | decrypts requests; pinned | each server; spare offline | switch to the spare |
| Hub key + spare ✂️ | signs answers with keys; pinned | each server; spare offline | switch to the spare |
| Admin token ✂️ | the server's admin routes | each server, admin page | new value, restart |
| **Push and vendors** | | | |
| APNs key, FCM account | push, per app | each server, `/etc/yo/APP/` | at Apple / Google |
| Play Integrity keys ✂️ | Android attestation, per app | each server, `/etc/yo/APP/` | in the Play Console |
| Cloudflare tunnel token | connects servers to Cloudflare | password manager, servers with ingress | at Cloudflare |
| Tailscale auth key | adds a server to the private network | password manager | in Tailscale |
| Vultr API token | creates servers | password manager | at Vultr |
| **Operations** | | | |
| Backup key (age) | decrypts backups | your machine and offline, never a server | new pair, `backup install` |
| Off-site storage keys | uploads backups to R2 / S3 | password manager, each server | new token, `backup install` |
| Admin page login | login, session key, Cloudflare Access | admin server, `admin.env` | edit, restart |
| SSH keys | your access to the servers | your machine | new key on every server |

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
