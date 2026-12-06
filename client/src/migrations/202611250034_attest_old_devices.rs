//! Devices registered before attestation came (8764123, 25.11.2026) are attested once, like a new one at its
//! registration. Kept permanently: migrates a device registered before attestation (local state without it).

use crate::state::State;
use crate::AppContent;

/// A device from before attestation, not attested yet: ask it (once it succeeds, `attested` ends it for good).
pub fn due<C: AppContent>(state: &State<C>) -> bool {
    !state.attestation.at_registration
}
