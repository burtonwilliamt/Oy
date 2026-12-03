# oy-client

The client core every Oy app links: transport (OHTTP, the server's pins), account (identity, backup and recovery
key, devices, linking, help), crypto (libsignal sessions, sealed sender), groups (zkgroup), inbox and outbox, media,
the local store (SQLite, sealed columns). It knows accounts, devices, sessions and delivery, never what a message
means: that is the app's.

An app gives its content type (`AppContent`, `src/app.rs`): OyIP's control messages (name, receipt, group change,
profile key, probe, sync) are the core's and handled alike for every app; everything else is the app's, and the core
asks only whether a person sent it, the media it names and how it is encoded. Its serde form is what the core saves
(events not yet handed out), so an app keeps it stable. `Client<C>`, `Event<C>`, `Message<C>`, `state::State<C>`.

- `demo.rs`: the demo app's content (app id `demo`): the reference client `oy-client` (`reference/`) and this crate's tests.
- Feature `ffi`: Swift and Kotlin through UniFFI, namespace `oy` (`src/bindings/`: the HTTP transport the app
  implements, the synced keychain item, recovery key, install id). An app builds ONE library from its own bindings
  crate plus this one, so the core is linked once (Yo: libyo with the namespaces `oy` and `yo`).
- Feature `test-support`: hooks for tests and fuzzing (test trust root, saved states in memory, clock skew).

Wire names stay as they were (`Yo-*` headers, HKDF and AAD labels, type numbers): they are protocol facts.
