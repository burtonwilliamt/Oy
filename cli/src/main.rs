//! `oy-client`: the reference client, the smallest app on Oy (app id `demo`, content `oy_client::demo::Demo`).
//! One account per state directory; every command prints one JSON line.
//!
//! ```text
//! oy-client [--state DIR] [--hub URL] [--hub-key B64]... [--trust-root B64]... [--zk-params B64]
//!           [--ohttp-key B64]... COMMAND
//!   register NAME     a new account named NAME in the app demo
//!   whoami            this account's user id, name and device
//!   send TO TEXT      a text to a user id or a name
//!   ping TO           a message with nothing
//!   sync [WAIT_S]     what came (events), waiting up to WAIT_S seconds for the first
//!   contacts          the contacts
//! ```
//! Every flag also comes from the environment: OY_STATE, OY_HUB, OY_HUB_KEYS, OY_TRUST_ROOTS, OY_ZK_PARAMS,
//! OY_OHTTP_KEYS (comma-separated). With no OHTTP key every request goes straight to the hub.

use oy_client::demo::{Demo, APP};
use oy_client::statedb::{DbStore, Loaded, StateDb};
use oy_client::{Event, Push, Response, Transport};
use serde_json::{json, Value};
use std::io::Read;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

type Client = oy_client::Client<Demo>;

/// The largest answer taken from the hub.
const MAX_RESPONSE: u64 = 64 << 20;

struct Config {
    state: PathBuf,
    hub: Option<String>,
    hub_keys: Vec<[u8; 32]>,
    trust_roots: Vec<[u8; 32]>,
    zk_params: Option<Vec<u8>>,
    ohttp_keys: Vec<Vec<u8>>,
}

fn fail(message: impl Into<String>) -> ! {
    println!("{}", json!({ "ok": false, "error": message.into() }));
    std::process::exit(1)
}

fn b64(what: &str, text: &str) -> Vec<u8> {
    oyip::unb64(text.trim()).unwrap_or_else(|_| fail(format!("{what}: base64url")))
}

fn key32(what: &str, text: &str) -> [u8; 32] {
    b64(what, text).try_into().unwrap_or_else(|_| fail(format!("{what}: 32 bytes")))
}

fn env_list(name: &str) -> Vec<String> {
    std::env::var(name).unwrap_or_default().split(',').filter(|s| !s.trim().is_empty()).map(str::to_owned).collect()
}

fn parse(args: &[String]) -> (Config, Vec<String>) {
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    let mut config = Config {
        state: std::env::var("OY_STATE")
            .map(PathBuf::from)
            .unwrap_or_else(|_| format!("{home}/.local/share/oy-demo").into()),
        hub: std::env::var("OY_HUB").ok(),
        hub_keys: env_list("OY_HUB_KEYS").iter().map(|k| key32("OY_HUB_KEYS", k)).collect(),
        trust_roots: env_list("OY_TRUST_ROOTS").iter().map(|k| key32("OY_TRUST_ROOTS", k)).collect(),
        zk_params: std::env::var("OY_ZK_PARAMS").ok().map(|p| b64("OY_ZK_PARAMS", &p)),
        ohttp_keys: env_list("OY_OHTTP_KEYS").iter().map(|k| b64("OY_OHTTP_KEYS", k)).collect(),
    };
    let mut rest = Vec::new();
    let mut args = args.iter();
    while let Some(arg) = args.next() {
        let mut value = || args.next().cloned().unwrap_or_else(|| fail(format!("{arg}: a value")));
        match arg.as_str() {
            "--state" => config.state = value().into(),
            "--hub" => config.hub = Some(value()),
            "--hub-key" => config.hub_keys.push(key32("--hub-key", &value())),
            "--trust-root" => config.trust_roots.push(key32("--trust-root", &value())),
            "--zk-params" => config.zk_params = Some(b64("--zk-params", &value())),
            "--ohttp-key" => config.ohttp_keys.push(b64("--ohttp-key", &value())),
            _ => rest.push(arg.clone()),
        }
    }
    (config, rest)
}

/// HTTP to the hub; every request names the app (`Yo-App: demo/cli/1`), as an app on a hub of several apps must.
struct Http {
    base: String,
    client: reqwest::blocking::Client,
}

impl Transport for Http {
    fn request(&self, method: &str, path: &str, headers: &[(String, String)], body: &[u8]) -> Result<Response, String> {
        let url = format!("{}{}", self.base, path);
        let mut request = self.client.request(method.parse().map_err(|_| "method")?, url).body(body.to_vec());
        for (name, value) in headers {
            request = request.header(name, value);
        }
        request = request.header(oyip::net::api::HEADER_APP, format!("{APP}/cli/1"));
        let response = request.send().map_err(|e| e.without_url().to_string())?;
        let status = response.status().as_u16();
        let mut body = Vec::new();
        response.take(MAX_RESPONSE + 1).read_to_end(&mut body).map_err(|_| "the answer broke off")?;
        if body.len() as u64 > MAX_RESPONSE {
            return Err("answer too large".into());
        }
        Ok(Response { status, body })
    }
}

fn transport(config: &Config) -> Arc<dyn Transport> {
    let base = config.hub.clone().unwrap_or_else(|| fail("no hub: --hub URL or OY_HUB"));
    let line = || {
        let client = reqwest::blocking::Client::builder()
            .timeout(Duration::from_secs(60))
            .build()
            .unwrap_or_else(|e| fail(format!("http: {e}")));
        Arc::new(Http { base: base.clone(), client })
    };
    if config.ohttp_keys.is_empty() {
        return line();
    }
    Arc::new(oy_client::ohttp::Ohttp::new(line(), line(), config.ohttp_keys.clone()))
}

/// The state's key: 32 random bytes in `DIR/key` (0600). A reference client; an app keeps it in the keychain.
fn state_key(config: &Config) -> [u8; 32] {
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&config.state)
        .unwrap_or_else(|e| fail(e.to_string()));
    let path = config.state.join("key");
    if let Ok(bytes) = std::fs::read(&path) {
        return bytes.try_into().unwrap_or_else(|_| fail("state key damaged"));
    }
    let mut key = [0u8; 32];
    getrandom::fill(&mut key).unwrap_or_else(|e| fail(e.to_string()));
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&path)
        .unwrap_or_else(|e| fail(e.to_string()));
    std::io::Write::write_all(&mut file, &key).unwrap_or_else(|e| fail(e.to_string()));
    key
}

fn database(config: &Config, key: [u8; 32]) -> Arc<StateDb> {
    let path = config.state.join("state.db");
    Arc::new(StateDb::open_fresh(path, key, Arc::new(|_| {})).unwrap_or_else(|e| fail(format!("state: {e}"))))
}

fn configure(client: &mut Client, config: &Config) {
    if !config.hub_keys.is_empty() {
        client.set_hub_keys(config.hub_keys.clone());
    }
    client.set_trust_roots(config.trust_roots.clone());
    if let Some(params) = &config.zk_params {
        client.set_zk_params(params).unwrap_or_else(|e| fail(format!("--zk-params: {e}")));
    }
}

fn open(config: &Config) -> Client {
    let key = state_key(config);
    let db = database(config, key);
    let store = DbStore::new(db.clone(), None, None);
    match store.load(&key).unwrap_or_else(|e| fail(format!("state: {e}"))) {
        Loaded::Newer { word, state, records } => {
            let (mut client, _) = Client::from_snapshot(transport(config), *state, records, false)
                .unwrap_or_else(|e| fail(e.to_string()));
            client
                .persist_to(Arc::new(DbStore::new(db, Some(word), None)), key)
                .unwrap_or_else(|e| fail(e.to_string()));
            configure(&mut client, config);
            client
        }
        Loaded::Same | Loaded::Gone => fail("no account here: register NAME"),
    }
}

fn event(event: &Event<Demo>) -> Value {
    let content = |content: &Demo| match content {
        Demo::Ping => json!({ "kind": "ping" }),
        Demo::Text(text) => json!({ "kind": "text", "text": text }),
        Demo::Media(media) => json!({ "kind": "media", "size": media.size }),
        other => json!({ "kind": format!("{other:?}") }),
    };
    match event {
        Event::Message { user, sent_at_ms, content: c } => {
            json!({ "event": "message", "from": user, "sent_at_ms": sent_at_ms, "content": content(c) })
        }
        Event::GroupMessage { group, user, sent_at_ms, content: c } => {
            json!({ "event": "group_message", "group": group, "from": user, "sent_at_ms": sent_at_ms, "content": content(c) })
        }
        Event::Sent { user, sent_at_ms, content: c } => {
            json!({ "event": "sent", "to": user, "sent_at_ms": sent_at_ms, "content": content(c) })
        }
        other => json!({ "event": format!("{other:?}") }),
    }
}

fn events(events: Vec<Event<Demo>>) -> Value {
    Value::Array(events.iter().map(event).collect())
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (config, command) = parse(&args);
    let words: Vec<&str> = command.iter().map(String::as_str).collect();
    let out = match words.as_slice() {
        ["register", name] => {
            let key = state_key(&config);
            let db = database(&config, key);
            if db.registered::<Demo>().unwrap_or(false) {
                fail("registered already");
            }
            let store = Arc::new(DbStore::new(db, None, None));
            let mut client = Client::register_username_saved(
                transport(&config),
                store,
                key,
                name,
                None,
                None,
                None,
                Push::none(),
                None,
            )
            .unwrap_or_else(|e| fail(e.to_string()));
            configure(&mut client, &config);
            json!({ "ok": true, "user": client.user_id(), "username": client.username(), "device": client.device_number() })
        }
        ["whoami"] => {
            let client = open(&config);
            json!({ "ok": true, "user": client.user_id(), "username": client.username(), "device": client.device_number() })
        }
        ["send", to, text @ ..] if !text.is_empty() => {
            let mut client = open(&config);
            let sent = client.send(to, Demo::Text(text.join(" "))).unwrap_or_else(|e| fail(e.to_string()));
            json!({ "ok": true, "events": events(sent) })
        }
        ["ping", to] => {
            let mut client = open(&config);
            let sent = client.send_ping(to).unwrap_or_else(|e| fail(e.to_string()));
            json!({ "ok": true, "events": events(sent) })
        }
        ["sync"] | ["sync", _] => {
            let wait = words.get(1).map(|w| w.parse().unwrap_or_else(|_| fail("WAIT_S: seconds"))).unwrap_or(0);
            let mut client = open(&config);
            let got = client.sync(wait).unwrap_or_else(|e| fail(e.to_string()));
            client.acknowledge_only(|_| true);
            json!({ "ok": true, "events": events(got) })
        }
        ["contacts"] => {
            let client = open(&config);
            let list: Vec<Value> = client
                .contacts()
                .into_iter()
                .map(|c| json!({ "user": c.user, "handles": c.handles, "accepted": c.accepted }))
                .collect();
            json!({ "ok": true, "contacts": list })
        }
        _ => {
            fail("usage: oy-client [flags] register NAME | whoami | send TO TEXT | ping TO | sync [WAIT_S] | contacts")
        }
    };
    println!("{out}");
}
