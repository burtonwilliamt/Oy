-- schema of a hub database from before the mesh (DDL only, no rows); user_version 9
CREATE TABLE users (
    id BLOB PRIMARY KEY,
    account_key BLOB NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE account_keys (
    key BLOB PRIMARY KEY,
    user_id BLOB NOT NULL REFERENCES users(id)
) WITHOUT ROWID;
CREATE TABLE handles (
    kind INTEGER NOT NULL,
    value BLOB NOT NULL,
    user_id BLOB NOT NULL REFERENCES users(id), spelling TEXT,
    PRIMARY KEY (kind, value)
) WITHOUT ROWID;
CREATE TABLE devices (
    id BLOB PRIMARY KEY,
    user_id BLOB NOT NULL REFERENCES users(id),
    device_key BLOB NOT NULL UNIQUE,
    auth_key BLOB NOT NULL,
    push_platform INTEGER NOT NULL,
    push_token BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL
, app TEXT, registration_id INTEGER NOT NULL DEFAULT 0, number INTEGER NOT NULL DEFAULT 1, prekey_max INTEGER NOT NULL DEFAULT 0, version TEXT) WITHOUT ROWID;
CREATE TABLE gone (
    id BLOB PRIMARY KEY,
    gone_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id BLOB NOT NULL,
    envelope BLOB NOT NULL,
    received_at INTEGER NOT NULL
);
CREATE TABLE _litestream_seq (id INTEGER PRIMARY KEY, seq INTEGER);
CREATE TABLE _litestream_lock (id INTEGER);
CREATE TABLE backups (
    user_id BLOB PRIMARY KEY REFERENCES users(id),
    locator BLOB UNIQUE,
    record BLOB NOT NULL,
    updated_at INTEGER NOT NULL
, auth_passkey BLOB, auth_code BLOB) WITHOUT ROWID;
CREATE TABLE reserved (
    skeleton TEXT PRIMARY KEY,
    spelling TEXT NOT NULL,
    note TEXT,
    created_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE reports (
    reporter BLOB NOT NULL,
    reported_id BLOB NOT NULL,
    reason INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (reporter, reported_id)
) WITHOUT ROWID;
CREATE TABLE blobs (
    id BLOB PRIMARY KEY,
    user_id BLOB NOT NULL,
    size INTEGER NOT NULL,
    fetches_left INTEGER NOT NULL,
    created_at INTEGER NOT NULL
, fetching INTEGER NOT NULL DEFAULT 0, ready INTEGER NOT NULL DEFAULT 1, gets_left INTEGER NOT NULL DEFAULT 192) WITHOUT ROWID;
CREATE TABLE blob_quota (
    user_id BLOB NOT NULL,
    day INTEGER NOT NULL,
    count INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    PRIMARY KEY (user_id, day)
) WITHOUT ROWID;
CREATE TABLE storage (
    user_id BLOB PRIMARY KEY,
    version INTEGER NOT NULL,
    data BLOB NOT NULL,
    updated_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE prekeys (
    device_id BLOB NOT NULL,
    kind INTEGER NOT NULL,
    id INTEGER NOT NULL,
    key BLOB NOT NULL,
    signature BLOB NOT NULL,
    PRIMARY KEY (device_id, kind, id)
) WITHOUT ROWID;
CREATE TABLE contact_keys (
    user_id BLOB PRIMARY KEY REFERENCES users(id),
    current BLOB NOT NULL,
    requests_open INTEGER NOT NULL DEFAULT 1
) WITHOUT ROWID;
CREATE TABLE deliveries_hourly (
    hour INTEGER PRIMARY KEY,
    n INTEGER NOT NULL
);
CREATE TABLE profile_commitments (
    user_id BLOB PRIMARY KEY,
    commitment BLOB NOT NULL
) WITHOUT ROWID;
CREATE TABLE zk_groups (
    id BLOB PRIMARY KEY,
    params BLOB NOT NULL,
    revision INTEGER NOT NULL,
    state BLOB NOT NULL,
    updated_at INTEGER NOT NULL
, created_at INTEGER) WITHOUT ROWID;
CREATE TABLE settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE diagnostics (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('crash','error')),
 signature TEXT NOT NULL UNIQUE, count INTEGER NOT NULL DEFAULT 1,
 first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL,
 app TEXT NOT NULL, os TEXT NOT NULL, model TEXT NOT NULL,
 payload TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0
, done_builds TEXT, done_at INTEGER);
CREATE TABLE diagnostic_seen (uuid TEXT PRIMARY KEY, diagnostic_id INTEGER NOT NULL REFERENCES diagnostics(id) ON DELETE CASCADE) WITHOUT ROWID;
CREATE TABLE diagnostic_days (
    day INTEGER NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL,
    PRIMARY KEY(day,kind)) WITHOUT ROWID;
CREATE TABLE support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, install BLOB NOT NULL,
            from_team INTEGER NOT NULL CHECK(from_team IN (0,1)), text TEXT NOT NULL,
            created_at INTEGER NOT NULL, read_at INTEGER, app_version TEXT NOT NULL DEFAULT '', done_at INTEGER);
CREATE TABLE events (
    kind TEXT NOT NULL,
    minute INTEGER NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (kind, minute)
) WITHOUT ROWID;
CREATE TABLE todos (id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL, created_at INTEGER NOT NULL, done_at INTEGER);
CREATE TABLE feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id BLOB NOT NULL,
    text TEXT NOT NULL,
    app_version TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    auto INTEGER NOT NULL DEFAULT 0,
    type TEXT NOT NULL DEFAULT 'feedback'
);
CREATE TABLE diagnostic_installs (
    diagnostic_id INTEGER NOT NULL REFERENCES diagnostics(id) ON DELETE CASCADE, install BLOB NOT NULL,
    day INTEGER NOT NULL, at INTEGER, PRIMARY KEY(diagnostic_id, install, day)) WITHOUT ROWID;
CREATE TABLE request_hours (
    user_id BLOB NOT NULL,
    hour INTEGER NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (user_id, hour)
) WITHOUT ROWID;
CREATE TABLE levels (
    kind TEXT NOT NULL,
    hour INTEGER NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (kind, hour)
) WITHOUT ROWID;
CREATE TABLE zk_groups_gone (
    id BLOB PRIMARY KEY,
    at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE diagnostic_builds (
    diagnostic_id INTEGER NOT NULL REFERENCES diagnostics(id) ON DELETE CASCADE, app TEXT NOT NULL,
    count INTEGER NOT NULL, last_seen INTEGER NOT NULL, PRIMARY KEY(diagnostic_id, app)) WITHOUT ROWID;
CREATE TABLE diagnostic_hours (
    diagnostic_id INTEGER NOT NULL REFERENCES diagnostics(id) ON DELETE CASCADE, hour INTEGER NOT NULL,
    count INTEGER NOT NULL, PRIMARY KEY(diagnostic_id, hour)) WITHOUT ROWID;
CREATE TABLE attestation (
            user_id BLOB PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            state TEXT NOT NULL CHECK(state IN ('attested','failed')),
            platform TEXT NOT NULL CHECK(platform IN ('ios','android')),
            reason TEXT, level TEXT, at_ms INTEGER NOT NULL
        ) WITHOUT ROWID;
CREATE INDEX handles_by_user ON handles(user_id, kind);
CREATE INDEX devices_by_user ON devices(user_id);
CREATE INDEX messages_by_device ON messages(device_id, id);
CREATE INDEX messages_by_age ON messages(received_at);
CREATE INDEX account_keys_by_user ON account_keys(user_id);
CREATE INDEX reports_by_reported ON reports(reported_id);
CREATE INDEX blobs_by_user ON blobs(user_id);
CREATE INDEX blobs_by_age ON blobs(created_at);
CREATE INDEX diagnostics_recent ON diagnostics(last_seen DESC);
CREATE INDEX feedback_by_user ON feedback(user_id);
CREATE INDEX diagnostic_installs_by_day ON diagnostic_installs(day);
CREATE INDEX support_by_install ON support_messages(install, created_at, id);
PRAGMA user_version = 9;
