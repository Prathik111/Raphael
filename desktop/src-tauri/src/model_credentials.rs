use tauri::WebviewWindow;

#[cfg(windows)]
const GROQ_TARGET: &str = "Raphael:Groq";

#[tauri::command]
pub fn store_groq_credential(webview: WebviewWindow, value: String) -> Result<(), String> {
    let url = webview
        .url()
        .map_err(|_| "Could not identify the Settings window.")?;
    let local_app =
        url.scheme() == "http" && url.host_str() == Some("tauri.localhost") && url.port().is_none();
    let local_dev = cfg!(debug_assertions)
        && url.scheme() == "http"
        && url.host_str() == Some("localhost")
        && url.port() == Some(1420);
    if webview.label() != "main" || !(local_app || local_dev) {
        return Err("Open Groq Settings in the Raphael desktop app.".into());
    }

    let key = value.trim().as_bytes();
    if key.is_empty() || key.len() > 512 || !key.iter().all(u8::is_ascii_graphic) {
        return Err("Enter a valid Groq API key.".into());
    }
    #[cfg(windows)]
    return crate::windows_vault::write_credential(GROQ_TARGET, key);
    #[cfg(not(windows))]
    Err("Saving a Groq API key here requires Windows Credential Manager.".into())
}
