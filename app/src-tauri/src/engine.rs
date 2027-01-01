//! Runs the Python engine as a separate process and passes its messages on.
//!
//! The shell doesn't interpret messages. It only knows how to start the engine,
//! write a line to it, forward its lines to the window, and kill it.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};

use crate::setup;

const KEPT_LOG_LINES: usize = 40;

struct Running {
    child: Arc<Mutex<Child>>,
    stdin: ChildStdin,
    generation: u64,
}

#[derive(Default)]
struct Inner {
    running: Option<Running>,
    generation: u64,
}

#[derive(Default)]
pub struct Engine(Mutex<Inner>);

impl Engine {
    /// Runs `action` if this engine is still the one in use. A killed engine's
    /// last messages must not be mistaken for those of its replacement.
    fn if_current(&self, generation: u64, action: impl FnOnce(&mut Inner)) {
        let mut inner = self.0.lock().unwrap();
        if matches!(&inner.running, Some(r) if r.generation == generation) {
            action(&mut inner);
        }
    }

    pub fn kill(&self) {
        if let Some(running) = self.0.lock().unwrap().running.take() {
            let _ = running.child.lock().unwrap().kill();
        }
    }
}

#[derive(Clone, Serialize)]
struct Exit {
    log: String,
}

/// Stops console windows from flashing up on Windows.
pub fn hide_window(command: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
}

#[tauri::command]
pub fn engine_start(app: AppHandle, engine: State<Engine>) -> Result<(), String> {
    let mut inner = engine.0.lock().unwrap();
    if inner.running.is_some() {
        return Ok(());
    }
    let python = setup::python(&app).ok_or("The engine isn't installed.")?;
    let mut command = Command::new(python);
    command
        .args(["-m", "sdx4", "serve"])
        .env("PYTHONUTF8", "1")
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = hide_window(&mut command)
        .spawn()
        .map_err(|e| format!("The engine could not be started: {e}"))?;

    let stdin = child.stdin.take().expect("stdin is piped");
    let stdout = child.stdout.take().expect("stdout is piped");
    let stderr = child.stderr.take().expect("stderr is piped");
    let child = Arc::new(Mutex::new(child));
    inner.generation += 1;
    let generation = inner.generation;
    inner.running = Some(Running {
        child: child.clone(),
        stdin,
        generation,
    });
    drop(inner);

    let log = Arc::new(Mutex::new(VecDeque::new()));
    let log_writer = log.clone();
    let stderr_thread = thread::spawn(move || {
        for line in BufReader::new(stderr).lines().map_while(Result::ok) {
            eprintln!("[engine] {line}");
            let mut kept = log_writer.lock().unwrap();
            if kept.len() == KEPT_LOG_LINES {
                kept.pop_front();
            }
            kept.push_back(line);
        }
    });

    thread::spawn(move || {
        let engine = app.state::<Engine>();
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            engine.if_current(generation, |_| {
                let _ = app.emit("engine", line);
            });
        }
        // stdout is closed, so the process has ended or is about to.
        let _ = child.lock().unwrap().wait();
        let _ = stderr_thread.join();
        engine.if_current(generation, |inner| {
            inner.running = None;
            let log = Vec::from(log.lock().unwrap().clone()).join("\n");
            let _ = app.emit("engine-exit", Exit { log });
        });
    });
    Ok(())
}

#[tauri::command]
pub fn engine_send(engine: State<Engine>, line: String) -> Result<(), String> {
    let mut inner = engine.0.lock().unwrap();
    let running = inner.running.as_mut().ok_or("The engine isn't running.")?;
    writeln!(running.stdin, "{line}")
        .and_then(|()| running.stdin.flush())
        .map_err(|e| format!("The engine stopped responding: {e}"))
}

/// Ends the engine at once, whatever it is doing.
#[tauri::command]
pub fn engine_kill(engine: State<Engine>) {
    engine.kill();
}
