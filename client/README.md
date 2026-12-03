# oy-client

The client core every Oy app links: transport (OHTTP, the server's pins), account (identity, vault and doors,
devices, linking), crypto (libsignal sessions, sealed sender), groups (zkgroup), inbox and outbox, media, the local
store, and Swift and Kotlin bindings (UniFFI). It knows accounts, devices, sessions and delivery, never what a
message means: that is the app's.

It is moving here from Yo's `app/core`; until then this directory holds only this note.
