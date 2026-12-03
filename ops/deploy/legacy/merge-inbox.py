#!/usr/bin/env python3
"""merge-inbox.py IMPORT_DIR [--drop-missing-blobs]: prepares the copy of a live Yo hub for `oy migrate`.

IMPORT_DIR holds the COPIES taken with the old hub stopped (never run this on the live files):
  yo-hub.sqlite (+ -wal)       the hub's database (schema 11)
  corrosion.db (+ -wal)        the live Corrosion cluster's database (yo #15): the waiting envelopes are there,
                               not in yo-hub.sqlite's `message`, which `oy migrate` reads
  blobs/                       the hub's blob files (blobs/<2 hex>/<id hex>.<created_at>)

It (1) folds the WAL files in (opening the copies), (2) copies every envelope of corrosion.db's `message` into
yo-hub.sqlite's `message` (INSERT OR IGNORE, ids kept: the clients' acks name them; AUTOINCREMENT's sqlite_sequence
follows the largest, so `oy migrate` starts the new ids above them), (3) checks every ready blob row has its file at
its size (missing ones are listed; with --drop-missing-blobs their rows are deleted from the copy, else exit 1, as
`oy migrate` would stop at the first), (4) runs integrity_check and prints one JSON line of counts.
"""
import json
import os
import sqlite3
import sys


def main(argv):
    d = argv[0]
    drop = "--drop-missing-blobs" in argv
    db_path, corro_path = os.path.join(d, "yo-hub.sqlite"), os.path.join(d, "corrosion.db")
    db = sqlite3.connect(db_path, isolation_level=None, uri=True)
    out = {"user_version": db.execute("PRAGMA user_version").fetchone()[0]}
    if out["user_version"] not in (11, 12):
        raise SystemExit(f"merge-inbox: {db_path}: schema {out['user_version']}, expected 11")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = db.execute("SELECT count(*) FROM message").fetchone()[0]
    out["message_local_before"] = before
    if os.path.exists(corro_path):
        c = sqlite3.connect(corro_path, isolation_level=None)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()
        db.execute("ATTACH DATABASE ? AS corro", (f"file:{corro_path}?mode=ro",))
        out["corrosion_messages"] = db.execute("SELECT count(*) FROM corro.message").fetchone()[0]
        out["corrosion_by_hub"] = dict(db.execute("SELECT hub, count(*) FROM corro.message GROUP BY hub").fetchall())
        db.execute("BEGIN IMMEDIATE")
        db.execute("""INSERT OR IGNORE INTO main.message(id, device_id, envelope, received_at)
                      SELECT id, device_id, envelope, received_at FROM corro.message WHERE length(envelope) > 0""")
        db.execute("COMMIT")
        db.execute("DETACH DATABASE corro")
    else:
        out["corrosion_messages"] = None
    # A full-mode hub (yo-hub-full-dev) keeps some tables in a second file (yo-hub.sqlite.local): photos'
    # message_blob, upload quotas, stats. Copied as local.sqlite, each table the main copy lacks comes over whole.
    local_path = os.path.join(d, "local.sqlite")
    if os.path.exists(local_path):
        db.execute("ATTACH DATABASE ? AS loc", (f"file:{local_path}?mode=ro",))
        moved = {}
        db.execute("BEGIN IMMEDIATE")
        for name, sql in db.execute("SELECT name, sql FROM loc.sqlite_schema WHERE type='table'").fetchall():
            if db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone():
                continue
            db.execute(sql)
            moved[name] = db.execute(f'INSERT INTO main."{name}" SELECT * FROM loc."{name}"').rowcount
        db.execute("COMMIT")
        db.execute("DETACH DATABASE loc")
        out["from_local"] = moved
    out["message_after"] = db.execute("SELECT count(*) FROM message").fetchone()[0]
    out["message_max_id"] = db.execute("SELECT max(id) FROM message").fetchone()[0]
    out["message_seq"] = db.execute("SELECT seq FROM sqlite_sequence WHERE name='message'").fetchone()
    # Envelopes for devices that no longer exist are imported too (as the old hub kept them); count them.
    out["message_no_device"] = db.execute(
        "SELECT count(*) FROM message WHERE device_id NOT IN (SELECT id FROM account_device)").fetchone()[0]
    missing, size_bad = [], []
    for bid, size, at in db.execute("SELECT id, size, created_at FROM message_blob WHERE ready=1"):
        h = bid.hex()
        path = os.path.join(d, "blobs", h[:2], f"{h}.{at}")
        try:
            if os.path.getsize(path) != size:
                size_bad.append(h)
        except FileNotFoundError:
            missing.append(h)
    out["blobs_ready"] = db.execute("SELECT count(*), coalesce(sum(size),0) FROM message_blob WHERE ready=1").fetchone()
    out["blobs_missing"], out["blobs_size_mismatch"] = len(missing), len(size_bad)
    if missing or size_bad:
        if not drop:
            print(json.dumps(out))
            raise SystemExit(f"merge-inbox: {len(missing)} blob files missing, {len(size_bad)} of another size "
                             "(copy them again, or --drop-missing-blobs: their photos are lost)")
        db.execute("BEGIN IMMEDIATE")
        for h in missing + size_bad:
            db.execute("DELETE FROM message_blob WHERE id=?", (bytes.fromhex(h),))
        db.execute("COMMIT")
        out["blobs_dropped"] = len(missing) + len(size_bad)
    for t in ("account", "account_device", "account_prekey", "account_backup", "account_name", "name_reserved",
              "grp", "support", "account_storage"):
        out[t] = db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    out["integrity"] = db.execute("PRAGMA integrity_check").fetchone()[0]
    db.close()
    print(json.dumps(out))
    return 0 if out["integrity"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
