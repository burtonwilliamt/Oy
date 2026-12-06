#[path = "support/ports.rs"]
mod ports;

use rusqlite::{params, Connection};
use std::{fs, process::Command};

/// Today's store taken back to schema 11, as the live single-node hub has it: no apps.
fn schema_11(db: &Connection) {
    db.execute_batch(
        "DROP INDEX account_by_app;
         ALTER TABLE account DROP COLUMN app;
         ALTER TABLE grp DROP COLUMN app;
         ALTER TABLE support DROP COLUMN app;
         DROP INDEX account_name_by_user;
         CREATE TABLE account_name_11 (kind INTEGER NOT NULL, value BLOB NOT NULL, user_id BLOB NOT NULL,
             spelling TEXT, PRIMARY KEY (kind, value)) WITHOUT ROWID;
         DROP TABLE account_name; ALTER TABLE account_name_11 RENAME TO account_name;
         CREATE INDEX account_name_by_user ON account_name(user_id, kind);
         CREATE TABLE name_reserved_11 (skeleton TEXT PRIMARY KEY, spelling TEXT NOT NULL, note TEXT,
             created_at INTEGER NOT NULL) WITHOUT ROWID;
         DROP TABLE name_reserved; ALTER TABLE name_reserved_11 RENAME TO name_reserved;
         PRAGMA user_version = 11;",
    )
    .unwrap();
}

/// A standalone store of schema 11 opens as 12: its accounts, names, reserved names, groups and help threads are
/// the app yo's, and a name is then unique per app.
#[test]
fn a_schema_11_store_opens_with_everything_the_app_yos() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("hub.db");
    drop(oy_hub::db::Db::open(path.to_str().unwrap()).unwrap());
    let db = Connection::open(&path).unwrap();
    schema_11(&db);
    db.execute("INSERT INTO account(id,account_key,created_at) VALUES(x'03',zeroblob(32),1)", []).unwrap();
    db.execute("INSERT INTO account_name VALUES(2,CAST('LEO' AS BLOB),x'03','Leo')", []).unwrap();
    db.execute("INSERT INTO name_reserved VALUES('BOSS','Boss',NULL,1)", []).unwrap();
    db.execute("INSERT INTO grp(id,params,revision,state,updated_at) VALUES(x'07',x'',1,x'',1)", []).unwrap();
    db.execute("INSERT INTO support(install,from_team,text,created_at) VALUES(x'09',0,'hi',1)", []).unwrap();
    drop(db);
    drop(oy_hub::db::Db::open(path.to_str().unwrap()).unwrap());
    let db = Connection::open(&path).unwrap();
    let one = |sql: &str| db.query_row(sql, [], |r| r.get::<_, String>(0)).unwrap();
    assert_eq!(db.query_row("PRAGMA user_version", [], |r| r.get::<_, i64>(0)).unwrap(), 12);
    for table in ["account", "account_name", "name_reserved", "grp", "support"] {
        assert_eq!(one(&format!("SELECT group_concat(DISTINCT app) FROM {table}")), "yo", "{table}");
    }
    // The same name in another app is another row.
    db.execute("INSERT INTO account_name VALUES('alpha',2,CAST('LEO' AS BLOB),x'03','Leo')", []).unwrap();
    assert!(db.execute("INSERT INTO account_name VALUES('yo',2,CAST('LEO' AS BLOB),x'03','Leo')", []).is_err());
}

#[tokio::test]
async fn imports_schema_11_without_modifying_the_source() {
    let dir = tempfile::tempdir().unwrap();
    let old = dir.path().join("old.db");
    drop(oy_hub::db::Db::open(old.to_str().unwrap()).unwrap());
    let db = Connection::open(&old).unwrap();
    schema_11(&db);
    let user = [3u8; 16];
    db.execute("INSERT INTO name_reserved VALUES('BOSS','Boss',NULL,1)", []).unwrap();
    let device = [5u8; 16];
    db.execute("INSERT INTO account(id,account_key,created_at) VALUES(?,zeroblob(32),1)", [user]).unwrap();
    db.execute("INSERT INTO account_name VALUES(2,CAST('LEO' AS BLOB),?,'Leo')", [user]).unwrap();
    db.execute("INSERT INTO account_device(id,user_id,device_key,auth_key,push_platform,push_token,created_at,last_seen_at) VALUES(?,?,zeroblob(32),zeroblob(32),0,x'',1,1)",params![device,user]).unwrap();
    db.execute("INSERT INTO account_prekey VALUES(?,2,14,x'01',x'')", [device]).unwrap();
    db.execute("INSERT INTO message(id,device_id,envelope,received_at) VALUES(42,?,x'01ff',1234)", [device]).unwrap();
    db.execute("INSERT INTO stat_minute VALUES('yo-in',1,2)", []).unwrap();
    db.execute("INSERT INTO support(id,install,from_team,text,created_at) VALUES(31,x'09',0,'help',5)", []).unwrap();
    db.execute("INSERT INTO support(id,install,from_team,text,created_at) VALUES(32,x'09',1,'here',6)", []).unwrap();
    db.execute("ALTER TABLE account_device ADD COLUMN old_mesh_hint TEXT", []).unwrap();
    db.execute("INSERT INTO support_report VALUES(?,?,1,123)", params![device, user]).unwrap();
    let blob = [7u8; 16];
    db.execute(
        "INSERT INTO message_blob(id,user_id,size,fetches_left,created_at) VALUES(?,?,4,2,123)",
        params![blob, user],
    )
    .unwrap();
    let files = dir.path().join("blobs/07");
    fs::create_dir_all(&files).unwrap();
    fs::write(files.join(format!("{}.123", "07".repeat(16))), [0, 1, 128, 255]).unwrap();
    drop(db);
    let before = fs::read(&old).unwrap();
    let dst = dir.path().join("new");
    let mut cfg: toml::Table = toml::from_str(include_str!("fixtures/node.toml")).unwrap();
    cfg["node"]["data_dir"] = "new".into();
    cfg["node"]["listen"] = format!("127.0.0.1:{}", ports::free_port()).into();
    fs::write(dir.path().join("murmur.toml"), toml::to_string(&cfg).unwrap()).unwrap();
    let run = || {
        Command::new(env!("CARGO_BIN_EXE_oy"))
            .env_clear()
            .current_dir(dir.path())
            .args(["migrate", "--from", "old.db"])
            .output()
            .unwrap()
    };
    let result = run();
    assert!(result.status.success(), "{}", String::from_utf8_lossy(&result.stderr));
    assert!(!run().status.success(), "never overwrite a completed import");
    assert_eq!(fs::read(old).unwrap(), before);
    let value =
        |file, sql| Connection::open(dst.join(file)).unwrap().query_row(sql, [], |r| r.get::<_, i64>(0)).unwrap();
    assert_eq!(value("stray.db", "SELECT count(*) FROM records WHERE id LIKE 'support_report%'"), 1);
    assert_eq!(value("stray.db", "SELECT count(*) FROM records WHERE id LIKE 'message_blob%'"), 1);
    assert_eq!(value("app.db", "SELECT id FROM account_prekey"), 14);
    assert_eq!(value("local.db", "SELECT n FROM stat_minute"), 2);
    assert_eq!(value("stray.db", "SELECT count(*) FROM records WHERE id='message'||char(0)||'42'"), 1);
    // A store from before apps: every account, name and reserved name is the app yo's.
    let text =
        |sql| Connection::open(dst.join("app.db")).unwrap().query_row(sql, [], |r| r.get::<_, String>(0)).unwrap();
    assert_eq!(text("SELECT group_concat(DISTINCT app) FROM account"), "yo");
    assert_eq!(text("SELECT app || ':' || spelling FROM account_name"), "yo:Leo");
    assert_eq!(text("SELECT app || ':' || spelling FROM name_reserved"), "yo:Boss");
    // Help threads are synced: every node has them, ids kept (the operator's done marks name them).
    assert_eq!(text("SELECT group_concat(id || ':' || text || ':' || app, ',') FROM support"), "31:help:yo,32:here:yo");
    cfg["node"]["data_dir"] = dst.to_str().unwrap().into();
    let config =
        murmur::Config::from_parts(include_str!("../../murmur.toml"), &toml::to_string(&cfg).unwrap()).unwrap();
    let node = murmur::Node::start(config).await.unwrap();
    let mut file = node.open_stray_file_from("message_blob", &"07".repeat(16), None).await.unwrap();
    let mut bytes = Vec::new();
    tokio::io::AsyncReadExt::read_to_end(&mut file, &mut bytes).await.unwrap();
    assert_eq!(bytes, [0, 1, 128, 255]);
    node.stop().await.unwrap();
}

/// A database of before (schema 9 or 11, the first node's final archive holds both) from the schema it was written
/// with (`fixtures/schema-N.sql`: the tables only), with an account, its name and a device in the names of that schema.
fn of_before(path: &std::path::Path, version: u32) {
    let db = Connection::open(path).unwrap();
    db.execute_batch(match version {
        9 => include_str!("fixtures/schema-9.sql"),
        _ => include_str!("fixtures/schema-11.sql"),
    })
    .unwrap();
    let (account, name, device) = match version {
        9 => ("users", "handles", "devices"),
        _ => ("account", "account_name", "account_device"),
    };
    db.execute(&format!("INSERT INTO {account}(id,account_key,created_at) VALUES(x'03',zeroblob(32),1)"), []).unwrap();
    db.execute(
        &format!("INSERT INTO {name}(kind,value,user_id,spelling) VALUES(2,CAST('LEO' AS BLOB),x'03','Leo')"),
        [],
    )
    .unwrap();
    db.execute(
        &format!(
            "INSERT INTO {device}(id,user_id,device_key,auth_key,push_platform,push_token,created_at,last_seen_at)
             VALUES(x'05',x'03',zeroblob(32),zeroblob(32),0,x'',1,1)"
        ),
        [],
    )
    .unwrap();
}

/// A schema-9 database of before opens as 12 in a standalone hub (then `oy migrate` takes it): its account, name and
/// device are there, the app yo's.
#[test]
fn a_schema_9_database_of_before_comes_up_to_12() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("hub.db");
    of_before(&path, 9);
    drop(oy_hub::db::Db::open(path.to_str().unwrap()).unwrap());
    let db = Connection::open(&path).unwrap();
    assert_eq!(db.query_row("PRAGMA user_version", [], |r| r.get::<_, i64>(0)).unwrap(), 12);
    let text = |sql: &str| db.query_row(sql, [], |r| r.get::<_, String>(0)).unwrap();
    assert_eq!(text("SELECT app || ':' || spelling FROM account_name"), "yo:Leo");
    assert_eq!(text("SELECT hex(user_id) FROM account_device"), "03");
}

/// A schema-11 database of before is imported by `oy migrate` into a new first node.
#[test]
fn a_schema_11_database_of_before_imports() {
    let dir = tempfile::tempdir().unwrap();
    of_before(&dir.path().join("old.db"), 11);
    let mut cfg: toml::Table = toml::from_str(include_str!("fixtures/node.toml")).unwrap();
    cfg["node"]["data_dir"] = "new".into();
    cfg["node"]["listen"] = format!("127.0.0.1:{}", ports::free_port()).into();
    fs::write(dir.path().join("murmur.toml"), toml::to_string(&cfg).unwrap()).unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_oy"))
        .env_clear()
        .current_dir(dir.path())
        .args(["migrate", "--from", "old.db"])
        .output()
        .unwrap();
    assert!(result.status.success(), "{}", String::from_utf8_lossy(&result.stderr));
    let app = Connection::open(dir.path().join("new/app.db")).unwrap();
    let text = |sql: &str| app.query_row(sql, [], |r| r.get::<_, String>(0)).unwrap();
    assert_eq!(text("SELECT app || ':' || spelling FROM account_name"), "yo:Leo");
    assert_eq!(text("SELECT hex(user_id) FROM account_device"), "03");
}
