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
| [`server/`](server) | the crate `oy-hub`, binary `oy`: mailboxes, prekeys, sender certificates, groups (zkgroup), blobs, push; its tables in Murmur. With its admin dashboard (`server/admin/`) and systemd units (`server/systemd/`) |
| [`deploy/`](deploy) | `oy-deploy`: provisions, joins, updates and watches servers over SSH |
| [`client/`](client) | the client core every app links (transport, accounts, sessions, groups, inbox, media, store, Swift and Kotlin bindings): moving here from Yo |
| [`tests/`](tests) | tests across server and clients |

## Build and test

```sh
cargo test --workspace --locked          # protoc must be installed (libsignal and Murmur build protobufs)
cargo run -p oy-hub --bin oy -- --version
(cd deploy && uv run --with pytest --with textual pytest)
(cd server/admin && python3 -m unittest discover -p 'test_*.py')
```

Murmur and libsignal come by git; Cargo.lock pins their commits.

## History

The code came from [YoAgain/yo](https://github.com/YoAgain/yo) with its history (tag `import/yo-2e56caf`);
[docs/yo-commit-map.txt](docs/yo-commit-map.txt) maps its commits to the ones here.

## License

[AGPL-3.0-only](LICENSE.md). Oy links [libsignal](https://github.com/signalapp/libsignal) (AGPL-3.0);
[Murmur](https://github.com/chriopter/murmur) is MIT.
