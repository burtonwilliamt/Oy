//! Ports for a process the test starts, which binds them itself (a hub's Murmur listener, its HTTP port): never the
//! kernel's choice of a free one. "Bind port 0, drop it, let the hub bind it" races with every connection the tests
//! open meanwhile, whose source ports come from the same ephemeral range (CI saw "Address already in use"). These come
//! from below that range (Linux: 32768 and up), each handed out once per test process, from a block of the process's
//! own, and only after a bind shows it free.

use std::sync::atomic::{AtomicU16, Ordering};

const FIRST: u16 = 20000;
const BLOCK: u16 = 400;
const BLOCKS: u16 = 30; // 20000 .. 32000

static NEXT: AtomicU16 = AtomicU16::new(0);

/// A free port on 127.0.0.1 for a process that binds it itself.
pub fn free_port() -> u16 {
    let block = (std::process::id() % u32::from(BLOCKS)) as u16;
    loop {
        let n = NEXT.fetch_add(1, Ordering::Relaxed);
        let port = FIRST + (block * BLOCK + n) % (BLOCK * BLOCKS);
        if std::net::TcpListener::bind(("127.0.0.1", port)).is_ok() {
            return port;
        }
    }
}
