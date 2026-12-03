//! The apps one Oy network serves (SPEC.md, Apps): each with accounts of its own, told apart by configuration only
//! (`[apps.NAME]` in oy.toml, `config::AppConfig`), never by code. What sets them apart at run time: their limits and
//! request buckets, their server certificate (its key id their devices accept), their zkgroup params, their push
//! credentials and texts. Shared: the OHTTP keys, the trust root, the hub key, the database and Murmur.
//!
//! `Apps` is built at start and again by `oy reload` (`Hub::reload_apps`); a request holds the `App` it was admitted
//! as, so a reload never changes one under way.

use crate::config::{AppConfig, DEFAULT_APP};
use crate::limiter::Requests;
use crate::{certificate, groups, push};
use std::collections::BTreeMap;
use std::sync::Arc;

/// One app at run time.
pub struct App {
    pub config: AppConfig,
    /// Signs its devices' sender certificates.
    pub signer: certificate::Signer,
    /// Its groups' zkgroup keys.
    pub zk: groups::Zk,
    pub pusher: push::Pusher,
    /// Its requests' buckets (spec 4.1), kept across a reload that leaves their limits as they were.
    pub requests: Arc<Requests>,
}

impl App {
    pub fn name(&self) -> &str {
        &self.config.name
    }
}

/// Every app this network serves, by name, and a digest of their configuration (what `oy status` compares).
pub struct Apps {
    by_name: BTreeMap<String, Arc<App>>,
    digest: String,
}

impl Apps {
    /// The apps of `configs`, checked: names valid and once each, one trust root for all and a key id of its own for
    /// each. `before`'s request buckets are kept for an app whose request limits did not change.
    pub fn build(
        configs: &[AppConfig],
        transport: Arc<dyn push::Transport>,
        before: Option<&Apps>,
        hour_ms: u64,
    ) -> Result<Apps, String> {
        if configs.is_empty() {
            return Err("no app: oy.toml names none in [apps.NAME]".into());
        }
        let mut by_name = BTreeMap::new();
        let mut roots = Vec::new();
        let mut key_ids: BTreeMap<u32, String> = BTreeMap::new();
        for config in configs {
            let name = &config.name;
            if !crate::config::valid_app_name(name) {
                return Err(format!("app {name:?}: a name is 2 to 16 of a-z, 0-9 and -, a letter first"));
            }
            let signer = certificate::Signer::from_bytes(&config.server_certificate)
                .map_err(|e| format!("app {name}: server certificate: {e}"))?;
            if let Some(other) = key_ids.insert(signer.key_id(), name.clone()) {
                return Err(format!("apps {other} and {name}: one server certificate key id ({})", signer.key_id()));
            }
            roots.push(signer.root());
            let zk = groups::Zk::from_bytes(&config.zk_params).map_err(|e| format!("app {name}: zk params: {e}"))?;
            let pusher = push::Pusher::new(
                transport.clone(),
                config.apns.as_ref(),
                config.fcm.as_ref(),
                config.push_text.clone(),
            )
            .map_err(|e| format!("app {name}: {e}"))?;
            let limits = &config.limits;
            let wanted =
                (limits.requests_per_pair, limits.request_recipients_per_sender, limits.requests_per_recipient);
            let requests = before
                .and_then(|apps| apps.get(name))
                .filter(|app| {
                    let l = &app.config.limits;
                    (l.requests_per_pair, l.request_recipients_per_sender, l.requests_per_recipient) == wanted
                })
                .map(|app| app.requests.clone())
                .unwrap_or_else(|| Arc::new(Requests::new(wanted.0, wanted.1, wanted.2, hour_ms)));
            let app = App { config: config.clone(), signer, zk, pusher, requests };
            if by_name.insert(name.clone(), Arc::new(app)).is_some() {
                return Err(format!("app {name}: named twice"));
            }
        }
        roots.dedup();
        if roots.len() > 1 {
            return Err("the apps' server certificates name more than one trust root: the network has one".into());
        }
        Ok(Apps { by_name, digest: digest(configs) })
    }

    pub fn get(&self, name: &str) -> Option<&Arc<App>> {
        self.by_name.get(name)
    }

    pub fn iter(&self) -> impl Iterator<Item = &Arc<App>> {
        self.by_name.values()
    }

    pub fn names(&self) -> Vec<&str> {
        self.by_name.keys().map(String::as_str).collect()
    }

    /// A digest of every app's configuration, keys as their hashes: equal on two nodes whose `[apps.*]` say the same.
    pub fn digest(&self) -> &str {
        &self.digest
    }

    /// The app of requests that name none, if this network serves it.
    pub fn default_app(&self) -> Option<&Arc<App>> {
        self.get(DEFAULT_APP)
    }
}

/// The app `yo` of the test hubs, alone: for tests that need an `App` without a hub.
#[cfg(test)]
pub(crate) fn test_app() -> Arc<App> {
    let config = AppConfig::for_tests(DEFAULT_APP);
    let apps = Apps::build(&[config], Arc::new(push::Recorder::default()), None, 3_600_000).expect("the test app");
    apps.default_app().expect("yo").clone()
}

fn digest(configs: &[AppConfig]) -> String {
    let mut text = String::new();
    let hash = |bytes: &[u8]| oyip::b64(&oyip::sha256(bytes));
    for c in configs {
        text += &format!(
            "{}|{}|{:?}|{}|{:?}|{:?}|{:?}|{}|{}|{}|{}|{}|{:?}|{:?}|{:?}|{}|{}|{}|{:?}\n",
            c.name,
            c.disabled,
            c.limits,
            c.group_size,
            c.total_accounts,
            c.total_blob_bytes,
            c.min_app,
            c.name_min,
            c.name_attest,
            c.add_devices,
            c.attest,
            c.play_package,
            c.apple_app_ids,
            c.apns.as_ref().map(|a| (&a.key_id, &a.team_id, &a.topic, hash(a.key_pem.as_bytes()))),
            c.fcm.as_ref().map(|f| hash(f.service_account_json.as_bytes())),
            hash(&c.server_certificate),
            hash(&c.zk_params),
            c.play_keys.as_ref().map(|k| hash(&[&k.decrypt[..], &k.verify].concat())).unwrap_or_default(),
            c.push_text,
        );
    }
    oyip::b64(&oyip::sha256(text.as_bytes()))
}
