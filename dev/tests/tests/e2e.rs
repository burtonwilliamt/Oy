//! Oy end to end: oy-client (the demo app's content) against a real oy-hub over HTTP on localhost, two apps on it.
//! Registration, sealed 1:1 messages both ways with their receipts, a group, and apps that never see each other.

use oy_client::demo::Demo;
use oy_client::{Event, Push, Response, Transport};
use oy_hub::config::{AppConfig, Config};
use oy_hub::{push, Hub};
use std::io::Read;
use std::sync::Arc;
use std::time::Duration;

type Client = oy_client::Client<Demo>;

/// A hub serving the apps `demo` and `alpha` on a free port of localhost, in a thread of its own.
fn hub() -> (String, Vec<u8>) {
    let (url, zk, _) = hub_handle();
    (url, zk)
}

/// `hub`, and the hub itself (its clock moved by tests).
fn hub_handle() -> (String, Vec<u8>, Arc<Hub>) {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let rt = tokio::runtime::Runtime::new().unwrap();
        rt.block_on(async move {
            let mut config = Config::for_tests();
            let demo = AppConfig::for_tests("demo");
            let zk = demo.zk_params.clone();
            config.apps = vec![demo, AppConfig::for_tests("alpha")];
            let hub = Hub::new(config, Arc::new(push::Recorder::default())).unwrap();
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            tx.send((format!("http://{}", listener.local_addr().unwrap()), zk, hub.clone())).unwrap();
            hub.serve(listener, std::future::pending::<()>()).await
        })
    });
    let (url, zk, hub) = rx.recv().unwrap();
    let secret: zkgroup::ServerSecretParams = zkgroup::deserialize(&zk).expect("the app's zk params");
    (url, zkgroup::serialize(&secret.get_public_params()), hub)
}

/// HTTP to the hub, every request naming its app (`Yo-App: APP/cli/1`).
struct Http {
    base: String,
    app: &'static str,
    client: reqwest::blocking::Client,
}

impl Transport for Http {
    fn request(&self, method: &str, path: &str, headers: &[(String, String)], body: &[u8]) -> Result<Response, String> {
        let mut request =
            self.client.request(method.parse().unwrap(), format!("{}{}", self.base, path)).body(body.to_vec());
        for (name, value) in headers {
            request = request.header(name, value);
        }
        request = request.header(oyip::net::api::HEADER_APP, format!("{}/cli/1", self.app));
        let response = request.send().map_err(|e| e.to_string())?;
        let status = response.status().as_u16();
        let mut body = Vec::new();
        response.take(64 << 20).read_to_end(&mut body).map_err(|e| e.to_string())?;
        Ok(Response { status, body })
    }
}

fn client(url: &str, app: &'static str, name: &str, zk: &[u8]) -> Client {
    client_over(http(url, app), name, zk)
}

fn http(url: &str, app: &'static str) -> Arc<Http> {
    Arc::new(Http {
        base: url.to_owned(),
        app,
        client: reqwest::blocking::Client::builder().timeout(Duration::from_secs(30)).build().unwrap(),
    })
}

/// `client`, every request wrapped in OHTTP to the hub's test key, as the apps send them (spec 4.1).
fn ohttp_client(url: &str, name: &str, zk: &[u8]) -> Client {
    let config = oy_hub::ohttp::key_config(oy_hub::config::TEST_OHTTP_KEY_ID, &oy_hub::config::TEST_OHTTP_KEY);
    let ohttp = oy_client::ohttp::Ohttp::new(http(url, "demo"), http(url, "demo"), vec![config.unwrap()]);
    client_over(Arc::new(ohttp), name, zk)
}

fn client_over(transport: Arc<dyn Transport>, name: &str, zk: &[u8]) -> Client {
    let mut client = Client::register_username(transport, name, None, None, Push::none()).unwrap();
    client.set_hub_keys(vec![oy_hub::config::hub_public_key(&oy_hub::config::TEST_HUB_KEY)]);
    client.set_zk_params(zk).unwrap();
    client
}

/// Syncs until `found` holds for an event, at most a few rounds.
fn until(c: &mut Client, found: impl Fn(&Event<Demo>) -> bool) -> Vec<Event<Demo>> {
    let mut all = Vec::new();
    for _ in 0..10 {
        let events = c.sync(1).unwrap();
        c.acknowledge_only(|_| true);
        let hit = events.iter().any(&found);
        all.extend(events);
        if hit {
            return all;
        }
    }
    panic!("never came: {all:?}");
}

#[test]
fn two_demo_clients_talk_both_ways_and_in_a_group() {
    let (url, zk) = hub();
    let mut a = client(&url, "demo", "ALICEALICE", &zk);
    let mut b = client(&url, "demo", "BOBBYBOBBY", &zk);
    let (a_id, b_id) = (a.user_id().to_owned(), b.user_id().to_owned());

    a.send("BOBBYBOBBY", Demo::Text("hello from a".into())).unwrap();
    let got = until(&mut b, |e| matches!(e, Event::Message { content: Demo::Text(t), .. } if t == "hello from a"));
    assert!(got.iter().any(|e| matches!(e, Event::Message { user, .. } if *user == a_id)));

    b.send(&a_id, Demo::Text("hello back".into())).unwrap();
    until(&mut a, |e| matches!(e, Event::Message { content: Demo::Text(t), .. } if t == "hello back"));
    b.send_ping(&a_id).unwrap();
    until(&mut a, |e| matches!(e, Event::Message { content: Demo::Ping, .. }));

    // A group of the two: made at the hub (zkgroup), a message to it arrives as the group's.
    let group = a.create_group("demo group", std::slice::from_ref(&b_id)).unwrap();
    a.send_group(&group.0, Demo::Text("to the group".into())).unwrap();
    until(&mut b, |e| matches!(e, Event::GroupMessage { content: Demo::Text(t), .. } if t == "to the group"));
}

/// A hub whose clock is more than the OHTTP window off from the phone's (Oy#2: a hub's or a phone's clock set wrong):
/// a Yo wrapped then is refused as "later", never for good. It waits in the sender's outbox, nothing dropped, and
/// arrives once the clocks agree again.
#[test]
fn a_yo_through_ohttp_while_the_hub_clock_is_minutes_off_waits_and_arrives() {
    let (url, zk, hub) = hub_handle();
    let mut a = ohttp_client(&url, "ALICEALICE", &zk);
    let mut b = ohttp_client(&url, "BOBBYBOBBY", &zk);
    a.send("BOBBYBOBBY", Demo::Text("before".into())).unwrap();
    until(&mut b, |e| matches!(e, Event::Message { content: Demo::Text(t), .. } if t == "before"));
    let off = oyip::net::limits::OHTTP_SKEW_MS as i64 + 60_000;
    for shift in [off, -off] {
        hub.shift_clock(shift);
        let text = format!("while {shift} ms off");
        let _ = a.send("BOBBYBOBBY", Demo::Text(text.clone()));
        assert_eq!((a.dropped(), a.drop_reasons()), (0, &[][..]), "{shift}: dropped by the sender");
        assert_eq!(a.waiting(), 1, "{shift}: kept for later");
        hub.shift_clock(0);
        a.sync(0).unwrap();
        assert_eq!(a.waiting(), 0, "{shift}: sent once the clocks agree");
        until(&mut b, |e| matches!(e, Event::Message { content: Demo::Text(t), .. } if *t == text));
    }
}

#[test]
fn apps_on_one_hub_never_see_each_other() {
    let (url, zk) = hub();
    // The same name in both apps: two accounts.
    let mut demo = client(&url, "demo", "CAROLCAROL", &zk);
    let alpha = client(&url, "alpha", "CAROLCAROL", &zk);
    assert_ne!(demo.user_id(), alpha.user_id());
    let other = client(&url, "alpha", "DAVIDDAVID", &zk);
    // A name of the other app is no account here; nor is its user id.
    assert!(demo.send("DAVIDDAVID", Demo::Ping).is_err());
    assert!(demo.send(other.user_id(), Demo::Ping).is_err());
}
