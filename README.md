# Oy

A meshable server for the Signal protocol. One binary on SQLite; any number of servers form one network through
[Murmuration](https://github.com/chriopter/murmur). The server sees only sealed envelopes, keys and blobs: what
a message holds is up to the clients.

One configuration file describes the whole behaviour: limits, name rules, envelope and file sizes, retention.

Oy is a platform for apps: one network serves several of them, each with its own accounts, told apart by
configuration only, never by code. What an app's messages mean lives on its devices; helpers an app runs on servers
(bots) are ordinary clients with accounts of their own. Yo is the first app.

## What is here

| | |
|---|---|
| [`protocol/`](protocol) | OyIP v1 ([SPEC.md](protocol/SPEC.md)), the crate `oyip`: what clients and the server exchange (`net/`) and what only devices read, end to end (`seal/`). Verifies, never signs; no I/O |
| [`server/`](server) | the crate `oy-hub`, binary `oy`: mailboxes, prekeys, sender certificates, groups (zkgroup), blobs, push; its tables in Murmur. Its systemd units: `server/systemd/` |
| [`ops/`](ops) | operating the network: [`ops/deploy/`](ops/deploy) `oy-deploy` (provisions, joins, updates and watches servers over SSH), [`ops/admin/`](ops/admin) the admin page (a viewer) |
| [`client/`](client) | the crate `oy-client`: the client core every app links (transport, accounts, sessions, groups, inbox, media, store), generic over the app's content (`AppContent`); Swift and Kotlin bindings with feature `ffi` (UniFFI namespace `oy`) |
| [`client/reference/`](client/reference) | the reference implementation, binary `oy-client`, app id `demo`: the smallest client on oy-client, for trying a server |
| [`dev/`](dev) | tools, CI scripts and docs: [`dev/tests/`](dev/tests) (crate `oy-tests`: oy-client against oy-hub over HTTP, two apps on one hub; `no-yo.sh`), go-live and backup rehearsals, commit maps (`dev/docs/`) |

## Apps

`oy.toml` ([server/oy.example.toml](server/oy.example.toml)) has a section per app, `[apps.NAME]`: its name rules,
limits and quotas, totals, retention, push credentials and texts, attestation and minimum builds, and its keys (a
server certificate under the network's one trust root, with a key id of its own, and zkgroup params). Every account
belongs to one app; a username is unique within its app; clients name their app in `Yo-App: APP/PLATFORM/BUILD`.
A new app is a new section and `oy reload`; a reload never changes the trust root, nor an app's key id or zk params
(two apps never share them). Shared by all apps: the OHTTP keys, the trust root, the hub key, the
mesh. See [SPEC.md §4.4](protocol/SPEC.md#44-apps).

## Build and test

```sh
cargo test --workspace --locked          # protoc must be installed (libsignal and Murmur build protobufs)
cargo run -p oy-hub --bin oy -- --version
cargo run -p oy-cli --bin oy-client -- --hub http://127.0.0.1:8080 register ALICEALICE   # the demo app
(cd ops/deploy && uv run --with pytest --with textual pytest)
(cd ops/admin && python3 -m unittest discover -p 'test_*.py')
```

Murmur and libsignal come by git; Cargo.lock pins their commits.

## Mesh

The servers of one network form a Murmur mesh: TLS 1.3 with ML-KEM-1024 only, each server known by its own
ML-DSA-87 node key. A server joins only with a join authorization for its key, signed by an operator key the
servers pin (`[cluster] mesh` and `operator_keys` in `murmur.toml`):

```sh
oy operator-key new op.key        # once, on the operator's machine: prints the pin; the key goes to a password manager
oy node-key new                   # on the new server: its key, never copied; prints its key id
oy authorize --operator-key - --node-pub KEYID --name hub-2 --mesh NAME --via HOST:7400=MEMBER_KEYID  # operator's machine
YO_MURMUR_JOIN=<authorization> oy  # on the new server, once
```

`oy-deploy add` does these steps over SSH ([ops/deploy/README.md](ops/deploy/README.md)). A key that was ever a member never
joins again: a lost or removed server comes back with a new key and an empty data dir.

## History

The code came from [YoAgain/yo](https://github.com/YoAgain/yo) with its history (tag `import/yo-2e56caf`);
[dev/docs/yo-commit-map.txt](dev/docs/yo-commit-map.txt) maps its commits to the ones here. The client core followed from
Yo's `app/core` (merge of `client/`); [dev/docs/yo-client-commit-map.txt](dev/docs/yo-client-commit-map.txt) maps those.

## License

[AGPL-3.0-only](LICENSE.md). Oy links [libsignal](https://github.com/signalapp/libsignal) (AGPL-3.0);
[Murmur](https://github.com/chriopter/murmur) is MIT.
