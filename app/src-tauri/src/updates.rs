use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Manager, State};
use tauri_plugin_updater::{Update, UpdaterExt};
use tokio::sync::Mutex;

use crate::engine::Engine;

#[derive(Default)]
pub struct PendingUpdate(Mutex<Option<Update>>);

#[derive(Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum UpdateStatus {
    Disabled,
    Current,
    Available { version: String },
}

#[tauri::command]
pub async fn check_app_update(
    app: AppHandle,
    pending: State<'_, PendingUpdate>,
) -> Result<UpdateStatus, String> {
    if !app.config().plugins.0.contains_key("updater") {
        return Ok(UpdateStatus::Disabled);
    }

    let mut pending = pending
        .0
        .try_lock()
        .map_err(|_| "An update is already in progress.")?;
    *pending = None;
    *pending = app
        .updater_builder()
        .timeout(Duration::from_secs(15))
        // The default hook hides the window before Windows launches the installer.
        // Leave it visible so a failed launch or canceled UAC prompt can be retried.
        .on_before_exit(|| {})
        .build()
        .map_err(|err| err.to_string())?
        .check()
        .await
        .map_err(|err| err.to_string())?;

    Ok(match pending.as_ref() {
        Some(update) => UpdateStatus::Available {
            version: update.version.clone(),
        },
        None => UpdateStatus::Current,
    })
}

#[tauri::command]
pub async fn install_app_update(
    app: AppHandle,
    pending: State<'_, PendingUpdate>,
    version: String,
) -> Result<(), String> {
    let mut pending = pending
        .0
        .try_lock()
        .map_err(|_| "An update is already in progress.")?;
    let mut update = pending
        .take_if(|update| update.version == version)
        .ok_or("Check for updates again before installing.")?;

    update.timeout = Some(Duration::from_secs(600));
    // Tauri verifies the signature during download. Once verified, release the
    // engine executable before the Windows installer replaces the sidecar.
    let bytes = update
        .download(|_, _| {}, || {})
        .await
        .map_err(|err| err.to_string())?;
    let engine = app.state::<Engine>();
    let result = engine
        .with_engine_stopped(&app, async move {
            tokio::task::spawn_blocking(move || update.install(bytes)).await
        })
        .await
        .map_err(|err| err.message)
        .and_then(|joined| joined.map_err(|err| err.to_string()))
        .and_then(|installed| installed.map_err(|err| err.to_string()));
    if result.is_err() {
        let _ = engine.ensure_started(&app).await;
    }
    result
}
