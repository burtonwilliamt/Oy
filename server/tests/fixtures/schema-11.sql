-- schema of a hub database from before the mesh (DDL only, no rows); user_version 11
CREATE TABLE "account" (
    id BLOB PRIMARY KEY,
    account_key BLOB NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
, bot INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE TABLE "account_key" (
    key BLOB PRIMARY KEY,
    user_id BLOB NOT NULL REFERENCES "account"(id)
) WITHOUT ROWID;
CREATE TABLE "account_name" (
    kind INTEGER NOT NULL,
    value BLOB NOT NULL,
    user_id BLOB NOT NULL REFERENCES "account"(id), spelling TEXT,
    PRIMARY KEY (kind, value)
) WITHOUT ROWID;
CREATE TABLE "account_device" (
    id BLOB PRIMARY KEY,
    user_id BLOB NOT NULL REFERENCES "account"(id),
    device_key BLOB NOT NULL UNIQUE,
    auth_key BLOB NOT NULL,
    push_platform INTEGER NOT NULL,
    push_token BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL
, app TEXT, registration_id INTEGER NOT NULL DEFAULT 0, number INTEGER NOT NULL DEFAULT 1, prekey_max INTEGER NOT NULL DEFAULT 0, version TEXT, ohttp_at INTEGER) WITHOUT ROWID;
CREATE TABLE "account_device_gone" (
    id BLOB PRIMARY KEY,
    gone_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE "message" (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id BLOB NOT NULL,
    envelope BLOB NOT NULL,
    received_at INTEGER NOT NULL
);
CREATE TABLE _litestream_seq (id INTEGER PRIMARY KEY, seq INTEGER);
CREATE TABLE _litestream_lock (id INTEGER);
CREATE TABLE "account_backup" (
    user_id BLOB PRIMARY KEY REFERENCES "account"(id),
    locator BLOB UNIQUE,
    record BLOB NOT NULL,
    updated_at INTEGER NOT NULL
, auth_passkey BLOB, auth_code BLOB) WITHOUT ROWID;
CREATE TABLE "name_reserved" (
    skeleton TEXT PRIMARY KEY,
    spelling TEXT NOT NULL,
    note TEXT,
    created_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE "support_report" (
    reporter BLOB NOT NULL,
    reported_id BLOB NOT NULL,
    reason INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (reporter, reported_id)
) WITHOUT ROWID;
CREATE TABLE "message_blob" (
    id BLOB PRIMARY KEY,
    user_id BLOB NOT NULL,
    size INTEGER NOT NULL,
    fetches_left INTEGER NOT NULL,
    created_at INTEGER NOT NULL
, fetching INTEGER NOT NULL DEFAULT 0, ready INTEGER NOT NULL DEFAULT 1, gets_left INTEGER NOT NULL DEFAULT 192) WITHOUT ROWID;
CREATE TABLE "message_blob_quota" (
    user_id BLOB NOT NULL,
    day INTEGER NOT NULL,
    count INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    PRIMARY KEY (user_id, day)
) WITHOUT ROWID;
CREATE TABLE "account_storage" (
    user_id BLOB PRIMARY KEY,
    version INTEGER NOT NULL,
    data BLOB NOT NULL,
    updated_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE "account_prekey" (
    device_id BLOB NOT NULL,
    kind INTEGER NOT NULL,
    id INTEGER NOT NULL,
    key BLOB NOT NULL,
    signature BLOB NOT NULL,
    PRIMARY KEY (device_id, kind, id)
) WITHOUT ROWID;
CREATE TABLE "account_contact_key" (
    user_id BLOB PRIMARY KEY REFERENCES "account"(id),
    current BLOB NOT NULL,
    requests_open INTEGER NOT NULL DEFAULT 1
) WITHOUT ROWID;
CREATE TABLE "account_profile" (
    user_id BLOB PRIMARY KEY,
    commitment BLOB NOT NULL
) WITHOUT ROWID;
CREATE TABLE "grp" (
    id BLOB PRIMARY KEY,
    params BLOB NOT NULL,
    revision INTEGER NOT NULL,
    state BLOB NOT NULL,
    updated_at INTEGER NOT NULL
, created_at INTEGER) WITHOUT ROWID;
CREATE TABLE "diag" (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('crash','error')),
 signature TEXT NOT NULL UNIQUE, count INTEGER NOT NULL DEFAULT 1,
 first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL,
 app TEXT NOT NULL, os TEXT NOT NULL, model TEXT NOT NULL,
 payload TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0
, done_builds TEXT, done_at INTEGER);
CREATE TABLE "diag_seen" (uuid TEXT PRIMARY KEY, diagnostic_id INTEGER NOT NULL REFERENCES "diag"(id) ON DELETE CASCADE) WITHOUT ROWID;
CREATE TABLE "support" (
            id INTEGER PRIMARY KEY AUTOINCREMENT, install BLOB NOT NULL,
            from_team INTEGER NOT NULL CHECK(from_team IN (0,1)), text TEXT NOT NULL,
            created_at INTEGER NOT NULL, read_at INTEGER, app_version TEXT NOT NULL DEFAULT '', done_at INTEGER);
CREATE TABLE "stat_minute" (
    kind TEXT NOT NULL,
    minute INTEGER NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (kind, minute)
) WITHOUT ROWID;
CREATE TABLE "diag_install" (
    diagnostic_id INTEGER NOT NULL REFERENCES "diag"(id) ON DELETE CASCADE, install BLOB NOT NULL,
    day INTEGER NOT NULL, at INTEGER, PRIMARY KEY(diagnostic_id, install, day)) WITHOUT ROWID;
CREATE TABLE "stat_request" (
    user_id BLOB NOT NULL,
    hour INTEGER NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (user_id, hour)
) WITHOUT ROWID;
CREATE TABLE "grp_gone" (
    id BLOB PRIMARY KEY,
    at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE "diag_build" (
    diagnostic_id INTEGER NOT NULL REFERENCES "diag"(id) ON DELETE CASCADE, app TEXT NOT NULL,
    count INTEGER NOT NULL, last_seen INTEGER NOT NULL, PRIMARY KEY(diagnostic_id, app)) WITHOUT ROWID;
CREATE TABLE "account_attestation" (
            user_id BLOB PRIMARY KEY REFERENCES "account"(id) ON DELETE CASCADE,
            state TEXT NOT NULL CHECK(state IN ('attested','failed')),
            platform TEXT NOT NULL CHECK(platform IN ('ios','android')),
            reason TEXT, level TEXT, at_ms INTEGER NOT NULL
        ) WITHOUT ROWID;
CREATE TABLE "stat" (
    metric TEXT NOT NULL,
    key TEXT NOT NULL DEFAULT '',
    hour INTEGER NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (metric, key, hour)
) WITHOUT ROWID;
CREATE TABLE todos (id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL, created_at INTEGER NOT NULL, done_at INTEGER);
CREATE TABLE peer_inbox_receipt (
                device_id BLOB NOT NULL, id INTEGER NOT NULL, seen_at INTEGER NOT NULL,
                PRIMARY KEY(device_id, id)
            );
CREATE TABLE mirror_dirty(tbl TEXT, pk BLOB, v INTEGER, PRIMARY KEY(tbl,pk));
CREATE TABLE stat_folded(hub TEXT, kind TEXT, minute INTEGER, n INTEGER, PRIMARY KEY(hub,kind,minute));
CREATE INDEX support_by_install ON "support"(install, created_at, id);
CREATE INDEX account_key_by_user ON account_key(user_id);
CREATE INDEX account_name_by_user ON account_name(user_id, kind);
CREATE INDEX account_device_by_user ON account_device(user_id);
CREATE INDEX message_by_device ON message(device_id, id);
CREATE INDEX message_by_age ON message(received_at);
CREATE INDEX support_report_by_reported ON support_report(reported_id);
CREATE INDEX message_blob_by_user ON message_blob(user_id);
CREATE INDEX message_blob_by_age ON message_blob(created_at);
CREATE INDEX diag_recent ON diag(last_seen DESC);
CREATE INDEX diag_install_by_day ON diag_install(day);
CREATE TRIGGER diag_stat_deleted AFTER DELETE ON diag BEGIN
    DELETE FROM stat WHERE metric = 'diag' AND key = CAST(OLD.id AS TEXT);
END;
PRAGMA user_version = 11;
