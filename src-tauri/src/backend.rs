use std::ffi::OsString;
use std::io::{BufRead, BufReader};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use tauri::Manager;

const MAX_LOG_LINES: usize = 200;

pub fn apply_no_window(_cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        _cmd.creation_flags(CREATE_NO_WINDOW);
    }
}

pub fn build_enriched_path(app_data_dir: &Path) -> OsString {
    let mut entries: Vec<PathBuf> = vec![app_data_dir.join("bin")];

    #[cfg(target_os = "macos")]
    {
        entries.push(PathBuf::from("/opt/homebrew/bin"));
        entries.push(PathBuf::from("/usr/local/bin"));
    }

    #[cfg(all(unix, not(target_os = "macos")))]
    {
        entries.push(PathBuf::from("/usr/local/bin"));
    }

    if let Some(existing) = std::env::var_os("PATH") {
        for p in std::env::split_paths(&existing) {
            if !p.as_os_str().is_empty() && !entries.iter().any(|e| e == &p) {
                entries.push(p);
            }
        }
    }

    std::env::join_paths(entries).unwrap_or_else(|_| std::env::var_os("PATH").unwrap_or_default())
}

pub struct BackendProcess {
    pub child: Child,
    pub base_url: String,
}

pub struct ManagedBackend {
    pub process: Mutex<Option<BackendProcess>>,
    pub logs: Arc<Mutex<Vec<String>>>,
}

impl ManagedBackend {
    pub fn new() -> Self {
        Self {
            process: Mutex::new(None),
            logs: Arc::new(Mutex::new(Vec::new())),
        }
    }

    pub fn recent_logs(&self) -> Vec<String> {
        self.logs.lock().map(|g| g.clone()).unwrap_or_default()
    }
}

pub fn pick_free_port() -> Result<u16, String> {
    let listener = TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("Failed to bind local TCP port: {e}"))?;
    let port = listener
        .local_addr()
        .map_err(|e| format!("Failed to inspect local TCP port: {e}"))?
        .port();
    Ok(port)
}

fn push_log(sink: &Arc<Mutex<Vec<String>>>, prefix: &str, line: String) {
    if let Ok(mut guard) = sink.lock() {
        guard.push(format!("[{prefix}] {line}"));
        if guard.len() > MAX_LOG_LINES {
            let drain = guard.len() - MAX_LOG_LINES;
            guard.drain(0..drain);
        }
    }
}

pub fn spawn_backend(
    python_bin: &Path,
    backend_dir: &Path,
    app_data_dir: &Path,
    port: u16,
    log_sink: Arc<Mutex<Vec<String>>>,
) -> Result<BackendProcess, String> {
    let data_dir = app_data_dir.join("data");
    let models_dir = app_data_dir.join("models");
    std::fs::create_dir_all(&data_dir)
        .map_err(|e| format!("Failed to create data directory: {e}"))?;
    std::fs::create_dir_all(&models_dir)
        .map_err(|e| format!("Failed to create models directory: {e}"))?;

    if let Ok(mut guard) = log_sink.lock() {
        guard.clear();
    }

    let onnx_path = models_dir.join("nmp.onnx");

    let mut pythonpath = OsString::from(backend_dir.as_os_str());
    if let Some(existing) = std::env::var_os("PYTHONPATH") {
        if !existing.is_empty() {
            let mut combined = vec![backend_dir.to_path_buf()];
            combined.extend(std::env::split_paths(&existing));
            if let Ok(joined) = std::env::join_paths(combined) {
                pythonpath = joined;
            }
        }
    }

    let mut cmd = Command::new(python_bin);
    cmd.args([
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        &port.to_string(),
    ])
    .current_dir(&data_dir)
    .env("PATH", build_enriched_path(app_data_dir))
    .env("LAMINA_TMP_DIR", &data_dir)
    .env("LAMINA_BASIC_PITCH_ONNX_PATH", &onnx_path)
    .env("PYTHONPATH", &pythonpath)
    .env("PYTHONUTF8", "1")
    .env("PYTHONIOENCODING", "utf-8")
    .env("PYTHONUNBUFFERED", "1")
    .stdout(Stdio::piped())
    .stderr(Stdio::piped());

    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        unsafe {
            cmd.pre_exec(|| {
                libc::setpgid(0, 0);
                Ok(())
            });
        }
    }

    apply_no_window(&mut cmd);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start Python backend ({}): {e}", python_bin.display()))?;

    if let Some(stdout) = child.stdout.take() {
        let sink = Arc::clone(&log_sink);
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines().map_while(Result::ok) {
                let trimmed = line.trim();
                if !trimmed.is_empty() {
                    push_log(&sink, "backend", trimmed.to_string());
                }
            }
        });
    }

    if let Some(stderr) = child.stderr.take() {
        let sink = Arc::clone(&log_sink);
        thread::spawn(move || {
            let reader = BufReader::new(stderr);
            for line in reader.lines().map_while(Result::ok) {
                let trimmed = line.trim();
                if !trimmed.is_empty() {
                    push_log(&sink, "backend", trimmed.to_string());
                }
            }
        });
    }

    Ok(BackendProcess {
        child,
        base_url: format!("http://127.0.0.1:{port}"),
    })
}

pub fn wait_for_health(
    proc: &mut BackendProcess,
    log_sink: &Arc<Mutex<Vec<String>>>,
    timeout: Duration,
) -> Result<(), String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_millis(1500))
        .build()
        .map_err(|e| format!("Failed to initialize health check client: {e}"))?;

    let health_url = format!("{}/api/health", proc.base_url);
    let deadline = Instant::now() + timeout;

    while Instant::now() < deadline {
        if let Ok(Some(status)) = proc.child.try_wait() {
            let logs = log_sink
                .lock()
                .map(|g| g.join("\n"))
                .unwrap_or_default();
            return Err(format!(
                "Local backend exited prematurely with status {status}.\n{logs}"
            ));
        }

        if let Ok(resp) = client.get(&health_url).send() {
            if resp.status().is_success() {
                return Ok(());
            }
        }
        thread::sleep(Duration::from_millis(250));
    }

    let logs = log_sink
        .lock()
        .map(|g| g.join("\n"))
        .unwrap_or_default();
    Err(format!(
        "Timed out waiting for local backend health check at {health_url}.\n{logs}"
    ))
}

pub fn stop_backend(proc: &mut BackendProcess) {
    if let Ok(Some(_)) = proc.child.try_wait() {
        return;
    }

    let pid = proc.child.id();

    #[cfg(unix)]
    {
        let pgid = pid as libc::pid_t;
        unsafe {
            libc::killpg(pgid, libc::SIGTERM);
        }
        let deadline = Instant::now() + Duration::from_millis(2500);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = proc.child.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(100));
        }
        unsafe {
            libc::killpg(pgid, libc::SIGKILL);
        }
        let _ = proc.child.wait();
    }

    #[cfg(windows)]
    {
        let mut kill_cmd = Command::new("taskkill");
        kill_cmd.args(["/F", "/T", "/PID", &pid.to_string()]);
        apply_no_window(&mut kill_cmd);
        let _ = kill_cmd.status();
        let _ = proc.child.kill();
        let _ = proc.child.wait();
    }
}

pub fn shutdown_managed(app: &tauri::AppHandle) {
    let state = app.state::<ManagedBackend>();
    let proc_opt = state.process.lock().ok().and_then(|mut g| g.take());
    if let Some(mut proc) = proc_opt {
        stop_backend(&mut proc);
    }
}
