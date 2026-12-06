//! Remove after the cutoff (#20): the one-time migration of an account from before the vault (backup v3) into the
//! vault (spec 2.6), and the deletion of its backup v3 record afterwards. Remove when no app from before the vault is
//! left (`YO_MIN_APP` at or above the first build with the vault) and every account has a vault.

use crate::vault::{sign_roster, vault_error, Held, Identity};
use crate::*;
use oyip::net::vault::{self as wire, VaultWrite};
use oyip::seal::vault::{self as seal, Contents, DoorNote, DoorSecret, Roster, RosterDevice, RosterDoor};

/// What the migration did (`Client::migrate_to_vault`).
#[derive(Debug, PartialEq, Eq)]
pub enum Migrated {
    /// The hub keeps no vaults for this app: nothing changed; asked again later.
    NotOffered,
    /// This device made the account's vault. The app writes the keychain door's secret into the synced keychain
    /// item (`keychain::Item::door`) in place of the account key; only then is the old item gone.
    Made { keychain: [u8; 32] },
    /// Another device of the account made it first: this device's mailbox waits for it (`vault_sync`).
    Waiting,
    /// This device holds the vault already.
    Done,
}

impl<C: AppContent> Client<C> {
    // ---- the migration (one time, from an account of before) ----

    /// The one-time step from before the vault (spec 2.6): this device makes the vault (a new identity bound to the
    /// account key, a random vault key, the keychain door, the recovery key's door when it is given), writes it,
    /// checks at the hub that it is there and opens through the keychain door, and sets its hub password. Fails:
    /// nothing changed here, the next start tries again. Another device was first: this one waits for it.
    pub fn migrate_to_vault(&mut self, recovery_key: Option<&str>) -> Result<Migrated> {
        if self.state.vault.is_some() {
            self.drop_backup_v3_quietly();
            return Ok(Migrated::Done);
        }
        let Some(found) = self.vault_get()? else { return Ok(Migrated::NotOffered) };
        if let Some(state) = found {
            self.check_state(&state)?;
            self.offer_mailbox()?;
            return Ok(Migrated::Waiting);
        }
        let pool = match recovery_key {
            Some(text) => Some(oyip::seal::backup::parse_recovery_key(text).ok_or(Error::Protocol("recovery key"))?),
            None => None,
        };
        let user = user_bytes(&self.state.user_id)?;
        let username = self.state.username.clone().unwrap_or_default();
        let identity_seed: [u8; 32] = identity::random();
        let identity = Identity::from_seed(&identity_seed);
        let keychain: [u8; 32] = identity::random();
        let mut contents = Contents::new(&self.state.account_secret, &identity_seed, &username);
        contents.recovery_key = pool.as_ref().map(|p| p.to_string());
        contents.profile_key = self.state.profile_key.map(|key| key.to_vec());
        contents.profile_key_gen = self.state.profile_key_gen;
        let mut doors = vec![DoorSecret::keychain(&keychain)];
        doors.extend(pool.as_ref().map(DoorSecret::recovery_key));
        let now = wall_ms();
        for door in &doors {
            contents.doors.push(DoorNote {
                kind: door.kind,
                id: door.id().to_vec(),
                created_ms: now,
                confirmed: false,
            });
        }
        let mut held = Held { key: identity::random(), serial: 1, contents, admitting_until: 0 };
        // The binding: the account key and the new identity vouch for each other.
        let binding = encode(&seal::Binding {
            format: seal::FORMAT,
            user_id: user,
            account_key: self.my_account_key(),
            identity_key: identity.public().into(),
            created_ms: now,
        });
        let message = seal::binding_to_be_signed(&binding);
        let account = identity::account_pair(&self.state.account_secret)?;
        let bound = wire::BoundIdentity {
            binding: binding.into(),
            by_account_key: identity::sign(&account, &message).to_vec().into(),
            by_identity: identity.sign(&message).into(),
        };
        let mine = self.mailbox_key();
        let devices = self.account_devices()?;
        let mut mailboxes = Vec::new();
        let mut roster_devices = Vec::new();
        for key in devices {
            match key == self.state.device_key {
                true => {
                    mailboxes.push(self.mailbox_for(
                        &user,
                        wire::MAILBOX_DEVICE,
                        &key,
                        &mine.public(),
                        &[],
                        &held.key,
                    )?);
                    roster_devices.push(RosterDevice { device_key: key, mailbox: sha256(&mine.public()) });
                }
                // A sibling from before: listed, its mailbox comes when it offers one (`vault_sync`).
                false => roster_devices.push(RosterDevice { device_key: key, mailbox: [0; 32] }),
            }
        }
        let mut roster_doors = Vec::new();
        for door in &doors {
            let public = door.mailbox().public();
            mailboxes.push(self.mailbox_for(&user, door.kind, &door.id(), &public, &door.verifier(), &held.key)?);
            roster_doors.push(RosterDoor { kind: door.kind, id: door.id(), mailbox: sha256(&public) });
        }
        let roster =
            Roster { format: seal::FORMAT, user_id: user, serial: 1, devices: roster_devices, doors: roster_doors };
        let write = VaultWrite {
            replaces: 0,
            vault: seal::seal_vault(&held.key, &user, 1, &held.contents, identity::random()).map_err(vault_error)?,
            roster: sign_roster(&identity, &roster),
            identity: Some(bound),
            mailboxes,
            remove: None,
        };
        let response = self.signed("PUT", wire::VAULT, &encode(&write))?;
        match response.status {
            status::NO_CONTENT => {}
            // Another device of the account was first: its vault is the account's.
            status::CONFLICT => {
                self.offer_mailbox()?;
                return Ok(Migrated::Waiting);
            }
            _ => return Err(refused(&response)),
        }
        // Checked: at the hub, and it opens through the keychain door alone (what a new phone has).
        let opened = Self::open_door(self.transport.as_ref(), &DoorSecret::keychain(&keychain))?;
        if opened.key != held.key || opened.contents != held.contents || opened.user_id != user {
            return Err(Error::Protocol("vault"));
        }
        self.set_hub_password()?;
        // The backup of before goes: the vault's doors replace it (spec 2.6), retried until the hub took it.
        self.state.backup_v3_due = true;
        held.serial = opened.serial;
        self.state.roster_serial = held.serial;
        self.state.vault = Some(held);
        // The storage goes under the vault's key with the next write.
        self.state.storage_dirty = true;
        self.persist()?;
        self.drop_backup_v3_quietly();
        let _ = self.sync_storage_quietly();
        Ok(Migrated::Made { keychain })
    }

    // ---- the backup of before ----

    /// Deletes the account's backup v3 record at the hub once the vault holds (spec 2.6), retried until done.
    fn drop_backup_v3_quietly(&mut self) {
        if !self.state.backup_v3_due {
            return;
        }
        match self.signed("DELETE", api::BACKUP, &[]) {
            Ok(response) if matches!(response.status, status::NO_CONTENT | status::NOT_FOUND) => {
                self.state.backup_v3_due = false;
                let _ = self.persist();
            }
            Ok(response) => self.note(format!("backup v3: {}", response.status)),
            Err(error) => self.note(format!("backup v3: {error}")),
        }
    }
}
