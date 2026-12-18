
pub const SECRET_ENV: &str = "VINC_DATABASE_SECRET";

pub fn secret_ref(config: &str) -> Option<String> {
    let v: serde_json::Value = serde_json::from_str(config).ok()?;
    if v.get("mode")?.as_str()? != "database" {
        return None;
    }
    let name = v.get("database")?.get("secret_ref")?.as_str()?;
    let ok = !name.is_empty()
        && name.len() <= 200
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "._:/@-".contains(c));
    if ok {
        Some(name.to_string())
    } else {
        None
    }
}

pub fn database_secret(home: &std::path::Path) -> Option<String> {
    let text = std::fs::read_to_string(home.join(".vinc").join("config.json")).ok()?;
    let name = secret_ref(&text)?;
    match crate::secret::get(&name) {
        Ok(Some(value)) => Some(value),
        Ok(None) => {
            log::warn!(target: "sidecar", "database password not in the keyring ({name})");
            None
        }
        Err(e) => {
            log::warn!(target: "sidecar", "keyring read failed for the database password: {e}");
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 데이터베이스_위치의_이름만_고른다() {
        let db = r#"{"mode":"database","database":{"secret_ref":"vinc-database:graph.example.com/vinc"}}"#;
        assert_eq!(secret_ref(db).as_deref(), Some("vinc-database:graph.example.com/vinc"));
        assert_eq!(secret_ref(r#"{"mode":"local","database":{"secret_ref":"x"}}"#), None);
        assert_eq!(secret_ref(r#"{"mode":"database"}"#), None);
        assert_eq!(secret_ref(r#"{"mode":"database","database":{"secret_ref":"has space"}}"#), None);
        assert_eq!(secret_ref("not json"), None);
    }
}
