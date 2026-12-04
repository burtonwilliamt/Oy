//! The account's item in the platform's synced keychain (iCloud Keychain, Android's backup): what signs in again.

use crate::keychain::Item;

#[uniffi::remote(Record)]
#[uniffi(name = "SyncedItem")]
pub struct Item {
    pub username: String,
    pub user_id: Vec<u8>,
    pub account_key: Vec<u8>,
    pub by_passkey: bool,
    pub by_code: Option<bool>,
    pub code_auth: Option<bool>,
    pub passkey_auth: Option<bool>,
    pub recovery_key: Option<String>,
    pub signed_out: Option<bool>,
    pub version: Option<i64>,
    pub legacy_seed: Option<Vec<u8>>,
    #[uniffi(default = None)]
    pub door: Option<Vec<u8>>,
}

#[uniffi::export]
pub fn synced_item_version() -> i64 {
    crate::keychain::ITEM_VERSION
}

#[uniffi::export]
pub fn synced_item_decode(json: Vec<u8>) -> Option<Item> {
    crate::keychain::decode(&json)
}

#[uniffi::export]
pub fn synced_item_encode(item: Item) -> Vec<u8> {
    crate::keychain::encode(&item)
}

/// The item in today's format (a v1 item converted), none when it is no account item.
#[uniffi::export]
pub fn synced_item_upgraded(item: Item) -> Option<Item> {
    crate::keychain::upgraded(&item)
}

/// The keychain door's secret of a door item (v4, spec 2.6), none for any other.
#[uniffi::export]
pub fn synced_item_door(item: Item) -> Option<Vec<u8>> {
    crate::keychain::door_secret(&item).map(Vec::from)
}

/// The account's item once it has a vault: the keychain door's secret in place of the account key and recovery key.
#[uniffi::export]
pub fn synced_item_with_door(item: Item, secret: Vec<u8>) -> Option<Item> {
    let secret: [u8; 32] = secret.try_into().ok()?;
    Some(crate::keychain::with_door(&item, &secret))
}
