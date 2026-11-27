// Tauri shell for AI Ecosystem.
//
// The shell hosts the React UI and supervises the local Python runtime:
// on startup it reuses a healthy backend on 127.0.0.1:8765 when one is
// already listening, otherwise it spawns `ai-ecosystem-serve` (falling
// back to `python -m ai_ecosystem.interface.serve` variants) as a child
// process, waits for authenticated readiness, and closes the child's
// control pipe when the app exits. No tool execution or policy
// logic lives here; the backend remains the only authority.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::OpenOptions;
use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::State;

mod backend_launch;
mod model_credentials;
#[cfg(windows)]
mod windows_vault;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

const BACKEND_HOST: &str = "127.0.0.1";
const BACKEND_PORT: u16 = 8765;
const BACKEND_URL: &str = "http://127.0.0.1:8765";
/// Total time spent trying backend candidates before giving up.
const STARTUP_BUDGET: Duration = Duration::from_secs(75);
/// Cold Python imports and database recovery can take longer than a fallback probe.
const PRIMARY_STARTUP_TIMEOUT: Duration = Duration::from_secs(45);
const FALLBACK_STARTUP_TIMEOUT: Duration = Duration::from_secs(15);
const POLL_STEP: Duration = Duration::from_millis(250);
const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(12);

#[derive(Clone, Serialize)]
struct BackendStatus {
    /// "external" (already running), "managed" (spawned by us), "failed".
    state: &'static str,
    url: &'static str,
    detail: String,
}

struct Backend {
    child: Option<Child>,
    status: BackendStatus,
}

struct BackendState(Arc<Mutex<Backend>>);

#[tauri::command]
fn backend_status(state: State<BackendState>) -> BackendStatus {
    match state.0.lock() {
        Ok(backend) => backend.status.clone(),
        Err(_) => BackendStatus {
            state: "failed",
            url: BACKEND_URL,
            detail: "backend state lock poisoned".to_string(),
        },
    }
}

/// Bearer credential for the local API, read from the backend's file.
///
/// Same-process IPC only (never leaves the machine): the UI needs this
/// because the backend requires `Authorization: Bearer` on every route.
/// Retries briefly -- the backend writes the file before binding, but a
/// slow first start can lag the UI's first poll.
#[tauri::command]
fn backend_api_credential() -> Result<String, String> {
    let path = data_dir().join("api_credential");
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        match std::fs::read_to_string(&path) {
            Ok(cred) if !cred.trim().is_empty() => {
                return Ok(cred.trim().to_string())
            }
            _ => {
                if Instant::now() >= deadline {
                    return Err(format!(
                        "no API credential at {} (is the backend running?)",
                        path.display()
                    ));
                }
                std::thread::sleep(POLL_STEP);
            }
        }
    }
}

fn backend_addr() -> SocketAddr {
    format!("{}:{}", BACKEND_HOST, BACKEND_PORT)
        .parse()
        .expect("loopback backend address must parse")
}

fn port_open() -> bool {
    TcpStream::connect_timeout(&backend_addr(), Duration::from_millis(400)).is_ok()
}

/// Make one authenticated loopback GET and return its HTTP status.
fn backend_get_status(path: &str, credential: &str) -> Option<String> {
    let mut stream = TcpStream::connect_timeout(&backend_addr(), Duration::from_secs(1)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let request = format!(
        "GET {} HTTP/1.0\r\nHost: {}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n\r\n",
        path, BACKEND_HOST, credential
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut response = String::new();
    stream.read_to_string(&mut response).ok()?;
    response
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .map(str::to_string)
}

/// Verify settings, MCP and durable-conversation routes before reusing a backend.
fn backend_supports_current_api() -> bool {
    let credential = match std::fs::read_to_string(data_dir().join("api_credential")) {
        Ok(value) if !value.trim().is_empty() => value.trim().to_string(),
        _ => return false,
    };
    if backend_get_status("/settings/model", &credential).as_deref() != Some("200") {
        return false;
    }
    if backend_get_status("/mcp/servers", &credential).as_deref() != Some("200") {
        return false;
    }
    if backend_get_status("/conversations", &credential).as_deref() != Some("200") {
        return false;
    }
    // The endpoint can return 500 when Ollama is offline, but that still proves
    // the route exists. Only a 404 indicates the backend lacks this route.
    !matches!(
        backend_get_status(
            "/settings/ollama/models?endpoint=http%3A%2F%2F127.0.0.1%3A11434",
            &credential,
        )
        .as_deref(),
        None | Some("404")
    )
}

fn managed_backend_ready(dir: &std::path::Path) -> bool {
    std::fs::read_to_string(dir.join("api_credential"))
        .ok()
        .filter(|value| !value.trim().is_empty())
        .is_some_and(|value| backend_get_status("/health", value.trim()).as_deref() == Some("200"))
}

/// Per-user data dir: `%APPDATA%\AI Ecosystem` on Windows, else the
/// current directory. The backend DB, workspace, and log live here so
/// the app never writes next to its own binaries.
fn data_dir() -> PathBuf {
    let base = std::env::var("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| std::env::current_dir().unwrap_or(PathBuf::from(".")));
    base.join("AI Ecosystem")
}

/// Resolve the checked-out repository when running from source. Setting
/// cwd and PYTHONPATH prevents Python from importing an older globally
/// installed ai_ecosystem package instead of the source tree being developed.
fn repository_root() -> Option<PathBuf> {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let root = root.canonicalize().ok()?;
    root.join("src/ai_ecosystem/interface/serve.py").is_file().then_some(root)
}

fn launch_candidate(
    program: &str,
    extra_args: &[String],
    log_path: &std::path::Path,
    repo_root: Option<&std::path::Path>,
) -> io::Result<Child> {
    let out_log = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_path)?;
    let err_log = out_log.try_clone()?;
    let mut cmd = Command::new(program);
    if let Some(root) = repo_root {
        cmd.current_dir(root);
        let source = root.join("src");
        let mut python_paths = vec![source];
        if let Some(existing) = std::env::var_os("PYTHONPATH") {
            python_paths.extend(std::env::split_paths(&existing));
        }
        if let Ok(joined) = std::env::join_paths(python_paths) {
            cmd.env("PYTHONPATH", joined);
        }
    }
    #[cfg(windows)]
    cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW: no console popup
    cmd.args(extra_args)
        .stdin(Stdio::piped())
        .stdout(Stdio::from(out_log))
        .stderr(Stdio::from(err_log));
    cmd.spawn()
}

fn startup_log(path: &std::path::Path, program: &str, detail: &str) {
    if let Ok(mut log) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(log, "Raphael launcher: {program}: {detail}");
    }
}

fn force_stop_child(child: &mut Child) -> io::Result<()> {
    if child.try_wait()?.is_some() {
        return Ok(());
    }
    #[cfg(windows)]
    {
        // The interpreter may have started a descendant before opening its port.
        let status = Command::new("taskkill")
            .args(["/F", "/T", "/PID", &child.id().to_string()])
            .creation_flags(0x08000000)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()?;
        if !status.success() && child.try_wait()?.is_none() {
            return Err(io::Error::other("could not stop the managed backend process"));
        }
    }
    #[cfg(not(windows))]
    child.kill()?;
    match backend_launch::wait_for_exit(child, Duration::from_secs(2), POLL_STEP)? {
        Some(_) => Ok(()),
        None => Err(io::Error::new(io::ErrorKind::TimedOut, "managed backend did not exit")),
    }
}

fn ensure_backend() -> Backend {
    let dir = data_dir();
    if port_open() {
        let (state, detail) = if backend_supports_current_api() {
            ("external", format!("reusing compatible backend already listening on {}", BACKEND_URL))
        } else {
            ("failed", format!("A process is already listening on {}. Close the older or incompatible backend, then restart Raphael.", BACKEND_URL))
        };
        return Backend { child: None, status: BackendStatus { state, url: BACKEND_URL, detail } };
    }

    let db_path = dir.join("runtime.db");
    let workspace = dir.join("workspace");
    let log_path = dir.join("backend.log");
    if let Err(err) = std::fs::create_dir_all(&workspace) {
        return Backend {
            child: None,
            status: BackendStatus {
                state: "failed",
                url: BACKEND_URL,
                detail: format!("cannot create data dir {}: {}", dir.display(), err),
            },
        };
    }
    let fixed_args = vec![
        "--host".to_string(),
        BACKEND_HOST.to_string(),
        "--port".to_string(),
        BACKEND_PORT.to_string(),
        "--db".to_string(),
        db_path.to_string_lossy().into_owned(),
        "--workspace".to_string(),
        workspace.to_string_lossy().into_owned(),
        "--managed-stdin".to_string(),
    ];

    // Direct `python -m` spawns first, console script last: pip and
    // Store launchers re-spawn Python as a grandchild, so a direct
    // spawn keeps the child handle closest to the port binder. A candidate
    // must answer authenticated health before it becomes managed.
    let repo_root = repository_root();
    let candidates = backend_launch::candidates(repo_root.as_deref(), &fixed_args);
    if repo_root.is_some() {
        eprintln!("Starting backend from checked-out repository source.");
    }

    let started = Instant::now();
    let mut tried: Vec<String> = Vec::new();
    for (index, (program, args)) in candidates.iter().enumerate() {
        if started.elapsed() >= STARTUP_BUDGET {
            break;
        }
        tried.push(program.clone());
        let timeout = if index == 0 {
            PRIMARY_STARTUP_TIMEOUT
        } else {
            FALLBACK_STARTUP_TIMEOUT
        };
        let deadline = (started + STARTUP_BUDGET).min(Instant::now() + timeout);
        startup_log(&log_path, program, "starting backend");
        match launch_candidate(program, args, &log_path, repo_root.as_deref()) {
            Ok(mut child) => {
                let ready = backend_launch::wait_for_ready(&mut child, deadline, POLL_STEP, || {
                    managed_backend_ready(&dir)
                });
                if let Err(err) = ready {
                    startup_log(&log_path, program, &err.to_string());
                    if let Err(cleanup) = force_stop_child(&mut child) {
                        startup_log(&log_path, program, &cleanup.to_string());
                        return Backend {
                            child: Some(child),
                            status: BackendStatus {
                                state: "failed",
                                url: BACKEND_URL,
                                detail: format!("Could not stop the backend after a startup failure. Check {} and restart Raphael.", log_path.display()),
                            },
                        };
                    }
                    if port_open() {
                        startup_log(&log_path, program, "the backend port is now occupied");
                        break;
                    }
                } else {
                    let pid = child.id();
                    startup_log(&log_path, program, "authenticated health check passed");
                    return Backend {
                        child: Some(child),
                        status: BackendStatus {
                            state: "managed",
                            url: BACKEND_URL,
                            detail: format!(
                                "started '{}' (pid {}); logs at {}",
                                program,
                                pid,
                                log_path.display()
                            ),
                        },
                    };
                }
            }
            Err(err) => startup_log(&log_path, program, &format!("could not launch: {err}")),
        }
    }
    Backend {
        child: None,
        status: BackendStatus {
            state: "failed",
            url: BACKEND_URL,
            detail: format!(
                "Could not start the Python backend (tried: {}). Check {} for startup details. Install the project dependencies in the repository environment with 'uv sync' and restart Raphael.",
                tried.join(", "), log_path.display()
            ),
        },
    }
}

fn stop_managed_backend(state: &Arc<Mutex<Backend>>) {
    let Some(mut child) = state.lock().unwrap_or_else(|err| err.into_inner()).child.take() else {
        return;
    };
    let log_path = data_dir().join("backend.log");
    drop(child.stdin.take());
    match backend_launch::wait_for_exit(&mut child, SHUTDOWN_TIMEOUT, POLL_STEP) {
        Ok(Some(status)) if status.success() => {
            startup_log(&log_path, "shutdown", "managed backend exited cleanly");
        }
        Ok(Some(status)) => {
            startup_log(&log_path, "shutdown", &format!("managed backend exited with {status}"));
        }
        result => {
            startup_log(&log_path, "shutdown", &format!("graceful shutdown did not finish ({result:?}); stopping managed process tree"));
            if let Err(err) = force_stop_child(&mut child) {
                startup_log(&log_path, "shutdown", &format!("could not confirm backend exit: {err}"));
            }
        }
    }
}

fn main() {
    let backend = ensure_backend();
    if let Some(ref child) = backend.child {
        eprintln!("AI Ecosystem backend: {}", child.id());
    } else {
        eprintln!(
            "AI Ecosystem backend: {} ({})",
            backend.status.state, backend.status.detail
        );
    }
    let shared = Arc::new(Mutex::new(backend));
    let app = tauri::Builder::default()
        .manage(BackendState(shared.clone()))
        .invoke_handler(tauri::generate_handler![
            backend_status,
            backend_api_credential,
            model_credentials::store_groq_credential
        ])
        .build(tauri::generate_context!())
        .expect("failed to build Raphael desktop shell");
    // Let Windows close the window and return from the UI loop before waiting
    // for the backend. Tauri's run() exits the process without returning.
    let exit_code = app.run_return(|_, _| {});
    stop_managed_backend(&shared);
    std::process::exit(exit_code);
}
