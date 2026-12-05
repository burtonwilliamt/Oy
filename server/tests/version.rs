//! `oy --version` names the Murmur commit it was built with (the one Cargo.lock pins), so a run can prove which
//! Murmur is inside, and its wire version, so that oy-deploy knows which builds run together.
use std::path::Path;
use std::process::Command;

#[test]
fn version_names_the_hub_and_the_murmur_revision_it_was_built_with() {
    let out = Command::new(env!("CARGO_BIN_EXE_oy")).arg("--version").env_clear().output().unwrap();
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout).unwrap();
    let again = Command::new(env!("CARGO_BIN_EXE_oy")).arg("version").env_clear().output().unwrap();
    assert_eq!(String::from_utf8(again.stdout).unwrap(), text, "the subcommand says the same");
    assert!(text.starts_with(&format!("oy {} (oy ", env!("CARGO_PKG_VERSION"))), "{text}");
    // Murmur's commit as Cargo.lock pins it (a git dependency).
    let lock = std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("../Cargo.lock")).unwrap();
    let block = lock.split("[[package]]").find(|b| b.contains("name = \"murmur\"")).unwrap();
    let source = block.lines().find(|l| l.starts_with("source = \"git+")).unwrap();
    let pinned = source.trim_end_matches('"').rsplit('#').next().unwrap();
    assert_eq!(pinned.len(), 40, "{pinned}");
    let (named, wire) = text.trim().rsplit("murmur ").next().unwrap().split_once(" wire ").unwrap();
    assert_eq!(named, pinned, "{text}");
    assert_eq!(wire, murmur::WIRE_VERSION, "{text}");
}
