mod backend;
mod bootstrap;

#[tauri::command]
fn get_backend_url(state: tauri::State<'_, bootstrap::BootstrapState>) -> Option<String> {
    state.backend_url()
}

#[tauri::command]
fn get_bootstrap_status(
    state: tauri::State<'_, bootstrap::BootstrapState>,
) -> bootstrap::BootstrapStatusResponse {
    state.status()
}

#[tauri::command]
fn retry_bootstrap(app: tauri::AppHandle) {
    bootstrap::start_bootstrap_thread(app);
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .manage(backend::ManagedBackend::new())
        .manage(bootstrap::BootstrapState::new())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            get_backend_url,
            get_bootstrap_status,
            retry_bootstrap
        ])
        .setup(|app| {
            bootstrap::start_bootstrap_thread(app.handle().clone());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Lamina desktop shell");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            backend::shutdown_managed(app_handle);
        }
    });
}
