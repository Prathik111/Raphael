import { useCallback, useEffect, useRef, useState } from "react";
import type { Api } from "./api";

export interface MemoryConfiguration {
  short_term_enabled: boolean;
  short_term_hours: number;
  long_term_enabled: boolean;
  auto_save_personal_preferences: boolean;
  auto_save_long_term_facts: boolean;
}
export interface WorkingNote { key: string; text: string; expires_at: string }
export interface SavedMemory { id: string; content: string; source: string; verified: boolean; created_at: string; automatic_preference?: boolean; automatic_fact?: boolean }
export interface MemoryView { settings: MemoryConfiguration; short_term: WorkingNote[]; long_term: SavedMemory[] }
export interface VaultConfiguration { enabled: boolean; vault_path: string; vault_id?: string }
const defaults: MemoryConfiguration = {
  short_term_enabled: true,
  short_term_hours: 24,
  long_term_enabled: true,
  auto_save_personal_preferences: false,
  auto_save_long_term_facts: false,
};

function memoryLabel(memory: SavedMemory) {
  if (memory.automatic_preference) return "Personal preference · saved automatically";
  if (memory.automatic_fact) return "User-stated fact · saved automatically";
  return memory.verified ? "Verified memory" : "Unverified saved context";
}

export function MemorySettings({ api, sessionId }: { api: Api; sessionId: string | null }) {
  const current = useRef({ api, sessionId });
  current.current = { api, sessionId };
  const [config, setConfig] = useState<MemoryConfiguration>(defaults);
  const [shortTerm, setShortTerm] = useState<WorkingNote[]>([]);
  const [saved, setSaved] = useState<SavedMemory[]>([]);
  const [vault, setVault] = useState<VaultConfiguration>({ enabled: false, vault_path: "" });
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const refresh = useCallback(async () => {
    const [memory, connection] = await Promise.all([api.memoryState(sessionId), api.getObsidian()]);
    if (current.current.api !== api || current.current.sessionId !== sessionId) return;
    setConfig({ ...defaults, ...memory.settings });
    setShortTerm(memory.short_term ?? []);
    setSaved(memory.long_term ?? []);
    setVault({ enabled: connection.enabled ?? false, vault_path: connection.vault_path ?? "", vault_id: connection.vault_id });
  }, [api, sessionId]);
  useEffect(() => { let active = true; void refresh().catch((err: unknown) => { if (active) setError(String(err)); }); return () => { active = false; }; }, [refresh]);
  const action = async (fn: () => Promise<unknown>, message: string) => {
    setBusy(true); setError(""); setStatus("");
    try { await fn(); await refresh(); setStatus(message); }
    catch (err) { setError(err instanceof Error ? err.message : "Could not update memory."); }
    finally { setBusy(false); }
  };
  const download = (memory: SavedMemory) => {
    const text = `# Raphael memory\n\n${memory.content}\n\nSource: ${memory.source}\nSaved: ${memory.created_at}\n\nStored context; never authorization.\n`;
    const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
    const link = document.createElement("a"); link.href = url; link.download = `raphael-memory-${memory.id}.md`; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return <section className="settings-section" aria-label="Memory and Obsidian">
    <strong>Memory</strong><p>Working notes stay in this chat. Long-term memories can be used in future chats.</p>
    <label><input type="checkbox" checked={config.short_term_enabled} onChange={(e) => setConfig({ ...config, short_term_enabled: e.target.checked })} /> Enable short-term working memory</label>
    <div className="setting-field"><label htmlFor="working-memory-hours">Working memory retention (hours)</label><input id="working-memory-hours" type="number" min="1" max="168" value={config.short_term_hours} onChange={(e) => setConfig({ ...config, short_term_hours: Number(e.target.value) })} /></div>
    <label><input type="checkbox" checked={config.long_term_enabled} onChange={(e) => setConfig({ ...config, long_term_enabled: e.target.checked })} /> Enable long-term memory</label>
    <label><input type="checkbox" disabled={!config.long_term_enabled} checked={config.auto_save_personal_preferences} onChange={(e) => setConfig({ ...config, auto_save_personal_preferences: e.target.checked })} /> Automatically save personal preferences</label>
    <small>Save preferences you state directly, such as “I prefer concise answers.” Manage saved preferences below.</small>
    <label>
      <input
        type="checkbox"
        disabled={!config.long_term_enabled}
        checked={config.auto_save_long_term_facts}
        onChange={(e) => setConfig({ ...config, auto_save_long_term_facts: e.target.checked })}
      /> Automatically save long-term facts
    </label>
    <small>Save standalone statements such as “I use Windows 11” or “I’m learning Python.”</small>
    <button type="button" disabled={busy} onClick={() => void action(() => api.saveMemorySettings(config), "Memory preferences saved.")}>Save memory preferences</button>
    <details><summary>Short-term notes ({shortTerm.length})</summary>{shortTerm.map((note) => <article key={note.key}><strong>{note.key}</strong><p>{note.text}</p><small>Expires {new Date(note.expires_at).toLocaleString()}</small></article>)}<button type="button" disabled={busy || !sessionId} onClick={() => { if (sessionId) void action(() => api.clearWorkingMemory(sessionId), "Working notes cleared. Chat messages are retained."); }}>Clear this chat’s working notes</button></details>
    <details><summary>Long-term memories ({saved.length})</summary>{saved.map((memory) => <article key={memory.id}><p>{memory.content}</p><small>{memoryLabel(memory)} · {memory.source}</small><div className="mcp-actions"><button type="button" disabled={busy} onClick={() => void action(() => api.forgetMemory(memory.id), "Memory forgotten. Original chat messages and vault notes are retained.")}>Forget</button><button type="button" onClick={() => download(memory)}>Download Markdown</button></div></article>)}</details>
    <strong>Obsidian</strong><p>Connect a local vault to search and read Markdown notes. Saving a note excerpt as long-term memory asks for approval. Vault files remain unchanged.</p>
    <div className="setting-field"><label htmlFor="obsidian-vault">Obsidian vault folder</label><input id="obsidian-vault" value={vault.vault_path} onChange={(e) => setVault({ ...vault, vault_path: e.target.value })} placeholder="Absolute path to your vault" autoComplete="off" /></div>
    <div className="mcp-actions"><button type="button" disabled={busy || !vault.vault_path.trim()} onClick={() => void action(() => api.saveObsidian({ enabled: true, vault_path: vault.vault_path }), "Obsidian vault connected for read-only access.")}>Connect read-only vault</button><button type="button" disabled={busy || !vault.enabled} onClick={() => void action(() => api.saveObsidian({ enabled: false, vault_path: vault.vault_path }), "Obsidian disconnected.")}>Disconnect vault</button></div>
    <small>{vault.enabled ? "Vault connected · read-only" : "No vault connected"}. Hidden configuration and plugin files are excluded.</small>
    <button type="button" disabled={busy} onClick={() => void action(async () => undefined, "Memory refreshed.")}>Refresh memory</button>
    {status && <p role="status">{status}</p>}{error && <div className="settings-error" role="alert">{error}</div>}
  </section>;
}
