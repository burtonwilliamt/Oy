//! One-time migrations, each in a file of its own named by when it came (Rails style, YYYYMMDDHHMM_name.rs) and saying
//! when it may go. Everything else in the core is current.
//!
//! - `keychain_v1`: an old install's keychain item and state files, signed in once (iOS: Migrations/KeychainV1.swift).
//!   Its old state formats are read by `state::legacy_identity` and `state::open_legacy`. Remove once every keychain
//!   item is v3.
//! - `attest_old_devices`: devices registered before attestation are attested once; new ones are at registration.
//! - `backup_v3_to_vault`: an account from before the vault makes it once, and its backup v3 record goes afterwards
//!   (spec 2.6, #20). Remove once no app from before the vault is left and every account has a vault.

#[path = "202611250034_attest_old_devices.rs"]
pub mod attest_old_devices;
#[path = "202612041300_backup_v3_to_vault.rs"]
pub mod backup_v3_to_vault;
#[path = "202611191330_keychain_v1.rs"]
pub mod keychain_v1;
