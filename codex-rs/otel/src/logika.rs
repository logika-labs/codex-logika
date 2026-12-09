//! The ledger Logika judges this build against: `logika.json` at the repository's root, built in,
//! so the binary carries the ledger it was instrumented for wherever it runs.

use std::path::PathBuf;

const LEDGER: &str = include_str!("../../../logika.json");

/// `LOGIKA_LEDGER` when set; otherwise the built-in ledger, written once per content to the
/// temporary directory, since the enhancer reads its ledger from a file.
pub(crate) fn ledger_path() -> std::io::Result<PathBuf> {
    if let Some(path) = std::env::var_os("LOGIKA_LEDGER").filter(|path| !path.is_empty()) {
        return Ok(PathBuf::from(path));
    }
    let digest = LEDGER
        .bytes()
        .fold(0xcbf2_9ce4_8422_2325_u64, |hash, byte| {
            (hash ^ u64::from(byte)).wrapping_mul(0x0100_0000_01b3)
        });
    let path = std::env::temp_dir().join(format!("codex-logika-{digest:016x}.json"));
    if !path.exists() {
        let partial = path.with_extension(format!("{}.tmp", std::process::id()));
        std::fs::write(&partial, LEDGER)?;
        std::fs::rename(&partial, &path)?;
    }
    Ok(path)
}
