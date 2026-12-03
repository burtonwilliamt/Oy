//! The client core for Swift and Kotlin (feature `ffi`), UniFFI namespace `oy`: what every app on Oy needs alike.
//! Each app builds ONE library from its own bindings crate and this one (Yo: libyo with the namespaces `oy` and `yo`),
//! so the core and its dependencies are linked once.

pub mod keychain;

/// An HTTP header.
#[derive(uniffi::Record)]
pub struct Header {
    pub name: String,
    pub value: String,
}

/// An HTTP answer, or `error` when there was none.
#[derive(uniffi::Record)]
pub struct HttpResult {
    pub status: u16,
    pub body: Vec<u8>,
    /// No answer: why. `clock: …` (`net::CLOCK_FAILURE`) when TLS refused the hub's certificate for its dates, so the
    /// app can say to check the phone's date and time.
    pub error: Option<String>,
    /// The answer's headers; only the name check reads one (`Yo-Name-Min`). Empty from an app that passes none.
    #[uniffi(default = [])]
    pub headers: Vec<Header>,
}

/// HTTP to the hub, implemented by the app (URLSession, OkHttp). `path` is relative to the hub's base URL.
#[uniffi::export(with_foreign)]
pub trait HttpTransport: Send + Sync {
    fn request(&self, method: String, path: String, headers: Vec<Header>, body: Vec<u8>) -> HttpResult;
    /// The status of the hub's answer to a request that went wrapped (OHTTP): the app sees only `200` outside.
    fn opened(&self, method: String, path: String, status: u16);
}

/// The client core's version.
#[uniffi::export]
pub fn oy_client_version() -> String {
    crate::VERSION.to_owned()
}

/// A new recovery key (spec 2.4): libsignal's account entropy pool, 64 characters a–z and 0–9.
#[uniffi::export]
pub fn new_recovery_key() -> String {
    crate::backup::new_recovery_key().to_string()
}

/// The recovery key in what was pasted, typed or scanned, as its 64 characters; `None` when it is none.
#[uniffi::export]
pub fn recovery_key_parse(typed: String) -> Option<String> {
    crate::backup::parse_recovery_key(&typed).map(|key| key.to_string())
}

/// Whether a request goes without a signature (spec 4.1), by the core's rule.
#[uniffi::export]
pub fn anonymous_request(method: String, path: String) -> bool {
    crate::anonymous_request(&method, &path)
}

/// A new install id (128 random bits, 32 hex digits) for help: the support thread, reports, crash and error reports
/// (spec 4). The app keeps it on the phone alone and sends it with nothing else.
#[uniffi::export]
pub fn new_install_id() -> String {
    crate::help::new_install_id()
}
