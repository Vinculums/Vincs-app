

#[cfg(unix)]
use std::path::{Path, PathBuf};

#[derive(Clone, serde::Serialize)]
pub struct Status {
    pub supported: bool,
    pub linked: bool,
    pub path: String,
    pub target: String,
    pub dir: String,
    pub on_path: bool,
}

#[cfg(unix)]
pub fn source_from(appimage: Option<String>, current_exe: PathBuf) -> PathBuf {
    match appimage {
        Some(p) if !p.trim().is_empty() => PathBuf::from(p),
        _ => current_exe,
    }
}

#[cfg(unix)]
fn source() -> Option<PathBuf> {
    Some(source_from(
        std::env::var("APPIMAGE").ok(),
        std::env::current_exe().ok()?,
    ))
}

#[cfg(unix)]
fn candidates() -> Vec<PathBuf> {
    let mut v = Vec::new();
    if let Some(d) = std::env::var_os("VINC_CLI_LINK_DIR") {
        if !d.is_empty() {
            v.push(PathBuf::from(d));
        }
    }
    v.push(PathBuf::from("/usr/local/bin"));
    if let Some(home) = std::env::var_os("HOME") {
        v.push(PathBuf::from(home).join(".local/bin"));
    }
    v
}

#[cfg(unix)]
fn writable(dir: &Path) -> bool {
    if !dir.is_dir() {
        return false;
    }
    let probe = dir.join(".vinc-write-probe");
    match std::fs::write(&probe, b"") {
        Ok(()) => {
            let _ = std::fs::remove_file(&probe);
            true
        }
        Err(_) => false,
    }
}

#[cfg(unix)]
fn choose_dir() -> Option<PathBuf> {
    if let Some(d) = candidates().into_iter().find(|d| writable(d)) {
        return Some(d);
    }
    let home = std::env::var_os("HOME")?;
    let local = PathBuf::from(home).join(".local/bin");
    std::fs::create_dir_all(&local).ok()?;
    writable(&local).then_some(local)
}

#[cfg(unix)]
fn likely_on_path(dir: &Path) -> bool {
    dir == Path::new("/usr/local/bin") || dir == Path::new("/usr/bin")
}

#[cfg(unix)]
fn is_our_link(link: &Path, src: &Path) -> bool {
    std::fs::read_link(link).map(|t| t == src).unwrap_or(false)
}

#[cfg(unix)]
fn find_existing(src: &Path) -> Option<PathBuf> {
    candidates()
        .into_iter()
        .map(|d| d.join("vinc"))
        .find(|p| is_our_link(p, src))
}

#[cfg(unix)]
pub fn status() -> Status {
    let Some(src) = source() else {
        return Status {
            supported: false,
            linked: false,
            path: String::new(),
            target: String::new(),
            dir: String::new(),
            on_path: false,
        };
    };
    match find_existing(&src) {
        Some(p) => {
            let dir = p.parent().map(Path::to_path_buf).unwrap_or_default();
            Status {
                supported: true,
                linked: true,
                path: p.display().to_string(),
                target: src.display().to_string(),
                on_path: likely_on_path(&dir),
                dir: dir.display().to_string(),
            }
        }
        None => Status {
            supported: true,
            linked: false,
            path: String::new(),
            target: src.display().to_string(),
            dir: String::new(),
            on_path: false,
        },
    }
}

#[cfg(unix)]
pub fn install() -> Result<Status, String> {
    let src = source().ok_or_else(|| "cannot resolve this executable's path".to_string())?;
    if let Some(p) = find_existing(&src) {
        let dir = p.parent().map(Path::to_path_buf).unwrap_or_default();
        return Ok(Status {
            supported: true,
            linked: true,
            path: p.display().to_string(),
            target: src.display().to_string(),
            on_path: likely_on_path(&dir),
            dir: dir.display().to_string(),
        });
    }
    let dir = choose_dir().ok_or_else(|| {
        "no writable directory (/usr/local/bin, ~/.local/bin)".to_string()
    })?;
    let link = dir.join("vinc");
    if link.exists() || link.symlink_metadata().is_ok() {
        return Err(format!(
            "{} already exists and is not ours — remove it first",
            link.display()
        ));
    }
    std::os::unix::fs::symlink(&src, &link)
        .map_err(|e| format!("cannot link {}: {e}", link.display()))?;
    Ok(Status {
        supported: true,
        linked: true,
        path: link.display().to_string(),
        target: src.display().to_string(),
        on_path: likely_on_path(&dir),
        dir: dir.display().to_string(),
    })
}

#[cfg(unix)]
pub fn remove() -> Result<Status, String> {
    let src = source().ok_or_else(|| "cannot resolve this executable's path".to_string())?;
    if let Some(p) = find_existing(&src) {
        std::fs::remove_file(&p).map_err(|e| format!("cannot remove {}: {e}", p.display()))?;
    }
    Ok(Status {
        supported: true,
        linked: false,
        path: String::new(),
        target: src.display().to_string(),
        dir: String::new(),
        on_path: false,
    })
}



pub fn path_contains(path_value: &str, dir: &str) -> bool {
    let want = normalize_dir(dir);
    path_value
        .split(';')
        .any(|p| !p.trim().is_empty() && normalize_dir(p) == want)
}

fn normalize_dir(p: &str) -> String {
    p.trim().trim_end_matches(['\\', '/']).to_lowercase()
}

pub fn path_with(path_value: &str, dir: &str) -> String {
    if path_contains(path_value, dir) {
        return path_value.to_string();
    }
    if path_value.trim().is_empty() {
        return dir.to_string();
    }
    format!("{dir};{path_value}")
}

pub fn path_without(path_value: &str, dir: &str) -> String {
    let want = normalize_dir(dir);
    path_value
        .split(';')
        .filter(|p| !p.trim().is_empty())
        .filter(|p| normalize_dir(p) != want)
        .collect::<Vec<_>>()
        .join(";")
}

#[cfg(windows)]
fn app_dir() -> Option<String> {
    Some(
        std::env::current_exe()
            .ok()?
            .parent()?
            .display()
            .to_string(),
    )
}

#[cfg(windows)]
fn powershell(script: &str) -> Result<String, String> {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let out = std::process::Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-Command", script])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
        .map_err(|e| format!("cannot run powershell: {e}"))?;
    if !out.status.success() {
        return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

#[cfg(windows)]
fn user_path() -> Result<String, String> {
    powershell("[Environment]::GetEnvironmentVariable('Path','User')")
}

#[cfg(windows)]
fn set_user_path(value: &str) -> Result<(), String> {
    let escaped = value.replace('\'', "''");
    powershell(&format!(
        "[Environment]::SetEnvironmentVariable('Path','{escaped}','User')"
    ))
    .map(|_| ())
}

#[cfg(windows)]
pub fn status() -> Status {
    let Some(dir) = app_dir() else {
        return Status {
            supported: false,
            linked: false,
            path: String::new(),
            target: String::new(),
            dir: String::new(),
            on_path: false,
        };
    };
    let target = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_default();
    let linked = user_path().map(|v| path_contains(&v, &dir)).unwrap_or(false);
    Status {
        supported: true,
        linked,
        path: if linked { dir.clone() } else { String::new() },
        target,
        dir,
        on_path: linked,
    }
}

#[cfg(windows)]
pub fn install() -> Result<Status, String> {
    let dir = app_dir().ok_or_else(|| "cannot resolve this executable's path".to_string())?;
    let current = user_path()?;
    let next = path_with(&current, &dir);
    if next != current {
        set_user_path(&next)?;
    }
    Ok(status())
}

#[cfg(windows)]
pub fn remove() -> Result<Status, String> {
    let dir = app_dir().ok_or_else(|| "cannot resolve this executable's path".to_string())?;
    let current = user_path()?;
    let next = path_without(&current, &dir);
    if next != current {
        set_user_path(&next)?;
    }
    Ok(status())
}

#[cfg(not(any(unix, windows)))]
pub fn unsupported() -> Status {
    Status {
        supported: false,
        linked: false,
        path: String::new(),
        target: String::new(),
        dir: String::new(),
        on_path: false,
    }
}

#[cfg(test)]
mod path_tests {
    use super::{path_contains, path_with, path_without};

    #[test]
    fn 대소문자와_끝_역슬래시를_같은_것으로_본다() {
        let p = r"C:\Windows;C:\Users\u\AppData\Local\Programs\Vinc";
        assert!(path_contains(p, r"c:\users\u\appdata\local\programs\vinc"));
        assert!(path_contains(p, r"C:\Users\u\AppData\Local\Programs\Vinc\"));
        assert!(!path_contains(p, r"C:\Users\u\AppData\Local\Programs\Vinc2"));
    }

    #[test]
    fn 더하기는_멱등이고_맨_앞에_붙는다() {
        let dir = r"C:\Apps\Vinc";
        let once = path_with(r"C:\Windows", dir);
        assert_eq!(once, r"C:\Apps\Vinc;C:\Windows");
        assert_eq!(path_with(&once, dir), once, "두 번 눌러도 하나만 있어야 한다");
        assert_eq!(path_with("", dir), dir, "빈 PATH 에서 세미콜론이 앞에 남지 않는다");
    }

    #[test]
    fn 빼기는_우리_것만_빼고_순서를_지킨다() {
        let dir = r"C:\Apps\Vinc";
        let p = r"C:\Windows;C:\Apps\Vinc;C:\Program Files\Git\cmd";
        assert_eq!(path_without(p, dir), r"C:\Windows;C:\Program Files\Git\cmd");
        assert_eq!(path_without(r"C:\Windows;;", dir), r"C:\Windows");
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    #[test]
    fn appimage_가_있으면_그_경로를_가리킨다() {
        let mount = PathBuf::from("/tmp/.mount_vinc12/usr/bin/vinc");
        assert_eq!(
            source_from(Some("/home/u/Apps/Vinc.AppImage".into()), mount.clone()),
            PathBuf::from("/home/u/Apps/Vinc.AppImage")
        );
        assert_eq!(source_from(None, mount.clone()), mount);
        assert_eq!(source_from(Some("".into()), mount.clone()), mount);
        assert_eq!(source_from(Some("   ".into()), mount.clone()), mount);
    }

    #[test]
    fn 셸_path_판정은_관례로만_한다() {
        assert!(likely_on_path(Path::new("/usr/local/bin")));
        assert!(likely_on_path(Path::new("/usr/bin")));
        assert!(!likely_on_path(Path::new("/home/u/.local/bin")));
    }

    #[test]
    fn 우리_링크만_우리_것으로_본다() {
        let dir = std::env::temp_dir().join("vinc-link-test");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let src = dir.join("Vinc.AppImage");
        let other = dir.join("someone-elses");
        std::fs::write(&src, b"x").unwrap();
        std::fs::write(&other, b"x").unwrap();

        let ours = dir.join("vinc-ours");
        let theirs = dir.join("vinc-theirs");
        std::os::unix::fs::symlink(&src, &ours).unwrap();
        std::os::unix::fs::symlink(&other, &theirs).unwrap();

        assert!(is_our_link(&ours, &src));
        assert!(!is_our_link(&theirs, &src), "다른 곳을 가리키면 우리 것이 아니다");
        assert!(!is_our_link(&src, &src), "실파일은 심링크가 아니다 — 지우면 안 된다");
        assert!(!is_our_link(&dir.join("없음"), &src));
    }

    #[test]
    fn 설치와_해제가_실제로_돈다() {
        let dir = std::env::temp_dir().join("vinc-cli-link-e2e");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        unsafe { std::env::set_var("VINC_CLI_LINK_DIR", &dir) };

        let before = status();
        assert!(before.supported && !before.linked, "처음엔 링크가 없다");

        let after = install().expect("설치되어야 한다");
        let link = dir.join("vinc");
        assert!(after.linked && after.path == link.display().to_string());
        assert!(link.symlink_metadata().unwrap().file_type().is_symlink());
        assert_eq!(std::fs::read_link(&link).unwrap(), std::env::current_exe().unwrap());
        assert!(!after.on_path, "임시 자리는 PATH 로 치지 않는다");

        let again = install().expect("이미 걸려 있어도 성공");
        assert_eq!(again.path, after.path);

        let gone = remove().expect("해제되어야 한다");
        assert!(!gone.linked);
        assert!(link.symlink_metadata().is_err(), "링크가 지워져야 한다");

        std::fs::write(&link, b"someone else's binary").unwrap();
        assert!(install().is_err(), "우리 것이 아니면 실패해야 한다");
        remove().expect("해제는 조용히 성공하되");
        assert!(link.is_file(), "남의 실파일은 그대로 남아야 한다");

        unsafe { std::env::remove_var("VINC_CLI_LINK_DIR") };
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn 쓸_수_있는지는_시도해서_본다() {
        let dir = std::env::temp_dir().join("vinc-writable-test");
        let _ = std::fs::create_dir_all(&dir);
        assert!(writable(&dir));
        assert!(!writable(&dir.join("존재하지-않는-하위")));
        assert!(!writable(Path::new("/proc/self/ns")), "쓸 수 없는 자리는 false");
    }
}
