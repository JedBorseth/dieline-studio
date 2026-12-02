mod engine;
mod job;
#[cfg(windows)]
mod updates;

use tauri::{Manager, RunEvent};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default()
        .manage(engine::Engine::new())
        .setup(|app| {
            #[cfg(windows)]
            if app.config().plugins.0.contains_key("updater") {
                app.handle()
                    .plugin(tauri_plugin_updater::Builder::new().build())?;
            }

            // Start the engine early so the first request doesn't wait for Python.
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                if let Err(err) = handle
                    .state::<engine::Engine>()
                    .ensure_started(&handle)
                    .await
                {
                    eprintln!("[engine] failed to start: {}", err.message);
                }
            });
            Ok(())
        });
    #[cfg(windows)]
    let builder = builder
        .manage(updates::PendingUpdate::default())
        .invoke_handler(tauri::generate_handler![
            engine::engine_request,
            updates::check_app_update,
            updates::install_app_update,
        ]);
    #[cfg(not(windows))]
    let builder = builder.invoke_handler(tauri::generate_handler![engine::engine_request]);

    let app = builder
        .build(tauri::generate_context!())
        .expect("error while building Dieline Studio");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            tauri::async_runtime::block_on(handle.state::<engine::Engine>().shutdown());
        }
    });
}
