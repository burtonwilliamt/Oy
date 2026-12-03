//! Which revision and which Murmur this binary is built from (`--version`): the git revision of this checkout, "-dirty"
//! if its tree has changes, and Murmur's commit as Cargo.lock pins it (a git dependency), or the revision of a local
//! Murmur checkout that a `[patch]` points at ("local" unless `YO_MURMUR_REV` names it). `YO_HUB_REV` / `YO_MURMUR_REV` set at build time win (a build without
//! git, a container).
use std::path::{Path, PathBuf};
use std::process::Command;

fn git(dir: &Path, args: &[&str]) -> Option<String> {
    let out = Command::new("git").arg("-C").arg(dir).args(args).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).trim().to_owned())
}

/// The revision of the git checkout `dir` is in, "-dirty" when it has changes; and the files whose change means a
/// new revision (HEAD and the ref it names).
fn revision(dir: &Path) -> (String, Vec<PathBuf>) {
    let Some(head) = git(dir, &["rev-parse", "HEAD"]) else { return ("unknown".into(), Vec::new()) };
    let dirty = git(dir, &["status", "--porcelain", "--untracked-files=no"]).is_some_and(|s| !s.is_empty());
    let mut watched = Vec::new();
    if let Some(git_dir) = git(dir, &["rev-parse", "--absolute-git-dir"]) {
        let git_dir = PathBuf::from(git_dir);
        watched.push(git_dir.join("HEAD"));
        if let Some(name) = git(dir, &["symbolic-ref", "-q", "HEAD"]) {
            if let Some(common) = git(dir, &["rev-parse", "--git-common-dir"]) {
                let common = if Path::new(&common).is_absolute() { PathBuf::from(common) } else { dir.join(common) };
                watched.push(common.join(name));
            }
        }
    }
    (if dirty { format!("{head}-dirty") } else { head }, watched)
}

/// Murmur's commit from the workspace's Cargo.lock: `source = "git+…#<commit>"` of the package `murmur`. None when it
/// comes from a path (a `[patch]` to a local checkout): then that checkout's revision is read instead.
fn murmur_locked(lock: &str) -> Option<String> {
    let mut in_murmur = false;
    for line in lock.lines() {
        let line = line.trim();
        if line == "[[package]]" {
            in_murmur = false;
        } else if line == "name = \"murmur\"" {
            in_murmur = true;
        } else if in_murmur && line.starts_with("source = \"git+") {
            return line.trim_end_matches('"').rsplit('#').next().map(str::to_owned);
        }
    }
    None
}

fn main() {
    let manifest_dir = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("set by cargo"));
    let lock_path = manifest_dir.join("../Cargo.lock");
    println!("cargo:rerun-if-changed=Cargo.toml");
    println!("cargo:rerun-if-changed={}", lock_path.display());
    println!("cargo:rerun-if-env-changed=YO_HUB_REV");
    println!("cargo:rerun-if-env-changed=YO_MURMUR_REV");
    let hub = match std::env::var("YO_HUB_REV") {
        Ok(given) if !given.is_empty() => given,
        _ => {
            let (rev, watched) = revision(&manifest_dir);
            for file in watched {
                println!("cargo:rerun-if-changed={}", file.display());
            }
            rev
        }
    };
    let murmur = match std::env::var("YO_MURMUR_REV") {
        Ok(given) if !given.is_empty() => given,
        _ => match std::fs::read_to_string(&lock_path).ok().and_then(|lock| murmur_locked(&lock)) {
            Some(commit) => commit,
            // A path source (a [patch] to a local checkout, dev/murmur-local.sh): YO_MURMUR_REV names it.
            None => "local".into(),
        },
    };
    println!("cargo:rustc-env=YO_HUB_REV={hub}");
    println!("cargo:rustc-env=YO_MURMUR_REV={murmur}");
}
