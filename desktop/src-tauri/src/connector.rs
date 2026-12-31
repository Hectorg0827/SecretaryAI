//! Launching the bundled QuickBooks Desktop connector.
//!
//! QuickBooks Desktop has no cloud API: a local agent has to run on the same
//! Windows machine as the company file and bridge it to the cloud. That agent
//! is `connector/` in this repository, packaged into a single executable by
//! `connector/connector.spec` and bundled into the Windows installer as a Tauri
//! resource (see `.github/workflows/release-desktop.yml`).
//!
//! Before this module existed the connector shipped to nobody: it was a Python
//! package in the repository, and the release notes told customers it was
//! "included in the installer" when nothing bundled it. This is what makes that
//! claim true.
//!
//! The connector is only bundled for Windows, because QuickBooks Desktop only
//! runs there. On macOS and Linux every function here reports `bundled: false`
//! and explains why rather than failing opaquely.

use std::path::PathBuf;
use std::process::Child;
use std::sync::{Mutex, OnceLock};

use serde::Serialize;
use tauri::{AppHandle, Manager};

/// Path of the connector inside the bundle, relative to the resource directory.
#[cfg(target_os = "windows")]
const CONNECTOR_RESOURCE: &str = "resources/SecretaryAIConnector.exe";
#[cfg(not(target_os = "windows"))]
const CONNECTOR_RESOURCE: &str = "resources/SecretaryAIConnector";

/// The child process, when we started one. Tauri commands can run concurrently,
/// so this is behind a mutex.
fn child_slot() -> &'static Mutex<Option<Child>> {
    static SLOT: OnceLock<Mutex<Option<Child>>> = OnceLock::new();
    SLOT.get_or_init(|| Mutex::new(None))
}

#[derive(Serialize)]
pub struct ConnectorStatus {
    /// Whether a connector executable is present in this build.
    pub bundled: bool,
    /// Whether this app started it and the process is still alive.
    pub running: bool,
    /// Whether the connector has already registered with the cloud.
    pub registered: bool,
    /// Where the connector writes its log, for support.
    pub log_path: Option<String>,
    /// Human-readable explanation when `bundled` is false.
    pub detail: Option<String>,
}

/// Per-user data directory the connector uses for its state and log file.
/// Mirrors `default_state_dir()` in `connector/config.py` exactly, including
/// the `SECRETARY_STATE_DIR` override (which the helper inherits from us).
fn connector_data_dir() -> Option<PathBuf> {
    resolve_state_dir(|k| std::env::var(k).ok(), dirs_next::home_dir())
}

/// Pure version of the helper's state-directory rule, for tests.
fn resolve_state_dir(
    env: impl Fn(&str) -> Option<String>,
    home: Option<PathBuf>,
) -> Option<PathBuf> {
    let set = |k: &str| env(k).filter(|v| !v.is_empty());
    if let Some(over) = set("SECRETARY_STATE_DIR") {
        // Python: Path(override).expanduser()
        if over == "~" {
            return home;
        }
        if let Some(rest) = over.strip_prefix("~/").or_else(|| over.strip_prefix("~\\")) {
            return home.map(|h| h.join(rest));
        }
        return Some(PathBuf::from(over));
    }
    let base = if cfg!(target_os = "windows") {
        set("APPDATA")
            .or_else(|| set("LOCALAPPDATA"))
            .map(PathBuf::from)
            .or_else(|| home.map(|h| h.join("AppData").join("Roaming")))?
    } else if cfg!(target_os = "macos") {
        home?.join("Library").join("Application Support")
    } else {
        set("XDG_DATA_HOME")
            .map(PathBuf::from)
            .or_else(|| home.map(|h| h.join(".local").join("share")))?
    };
    Some(base.join("SecretaryAI"))
}

/// Whether a helper state file holds a usable connector token. Mirrors
/// `ConnectorConfig._load_state()` + `is_registered`: a missing, unreadable or
/// invalid file, or a missing/empty token, means "not registered".
pub(crate) fn state_file_has_token(path: &std::path::Path) -> bool {
    let Ok(text) = std::fs::read_to_string(path) else {
        return false;
    };
    let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) else {
        return false;
    };
    value
        .get("connector_token")
        .and_then(|t| t.as_str())
        .map(|t| !t.is_empty())
        .unwrap_or(false)
}

fn connector_path(app: &AppHandle) -> Option<PathBuf> {
    let p = app
        .path()
        .resolve(CONNECTOR_RESOURCE, tauri::path::BaseDirectory::Resource)
        .ok()?;
    if p.is_file() {
        Some(p)
    } else {
        None
    }
}

#[tauri::command]
pub fn connector_status(app: AppHandle) -> ConnectorStatus {
    let data_dir = connector_data_dir();
    let registered = data_dir
        .as_ref()
        .map(|d| state_file_has_token(&d.join("connector_state.json")))
        .unwrap_or(false);
    let log_path = data_dir
        .as_ref()
        .map(|d| d.join("connector.log").to_string_lossy().into_owned());

    // `try_wait` reaps the child and tells us whether it is still running.
    let running = {
        let mut slot = child_slot().lock().expect("connector mutex poisoned");
        match slot.as_mut() {
            Some(child) => match child.try_wait() {
                Ok(Some(_status)) => {
                    *slot = None; // exited
                    false
                }
                Ok(None) => true,
                Err(_) => false,
            },
            None => false,
        }
    };

    let bundled = connector_path(&app).is_some();
    let detail = if bundled {
        None
    } else if cfg!(target_os = "windows") {
        Some(
            "The QuickBooks Desktop connector is missing from this installation. \
             Reinstall SecretaryAI, or contact support."
                .to_string(),
        )
    } else {
        Some(
            "QuickBooks Desktop runs only on Windows, so the connector is not \
             included in this build. Use QuickBooks Online here instead."
                .to_string(),
        )
    };

    ConnectorStatus {
        bundled,
        running,
        registered,
        log_path,
        detail,
    }
}

/// Start the connector (manual setup with an install secret).
///
/// The server address is NOT taken from the caller: it comes from this build,
/// exactly as for `launch_qb_helper`, so web content cannot point the helper
/// (and the company's QuickBooks data) at another server. `install_secret` is
/// only needed for the very first registration; afterwards the connector
/// authenticates with the token it persisted, so the caller may pass "".
#[tauri::command]
pub fn start_connector(
    app: AppHandle,
    company_id: String,
    install_secret: String,
) -> Result<(), String> {
    validate_company_id(&company_id)?;
    if install_secret.len() > 200 || install_secret.chars().any(|c| c.is_control()) {
        return Err("The install secret is not valid.".to_string());
    }
    let cloud_url = helper_cloud_url()?;

    let mut slot = child_slot().lock().map_err(|e| e.to_string())?;

    // Already running? Don't start a second one: two connectors polling the
    // same company would execute every task twice.
    if let Some(child) = slot.as_mut() {
        match child.try_wait() {
            Ok(None) => return Ok(()),
            _ => *slot = None,
        }
    }

    let exe = connector_path(&app).ok_or_else(|| {
        if cfg!(target_os = "windows") {
            "The connector executable is missing from this installation.".to_string()
        } else {
            "QuickBooks Desktop is Windows-only; no connector is bundled in this build.".to_string()
        }
    })?;

    // First registration needs the install secret plus the signed-in user's
    // token (POST /register checks both). Already registered: pass neither.
    let user_token;
    let first_registration = if !install_secret.is_empty() && !helper_is_registered() {
        user_token = vault_user_token()?;
        Some((install_secret.as_str(), user_token.as_str()))
    } else {
        None
    };
    let envs = manual_launch_envs(&cloud_url, &company_id, first_registration);
    let child = spawn_helper(&exe, &envs)?;

    log::info!(
        "connector started: {} (first registration: {})",
        exe.display(),
        first_registration.is_some()
    );
    *slot = Some(child);
    Ok(())
}

// ── "Connect QuickBooks Desktop" button ───────────────────────────────────────
//
// `launch_qb_helper` is the narrow command behind the dashboard button. Unlike
// `start_connector` it does not let the webview choose where the helper talks
// to: the backend address comes from this build (never from web content), and
// the only values the webview may pass are the company id from the signed-in
// session and the Conductor end-user id the setup endpoint returned. Both are
// checked against strict formats before anything is launched. It launches only
// the one bundled helper executable, with no command-line arguments.

/// What happened when the button asked for the helper.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum HelperLaunch {
    /// The helper was started now.
    Started,
    /// This app had already started it and it is still running.
    AlreadyRunning,
    /// The helper executable is not in this installation.
    NotInstalled,
    /// This is not Windows, where QuickBooks Desktop runs.
    UnsupportedOs,
}

/// A company id must be a canonical UUID (8-4-4-4-12 hex digits).
pub(crate) fn validate_company_id(value: &str) -> Result<(), String> {
    let groups: Vec<&str> = value.split('-').collect();
    let lengths = [8, 4, 4, 4, 12];
    let ok = groups.len() == lengths.len()
        && groups
            .iter()
            .zip(lengths)
            .all(|(g, n)| g.len() == n && g.chars().all(|c| c.is_ascii_hexdigit()));
    if ok {
        Ok(())
    } else {
        Err("The company id is not valid.".to_string())
    }
}

/// A Conductor end-user id (e.g. `end_usr_1a2b3c`): 1–128 letters, digits,
/// `_` or `-`. Nothing that could be read as a path, option or shell syntax.
pub(crate) fn validate_end_user_id(value: &str) -> Result<(), String> {
    let ok = !value.is_empty()
        && value.len() <= 128
        && value
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
    if ok {
        Ok(())
    } else {
        Err("The QuickBooks setup id is not valid.".to_string())
    }
}

/// The backend address must be `https://host[:port]` with no user info, path,
/// query or fragment. `allow_local` (debug builds only) also permits
/// `http://localhost` and `http://127.0.0.1`. Returns the address without a
/// trailing slash.
pub(crate) fn validate_cloud_url(raw: &str, allow_local: bool) -> Result<String, String> {
    let bad = || Err("The Lion BI server address in this build is not valid.".to_string());
    let url = raw.trim().trim_end_matches('/');
    let (rest, is_https) = if let Some(r) = url.strip_prefix("https://") {
        (r, true)
    } else if let Some(r) = url.strip_prefix("http://") {
        (r, false)
    } else {
        return bad();
    };
    if rest.is_empty()
        || !rest
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-' || c == ':')
    {
        return bad();
    }
    let host = rest.split(':').next().unwrap_or("");
    if host.is_empty() || rest.matches(':').count() > 1 {
        return bad();
    }
    if let Some(port) = rest.split(':').nth(1) {
        if port.is_empty() || port.parse::<u16>().is_err() {
            return bad();
        }
    }
    if !is_https && !(allow_local && (host == "localhost" || host == "127.0.0.1")) {
        return bad();
    }
    Ok(url.to_string())
}

/// The backend address for this build: baked in at build time (`VITE_API_URL`,
/// the same value the UI uses), else `SECRETARY_API_URL`, else localhost in a
/// debug build.
pub(crate) fn helper_cloud_url() -> Result<String, String> {
    let raw = option_env!("VITE_API_URL")
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .or_else(|| std::env::var("SECRETARY_API_URL").ok())
        .or_else(|| cfg!(debug_assertions).then(|| "http://localhost:8000".to_string()))
        .ok_or_else(|| "This build has no Lion BI server address.".to_string())?;
    validate_cloud_url(&raw, cfg!(debug_assertions))
}

/// A registration code from the server: `lbrc_` + 43 URL-safe characters.
/// Checked before it is put in the helper's environment.
pub(crate) fn validate_registration_code(value: &str) -> Result<(), String> {
    let ok = value.len() == 48
        && value.starts_with("lbrc_")
        && value[5..]
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
    if ok {
        Ok(())
    } else {
        Err("The server sent an unexpected QuickBooks registration code.".to_string())
    }
}

/// Plain-words message for a refused registration-code request.
pub(crate) fn registration_code_error(status: u16) -> String {
    match status {
        401 => "Your Lion BI session has expired. Sign out, sign in again, and try again.",
        402 => "Your Lion BI subscription is not active, so QuickBooks cannot be connected.",
        403 => "Only an owner or manager can connect QuickBooks Desktop, and the QuickBooks Desktop helper must be switched on for your company.",
        429 => "Too many QuickBooks setup attempts. Wait 15 minutes and try again.",
        _ => "Could not prepare the QuickBooks helper. Please try again.",
    }
    .to_string()
}

/// Whether the helper on this computer already holds a connector token.
fn helper_is_registered() -> bool {
    connector_data_dir()
        .map(|d| state_file_has_token(&d.join("connector_state.json")))
        .unwrap_or(false)
}

/// Ask the server for a one-time registration code with the signed-in
/// person's session from the OS credential vault. The code goes only to the
/// helper's environment: it is never returned to the webview or logged.
async fn fetch_registration_code(cloud_url: &str) -> Result<String, String> {
    let token = vault_user_token()?;
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|_| registration_code_error(0))?;
    let response = client
        .post(format!("{cloud_url}/api/connectors/registration-code"))
        .bearer_auth(token)
        .json(&serde_json::json!({}))
        .send()
        .await
        .map_err(|_| {
            "Could not reach the Lion BI server. Check the internet connection.".to_string()
        })?;
    let status = response.status();
    if !status.is_success() {
        log::warn!(
            "registration code request refused: HTTP {}",
            status.as_u16()
        );
        return Err(registration_code_error(status.as_u16()));
    }
    let body: serde_json::Value = response
        .json()
        .await
        .map_err(|_| registration_code_error(0))?;
    let code = body
        .get("registration_code")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    validate_registration_code(&code)?;
    Ok(code)
}

/// Credentials that are never inherited from this app's own environment. A
/// launch passes one of them only when it sets it explicitly.
pub(crate) const STRIPPED_CREDENTIALS: [&str; 3] = [
    "SECRETARY_REGISTRATION_CODE",
    "SECRETARY_INSTALL_SECRET",
    "SECRETARY_USER_TOKEN",
];

/// Environment for the button's launch (`launch_qb_helper`). The one-time
/// code, if any, is the only credential; no user token.
pub(crate) fn code_launch_envs<'a>(
    cloud_url: &'a str,
    company_id: &'a str,
    end_user_id: &'a str,
    code: Option<&'a str>,
) -> Vec<(&'static str, &'a str)> {
    let mut envs = vec![
        ("SECRETARY_CLOUD_URL", cloud_url),
        ("SECRETARY_COMPANY_ID", company_id),
        ("CONDUCTOR_END_USER_ID", end_user_id),
    ];
    if let Some(code) = code {
        envs.push(("SECRETARY_REGISTRATION_CODE", code));
    }
    envs
}

/// Environment for the manual launch (`start_connector`). POST /register
/// needs the install secret AND the signed-in user's token, so on a first
/// registration both are passed explicitly; once registered, neither is.
pub(crate) fn manual_launch_envs<'a>(
    cloud_url: &'a str,
    company_id: &'a str,
    first_registration: Option<(&'a str, &'a str)>,
) -> Vec<(&'static str, &'a str)> {
    let mut envs = vec![
        ("SECRETARY_CLOUD_URL", cloud_url),
        ("SECRETARY_COMPANY_ID", company_id),
    ];
    if let Some((install_secret, user_token)) = first_registration {
        envs.push(("SECRETARY_INSTALL_SECRET", install_secret));
        envs.push(("SECRETARY_USER_TOKEN", user_token));
    }
    envs
}

/// The signed-in user's session token from the OS vault (never the webview).
fn vault_user_token() -> Result<String, String> {
    crate::credentials::get_credential("secretary-auth".into(), "token".into())?
        .filter(|t| !t.is_empty())
        .ok_or_else(|| "You are not signed in to Lion BI.".to_string())
}

/// Start the bundled helper with exactly these environment variables.
fn spawn_helper(exe: &std::path::Path, envs: &[(&str, &str)]) -> Result<Child, String> {
    let mut cmd = std::process::Command::new(exe);
    // Never pass a stale code, secret or token inherited from this app's
    // environment; each launch sets the one it needs explicitly.
    for k in STRIPPED_CREDENTIALS {
        cmd.env_remove(k);
    }
    for (k, v) in envs {
        cmd.env(k, v);
    }
    // Don't flash a console window on Windows — the connector logs to a file in
    // per-user appdata, which is what support actually reads.
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.spawn()
        .map_err(|e| format!("Could not start the QuickBooks helper: {e}"))
}

/// Whether this app already has a live helper process.
fn helper_running() -> Result<bool, String> {
    let mut slot = child_slot().lock().map_err(|e| e.to_string())?;
    if let Some(child) = slot.as_mut() {
        if let Ok(None) = child.try_wait() {
            return Ok(true);
        }
        *slot = None;
    }
    Ok(false)
}

#[tauri::command]
pub async fn launch_qb_helper(
    app: AppHandle,
    company_id: String,
    end_user_id: String,
) -> Result<HelperLaunch, String> {
    // Validate first, so bad input is refused the same way on every OS.
    validate_company_id(&company_id)?;
    validate_end_user_id(&end_user_id)?;

    if !cfg!(target_os = "windows") {
        return Ok(HelperLaunch::UnsupportedOs);
    }
    let cloud_url = helper_cloud_url()?;

    if helper_running()? {
        return Ok(HelperLaunch::AlreadyRunning);
    }
    let Some(exe) = connector_path(&app) else {
        return Ok(HelperLaunch::NotInstalled);
    };

    // First run on this computer: get a one-time registration code (no mutex
    // is held across this network call).
    let code = if helper_is_registered() {
        None
    } else {
        Some(fetch_registration_code(&cloud_url).await?)
    };

    let mut slot = child_slot().lock().map_err(|e| e.to_string())?;
    if let Some(child) = slot.as_mut() {
        if let Ok(None) = child.try_wait() {
            return Ok(HelperLaunch::AlreadyRunning);
        }
    }
    let envs = code_launch_envs(&cloud_url, &company_id, &end_user_id, code.as_deref());
    let child = spawn_helper(&exe, &envs)?;
    log::info!(
        "QuickBooks helper started: {} (first registration: {})",
        exe.display(),
        code.is_some()
    );
    *slot = Some(child);
    Ok(HelperLaunch::Started)
}

#[tauri::command]
pub fn stop_connector() -> Result<(), String> {
    let mut slot = child_slot().lock().map_err(|e| e.to_string())?;
    if let Some(mut child) = slot.take() {
        child.kill().map_err(|e| e.to_string())?;
        let _ = child.wait();
        log::info!("connector stopped");
    }
    Ok(())
}

/// Last `lines` lines of the connector log, for the support/diagnostics screen.
#[tauri::command]
pub fn connector_log_tail(lines: usize) -> Result<String, String> {
    let path = connector_data_dir()
        .map(|d| d.join("connector.log"))
        .ok_or_else(|| "Could not determine the application data directory".to_string())?;
    if !path.is_file() {
        return Ok(String::new());
    }
    let text = std::fs::read_to_string(&path).map_err(|e| e.to_string())?;
    let n = lines.clamp(1, 2000);
    let kept: Vec<&str> = text.lines().rev().take(n).collect();
    Ok(kept.into_iter().rev().collect::<Vec<_>>().join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn data_dir_is_resolvable_and_namespaced() {
        let d = connector_data_dir().expect("a data directory should resolve");
        assert!(
            d.ends_with("SecretaryAI"),
            "connector state must live under a SecretaryAI directory, got {}",
            d.display()
        );
    }

    #[test]
    fn log_tail_is_empty_when_no_log_exists_rather_than_erroring() {
        // A fresh install has no log yet; the diagnostics screen must not error.
        let out = connector_log_tail(50);
        assert!(out.is_ok(), "expected Ok, got {out:?}");
    }

    #[test]
    fn company_id_must_be_a_uuid() {
        assert!(validate_company_id("0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5e").is_ok());
        assert!(validate_company_id("0B7C1F2E-3D4A-4B5C-8D9E-0F1A2B3C4D5E").is_ok());
        for bad in [
            "",
            "company-1",
            "0b7c1f2e3d4a4b5c8d9e0f1a2b3c4d5e",
            "0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5",
            "0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5ez",
            "0b7c1f2g-3d4a-4b5c-8d9e-0f1a2b3c4d5e",
            "0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5e;calc.exe",
            " 0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5e",
        ] {
            assert!(validate_company_id(bad).is_err(), "accepted {bad:?}");
        }
    }

    #[test]
    fn end_user_id_allows_only_a_plain_token() {
        assert!(validate_end_user_id("end_usr_1a2B3c").is_ok());
        assert!(validate_end_user_id("abc-123").is_ok());
        assert!(validate_end_user_id(&"a".repeat(128)).is_ok());
        for bad in [
            String::new(),
            "a".repeat(129),
            "end_usr 1".to_string(),
            "a/b".to_string(),
            "..\\..\\evil".to_string(),
            "a&calc".to_string(),
            "a|b".to_string(),
            "a\nb".to_string(),
            "a\"b".to_string(),
            "ñ".to_string(),
        ] {
            assert!(validate_end_user_id(&bad).is_err(), "accepted {bad:?}");
        }
    }

    #[test]
    fn cloud_url_must_be_plain_https() {
        assert_eq!(
            validate_cloud_url("https://api.example.com/", false).unwrap(),
            "https://api.example.com"
        );
        assert!(validate_cloud_url("https://api.example.com:8443", false).is_ok());
        for bad in [
            "",
            "api.example.com",
            "http://api.example.com",
            "http://localhost:8000",
            "https://user:pw@api.example.com",
            "https://api.example.com/path",
            "https://api.example.com?x=1",
            "https://api.example.com#frag",
            "https://",
            "https://:443",
            "https://api.example.com:99999",
            "https://api.example.com:",
            "file:///C:/evil.exe",
            "javascript:alert(1)",
        ] {
            assert!(validate_cloud_url(bad, false).is_err(), "accepted {bad:?}");
        }
    }

    #[test]
    fn local_http_is_only_allowed_when_asked_for() {
        assert!(validate_cloud_url("http://localhost:8000", true).is_ok());
        assert!(validate_cloud_url("http://127.0.0.1:8000", true).is_ok());
        assert!(validate_cloud_url("http://evil.example.com", true).is_err());
        assert!(validate_cloud_url("http://localhost.evil.com", true).is_err());
    }

    #[test]
    fn helper_launch_outcomes_serialize_as_snake_case() {
        assert_eq!(
            serde_json::to_string(&HelperLaunch::AlreadyRunning).unwrap(),
            "\"already_running\""
        );
        assert_eq!(
            serde_json::to_string(&HelperLaunch::NotInstalled).unwrap(),
            "\"not_installed\""
        );
        assert_eq!(
            serde_json::to_string(&HelperLaunch::UnsupportedOs).unwrap(),
            "\"unsupported_os\""
        );
    }

    #[test]
    fn registration_code_must_have_the_server_shape() {
        let good = format!("lbrc_{}", "aZ09_-".repeat(7) + "x");
        assert_eq!(good.len(), 48);
        assert!(validate_registration_code(&good).is_ok());
        for bad in [
            String::new(),
            "lbrc_".to_string(),
            format!("lbrc_{}", "a".repeat(42)),
            format!("lbrc_{}", "a".repeat(44)),
            format!("xbrc_{}", "a".repeat(43)),
            format!("lbrc_{}=", "a".repeat(42)),
            format!("lbrc_{} ", "a".repeat(42)),
            format!("lbrc_{}\n", "a".repeat(42)),
            format!("lbrc_{}ñ", "a".repeat(41)),
        ] {
            assert!(
                validate_registration_code(&bad).is_err(),
                "accepted {bad:?}"
            );
        }
    }

    #[test]
    fn refused_code_requests_get_plain_messages() {
        assert!(registration_code_error(401).contains("sign in again"));
        assert!(registration_code_error(402).contains("subscription"));
        assert!(registration_code_error(403).contains("owner or manager"));
        assert!(registration_code_error(429).contains("15 minutes"));
        assert!(registration_code_error(500).contains("try again"));
    }

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "lionbi-connector-test-{}-{name}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn only_a_state_file_with_a_non_empty_token_counts_as_registered() {
        let dir = scratch("state");
        let file = dir.join("connector_state.json");

        assert!(!state_file_has_token(&file), "missing file");

        // Unreadable: a directory where the file should be.
        std::fs::create_dir_all(&file).unwrap();
        assert!(!state_file_has_token(&file), "unreadable");
        std::fs::remove_dir_all(&file).unwrap();

        for (label, text) in [
            ("invalid json", "{ this is not json"),
            ("not an object", "[1, 2]"),
            ("no token", r#"{"registration_id": "reg-1"}"#),
            (
                "empty token",
                r#"{"connector_token": "", "registration_id": "reg-1"}"#,
            ),
            ("null token", r#"{"connector_token": null}"#),
            ("non-string token", r#"{"connector_token": 5}"#),
            ("empty file", ""),
        ] {
            std::fs::write(&file, text).unwrap();
            assert!(!state_file_has_token(&file), "{label}");
        }

        std::fs::write(
            &file,
            r#"{"connector_token": "tok-1", "registration_id": "reg-1"}"#,
        )
        .unwrap();
        assert!(state_file_has_token(&file), "valid");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn state_dir_follows_the_helper_rules() {
        let home = Some(PathBuf::from("/home/u"));
        let none = |_: &str| None;
        // SECRETARY_STATE_DIR wins, with ~ expanded like Python's expanduser.
        let over =
            |v: &'static str| move |k: &str| (k == "SECRETARY_STATE_DIR").then(|| v.to_string());
        assert_eq!(
            resolve_state_dir(over("/srv/state"), home.clone()),
            Some(PathBuf::from("/srv/state"))
        );
        assert_eq!(
            resolve_state_dir(over("~/x"), home.clone()),
            Some(PathBuf::from("/home/u/x"))
        );
        // An empty override is ignored.
        let default = resolve_state_dir(none, home.clone()).unwrap();
        assert_eq!(resolve_state_dir(over(""), home.clone()).unwrap(), default);
        assert!(default.ends_with("SecretaryAI"));
        #[cfg(not(any(target_os = "windows", target_os = "macos")))]
        {
            assert_eq!(default, PathBuf::from("/home/u/.local/share/SecretaryAI"));
            let xdg = |k: &str| (k == "XDG_DATA_HOME").then(|| "/xdg".to_string());
            assert_eq!(
                resolve_state_dir(xdg, home.clone()),
                Some(PathBuf::from("/xdg/SecretaryAI"))
            );
        }
    }

    #[test]
    fn the_code_launch_never_carries_a_user_token() {
        let envs = code_launch_envs("https://api.example.com", "c", "e", Some("lbrc_x"));
        let keys: Vec<&str> = envs.iter().map(|(k, _)| *k).collect();
        assert!(keys.contains(&"SECRETARY_REGISTRATION_CODE"));
        assert!(!keys.contains(&"SECRETARY_USER_TOKEN"));
        assert!(!keys.contains(&"SECRETARY_INSTALL_SECRET"));
        // ...and an inherited one is stripped before launch.
        assert!(STRIPPED_CREDENTIALS.contains(&"SECRETARY_USER_TOKEN"));
        let registered = code_launch_envs("https://api.example.com", "c", "e", None);
        assert!(registered
            .iter()
            .all(|(k, _)| !STRIPPED_CREDENTIALS.contains(k)));
    }

    #[test]
    fn the_manual_first_registration_gets_the_user_token_explicitly() {
        let envs = manual_launch_envs("https://api.example.com", "c", Some(("secret", "jwt")));
        assert!(envs.contains(&("SECRETARY_INSTALL_SECRET", "secret")));
        assert!(envs.contains(&("SECRETARY_USER_TOKEN", "jwt")));
        // Already registered: no secret and no token.
        let later = manual_launch_envs("https://api.example.com", "c", None);
        assert!(later.iter().all(|(k, _)| !STRIPPED_CREDENTIALS.contains(k)));
    }

    #[test]
    fn nothing_is_running_before_anything_is_started() {
        let slot = child_slot().lock().unwrap();
        assert!(slot.is_none());
    }
}
