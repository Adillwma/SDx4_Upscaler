//! Installs the engine on first start.
//!
//! PyTorch for NVIDIA cards is several gigabytes, too big for an installer, and
//! the right build depends on the computer. So the installer carries `uv`, the
//! engine and a list of pinned versions, and uv fetches the matching build.

use std::fs;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use serde::Serialize;
use tauri::path::BaseDirectory;
use tauri::{AppHandle, Emitter, Manager, State};

use crate::engine::{hide_window, Engine};

#[derive(Default)]
struct Progress {
    busy: bool,
    cancelled: bool,
    child: Option<Child>,
}

#[derive(Default)]
pub struct Setup(Mutex<Progress>);

impl Setup {
    pub fn cancel(&self) {
        let mut progress = self.0.lock().unwrap();
        progress.cancelled = true;
        if let Some(child) = progress.child.as_mut() {
            let _ = child.kill();
        }
    }
}

#[derive(Serialize)]
pub struct Status {
    installed: bool,
    /// An engine from an earlier version of the app is there to build on.
    update: bool,
    /// False for a build without the bundled engine files (a developer build).
    can_install: bool,
}

fn engine_dir(app: &AppHandle) -> Option<PathBuf> {
    Some(app.path().app_local_data_dir().ok()?.join("engine"))
}

fn python_in(venv: &Path) -> PathBuf {
    if cfg!(windows) {
        venv.join("Scripts").join("python.exe")
    } else {
        venv.join("bin").join("python")
    }
}

/// The Python to run the engine with, if it is installed and up to date.
pub fn python(app: &AppHandle) -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("SDX4_ENGINE_PYTHON") {
        return Some(path.into());
    }
    if cfg!(debug_assertions) {
        let checkout = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../engine/.venv");
        let python = python_in(&checkout);
        if python.is_file() {
            return Some(python);
        }
    }
    let dir = engine_dir(app)?;
    // Written last, so an interrupted installation doesn't count.
    let installed = fs::read_to_string(dir.join("installed")).ok()?;
    let python = python_in(&dir.join("venv"));
    (installed == fingerprint(app)? && python.is_file()).then_some(python)
}

fn resource(app: &AppHandle, name: &str) -> Option<PathBuf> {
    let path = app
        .path()
        .resolve(format!("resources/engine/{name}"), BaseDirectory::Resource)
        .ok()?;
    path.exists().then_some(path)
}

/// Identifies the bundled engine, so an app update also updates the engine.
fn fingerprint(app: &AppHandle) -> Option<String> {
    fs::read_to_string(resource(app, "fingerprint.txt")?).ok()
}

fn wheel(app: &AppHandle) -> Option<PathBuf> {
    fs::read_dir(resource(app, "")?)
        .ok()?
        .filter_map(|entry| Some(entry.ok()?.path()))
        .find(|path| path.extension().is_some_and(|e| e == "whl"))
}

fn uv() -> Option<PathBuf> {
    let name = if cfg!(windows) {
        "sdx4-uv.exe"
    } else {
        "sdx4-uv"
    };
    let path = std::env::current_exe().ok()?.parent()?.join(name);
    path.is_file().then_some(path)
}

#[tauri::command]
pub fn setup_status(app: AppHandle) -> Status {
    Status {
        installed: python(&app).is_some(),
        update: engine_dir(&app).is_some_and(|dir| python_in(&dir.join("venv")).is_file()),
        can_install: uv().is_some() && wheel(&app).is_some() && fingerprint(&app).is_some(),
    }
}

#[tauri::command]
pub async fn setup_run(app: AppHandle) -> Result<(), String> {
    {
        let setup = app.state::<Setup>();
        let mut progress = setup.0.lock().unwrap();
        if progress.busy {
            return Err("Setup is already running.".into());
        }
        *progress = Progress {
            busy: true,
            ..Default::default()
        };
    }
    app.state::<Engine>().kill();
    let worker = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || install(&worker))
        .await
        .map_err(|e| e.to_string())
        .and_then(|r| r);
    let setup = app.state::<Setup>();
    let mut progress = setup.0.lock().unwrap();
    progress.busy = false;
    progress.child = None;
    if progress.cancelled {
        return Err("cancelled".into());
    }
    result
}

#[tauri::command]
pub fn setup_cancel(setup: State<Setup>) {
    setup.cancel();
}

fn install(app: &AppHandle) -> Result<(), String> {
    let missing = "This build doesn't include the engine. Please reinstall the app.";
    let uv = uv().ok_or(missing)?;
    let wheel = wheel(app).ok_or(missing)?;
    let requirements = resource(app, "requirements.txt").ok_or(missing)?;
    let fingerprint = fingerprint(app).ok_or(missing)?;
    let dir = engine_dir(app).ok_or("The app data folder could not be found.")?;
    let venv = dir.join("venv");
    fs::create_dir_all(&dir).map_err(|e| format!("{} can't be written: {e}", dir.display()))?;
    let _ = fs::remove_file(dir.join("installed"));

    let base = || {
        let mut command = Command::new(&uv);
        command
            .env("UV_CACHE_DIR", dir.join("cache"))
            .env("UV_PYTHON_INSTALL_DIR", dir.join("python"))
            .env("UV_PYTHON_PREFERENCE", "only-managed")
            .env("UV_NO_CONFIG", "1")
            .env_remove("VIRTUAL_ENV");
        command
    };
    let fill = || {
        run(
            app,
            base()
                .args(["pip", "install", "--torch-backend", "auto"])
                // The version alone doesn't tell whether the engine changed.
                .args(["--reinstall-package", "sdx4-engine", "--python"])
                .arg(python_in(&venv))
                .arg("--requirements")
                .arg(&requirements)
                .arg(&wheel),
        )
    };
    // Updating in place only downloads what changed, not all of PyTorch.
    let updated = python_in(&venv).is_file() && fill().is_ok();
    if !updated {
        run(
            app,
            base()
                .args(["venv", "--clear", "--python", "3.12"])
                .arg(&venv),
        )?;
        fill()?;
    }
    fs::write(dir.join("installed"), fingerprint).map_err(|e| e.to_string())?;
    // Kept until now so that a failed setup can continue where it stopped.
    let _ = fs::remove_dir_all(dir.join("cache"));
    Ok(())
}

/// Runs uv, sending each line it prints to the window.
fn run(app: &AppHandle, command: &mut Command) -> Result<(), String> {
    let setup = app.state::<Setup>();
    let stderr = {
        let mut progress = setup.0.lock().unwrap();
        if progress.cancelled {
            return Err("cancelled".into());
        }
        let mut child = hide_window(command)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("The installer could not be started: {e}"))?;
        let stderr = child.stderr.take().expect("stderr is piped");
        progress.child = Some(child);
        stderr
    };
    let mut tail = Vec::new();
    for line in BufReader::new(stderr).lines().map_while(Result::ok) {
        let _ = app.emit("setup-log", &line);
        tail.push(line);
        if tail.len() > 12 {
            tail.remove(0);
        }
    }
    let mut child = setup.0.lock().unwrap().child.take().expect("still running");
    let status = child.wait().map_err(|e| e.to_string())?;
    if status.success() {
        Ok(())
    } else {
        Err(tail.join("\n"))
    }
}
