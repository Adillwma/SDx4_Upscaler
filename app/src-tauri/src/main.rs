#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod engine;
mod setup;

use tauri::{Manager, RunEvent};

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(engine::Engine::default())
        .manage(setup::Setup::default())
        .invoke_handler(tauri::generate_handler![
            engine::engine_start,
            engine::engine_send,
            engine::engine_kill,
            setup::setup_status,
            setup::setup_run,
            setup::setup_cancel,
        ])
        .build(tauri::generate_context!())
        .expect("could not start the app")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                app.state::<setup::Setup>().cancel();
                app.state::<engine::Engine>().kill();
            }
        });
}
