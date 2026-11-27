import { useEffect, useState } from "react";
import type { Api } from "./api";

export function FileSearchSettings({ api }: { api: Api }) {
  const [folders, setFolders] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoaded(false);
    setStatus("");
    setError("");
    void api.getFileSearch().then((settings) => {
      if (!active) return;
      setFolders(settings.folders.join("\n"));
      setLoaded(true);
    }).catch((err: unknown) => {
      if (active) setError(err instanceof Error ? err.message : "Could not load file search settings.");
    });
    return () => { active = false; };
  }, [api]);

  const save = async () => {
    setSaving(true);
    setError("");
    setStatus("");
    try {
      const next = folders.split(/\r?\n/).map((folder) => folder.trim()).filter(Boolean);
      const saved = await api.saveFileSearch(next);
      setFolders(saved.folders.join("\n"));
      setStatus(saved.folders.length ? "Allowed folders saved." : "File search access cleared.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save file search settings.");
    } finally {
      setSaving(false);
    }
  };

  return <section className="settings-section mcp-settings" aria-label="File search">
    <strong>File search</strong>
    <p>Let Raphael find filenames and return paths within the folders you choose. Searches require approval.</p>
    <div className="setting-field">
      <label htmlFor="file-search-folders">Allowed folders</label>
      <textarea id="file-search-folders" disabled={!loaded || saving} value={folders}
        onChange={(event) => { setFolders(event.target.value); setStatus(""); }} spellCheck={false} />
      <small>Enter one full local folder path per line. Clear the list and save to remove access.</small>
    </div>
    <button type="button" className="ghost" disabled={!loaded || saving} onClick={() => void save()}>
      {saving ? "Saving folders…" : "Save file search folders"}
    </button>
    {status && <p role="status">{status}</p>}
    {error && <p className="settings-error" role="alert">{error}</p>}
  </section>;
}
