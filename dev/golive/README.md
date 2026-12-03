# Go-live rehearsal: today's Yo hub into an Oy mesh

`rehearsal.py` runs the move end to end on one machine, with nothing but the binaries:

1. Today's live hub (`yo-hub` of YoAgain/yo `main`, standalone SQLite, schema 11) with keys made by its own tools,
   filled by Yo `main`'s CLI (`yo`): three accounts, friends, read and waiting Yos, a photo, a group and a group Yo,
   recovery keys (backups), a reserved name (admin API), an attestation verdict. Then stopped.
2. `oy migrate --from yo-hub.sqlite` into a new Murmur data dir (the first node).
3. Row by row, byte for byte: every synced table, every waiting envelope (id, device, bytes, time), every blob file;
   accounts, names, reserved names and groups are the app `yo`.
4. Three Oy nodes on the same keys (hub key, server certificate, zk params, OHTTP key; the trust root's public key is
   the one the apps pin): the imported one and two that join with a join authorization
   for their own node key, signed by the rehearsal's operator key.
5. Yo `main`'s CLI, unchanged, against the new nodes, each account on another node: waiting Yos, photo and group Yo
   arrive; the migrated photo's blob comes byte for byte from both joined nodes; new Yos, a new photo and a group Yo
   go both ways; a recovery-key sign-in finds its backup; the reserved name is still taken.

```sh
# Yo main: the live hub and the CLI
git clone https://github.com/YoAgain/yo yo-main
(cd yo-main && cargo build -p yo-hub -p yo-cli)
# Oy wip-split: the server
git clone -b wip-split https://github.com/chriopter/Oy oy
(cd oy && cargo build -p oy-hub --bin oy)
python3 -I oy/dev/golive/rehearsal.py /tmp/golive \
  yo-main/target/debug/yo-hub yo-main/target/debug/yo oy/target/debug/oy oy/server/murmur.toml
```

It prints one line per check and a JSON summary; it stops at the first failed check (exit 1).
