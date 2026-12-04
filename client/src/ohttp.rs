//! Oblivious HTTP (spec 4.1, RFC 9458 with Binary HTTP, RFC 9292): a `Transport` that wraps every request to the
//! hub's pinned OHTTP key and posts it to `/v1/ohttp` over the platform's transport; blob data goes direct, by a
//! one-time ticket asked for inside OHTTP. Anonymous and signed requests keep their separate connections: each goes
//! over its own inner transport (`signed`, `anonymous`), which must never share a connection pool.
//! A failing OHTTP path never falls back to direct requests, and a wrapped request is never sent twice by itself.
//!
//! Two kinds of key (issue #20): ML-KEM-1024 (`oyip::net::ohttp`, pure post-quantum) and X25519 (the `ohttp` crate's,
//! until the cutoff). Pinned ML-KEM keys go first; a hub that does not hold one answers `422` (nothing processed) and
//! the next pin is tried, so a new app works with an old hub. Once a hub answered under an ML-KEM key, this transport
//! never wraps to an X25519 key again: a `422` from whoever sits in between cannot downgrade it.

use crate::net::{Response, Transport};
use oyip::net::{api, limits};
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

/// The OHTTP key configs apps pin, per hub (`yo-hub ohttp public`): the one in use first, then the spare.
/// The hub holds the private key in use (key id 1); the spare (key id 2) stays offline until a rotation.
pub const PINNED: &[(&str, [&str; 2])] = &[
    (
        "hub.justyo.app",
        [
            "AQAg_zAjtMn6p4tcnHm8nuP7Uuf0KUxuWKxjOaEE-jiA8SYABAABAAE",
            "AgAglUWOVedJ-uCGXmHyh_FMTWJ4-z_KX37XsT_uOuM2CwcABAABAAE",
        ],
    ),
    (
        "dev.justyo.app",
        [
            "AQAgc4Nmtb9Xetv3JRWgyK84H-y3a_Laq66Y7BxAhcw3oXAABAABAAE",
            "AgAgGWGVbRyIX8vtfoUSd_8t9HhZpE0iOsZIUia7LfkL3VoABAABAAE",
        ],
    ),
];

/// The ML-KEM-1024 OHTTP key configs apps pin, per hub: the service seed's (key id 3) and the spare seed's (key id 4),
/// as `oy service-keys public SEED_FILE [--spare]` prints them. Pinned here once the operator made the seeds and the
/// hubs hold the key (`YO_OHTTP_PQ_KEY_FILE`); until then the X25519 pins above serve alone.
pub const PINNED_PQ: &[(&str, &[&str])] = &[];

/// The pinned configs of a hub's host, decoded, ML-KEM-1024 first; none for a hub not listed.
pub fn pinned(host: &str) -> Vec<Vec<u8>> {
    let host = host.trim_start_matches("https://").trim_start_matches("http://").split(['/', ':']).next().unwrap_or("");
    let pq = PINNED_PQ.iter().filter(|(h, _)| *h == host).flat_map(|(_, configs)| configs.iter());
    let x25519 = PINNED.iter().filter(|(h, _)| *h == host).flat_map(|(_, configs)| configs.iter());
    pq.chain(x25519).filter_map(|c| oyip::unb64(c).ok()).collect()
}

/// A pinned key config, by its KEM.
enum Pin {
    MlKem(Box<oyip::net::ohttp::Config>),
    /// X25519 (or a config that does not decode: its request fails as before).
    X25519(Vec<u8>),
}

impl Pin {
    fn new(config: Vec<u8>) -> Pin {
        match oyip::net::ohttp::kem_of(&config) {
            Some(oyip::net::ohttp::KEM_MLKEM1024) => match oyip::net::ohttp::Config::decode(&config) {
                Ok(config) => Pin::MlKem(Box::new(config)),
                Err(_) => Pin::X25519(config),
            },
            _ => Pin::X25519(config),
        }
    }
}

/// How long a pin a hub answered `422` to (a key it does not hold) is skipped while another remains.
const REFUSED_FOR: Duration = Duration::from_secs(3600);

/// What opens one answer, by the kind of key its request went to.
enum Opener {
    MlKem(oyip::net::ohttp::ClientResponse),
    X25519(::ohttp::ClientResponse),
}

impl Opener {
    fn decapsulate(self, answer: &[u8]) -> Result<Vec<u8>, String> {
        let opened = match self {
            Opener::MlKem(opener) => opener.decapsulate(answer).ok(),
            Opener::X25519(opener) => opener.decapsulate(answer).ok(),
        };
        opened.ok_or_else(|| "ohttp: the answer does not open".to_owned())
    }
}

/// A round trip's bucket (spec 4.1, round trip): 0 < 50 ms, 1 < 100, 2 < 200, 3 < 400, 4 beyond.
pub(crate) fn rtt_bucket(ms: u128) -> u8 {
    match ms {
        0..50 => 0,
        50..100 => 1,
        100..200 => 2,
        200..400 => 3,
        _ => 4,
    }
}

/// The last round trip's bucket, in memory only, and when the next report may go (every 10 minutes at most).
#[derive(Default)]
struct Rtt {
    pending: Option<u8>,
    next: Option<Instant>,
}

impl Rtt {
    /// The bucket to report on this anonymous request, if one is due.
    fn take(&mut self, now: Instant) -> Option<u8> {
        if self.next.is_some_and(|next| now < next) {
            return None;
        }
        let bucket = self.pending.take()?;
        self.next = Some(now + Duration::from_secs(600));
        Some(bucket)
    }
}

pub struct Ohttp {
    rtt: Mutex<Rtt>,
    signed: Arc<dyn Transport>,
    anonymous: Arc<dyn Transport>,
    /// Pinned key configs (`application/ohttp-keys` items): ML-KEM-1024 first, each kind in the order given.
    configs: Vec<Pin>,
    /// When the hub last answered `422` to each pin (it does not hold that key).
    refused: Mutex<Vec<Option<Instant>>>,
    /// The hub answered under an ML-KEM key: no X25519 key from now on.
    pq_answered: AtomicBool,
    /// How far the hub's clock is from this device's (ms), as its last `503 clock` told: the `Date` is the hub's time.
    offset_ms: AtomicI64,
}

impl Ohttp {
    pub fn new(signed: Arc<dyn Transport>, anonymous: Arc<dyn Transport>, configs: Vec<Vec<u8>>) -> Ohttp {
        let mut configs: Vec<Pin> = configs.into_iter().map(Pin::new).collect();
        configs.sort_by_key(|pin| matches!(pin, Pin::X25519(_)));
        Ohttp {
            signed,
            anonymous,
            refused: Mutex::new(vec![None; configs.len()]),
            configs,
            pq_answered: AtomicBool::new(false),
            rtt: Mutex::default(),
            offset_ms: AtomicI64::new(0),
        }
    }

    /// The pins to try now, in order: ML-KEM first; none of X25519 once an ML-KEM key answered; one the hub refused
    /// within the hour only if nothing else is left.
    fn order(&self, now: Instant) -> Vec<usize> {
        let pq_answered = self.pq_answered.load(Ordering::Relaxed);
        let usable: Vec<usize> =
            (0..self.configs.len()).filter(|&i| !(pq_answered && matches!(self.configs[i], Pin::X25519(_)))).collect();
        let refused = self.refused.lock().unwrap();
        let fresh = |i: &usize| refused[*i].is_none_or(|at| now.duration_since(at) >= REFUSED_FOR);
        let (mut order, later): (Vec<usize>, Vec<usize>) = usable.into_iter().partition(fresh);
        order.extend(later);
        order
    }

    /// One request wrapped, sent and its answer unwrapped. Dated outside the hub's window (one of the clocks off, Oy#2)
    /// it was not processed: the hub's time told is taken and it goes once more, dated by it (spec 4.1).
    fn wrapped(
        &self,
        line: &dyn Transport,
        method: &str,
        path: &str,
        headers: &[(String, String)],
        body: &[u8],
    ) -> Result<(Response, Vec<(String, String)>), String> {
        let answer = self.wrapped_once(line, method, path, headers, body)?;
        let Some(hub) = clock_told(&answer.0) else { return Ok(answer) };
        self.offset_ms.store(hub as i64 - wall_ms() as i64, Ordering::Relaxed);
        self.wrapped_once(line, method, path, headers, body)
    }

    /// This device's clock corrected by the hub's (`offset_ms`).
    fn date(&self) -> SystemTime {
        let ms = wall_ms().saturating_add_signed(self.offset_ms.load(Ordering::Relaxed));
        UNIX_EPOCH + Duration::from_millis(ms)
    }

    /// `wrapped` without the second try. A `422` (key id unknown: not processed) tries the spare.
    fn wrapped_once(
        &self,
        line: &dyn Transport,
        method: &str,
        path: &str,
        headers: &[(String, String)],
        body: &[u8],
    ) -> Result<(Response, Vec<(String, String)>), String> {
        if self.configs.is_empty() {
            return Err("no OHTTP key pinned for this hub".into());
        }
        let started = Instant::now();
        let message = encode_message(method, path, headers, body, self.date())?;
        let outer = [("content-type".to_owned(), api::OHTTP_REQUEST_TYPE.to_owned())];
        for i in self.order(started) {
            let (request, opener) = match &self.configs[i] {
                Pin::MlKem(config) => {
                    let mut plain = message.clone();
                    plain.resize(limits::ohttp_pq_request_padded(plain.len()).ok_or("request too large")?, 0);
                    let (request, opener) = config.encapsulate(&plain).map_err(|e| e.to_string())?;
                    (request, Opener::MlKem(opener))
                }
                Pin::X25519(config) => {
                    let mut plain = message.clone();
                    let padded = limits::ohttp_padded(plain.len(), limits::OHTTP_REQUEST_OVERHEAD);
                    plain.resize(padded.ok_or("request too large")?, 0);
                    let client =
                        ::ohttp::ClientRequest::from_encoded_config(config).map_err(|e| format!("ohttp: {e}"))?;
                    let (request, opener) = client.encapsulate(&plain).map_err(|e| format!("ohttp: {e}"))?;
                    (request, Opener::X25519(opener))
                }
            };
            let wrapped = started.elapsed();
            let response = line.request("POST", api::OHTTP, &outer, &request)?;
            let answered = started.elapsed();
            match response.status {
                200 => {
                    let long_poll = path.split_once('?').is_some_and(|(_, query)| query.contains("wait="));
                    if !long_poll && request.len() <= 16 * 1024 && response.body.len() <= 16 * 1024 {
                        self.rtt.lock().unwrap().pending = Some(rtt_bucket((answered - wrapped).as_millis()));
                    }
                    let pq = matches!(opener, Opener::MlKem(_));
                    let plain = opener.decapsulate(&response.body)?;
                    if pq {
                        self.pq_answered.store(true, Ordering::Relaxed);
                    }
                    self.refused.lock().unwrap()[i] = None;
                    if crate::timing::on() {
                        crate::timing::note(&format!(
                            "ohttp {method} {} wrap {:?} http {:?} unwrap {:?} out {} in {}",
                            crate::timing::route(path),
                            wrapped,
                            answered - wrapped,
                            started.elapsed() - answered,
                            request.len(),
                            response.body.len()
                        ));
                    }
                    return decode_response(&plain);
                }
                422 => {
                    self.refused.lock().unwrap()[i] = Some(Instant::now());
                    continue;
                }
                // Refused before it was unwrapped: the proxy's or the hub's limits, a broken request.
                _ => return Ok((response, Vec::new())),
            }
        }
        Err("ohttp: the hub knows none of the pinned keys".into())
    }
}

fn wall_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64)
}

/// The hub's time an inner `503` tells: the request's `Date` was outside its window, nothing was processed (spec 4.1).
pub fn clock_told(response: &Response) -> Option<u64> {
    (response.status == 503).then(|| oyip::net::request::clock_of(&response.body)).flatten()
}

/// A request as Binary HTTP with its `Date` (spec 4.1: replay), zero padded so that wrapped to an X25519 key it fills
/// a bucket.
pub fn encode_request(
    method: &str,
    path: &str,
    headers: &[(String, String)],
    body: &[u8],
    date: SystemTime,
) -> Result<Vec<u8>, String> {
    let mut out = encode_message(method, path, headers, body, date)?;
    let padded = limits::ohttp_padded(out.len(), limits::OHTTP_REQUEST_OVERHEAD).ok_or("request too large")?;
    out.resize(padded, 0);
    Ok(out)
}

/// A request as Binary HTTP with its `Date`, not yet padded.
fn encode_message(
    method: &str,
    path: &str,
    headers: &[(String, String)],
    body: &[u8],
    date: SystemTime,
) -> Result<Vec<u8>, String> {
    let mut message = ::bhttp::Message::request(method.into(), b"https".to_vec(), Vec::new(), path.into());
    for (name, value) in headers {
        message.put_header(name.to_ascii_lowercase(), value.as_bytes());
    }
    message.put_header("date", ::httpdate::fmt_http_date(date));
    message.write_content(body);
    let mut out = Vec::new();
    message.write_bhttp(::bhttp::Mode::KnownLength, &mut out).map_err(|e| format!("bhttp: {e}"))?;
    Ok(out)
}

fn decode_response(plain: &[u8]) -> Result<(Response, Vec<(String, String)>), String> {
    let mut cursor = std::io::Cursor::new(plain);
    let message = ::bhttp::Message::read_bhttp(&mut cursor).map_err(|_| "bhttp: the answer does not parse")?;
    let status = message.control().status().map(|s| s.code()).ok_or("bhttp: no status")?;
    let headers = message
        .header()
        .iter()
        .map(|f| {
            (String::from_utf8_lossy(f.name()).to_ascii_lowercase(), String::from_utf8_lossy(f.value()).into_owned())
        })
        .collect();
    Ok((Response { status, body: message.content().to_vec() }, headers))
}

impl Transport for Ohttp {
    fn authenticated(&self) -> bool {
        true
    }

    fn warm(&self) {
        self.anonymous.warm();
    }

    fn request(&self, method: &str, path: &str, headers: &[(String, String)], body: &[u8]) -> Result<Response, String> {
        self.request_headers(method, path, headers, body).map(|(response, _)| response)
    }

    fn request_headers(
        &self,
        method: &str,
        path: &str,
        headers: &[(String, String)],
        body: &[u8],
    ) -> Result<(Response, Vec<(String, String)>), String> {
        let signed = headers.iter().any(|(name, _)| name.eq_ignore_ascii_case(oyip::net::request::HEADER_DEVICE));
        let anonymous = !signed && api::anonymous(method, path);
        let line = if anonymous { self.anonymous.as_ref() } else { self.signed.as_ref() };
        let mut headers = std::borrow::Cow::Borrowed(headers);
        if headers.iter().any(|(name, _)| name.eq_ignore_ascii_case(api::HEADER_RTT)) {
            headers.to_mut().retain(|(name, _)| !name.eq_ignore_ascii_case(api::HEADER_RTT));
        }
        if anonymous {
            if let Some(bucket) = self.rtt.lock().unwrap().take(Instant::now()) {
                headers.to_mut().push((api::HEADER_RTT.to_owned(), bucket.to_string()));
            }
        }
        let blob = path.starts_with(&format!("{}/", api::BLOBS));
        if !(blob && matches!(method, "PUT" | "GET")) {
            return self.wrapped(line, method, path, &headers, body);
        }
        // Media (spec 4.1): a ticket inside OHTTP for this blob and direction, then the transfer direct.
        let mut asking = headers.into_owned();
        asking.push((api::HEADER_TICKET.to_owned(), "1".to_owned()));
        if method == "PUT" {
            asking.push((api::HEADER_BLOB_LENGTH.to_owned(), body.len().to_string()));
        }
        let (answer, answer_headers) = self.wrapped(line, method, path, &asking, &[])?;
        if answer.status != 200 {
            return Ok((answer, answer_headers));
        }
        let ticket = std::str::from_utf8(&answer.body).map_err(|_| "ohttp: no ticket")?;
        let response = line.request(method, &api::ticket_path(ticket), &[], body)?;
        Ok((response, Vec::new()))
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn round_trip_buckets() {
        for (ms, bucket) in [(0, 0), (49, 0), (50, 1), (99, 1), (100, 2), (199, 2), (200, 3), (399, 3), (400, 4)] {
            assert_eq!(super::rtt_bucket(ms), bucket);
        }
    }

    #[test]
    fn round_trip_reports_take_the_latest_bucket_every_ten_minutes() {
        use super::{Duration, Instant, Rtt};
        let now = Instant::now();
        let mut rtt = Rtt::default();
        assert_eq!(rtt.take(now), None);
        rtt.pending = Some(1);
        assert_eq!(rtt.take(now), Some(1));
        rtt.pending = Some(2);
        assert_eq!(rtt.take(now + Duration::from_secs(599)), None);
        rtt.pending = Some(3);
        assert_eq!(rtt.take(now + Duration::from_secs(600)), Some(3));
        assert_eq!(rtt.take(now + Duration::from_secs(1200)), None);
    }

    #[test]
    fn the_pinned_configs_decode_with_the_suite() {
        for host in ["hub.justyo.app", "https://dev.justyo.app/"] {
            let configs = super::pinned(host);
            assert_eq!(configs.len(), 2);
            for config in configs {
                assert!(::ohttp::ClientRequest::from_encoded_config(&config).is_ok());
                // Key id, X25519 (0x0020), its 32-byte key, one suite: HKDF-SHA256 (1), AES-128-GCM (1).
                assert_eq!((config.len(), &config[1..3], &config[35..]), (41, &[0, 0x20][..], &[0, 4, 0, 1, 0, 1][..]));
            }
        }
        assert!(super::pinned("example.org").is_empty());
    }
}
