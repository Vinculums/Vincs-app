#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod cli_link;
mod pack_file;
mod secret;
mod session_file;
mod sidecar_log;
mod storage_secret;

use tauri::{Emitter, Manager, RunEvent};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const SIDECAR_PORT: u16 = 8787;

struct Sidecar(std::sync::Mutex<Option<CommandChild>>);

struct SidecarExited(std::sync::Mutex<std::collections::HashSet<u32>>);

struct SidecarLog(std::sync::Mutex<Vec<String>>);

impl SidecarLog {
    fn push(&self, level: log::Level, line: String) {
        log::log!(target: "sidecar", level, "{line}");
        let mut v = self.0.lock().unwrap();
        if v.len() < 24 {
            v.push(line);
        }
    }
}

#[derive(Clone, serde::Serialize)]
struct Conn {
    port: u16,
    token: String,
}

#[tauri::command]
fn sidecar_conn(conn: tauri::State<'_, Conn>) -> Conn {
    conn.inner().clone()
}

#[tauri::command]
fn sidecar_status(log: tauri::State<'_, SidecarLog>) -> String {
    let v = log.0.lock().unwrap();
    if v.is_empty() {
        "no sidecar events".into()
    } else {
        v.join(" ; ")
    }
}

#[tauri::command]
fn sidecar_alive(app: tauri::AppHandle) -> bool {
    let Some(pid) = app.state::<Sidecar>().0.lock().unwrap().as_ref().map(|c| c.pid()) else {
        return false;
    };
    !app.state::<SidecarExited>().0.lock().unwrap().contains(&pid)
}

const MCP_CLIENTS: [&str; 4] = ["code", "desktop", "cursor", "codex"];

async fn mcp_action(app: &tauri::AppHandle, action: &str, client: &str) -> Result<String, String> {
    if !MCP_CLIENTS.contains(&client) {
        return Err(format!("unknown client: {client}"));
    }
    let out = app
        .shell()
        .sidecar("vinc")
        .map_err(|e| e.to_string())?
        .args(["mcp", action, "--client", client])
        .output()
        .await
        .map_err(|e| e.to_string())?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    if out.status.success() {
        log::info!(target: "mcp", "{action} {client} ok");
        Ok(stdout)
    } else {
        let err = if stderr.trim().is_empty() { stdout } else { stderr };
        log::warn!(target: "mcp", "{action} {client} failed: {}", err.trim());
        Err(err)
    }
}

#[tauri::command]
async fn mcp_install(app: tauri::AppHandle, client: String) -> Result<String, String> {
    mcp_action(&app, "install", &client).await
}

#[tauri::command]
async fn mcp_uninstall(app: tauri::AppHandle, client: String) -> Result<String, String> {
    mcp_action(&app, "uninstall", &client).await
}

const SYNC_HOSTS: [&str; 6] = ["claude-code", "agents-md", "skill", "codex", "cursor", "antigravity"];

struct PickedDirs(std::sync::Mutex<Vec<String>>);

async fn vinc_json(app: &tauri::AppHandle, args: Vec<String>) -> Result<String, String> {
    let (mut events, child) = app
        .shell()
        .sidecar("vinc")
        .map_err(|e| e.to_string())?
        .args(args)
        .spawn()
        .map_err(|e| e.to_string())?;
    let collect = async move {
        let (mut out, mut err, mut ok) = (Vec::new(), Vec::new(), false);
        while let Some(ev) = events.recv().await {
            match ev {
                CommandEvent::Stdout(b) => { out.extend_from_slice(&b); out.push(b'\n'); }
                CommandEvent::Stderr(b) => { err.extend_from_slice(&b); err.push(b'\n'); }
                CommandEvent::Error(e) => { err.extend_from_slice(e.as_bytes()); }
                CommandEvent::Terminated(p) => { ok = p.code == Some(0); break; }
                _ => {}
            }
        }
        (out, err, ok)
    };
    let (stdout, stderr, success) = match tokio::time::timeout(std::time::Duration::from_secs(120), collect).await {
        Ok(got) => got,
        Err(_) => {
            let _ = child.kill();
            return Err("vinc did not answer within 120 seconds".to_string());
        }
    };
    let stdout = String::from_utf8_lossy(&stdout).to_string();
    let stderr = String::from_utf8_lossy(&stderr).to_string();
    if success || stdout.trim_start().starts_with('{') {
        Ok(stdout)
    } else {
        let err = if stderr.trim().is_empty() { stdout } else { stderr };
        log::warn!(target: "roles", "sidecar failed: {}", err.trim());
        Err(err)
    }
}

fn sync_host(host: &str) -> Result<String, String> {
    if SYNC_HOSTS.contains(&host) {
        Ok(host.to_string())
    } else {
        Err(format!("unknown host: {host}"))
    }
}

#[tauri::command]
async fn host_pick_folder(app: tauri::AppHandle) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let Some(picked) = app.dialog().file().blocking_pick_folder() else {
        return Ok(None);
    };
    let path = picked.into_path().map_err(|e| e.to_string())?;
    let dir = path.to_string_lossy().to_string();
    app.state::<PickedDirs>().0.lock().unwrap().push(dir.clone());
    Ok(Some(dir))
}

#[tauri::command]
async fn hosts_list(app: tauri::AppHandle) -> Result<String, String> {
    vinc_json(&app, vec!["--json".into(), "host".into(), "ls".into()]).await
}

#[tauri::command]
async fn host_off(app: tauri::AppHandle, host: String) -> Result<String, String> {
    let host = sync_host(&host)?;
    vinc_json(&app, vec!["--json".into(), "host".into(), "off".into(), host]).await
}

#[tauri::command]
async fn roles_sync(
    app: tauri::AppHandle,
    dir: Option<String>,
    host: Option<String>,
    check: Option<bool>,
) -> Result<String, String> {
    let host = host.as_deref().map(sync_host).transpose()?;
    if let Some(dir) = dir {
        let Some(h) = host.clone() else {
            return Err("a folder needs a host".into());
        };
        if !app.state::<PickedDirs>().0.lock().unwrap().contains(&dir) {
            return Err("pick the folder first".into());
        }
        vinc_json(
            &app,
            vec!["--json".into(), "host".into(), "on".into(), h, "--dir".into(), dir],
        )
        .await?;
    }
    let mut args: Vec<String> = vec!["--json".into(), "role".into(), "sync".into()];
    if let Some(h) = host {
        args.push("--host".into());
        args.push(h);
    }
    if check.unwrap_or(false) {
        args.push("--check".into());
    }
    vinc_json(&app, args).await
}

#[tauri::command]
fn cli_link_status() -> cli_link::Status {
    #[cfg(any(unix, windows))]
    {
        cli_link::status()
    }
    #[cfg(not(any(unix, windows)))]
    {
        cli_link::unsupported()
    }
}

#[tauri::command]
fn cli_link_install() -> Result<cli_link::Status, String> {
    #[cfg(any(unix, windows))]
    {
        cli_link::install()
    }
    #[cfg(not(any(unix, windows)))]
    {
        Err("not supported on this platform".into())
    }
}

#[tauri::command]
fn cli_link_remove() -> Result<cli_link::Status, String> {
    #[cfg(any(unix, windows))]
    {
        cli_link::remove()
    }
    #[cfg(not(any(unix, windows)))]
    {
        Err("not supported on this platform".into())
    }
}

#[derive(Default)]
struct PendingOpen(std::sync::Mutex<Vec<String>>);

#[derive(serde::Serialize, Clone)]
struct OpenedFile {
    name: String,
    b64: String,
}

fn b64(bytes: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((bytes.len() + 2) / 3 * 4);
    for c in bytes.chunks(3) {
        let b = [c[0], *c.get(1).unwrap_or(&0), *c.get(2).unwrap_or(&0)];
        let n = ((b[0] as u32) << 16) | ((b[1] as u32) << 8) | b[2] as u32;
        out.push(T[(n >> 18 & 63) as usize] as char);
        out.push(T[(n >> 12 & 63) as usize] as char);
        out.push(if c.len() > 1 { T[(n >> 6 & 63) as usize] as char } else { '=' });
        out.push(if c.len() > 2 { T[(n & 63) as usize] as char } else { '=' });
    }
    out
}


const CLI_VERBS: [&str; 54] = [
    "activate", "backup", "brief", "call", "conventions", "decide", "decide-paths", "delete", "diagnose",
    "doc", "domain-backfill", "domains", "edge", "edges", "eval", "events", "export", "gate",
    "graph", "graph-md", "host", "import", "ingest", "learner", "mcp", "merge", "migrate-dim", "node",
    "onboard", "operation", "path", "pin", "plan", "policy", "procedure", "recall", "refs", "role",
    "run", "runs", "search",
    "serve", "share", "shim", "storage", "tag", "ties", "topic", "touch", "whoami", "--help", "-h",
    "--version", "-V",
];

fn cli_forward<I: IntoIterator<Item = String>>(args: I) -> Option<Vec<String>> {
    let all: Vec<String> = args.into_iter().collect();
    let mut index = 1;
    let mut global_option = false;
    while index < all.len() {
        let token = all[index].as_str();
        match token {
            "--format" | "--target" | "--space" => { index += 2; global_option = true; },
            "--json" | "--debug" => { index += 1; global_option = true; },
            _ if token.starts_with("--format=") || token.starts_with("--target=")
                || token.starts_with("--space=") => { index += 1; global_option = true; },
            _ => break,
        }
    }
    if index >= all.len() {
        return global_option.then(|| all[1..].to_vec());
    }
    if !CLI_VERBS.contains(&all[index].as_str()) {
        return None;
    }
    Some(all[1..].to_vec())
}

fn sidecar_binary() -> Option<std::path::PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?.to_path_buf();
    let exe_name = exe.file_name().and_then(|s| s.to_str()).unwrap_or("").to_string();
    for name in ["vinc", "vinc-sidecar"] {
        let exact = dir.join(if cfg!(windows) {
            format!("{name}.exe")
        } else {
            name.to_string()
        });
        if exact.is_file() && exact != exe {
            return Some(exact);
        }
    }
    let usable = |n: &str| {
        n != exe_name
            && !n.starts_with("vinc-app")
            && (n.starts_with("vinc-sidecar") || n.starts_with("vinc-"))
    };
    std::fs::read_dir(&dir)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .find(|p| {
            p.is_file()
                && p.file_name()
                    .and_then(|s| s.to_str())
                    .map_or(false, usable)
        })
}

fn run_cli(fwd: Vec<String>) -> ! {
    #[cfg(windows)]
    unsafe {
        const ATTACH_PARENT_PROCESS: u32 = 0xFFFF_FFFF;
        #[link(name = "kernel32")]
        extern "system" {
            fn AttachConsole(dwProcessId: u32) -> i32;
        }
        AttachConsole(ATTACH_PARENT_PROCESS);
    }
    let Some(bin) = sidecar_binary() else {
        eprintln!("vinc: 번들 엔진(vinc)을 찾지 못했다 — 설치본이 온전한지 확인할 것.");
        std::process::exit(127);
    };
    match std::process::Command::new(&bin).args(&fwd).status() {
        Ok(st) => std::process::exit(st.code().unwrap_or(1)),
        Err(e) => {
            eprintln!("vinc: 엔진을 실행하지 못했다 ({}): {e}", bin.display());
            std::process::exit(126);
        }
    }
}

fn openable_from_args<I: IntoIterator<Item = String>>(args: I) -> Vec<String> {
    args.into_iter()
        .skip(1)
        .filter(|a| !a.starts_with('-'))
        .filter(|a| {
            let low = a.to_lowercase();
            (low.ends_with(".vincpack") || low.ends_with(".json"))
                && std::path::Path::new(a).is_file()
        })
        .collect()
}

#[tauri::command]
fn secret_get(name: String) -> Result<Option<String>, String> {
    if !secret::is_webview_readable(&name) {
        return Err("secret name is not allowed".to_string());
    }
    secret::get(&name)
}

#[tauri::command]
fn secret_set(name: String, value: String) -> Result<(), String> {
    if !secret::is_webview_writable(&name) {
        return Err("secret name is not allowed".to_string());
    }
    secret::set(&name, &value)
}

#[tauri::command]
fn secret_delete(name: String) -> Result<(), String> {
    if !secret::is_webview_writable(&name) {
        return Err("secret name is not allowed".to_string());
    }
    secret::delete(&name)
}

#[tauri::command]
fn secret_available() -> bool {
    secret::available()
}

#[tauri::command]
fn take_pending_files(state: tauri::State<'_, PendingOpen>) -> Vec<OpenedFile> {
    let paths: Vec<String> = state.0.lock().map(|mut v| std::mem::take(&mut *v)).unwrap_or_default();
    paths
        .iter()
        .filter_map(|p| match std::fs::read(p) {
            Ok(bytes) => {
                log::info!(target: "open", "file association: {p} ({} bytes)", bytes.len());
                Some(OpenedFile {
                    name: std::path::Path::new(p)
                        .file_name()
                        .map(|s| s.to_string_lossy().into_owned())
                        .unwrap_or_else(|| p.clone()),
                    b64: b64(&bytes),
                })
            }
            Err(e) => {
                log::warn!(target: "open", "file association: {p} read failed: {e}");
                None
            }
        })
        .collect()
}

fn b64url_nopad(bytes: &[u8]) -> String {
    const T: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::with_capacity((bytes.len() * 4).div_ceil(3));
    for chunk in bytes.chunks(3) {
        let b0 = chunk[0] as usize;
        let b1 = *chunk.get(1).unwrap_or(&0) as usize;
        let b2 = *chunk.get(2).unwrap_or(&0) as usize;
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[(n >> 18) & 63] as char);
        out.push(T[(n >> 12) & 63] as char);
        if chunk.len() > 1 {
            out.push(T[(n >> 6) & 63] as char);
        }
        if chunk.len() > 2 {
            out.push(T[n & 63] as char);
        }
    }
    out
}

fn session_token() -> String {
    let mut buf = [0u8; 32];
    getrandom::getrandom(&mut buf).expect("OS CSPRNG unavailable");
    b64url_nopad(&buf)
}

fn pick_free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(SIDECAR_PORT)
}

fn session_path(app: &tauri::AppHandle) -> Option<std::path::PathBuf> {
    app.path().home_dir().ok().map(|h| h.join(".vinc").join("session.json"))
}

fn write_session(app: &tauri::AppHandle, port: u16, token: &str) {
    let Some(path) = session_path(app) else {
        log::warn!(target: "session", "home directory unavailable; session.json not written (MCP bridge cannot attach)");
        return;
    };
    let body = serde_json::json!({
        "port": port, "token": token, "pid": std::process::id(), "v": "0.1.9"
    });
    let wrote = session_file::write_private(&path, body.to_string().as_bytes());
    match wrote {
        Ok(()) => log::info!(target: "session", "session.json written {}", path.display()),
        Err(e) => log::warn!(
            target: "session",
            "session.json write failed: {e} ({}) - MCP bridge cannot attach",
            path.display(),
        ),
    }
}

#[cfg(windows)]
fn kill_sidecar_tree(pid: u32) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let _ = std::process::Command::new("taskkill")
        .args(["/F", "/T", "/PID", &pid.to_string()])
        .creation_flags(CREATE_NO_WINDOW)
        .output();
}

fn spawn_sidecar(app: &tauri::AppHandle, port: u16, token: &str) -> Result<u32, String> {
    let parent_pid = std::process::id().to_string();
    let port_arg = port.to_string();
    let sidecar = app
        .shell()
        .sidecar("vinc")
        .map_err(|e| e.to_string())?
        .args([
            "--target",
            "local",
            "serve",
            "--port",
            &port_arg,
            "--parent-pid",
            &parent_pid,
        ])
        .env("VINC_SIDECAR_TOKEN", token)
        .env("VINC_LEX_BACKFILL", "background");
    let sidecar = match app.path().home_dir().ok().and_then(|h| storage_secret::database_secret(&h)) {
        Some(secret) => sidecar.env(storage_secret::SECRET_ENV, secret),
        None => sidecar,
    };
    let (mut events, child) = sidecar.spawn().map_err(|e| {
        log::error!(target: "sidecar", "spawn failed: {e}");
        e.to_string()
    })?;
    let pid = child.pid();
    log::info!(
        target: "sidecar",
        "spawned v{} pid={} port={} parent={}",
        app.package_info().version, pid, port, parent_pid,
    );
    *app.state::<Sidecar>().0.lock().unwrap() = Some(child);
    write_session(app, port, token);
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(ev) = events.recv().await {
            let (level, line) = match ev {
                CommandEvent::Stderr(b) => {
                    let s = String::from_utf8_lossy(&b).trim().to_string();
                    if s.is_empty() { continue; }
                    (sidecar_log::output_level(&s), format!("stderr: {}", s.chars().take(200).collect::<String>()))
                }
                CommandEvent::Stdout(b) => {
                    let s = String::from_utf8_lossy(&b).trim().to_string();
                    if s.is_empty() { continue; }
                    (sidecar_log::output_level(&s), format!("stdout: {}", s.chars().take(200).collect::<String>()))
                }
                CommandEvent::Error(e) => (log::Level::Error, format!("spawn error: {e}")),
                CommandEvent::Terminated(p) => {
                    handle.state::<SidecarExited>().0.lock().unwrap().insert(pid);
                    (sidecar_log::exit_level(p.code, p.signal), format!("terminated: code={:?} signal={:?}", p.code, p.signal))
                }
                _ => continue,
            };
            handle.state::<SidecarLog>().push(level, line);
        }
        handle.state::<SidecarExited>().0.lock().unwrap().insert(pid);
    });
    Ok(pid)
}

fn request_shutdown(port: u16, token: &str) -> bool {
    use std::io::{Read, Write};
    use std::time::Duration;
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut s) = std::net::TcpStream::connect_timeout(&addr, Duration::from_secs(2)) else {
        return false;
    };
    let _ = s.set_read_timeout(Some(Duration::from_secs(5)));
    let req = format!(
        "POST /shutdown HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\n\
         Content-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}"
    );
    if s.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut buf = [0u8; 64];
    match s.read(&mut buf) {
        Ok(n) if n > 0 => status_is_accepted(&String::from_utf8_lossy(&buf[..n])),
        _ => false,
    }
}

fn status_is_accepted(head: &str) -> bool {
    head.lines()
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .map(|code| code == "202")
        .unwrap_or(false)
}

fn wait_exit(app: &tauri::AppHandle, pid: u32, ms: u64) -> bool {
    let deadline = std::time::Instant::now() + std::time::Duration::from_millis(ms);
    loop {
        if app.state::<SidecarExited>().0.lock().unwrap().contains(&pid) {
            return true;
        }
        if std::time::Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
}

#[tauri::command]
async fn sidecar_restart(app: tauri::AppHandle) -> Result<u32, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let (port, token) = {
            let c = app.state::<Conn>();
            (c.port, c.token.clone())
        };
        let old = app.state::<Sidecar>().0.lock().unwrap().take();
        if let Some(child) = old {
            let pid = child.pid();
            let asked = request_shutdown(port, &token);
            log::info!(target: "sidecar", "restart: pid={pid} shutdown requested={asked}");
            if !(asked && wait_exit(&app, pid, 20_000)) {
                log::warn!(target: "sidecar", "restart: pid={pid} did not stop, killing");
                #[cfg(windows)]
                kill_sidecar_tree(pid);
                let _ = child.kill();
                if !wait_exit(&app, pid, 5_000) {
                    return Err(format!("the previous sidecar (pid {pid}) did not exit"));
                }
            }
        }
        app.state::<SidecarLog>().0.lock().unwrap().clear();
        spawn_sidecar(&app, port, &token)
    })
    .await
    .map_err(|e| e.to_string())?
}

fn main() {
    if let Some(fwd) = cli_forward(std::env::args()) {
        run_cli(fwd);
    }
    let token = session_token();
    let port = pick_free_port();
    let mut builder = tauri::Builder::default();
    #[cfg(desktop)]
    {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, args, _cwd| {
            let files = openable_from_args(args);
            if !files.is_empty() {
                if let Some(st) = app.try_state::<PendingOpen>() {
                    if let Ok(mut q) = st.0.lock() {
                        q.extend(files);
                    }
                }
                let _ = app.emit("vinc://open-files", ());
            }
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.unminimize();
                let _ = win.set_focus();
            }
        }));
    }
    builder = builder.plugin(
        tauri_plugin_log::Builder::new()
            .targets([
                tauri_plugin_log::Target::new(tauri_plugin_log::TargetKind::Stdout),
                tauri_plugin_log::Target::new(tauri_plugin_log::TargetKind::LogDir {
                    file_name: Some("vinc".into()),
                }),
            ])
            .level(log::LevelFilter::Info)
            .format(|out, message, record| {
                let now = tauri_plugin_log::TimezoneStrategy::UseUtc.get_now();
                out.finish(format_args!(
                    "[{}T{:02}:{:02}:{:02}Z][{}][{}] {}",
                    now.date(), now.hour(), now.minute(), now.second(),
                    record.target(), record.level(), message,
                ));
            })
            .max_file_size(2 * 1024 * 1024)
            .rotation_strategy(tauri_plugin_log::RotationStrategy::KeepOne)
            .build(),
    );
    let app = builder
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .manage(Sidecar(std::sync::Mutex::new(None)))
        .manage(SidecarExited(std::sync::Mutex::new(std::collections::HashSet::new())))
        .manage(SidecarLog(std::sync::Mutex::new(Vec::new())))
        .manage(PickedDirs(std::sync::Mutex::new(Vec::new())))
        .manage(Conn {
            port,
            token: token.clone(),
        })
        .manage(PendingOpen(std::sync::Mutex::new(openable_from_args(
            std::env::args().collect::<Vec<_>>(),
        ))))
        .invoke_handler(tauri::generate_handler![
            sidecar_conn, sidecar_status, sidecar_alive, sidecar_restart, mcp_install, mcp_uninstall,
            host_pick_folder, hosts_list, host_off, roles_sync,
            take_pending_files,
            pack_file::save_pack_file,
            cli_link_status, cli_link_install, cli_link_remove,
            secret_get, secret_set, secret_delete, secret_available])
        .setup(move |app| {
            spawn_sidecar(app.handle(), port, &token)?;
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.eval("localStorage.removeItem('vinc.sidecar.token')");
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Vinc");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            log::info!(target: "shell", "exit - removing session file and stopping sidecar");
            if let Some(path) = session_path(app) {
                let _ = std::fs::remove_file(path);
            }
            if let Some(child) = app.state::<Sidecar>().0.lock().unwrap().take() {
                let pid = child.pid();
                let (port, token) = {
                    let c = app.state::<Conn>();
                    (c.port, c.token.clone())
                };
                if !(request_shutdown(port, &token) && wait_exit(app, pid, 5_000)) {
                    #[cfg(windows)]
                    kill_sidecar_tree(pid);
                    let _ = child.kill();
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn argv_에서_열_수_있는_파일만_고른다() {
        let dir = std::env::temp_dir().join("vinc-argv-test");
        let _ = std::fs::create_dir_all(&dir);
        let pack = dir.join("shared.vincpack");
        let json = dir.join("backup.json");
        let other = dir.join("notes.md");
        for p in [&pack, &json, &other] {
            std::fs::write(p, b"x").unwrap();
        }
        let missing = dir.join("gone.vincpack");
        let _ = std::fs::remove_file(&missing);

        let argv = vec![
            "vinc.exe".to_string(),
            "--port".to_string(),
            "8787".to_string(),
            pack.to_string_lossy().into_owned(),
            json.to_string_lossy().into_owned(),
            other.to_string_lossy().into_owned(),
            missing.to_string_lossy().into_owned(),
        ];
        let got = openable_from_args(argv);
        assert_eq!(got.len(), 2, "고른 것: {got:?}");
        assert!(got[0].ends_with("shared.vincpack"));
        assert!(got[1].ends_with("backup.json"));
    }

    #[test]
    fn argv_가_실행파일뿐이면_아무것도_안_연다() {
        assert!(openable_from_args(vec!["vinc.exe".to_string()]).is_empty());
    }

    #[test]
    fn cli_동사는_사이드카로_넘어간다() {
        let argv = vec![
            "/usr/bin/vinc".to_string(),
            "mcp".to_string(),
            "install".to_string(),
            "--client".to_string(),
            "desktop".to_string(),
        ];
        let fwd = cli_forward(argv).expect("동사면 넘겨야 한다");
        assert_eq!(fwd, vec!["mcp", "install", "--client", "desktop"]);
    }

    #[test]
    fn 창을_열어야_하는_argv_는_넘기지_않는다() {
        let cases: Vec<Vec<String>> = vec![
            vec!["/usr/bin/vinc".into()],
            vec!["/usr/bin/vinc".into(), "/home/u/shared.vincpack".into()],
            vec!["/usr/bin/vinc".into(), "-psn_0_12345".into()],
            vec!["/usr/bin/vinc".into(), "instal".into()],
            vec!["/usr/bin/vinc".into(), "--port".into(), "8787".into()],
        ];
        for argv in cases {
            assert!(cli_forward(argv.clone()).is_none(), "창을 열어야 한다: {argv:?}");
        }
    }

    #[test]
    fn 동사_뒤_인자는_변형없이_전달된다() {
        let argv = vec![
            "vinc".to_string(),
            "search".to_string(),
            "--query".to_string(),
            "vector search".to_string(),
            "--limit".to_string(),
            "5".to_string(),
        ];
        let fwd = cli_forward(argv).unwrap();
        assert_eq!(fwd, vec!["search", "--query", "vector search", "--limit", "5"]);
    }

    #[test]
    fn help_는_cli_로_간다() {
        assert!(cli_forward(vec!["vinc".to_string(), "--help".to_string()]).is_some());
        assert!(cli_forward(vec!["vinc".to_string(), "-h".to_string()]).is_some());
    }

    #[test]
    fn version_별칭은_설정과_무관하게_cli_로_간다() {
        for alias in ["--version", "-V"] {
            for prefix in [
                vec![],
                vec!["--target", "invalid", "--space", "missing"],
                vec!["--target=account", "--format=json", "--debug"],
            ] {
                let mut argv = vec!["vinc-app"];
                argv.extend(prefix);
                argv.push(alias);
                let args = argv.iter().map(|s| s.to_string()).collect::<Vec<_>>();
                assert_eq!(cli_forward(args.clone()), Some(args[1..].to_vec()), "{argv:?}");
            }
            let args = ["vinc-app", alias, "--target", "invalid"]
                .into_iter().map(str::to_string).collect::<Vec<_>>();
            assert_eq!(cli_forward(args.clone()), Some(args[1..].to_vec()));
        }
    }

    #[test]
    fn 전역_출력_옵션_뒤_동사도_cli_로_간다() {
        let args = vec!["vinc", "--format", "json", "doc", "ls"]
            .into_iter().map(str::to_string).collect::<Vec<_>>();
        assert_eq!(cli_forward(args), Some(vec!["--format", "json", "doc", "ls"]
            .into_iter().map(str::to_string).collect()));
        let missing = vec!["vinc", "--format", "json"]
            .into_iter().map(str::to_string).collect::<Vec<_>>();
        assert_eq!(cli_forward(missing), Some(vec!["--format", "json"]
            .into_iter().map(str::to_string).collect()));
    }

    #[test]
    fn 대상_스페이스_옵션_뒤_동사도_cli_로_간다() {
        for argv in [
            vec!["vinc", "--target", "account", "search", "--query", "x"],
            vec!["vinc", "--space", "personal", "domains"],
            vec!["vinc", "--target=local", "--format=json", "doc", "ls"],
        ] {
            let args = argv.iter().map(|s| s.to_string()).collect::<Vec<_>>();
            assert_eq!(cli_forward(args.clone()), Some(args[1..].to_vec()), "{argv:?}");
        }
    }

    #[test]
    fn 동사_목록은_사이드카_cli_와_짝이다() {
        for v in ["mcp", "serve", "search", "doc", "import", "share", "graph-md", "onboard",
                  "brief", "migrate-dim", "whoami", "conventions", "node", "path", "ties",
                  "diagnose", "ingest", "delete", "edge", "merge", "call", "export", "refs",
                  "edges", "operation", "role", "procedure", "policy", "gate", "shim", "events",
                  "run", "eval", "storage", "--help", "-h", "--version", "-V"] {
            assert!(CLI_VERBS.contains(&v), "{v} 가 목록에 없다");
        }
        assert!(!CLI_VERBS.contains(&"install"), "install 은 mcp 의 하위라 최상위가 아니다");
    }

    #[test]
    fn 재기동은_202_만_정상_종료로_본다() {
        assert!(status_is_accepted("HTTP/1.0 202 Accepted\r\nServer: x\r\n"));
        assert!(!status_is_accepted("HTTP/1.0 401 Unauthorized\r\n"));
        assert!(!status_is_accepted("HTTP/1.0 409 Conflict\r\n"));
        assert!(!status_is_accepted(""));
    }

    #[test]
    fn base64_가_패딩_경계에서_정확하다() {
        assert_eq!(b64(b""), "");
        assert_eq!(b64(b"f"), "Zg==");
        assert_eq!(b64(b"fo"), "Zm8=");
        assert_eq!(b64(b"foo"), "Zm9v");
        assert_eq!(b64(b"foob"), "Zm9vYg==");
        assert_eq!(b64(b"fooba"), "Zm9vYmE=");
        assert_eq!(b64(b"foobar"), "Zm9vYmFy");
        assert_eq!(b64(&[0x50, 0x4b, 0x03, 0x04]), "UEsDBA==");
    }

    #[test]
    fn session_token_uses_csprng_url_safe_32_bytes() {
        let a = session_token();
        let b = session_token();
        assert_eq!(a.len(), 43);
        assert_eq!(b.len(), 43);
        assert_ne!(a, b);
        assert!(a.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_'));
        assert!(b.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_'));
    }

    #[test]
    fn keyring_commands_enforce_allowlist_and_hide_database_secret() {
        assert!(secret::is_webview_readable("vinc.sync.key"));
        assert!(secret::is_webview_readable("vinc.mcp.key"));
        assert!(secret::is_webview_readable("vinc.team.key.user:abc.team1"));
        assert!(!secret::is_webview_readable("vinc-database:graph.example.com/vinc"));
        assert!(!secret::is_webview_readable("vinc.team.key."));
        assert!(!secret::is_webview_readable("vinc.team.key.has space"));
        assert!(!secret::is_webview_readable("arbitrary"));
        assert!(!secret::is_webview_readable("__vinc_probe__"));

        assert!(secret::is_webview_writable("vinc-database:graph.example.com/vinc"));
        assert!(!secret::is_webview_writable("vinc-database:"));
        assert!(!secret::is_webview_writable("vinc-database:has space"));
        assert!(!secret::is_webview_writable("arbitrary"));

        assert!(secret_get("vinc-database:graph.example.com/vinc".to_string()).is_err());
        assert!(secret_get("arbitrary".to_string()).is_err());
        assert!(secret_set("arbitrary".to_string(), "x".to_string()).is_err());
        assert!(secret_delete("arbitrary".to_string()).is_err());
    }
}
