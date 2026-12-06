//! One-time migrations of local data, each in a file of its own named by when it came (Rails style,
//! YYYYMMDDHHMM_name.rs). They are kept permanently, so an install of any age can always update (spec 4.4); only the
//! hub's compatibility with old clients goes, by the minimum builds. Everything else in the core is current.
//!
//! - `keychain_v1`: an old install's keychain item and state files, signed in once (iOS: Migrations/KeychainV1.swift).
//!   Its old state formats are read by `state::legacy_identity` and `state::open_legacy`.
//! - `attest_old_devices`: devices registered before attestation are attested once; new ones are at registration.
//! - `backup_v3_to_vault`: an account from before the vault makes it once, and its backup v3 record goes afterwards
//!   (spec 2.6, #20).

#[path = "202611250034_attest_old_devices.rs"]
pub mod attest_old_devices;
#[path = "202612041300_backup_v3_to_vault.rs"]
pub mod backup_v3_to_vault;
#[path = "202611191330_keychain_v1.rs"]
pub mod keychain_v1;
