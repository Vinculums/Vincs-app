
use keyring::Entry;

const SERVICE: &str = "io.vincs.app";

const WEBVIEW_READ_EXACT: &[&str] = &["vinc.sync.key", "vinc.mcp.key"];
const WEBVIEW_READ_PREFIX: &str = "vinc.team.key.";
const DATABASE_SECRET_PREFIX: &str = "vinc-database:";

fn valid_secret_chars(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 256
        && s.bytes().all(|b| b.is_ascii_graphic() && b != b' ')
}

pub fn is_webview_readable(name: &str) -> bool {
    if WEBVIEW_READ_EXACT.contains(&name) {
        return true;
    }
    if let Some(rest) = name.strip_prefix(WEBVIEW_READ_PREFIX) {
        return valid_secret_chars(rest);
    }
    false
}

pub fn is_webview_writable(name: &str) -> bool {
    if is_webview_readable(name) {
        return true;
    }
    if let Some(rest) = name.strip_prefix(DATABASE_SECRET_PREFIX) {
        return valid_secret_chars(rest);
    }
    false
}

fn entry(name: &str) -> Result<Entry, String> {
    Entry::new(SERVICE, name).map_err(|e| e.to_string())
}

pub fn get(name: &str) -> Result<Option<String>, String> {
    match entry(name)?.get_password() {
        Ok(v) => Ok(Some(v)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

pub fn set(name: &str, value: &str) -> Result<(), String> {
    entry(name)?.set_password(value).map_err(|e| e.to_string())
}

pub fn delete(name: &str) -> Result<(), String> {
    match entry(name)?.delete_credential() {
        Ok(()) => Ok(()),
        Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

pub fn available() -> bool {
    const PROBE: &str = "__vinc_probe__";
    if set(PROBE, "1").is_err() {
        return false;
    }
    let ok = matches!(get(PROBE), Ok(Some(_)));
    let _ = delete(PROBE);
    ok
}
