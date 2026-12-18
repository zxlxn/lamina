use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tauri::{Emitter, Manager};

use crate::backend::{self, ManagedBackend};

const PYTHON_VERSION: &str = "3.11";
const MIN_ONNX_BYTES: u64 = 100 * 1024;
const MAX_BOOTSTRAP_LOGS: usize = 300;
const HEALTH_TIMEOUT_SECS: u64 = 45;

#[derive(Debug, Clone, Serialize)]
pub struct BootstrapProgress {
    pub phase: String,
    pub percent: u8,
    pub detail: String,
    pub log_line: Option<String>,
    pub backend_url: Option<String>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct BootstrapStatusResponse {
    pub progress: BootstrapProgress,
    pub logs: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
struct EnvStamp {
    requirements_sha256: String,
    app_version: String,
    compute_backend: String,
    python_version: String,
}

struct BootstrapInner {
    progress: BootstrapProgress,
    logs: Vec<String>,
    running: bool,
    backend_url: Option<String>,
}

pub struct BootstrapState {
    inner: Mutex<BootstrapInner>,
}

impl BootstrapState {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(BootstrapInner {
                progress: BootstrapProgress {
                    phase: "python".to_string(),
                    percent: 0,
                    detail: String::new(),
                    log_line: None,
                    backend_url: None,
                    error: None,
                },
                logs: Vec::new(),
                running: false,
                backend_url: None,
            }),
        }
    }

    pub fn backend_url(&self) -> Option<String> {
        self.inner.lock().ok().and_then(|g| g.backend_url.clone())
    }

    pub fn status(&self) -> BootstrapStatusResponse {
        match self.inner.lock() {
            Ok(g) => BootstrapStatusResponse {
                progress: g.progress.clone(),
                logs: g.logs.clone(),
            },
            Err(_) => BootstrapStatusResponse {
                progress: BootstrapProgress {
                    phase: "error".to_string(),
                    percent: 0,
                    detail: String::new(),
                    log_line: None,
                    backend_url: None,
                    error: Some("Bootstrap state lock poisoned".to_string()),
                },
                logs: Vec::new(),
            },
        }
    }

    fn try_mark_running(&self) -> bool {
        if let Ok(mut guard) = self.inner.lock() {
            if guard.running {
                return false;
            }
            guard.running = true;
            guard.logs.clear();
            guard.backend_url = None;
            guard.progress = BootstrapProgress {
                phase: "python".to_string(),
                percent: 0,
                detail: String::new(),
                log_line: None,
                backend_url: None,
                error: None,
            };
            true
        } else {
            false
        }
    }

    fn finish_running(&self) {
        if let Ok(mut guard) = self.inner.lock() {
            guard.running = false;
        }
    }
}

pub fn start_bootstrap_thread(app: tauri::AppHandle) {
    let state = app.state::<BootstrapState>();
    if !state.try_mark_running() {
        return;
    }

    thread::spawn(move || {
        let result = run_bootstrap(&app);
        if let Err(err) = result {
            let logs = {
                let backend_logs = app.state::<ManagedBackend>().recent_logs();
                for line in backend_logs {
                    append_log_only(&app, line);
                }
                err
            };
            emit_progress(&app, "error", 0, "", None, None, Some(logs));
        }
        app.state::<BootstrapState>().finish_running();
    });
}

fn append_log_only(app: &tauri::AppHandle, line: String) {
    let state = app.state::<BootstrapState>();
    if let Ok(mut guard) = state.inner.lock() {
        guard.logs.push(line);
        if guard.logs.len() > MAX_BOOTSTRAP_LOGS {
            let drain = guard.logs.len() - MAX_BOOTSTRAP_LOGS;
            guard.logs.drain(0..drain);
        }
    };
}

fn emit_progress(
    app: &tauri::AppHandle,
    phase: &str,
    percent: u8,
    detail: &str,
    log_line: Option<String>,
    backend_url: Option<String>,
    error: Option<String>,
) {
    let payload = BootstrapProgress {
        phase: phase.to_string(),
        percent: percent.min(100),
        detail: detail.to_string(),
        log_line: log_line.clone(),
        backend_url: backend_url.clone(),
        error,
    };

    let state = app.state::<BootstrapState>();
    if let Ok(mut guard) = state.inner.lock() {
        if let Some(line) = log_line {
            guard.logs.push(line);
            if guard.logs.len() > MAX_BOOTSTRAP_LOGS {
                let drain = guard.logs.len() - MAX_BOOTSTRAP_LOGS;
                guard.logs.drain(0..drain);
            }
        }
        if let Some(ref url) = backend_url {
            guard.backend_url = Some(url.clone());
        }
        guard.progress = payload.clone();
    }

    let _ = app.emit("bootstrap:progress", &payload);
}

fn resolve_backend_dir(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    if let Ok(res_dir) = app.path().resource_dir() {
        let candidates = [
            res_dir.join("backend"),
            res_dir.join("_up_").join("backend"),
        ];
        for cand in candidates {
            if cand.join("requirements.txt").is_file() && cand.join("app").is_dir() {
                return Ok(cand);
            }
        }
    }

    if let Some(repo_root) = PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent() {
        let dev_backend = repo_root.join("backend");
        if dev_backend.join("requirements.txt").is_file() && dev_backend.join("app").is_dir() {
            return Ok(dev_backend);
        }
    }

    Err("Bundled backend directory (backend/app & requirements.txt) not found.".to_string())
}

fn detect_compute_backend() -> &'static str {
    #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
    {
        return "mps";
    }

    #[cfg(target_os = "windows")]
    {
        let mut cmd = Command::new("nvidia-smi");
        cmd.stdout(Stdio::null()).stderr(Stdio::null());
        backend::apply_no_window(&mut cmd);
        if let Ok(status) = cmd.status() {
            if status.success() {
                return "cu124";
            }
        }
        return "cpu";
    }

    #[cfg(not(any(
        all(target_os = "macos", target_arch = "aarch64"),
        target_os = "windows"
    )))]
    {
        "cpu"
    }
}

fn compute_sha256(path: &Path) -> Result<String, String> {
    let bytes =
        fs::read(path).map_err(|e| format!("Failed to read {}: {e}", path.display()))?;
    let mut hasher = Sha256::new();
    hasher.update(&bytes);
    Ok(hex::encode(hasher.finalize()))
}

fn venv_python_path(venv_dir: &Path) -> PathBuf {
    #[cfg(windows)]
    {
        venv_dir.join("Scripts").join("python.exe")
    }
    #[cfg(not(windows))]
    {
        venv_dir.join("bin").join("python")
    }
}

fn uv_binary_name() -> &'static str {
    #[cfg(windows)]
    {
        "uv.exe"
    }
    #[cfg(not(windows))]
    {
        "uv"
    }
}

fn uv_download_url() -> Result<&'static str, String> {
    #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
    {
        return Ok("https://github.com/astral-sh/uv/releases/latest/download/uv-aarch64-apple-darwin.tar.gz");
    }
    #[cfg(all(target_os = "macos", target_arch = "x86_64"))]
    {
        return Ok("https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-apple-darwin.tar.gz");
    }
    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    {
        return Ok("https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-unknown-linux-gnu.tar.gz");
    }
    #[cfg(all(target_os = "linux", target_arch = "aarch64"))]
    {
        return Ok("https://github.com/astral-sh/uv/releases/latest/download/uv-aarch64-unknown-linux-gnu.tar.gz");
    }
    #[cfg(target_os = "windows")]
    {
        return Ok("https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip");
    }
    #[cfg(not(any(
        all(target_os = "macos", target_arch = "aarch64"),
        all(target_os = "macos", target_arch = "x86_64"),
        all(target_os = "linux", target_arch = "x86_64"),
        all(target_os = "linux", target_arch = "aarch64"),
        target_os = "windows"
    )))]
    {
        Err("Unsupported OS/architecture for automatic uv download.".to_string())
    }
}

fn ensure_uv(app: &tauri::AppHandle, app_data_dir: &Path) -> Result<PathBuf, String> {
    let mut path_cmd = Command::new(uv_binary_name());
    path_cmd
        .arg("--version")
        .env("PATH", backend::build_enriched_path(app_data_dir))
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    backend::apply_no_window(&mut path_cmd);
    if let Ok(status) = path_cmd.status() {
        if status.success() {
            return Ok(PathBuf::from(uv_binary_name()));
        }
    }

    let bin_dir = app_data_dir.join("bin");
    fs::create_dir_all(&bin_dir)
        .map_err(|e| format!("Failed to create uv bin directory: {e}"))?;
    let local_uv = bin_dir.join(uv_binary_name());
    if local_uv.is_file() {
        return Ok(local_uv);
    }

    let url = uv_download_url()?;
    emit_progress(
        app,
        "python",
        2,
        "uv",
        Some(format!("Downloading standalone uv from {url}")),
        None,
        None,
    );

    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(120))
        .build()
        .map_err(|e| format!("Failed to build HTTP client for uv download: {e}"))?;
    let bytes = client
        .get(url)
        .send()
        .and_then(|r| r.error_for_status())
        .and_then(|r| r.bytes())
        .map_err(|e| format!("Failed to download uv: {e}"))?;

    let tmp_uv = bin_dir.join(format!(".{}.tmp", uv_binary_name()));

    #[cfg(unix)]
    {
        use flate2::read::GzDecoder;
        use std::os::unix::fs::PermissionsExt;
        use tar::Archive;

        let gz = GzDecoder::new(std::io::Cursor::new(bytes));
        let mut archive = Archive::new(gz);
        let mut extracted = false;
        let entries = archive
            .entries()
            .map_err(|e| format!("Failed to read uv tar.gz archive: {e}"))?;
        for entry in entries {
            let mut entry = entry.map_err(|e| format!("Corrupt uv archive entry: {e}"))?;
            let path = entry
                .path()
                .map_err(|e| format!("Invalid uv archive path: {e}"))?;
            if path.file_name().and_then(|n| n.to_str()) == Some("uv") {
                let mut out = fs::File::create(&tmp_uv)
                    .map_err(|e| format!("Failed to create {}: {e}", tmp_uv.display()))?;
                std::io::copy(&mut entry, &mut out)
                    .map_err(|e| format!("Failed to extract uv: {e}"))?;
                out.flush()
                    .map_err(|e| format!("Failed to flush uv binary: {e}"))?;
                let mut perms = fs::metadata(&tmp_uv)
                    .map_err(|e| format!("Failed to stat uv binary: {e}"))?
                    .permissions();
                perms.set_mode(0o755);
                fs::set_permissions(&tmp_uv, perms)
                    .map_err(|e| format!("Failed to mark uv executable: {e}"))?;
                extracted = true;
                break;
            }
        }
        if !extracted {
            return Err("Downloaded uv archive did not contain uv binary.".to_string());
        }
    }

    #[cfg(windows)]
    {
        use zip::ZipArchive;

        let mut archive = ZipArchive::new(std::io::Cursor::new(bytes))
            .map_err(|e| format!("Failed to open uv zip archive: {e}"))?;
        let mut extracted = false;
        for idx in 0..archive.len() {
            let mut file = archive
                .by_index(idx)
                .map_err(|e| format!("Corrupt uv zip entry: {e}"))?;
            let name = file.name().to_string();
            if name.ends_with("/uv.exe") || name == "uv.exe" {
                let mut out = fs::File::create(&tmp_uv)
                    .map_err(|e| format!("Failed to create {}: {e}", tmp_uv.display()))?;
                std::io::copy(&mut file, &mut out)
                    .map_err(|e| format!("Failed to extract uv.exe: {e}"))?;
                out.flush()
                    .map_err(|e| format!("Failed to flush uv.exe: {e}"))?;
                extracted = true;
                break;
            }
        }
        if !extracted {
            return Err("Downloaded uv archive did not contain uv.exe.".to_string());
        }
    }

    fs::rename(&tmp_uv, &local_uv)
        .map_err(|e| format!("Failed to finalize uv binary at {}: {e}", local_uv.display()))?;
    Ok(local_uv)
}

fn strip_ansi(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut chars = input.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '\x1b' {
            if chars.peek() == Some(&'[') {
                chars.next();
                for inner in chars.by_ref() {
                    if inner.is_ascii_alphabetic() {
                        break;
                    }
                }
            }
        } else {
            out.push(c);
        }
    }
    out
}

fn parse_uv_activity(line: &str) -> Option<String> {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        return None;
    }
    for prefix in [
        "Downloading ",
        "Downloaded ",
        "Prepared ",
        "Installed ",
        "Building ",
        "Uninstalled ",
        "Using ",
        "Creating ",
        "Resolved ",
    ] {
        if let Some(rest) = trimmed.strip_prefix(prefix) {
            let pkg = rest
                .split_whitespace()
                .next()
                .unwrap_or("")
                .trim_end_matches(':');
            if !pkg.is_empty() {
                return Some(format!("{prefix}{pkg}"));
            }
            return Some(trimmed.to_string());
        }
    }
    if let Some(stripped) = trimmed.strip_prefix("+ ") {
        let pkg = stripped.split_whitespace().next().unwrap_or("");
        if !pkg.is_empty() {
            return Some(format!("Installed {pkg}"));
        }
    }
    None
}

fn read_stream_lines<R: Read>(
    mut reader: R,
    tx: std::sync::mpsc::Sender<String>,
) {
    let mut buf = [0u8; 4096];
    let mut pending = String::new();
    loop {
        match reader.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                let chunk = String::from_utf8_lossy(&buf[..n]);
                pending.push_str(&chunk);
                while let Some(pos) = pending.find(['\n', '\r']) {
                    let line = pending[..pos].to_string();
                    pending.drain(..=pos);
                    let cleaned = strip_ansi(&line).trim().to_string();
                    if !cleaned.is_empty() {
                        let _ = tx.send(cleaned);
                    }
                }
            }
            Err(_) => break,
        }
    }
    let cleaned = strip_ansi(&pending).trim().to_string();
    if !cleaned.is_empty() {
        let _ = tx.send(cleaned);
    }
}

fn run_streaming_cmd(
    app: &tauri::AppHandle,
    app_data_dir: &Path,
    program: &Path,
    args: &[&str],
    envs: &[(&str, &Path)],
    phase: &str,
    min_pct: u8,
    max_pct: u8,
    default_detail: &str,
) -> Result<(), String> {
    let mut cmd = Command::new(program);
    cmd.args(args)
        .env("PATH", backend::build_enriched_path(app_data_dir))
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    for (k, v) in envs {
        cmd.env(k, v);
    }

    backend::apply_no_window(&mut cmd);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to spawn {}: {e}", program.display()))?;

    let (tx, rx) = std::sync::mpsc::channel::<String>();

    let t_out = child.stdout.take().map(|stdout| {
        let tx_out = tx.clone();
        thread::spawn(move || read_stream_lines(stdout, tx_out))
    });
    let t_err = child.stderr.take().map(|stderr| {
        let tx_err = tx.clone();
        thread::spawn(move || read_stream_lines(stderr, tx_err))
    });
    drop(tx);

    let span = max_pct.saturating_sub(min_pct) as f32;
    let mut line_count: usize = 0;
    let mut recent_tail: Vec<String> = Vec::new();
    let mut current_detail = default_detail.to_string();

    emit_progress(app, phase, min_pct, &current_detail, None, None, None);

    for line in rx {
        line_count += 1;
        recent_tail.push(line.clone());
        if recent_tail.len() > 25 {
            recent_tail.remove(0);
        }
        if let Some(activity) = parse_uv_activity(&line) {
            current_detail = activity;
        }
        let frac = 1.0 - (-(line_count as f32) / 18.0).exp();
        let pct = (min_pct as f32 + span * frac)
            .round()
            .clamp(min_pct as f32, max_pct as f32) as u8;
        emit_progress(app, phase, pct, &current_detail, Some(line), None, None);
    }

    if let Some(h) = t_out {
        let _ = h.join();
    }
    if let Some(h) = t_err {
        let _ = h.join();
    }

    let status = child
        .wait()
        .map_err(|e| format!("Failed waiting for {}: {e}", program.display()))?;
    if !status.success() {
        return Err(format!(
            "Command {} {:?} failed ({status}).\n{}",
            program.display(),
            args,
            recent_tail.join("\n")
        ));
    }

    emit_progress(app, phase, max_pct, &current_detail, None, None, None);
    Ok(())
}

fn venv_has_matching_torch(
    venv_python: &Path,
    app_data_dir: &Path,
    compute_backend: &str,
) -> bool {
    if !venv_python.is_file() {
        return false;
    }
    let check_script = match compute_backend {
        "cu124" => "import torch, torchaudio; assert '+cu' in torch.__version__ or torch.cuda.is_available()",
        _ => "import torch, torchaudio",
    };
    let mut cmd = Command::new(venv_python);
    cmd.args(["-c", check_script])
        .env("PATH", backend::build_enriched_path(app_data_dir))
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    backend::apply_no_window(&mut cmd);
    cmd.status().map(|s| s.success()).unwrap_or(false)
}

fn write_runtime_requirements(src: &Path, dst: &Path) -> Result<(), String> {
    let raw = fs::read_to_string(src)
        .map_err(|e| format!("Failed to read {}: {e}", src.display()))?;
    let mut lines = Vec::new();
    for line in raw.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let pkg_name = trimmed
            .split(['=', '>', '<', '~', '!', '[', ';', ' '])
            .next()
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        if matches!(
            pkg_name.as_str(),
            "torch"
                | "torchaudio"
                | "pytest"
                | "pytest-asyncio"
                | "audio-separator"
                | "diffq"
                | "tensorflow"
                | "tensorflow-cpu"
                | "tensorflow-macos"
        ) {
            continue;
        }
        lines.push(trimmed.to_string());
    }
    fs::write(dst, format!("{}\n", lines.join("\n")))
        .map_err(|e| format!("Failed to write {}: {e}", dst.display()))
}

fn write_torch_constraints(
    venv_python: &Path,
    app_data_dir: &Path,
    dst: &Path,
) -> Option<PathBuf> {
    if !venv_python.is_file() {
        return None;
    }
    let mut cmd = Command::new(venv_python);
    cmd.args([
        "-c",
        "import torch, torchaudio; print(f'torch=={torch.__version__}\\ntorchaudio=={torchaudio.__version__}')",
    ])
    .env("PATH", backend::build_enriched_path(app_data_dir))
    .env("PYTHONUTF8", "1")
    .env("PYTHONIOENCODING", "utf-8")
    .stdout(Stdio::piped())
    .stderr(Stdio::null());
    backend::apply_no_window(&mut cmd);

    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if text.is_empty() {
        return None;
    }
    fs::write(dst, format!("{text}\n")).ok()?;
    Some(dst.to_path_buf())
}

fn run_bootstrap(app: &tauri::AppHandle) -> Result<(), String> {
    let app_data_dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("Unable to resolve OS app_data_dir: {e}"))?;
    fs::create_dir_all(&app_data_dir)
        .map_err(|e| format!("Failed to create app_data_dir: {e}"))?;

    let backend_dir = resolve_backend_dir(app)?;
    let requirements_path = backend_dir.join("requirements.txt");
    let requirements_sha256 = compute_sha256(&requirements_path)?;
    let app_version = app.package_info().version.to_string();
    let compute_backend = detect_compute_backend().to_string();

    let expected_stamp = EnvStamp {
        requirements_sha256,
        app_version,
        compute_backend: compute_backend.clone(),
        python_version: PYTHON_VERSION.to_string(),
    };

    let stamp_path = app_data_dir.join("env_stamp.json");
    let venv_dir = app_data_dir.join("venv");
    let venv_python = venv_python_path(&venv_dir);
    let onnx_path = app_data_dir.join("models").join("nmp.onnx");

    let onnx_ready = fs::metadata(&onnx_path)
        .map(|m| m.is_file() && m.len() >= MIN_ONNX_BYTES)
        .unwrap_or(false);

    let stamp_matches = fs::read_to_string(&stamp_path)
        .ok()
        .and_then(|raw| serde_json::from_str::<EnvStamp>(&raw).ok())
        .map(|existing| existing == expected_stamp)
        .unwrap_or(false);

    if !(stamp_matches && venv_python.is_file() && onnx_ready) {
        let uv_python_dir = app_data_dir.join("python");
        fs::create_dir_all(&uv_python_dir)
            .map_err(|e| format!("Failed to create python install dir: {e}"))?;
        let uv_envs = [("UV_PYTHON_INSTALL_DIR", uv_python_dir.as_path())];

        // 1) 0–15%: Python 3.11 runtime + venv (reuse existing venv across app updates)
        emit_progress(app, "python", 1, "uv", None, None, None);
        let uv_bin = ensure_uv(app, &app_data_dir)?;

        if !venv_python.is_file() {
            run_streaming_cmd(
                app,
                &app_data_dir,
                &uv_bin,
                &["python", "install", PYTHON_VERSION],
                &uv_envs,
                "python",
                4,
                11,
                "Python 3.11",
            )?;

            let venv_str = venv_dir.to_string_lossy().to_string();
            run_streaming_cmd(
                app,
                &app_data_dir,
                &uv_bin,
                &["venv", "--python", PYTHON_VERSION, &venv_str],
                &uv_envs,
                "python",
                11,
                15,
                "venv",
            )?;
        } else {
            emit_progress(app, "python", 15, "venv (cached)", None, None, None);
        }

        // 2) 15–55%: PyTorch engine (reuse cached ~2GB torch+torchaudio across app updates when compatible)
        let venv_py_str = venv_python.to_string_lossy().to_string();
        if venv_has_matching_torch(&venv_python, &app_data_dir, &compute_backend) {
            let cached_label = format!("torch ({compute_backend} cached)");
            emit_progress(app, "pytorch", 55, &cached_label, None, None, None);
        } else {
            let torch_args: Vec<&str> = match compute_backend.as_str() {
                "cu124" => vec![
                    "pip",
                    "install",
                    "--only-binary",
                    ":all:",
                    "--python",
                    &venv_py_str,
                    "torch>=2.3.0",
                    "torchaudio>=2.3.0",
                    "--index-url",
                    "https://download.pytorch.org/whl/cu124",
                ],
                "cpu" => vec![
                    "pip",
                    "install",
                    "--only-binary",
                    ":all:",
                    "--python",
                    &venv_py_str,
                    "torch>=2.3.0",
                    "torchaudio>=2.3.0",
                    "--index-url",
                    "https://download.pytorch.org/whl/cpu",
                ],
                _ => vec![
                    "pip",
                    "install",
                    "--only-binary",
                    ":all:",
                    "--python",
                    &venv_py_str,
                    "torch>=2.3.0",
                    "torchaudio>=2.3.0",
                ],
            };
            let torch_label = format!("torch ({compute_backend})");
            run_streaming_cmd(
                app,
                &app_data_dir,
                &uv_bin,
                &torch_args,
                &uv_envs,
                "pytorch",
                15,
                55,
                &torch_label,
            )?;
        }

        // 3) 55–80%: Audio & score transcription packages (pin installed torch/torchaudio so updates never re-download 2GB wheels)
        let runtime_reqs = app_data_dir.join("requirements-runtime.txt");
        write_runtime_requirements(&requirements_path, &runtime_reqs)?;
        let reqs_str = runtime_reqs.to_string_lossy().to_string();
        let constraints_path = write_torch_constraints(
            &venv_python,
            &app_data_dir,
            &app_data_dir.join("torch-constraints.txt"),
        );
        let constraints_str = constraints_path
            .as_ref()
            .map(|p| p.to_string_lossy().to_string());

        let mut pip_args: Vec<String> = vec![
            "pip".to_string(),
            "install".to_string(),
            "--only-binary".to_string(),
            ":all:".to_string(),
            "--python".to_string(),
            venv_py_str.clone(),
            "-r".to_string(),
            reqs_str,
        ];
        if let Some(ref c_str) = constraints_str {
            pip_args.push("-c".to_string());
            pip_args.push(c_str.clone());
        }
        if compute_backend == "cu124" {
            pip_args.push("--extra-index-url".to_string());
            pip_args.push("https://download.pytorch.org/whl/cu124".to_string());
            pip_args.push("--index-strategy".to_string());
            pip_args.push("unsafe-best-match".to_string());
        } else if compute_backend == "cpu" {
            pip_args.push("--extra-index-url".to_string());
            pip_args.push("https://download.pytorch.org/whl/cpu".to_string());
            pip_args.push("--index-strategy".to_string());
            pip_args.push("unsafe-best-match".to_string());
        }
        let pip_arg_refs: Vec<&str> = pip_args.iter().map(String::as_str).collect();
        run_streaming_cmd(
            app,
            &app_data_dir,
            &uv_bin,
            &pip_arg_refs,
            &uv_envs,
            "packages",
            55,
            80,
            "demucs · beat-this · torchfcpe · dettato",
        )?;

        // 4) 80–92%: Default Basic Pitch ONNX model (nmp.onnx)
        let model_script = backend_dir
            .join("scripts")
            .join("download_basic_pitch_onnx.py");
        let onnx_str = onnx_path.to_string_lossy().to_string();
        let script_str = model_script.to_string_lossy().to_string();
        if fs::metadata(&onnx_path)
            .map(|m| m.is_file() && m.len() >= MIN_ONNX_BYTES)
            .unwrap_or(false)
        {
            emit_progress(app, "model", 92, "nmp.onnx", None, None, None);
        } else {
            run_streaming_cmd(
                app,
                &app_data_dir,
                &venv_python,
                &[&script_str, "--output", &onnx_str],
                &[],
                "model",
                80,
                92,
                "nmp.onnx",
            )?;
        }

        let stamp_json = serde_json::to_string_pretty(&expected_stamp)
            .map_err(|e| format!("Failed to serialize env_stamp.json: {e}"))?;
        fs::write(&stamp_path, stamp_json)
            .map_err(|e| format!("Failed to write {}: {e}", stamp_path.display()))?;
    }

    // 5) 92–100%: Start local studio backend & verify /api/health
    emit_progress(app, "server", 93, "uvicorn", None, None, None);
    backend::shutdown_managed(app);

    let port = backend::pick_free_port()?;
    let managed = app.state::<ManagedBackend>();
    let mut proc = backend::spawn_backend(
        &venv_python,
        &backend_dir,
        &app_data_dir,
        port,
        Arc::clone(&managed.logs),
    )?;

    emit_progress(app, "server", 96, "/api/health", None, None, None);
    if let Err(err) = backend::wait_for_health(
        &mut proc,
        &managed.logs,
        Duration::from_secs(HEALTH_TIMEOUT_SECS),
    ) {
        backend::stop_backend(&mut proc);
        return Err(err);
    }

    let base_url = proc.base_url.clone();
    if let Ok(mut guard) = managed.process.lock() {
        *guard = Some(proc);
    }

    emit_progress(
        app,
        "ready",
        100,
        &base_url.clone(),
        None,
        Some(base_url),
        None,
    );
    Ok(())
}
