import type { McpConfig, ServerView, Suggestion, Community } from "./McpSettings";
import type { MemoryView, MemoryConfiguration, VaultConfiguration } from "./MemorySettings";
const DEFAULT_BASE = "http://127.0.0.1:8765";
const STORAGE_KEY = "ai-eco-backend-url";
const MODEL_SETTINGS_KEY = "raphael-model-settings";
export const GROQ_ENDPOINT = "https://api.groq.com/openai/v1";

export function canStoreGroqCredential(base: string): boolean {
  try {
    const {hostname} = new URL(base);
    return Boolean(window.__TAURI__?.core) && ["localhost", "127.0.0.1", "[::1]"].includes(hostname);
  } catch {
    return false;
  }
}

export async function storeGroqCredential(value: string): Promise<void> {
  const core = window.__TAURI__?.core;
  if (!core) throw new Error("Open Raphael for Windows to save your Groq key.");
  try {
    await core.invoke<void>("store_groq_credential", {value});
  } catch {
    throw new Error("Could not save the Groq key in Windows Credential Manager.");
  }
}

export interface ModelSettings {
  provider: "ollama" | "openai-compatible" | "groq";
  endpoint: string;
  model: string;
  subagent_model: string;
  review_model: string;
  tool_mode: "auto" | "native" | "json";
  temperature: number;
  top_p: number;
  top_k: number;
  repeat_penalty: number;
  num_ctx: number;
  num_predict: number;
  timeout_s: number;
  think: boolean;
  stream_output?: boolean;
  api_key_env?: string;
  allow_remote?: boolean;
  allow_personal?: boolean;
  auto_discover?: boolean;
  schema_mode?: "json_object" | "json_schema" | "none";
  fallback_model?: string;
}

interface ModelSettingsStatus extends ModelSettings {
  settings_persisted?: boolean;
  groq_credential_configured?: boolean;
  startup_error?: string;
}

export interface OllamaModelList {
  provider: ModelSettings["provider"];
  endpoint: string;
  connected: boolean;
  models: string[];
}

export interface AgentReadiness {
  model: string;
  passed: number;
  total: number;
  cases: {name: string; passed: boolean; tool_calls: number; verification: string}[];
  scope: string;
}

export const DEFAULT_MODEL_SETTINGS: ModelSettings = {
  provider: "ollama",
  endpoint: "http://127.0.0.1:11434",
  model: "",
  subagent_model: "",
  review_model: "",
  tool_mode: "auto",
  temperature: 0.7,
  top_p: 0.9,
  top_k: 40,
  repeat_penalty: 1.1,
  num_ctx: 8192,
  num_predict: 1024,
  timeout_s: 180,
  think: false,
};

export function readStoredModelSettings(): ModelSettings | null {
  try {
    const raw = window.localStorage.getItem(MODEL_SETTINGS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ModelSettings>;
    return {
      ...DEFAULT_MODEL_SETTINGS,
      ...parsed,
      provider: parsed.provider === "groq" || parsed.provider === "openai-compatible" ? parsed.provider : "ollama",
      endpoint: parsed.provider === "groq" ? GROQ_ENDPOINT : typeof parsed.endpoint === "string" ? parsed.endpoint : DEFAULT_MODEL_SETTINGS.endpoint,
      ...(parsed.provider === "groq" ? {api_key_env: "GROQ_API_KEY"} : {}),
      model: typeof parsed.model === "string" ? parsed.model : "",
    };
  } catch {
    return null;
  }
}

export function clearStoredModelSettings(): void {
  try {
    window.localStorage.removeItem(MODEL_SETTINGS_KEY);
  } catch {
    // The backend remains authoritative if browser storage is unavailable.
  }
}

function sanitizeBase(raw: string): string {
  const value = raw.trim().replace(/\/$/, "");
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error("Backend URL is invalid");
  }
  const host = url.hostname.toLowerCase();
  const loopback = host === "127.0.0.1" || host === "localhost" || host === "[::1]";
  if (url.protocol !== "https:" && !loopback) {
    throw new Error("Remote backends must use HTTPS");
  }
  if (!loopback && !url.hostname) throw new Error("Backend host is required");
  return url.toString().replace(/\/$/, "");
}

export function defaultBase(): string {
  return DEFAULT_BASE;
}

export function loadBase(): string {
  try {
    const params = new URLSearchParams(window.location.search);
    const fromQuery = params.get("api");
    if (fromQuery) return sanitizeBase(fromQuery);
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored) return sanitizeBase(stored);
  } catch {
    // Invalid or unavailable persistence falls back to the safe loopback default.
  }
  return DEFAULT_BASE;
}

export function saveBase(url: string): void {
  const safe = sanitizeBase(url);
  try {
    window.localStorage.setItem(STORAGE_KEY, safe);
  } catch {
    // The current runtime keeps using the edited value even without storage.
  }
}

export interface TaskView {
  task_id: string;
  title: string;
  state: string;
  created_at: string;
  completed: boolean;
  session_id?: string;
}

export interface ConversationView { session_id: string; title: string; active_task: string | null; created_at: string }
export interface ConversationMessage { seq: number; task_id: string; created_at: string; message: { role: string; content: string; internal?: boolean; name?: string; tool_calls?: { id: string; name: string; arguments: Record<string, unknown> }[] } }

export interface TaskStatus {
  task_id: string;
  state: string;
  next: string[];
}

export interface TaskEvent {
  seq: number;
  type: string;
  task_id: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface TaskResult {
  task_id: string;
  status: string;
  summary: string;
  reply: string;
  step_states: Record<string, string>;
  verification_status: string;
  memory_ids: string[];
  evidence: string[];
  timings: Record<string, number>;
  error: string;
  sources?: { title: string; origin: string; url: string }[];
  termination_unknown?: boolean;
}

export interface ModelInfo {
  provider_id: string;
  capabilities: Record<string, unknown>;
}

export interface SkillInfo {
  name: string;
  version: string;
  status: string;
}

export interface ApprovalView {
  id: string;
  task_id: string;
  tool: string;
  arguments: Record<string, unknown>;
  risk: string;
  reason: string;
  policy: string;
  status: string;
  created_at: string;
  expires_at: string | null;
}

export interface BackendStatus {
  state: "managed" | "external" | "failed" | "unknown";
  url: string;
  detail: string;
}

declare global {
  interface Window {
    __TAURI__?: {
      core: {
        invoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T>;
      };
    };
  }
}

export async function backendStatus(): Promise<BackendStatus | null> {
  try {
    const core = window.__TAURI__?.core;
    if (!core) return null;
    return await core.invoke<BackendStatus>("backend_status");
  } catch {
    return null;
  }
}

// Session-only credential. Prefer Tauri IPC; never persist bearer tokens in renderer storage.
let apiCredential: string | null = null;

export function setApiCredential(credential: string | null): void {
  apiCredential = credential && credential.trim() ? credential.trim() : null;
}

export function loadApiCredential(): string | null {
  return apiCredential;
}

export async function fetchBackendCredential(): Promise<string | null> {
  try {
    const core = window.__TAURI__?.core;
    if (!core) return loadApiCredential();
    const credential = await core.invoke<string>("backend_api_credential");
    setApiCredential(credential);
    return credential;
  } catch {
    return loadApiCredential();
  }
}

export class BackendError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(base: string, path: string, init?: RequestInit): Promise<T> {
  const safeBase = sanitizeBase(base);
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const credential = loadApiCredential();
  if (credential) headers.Authorization = `Bearer ${credential}`;

  let response: Response;
  try {
    response = await fetch(`${safeBase}${path}`, {
      ...init,
      headers: { ...headers, ...((init?.headers as Record<string, string>) ?? {}) },
    });
  } catch (err) {
    throw new Error(`Cannot reach the backend at ${safeBase}.`, { cause: err });
  }
  if (!response.ok) {
    const detail = await response.text();
    if (response.status === 404 && detail.includes('"unknown route"')) {
      throw new BackendError(
        404,
        "The backend at " + safeBase + " does not support " + path + ". It is likely an older Raphael process. Close the old backend and restart Raphael so the updated settings routes can load.",
      );
    }
    let message = `${response.status}: ${detail}`;
    try {
      const payload = JSON.parse(detail);
      if (typeof payload?.message === "string" && payload.message) message = payload.message;
    } catch {
      // Some older backends return an HTTP error page instead of JSON.
    }
    throw new BackendError(response.status, message);
  }
  return (await response.json()) as T;
}

export function makeApi(base: string) {
  const safeBase = sanitizeBase(base);
  return {
    base: safeBase,
    mcpServers: () => request<{ servers: ServerView[] }>(safeBase, "/mcp/servers"),
    getFileSearch: () => request<{ folders: string[] }>(safeBase, "/settings/file-search"),
    saveFileSearch: (folders: string[]) => request<{ folders: string[] }>(safeBase, "/settings/file-search", {
      method: "POST", body: JSON.stringify({ folders }),
    }),
    discoverMcp: () => request<{ discovered: Suggestion[]; warnings: string[]; community: Community[] }>(safeBase, "/mcp/discover"),
    saveMcp: (config: McpConfig) => request<{ servers: ServerView[] }>(safeBase, "/mcp/servers", { method: "POST", body: JSON.stringify(config) }),
    memoryState: (sessionId: string | null) => request<MemoryView>(safeBase, `/memory${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`),
    saveMemorySettings: (settings: MemoryConfiguration) => request<MemoryConfiguration>(safeBase, "/settings/memory", { method: "POST", body: JSON.stringify(settings) }),
    clearWorkingMemory: (sessionId: string) => request<{cleared: boolean}>(safeBase, "/memory/clear", { method: "POST", body: JSON.stringify({session_id: sessionId}) }),
    forgetMemory: (memoryId: string) => request<{forgotten: boolean}>(safeBase, "/memory/forget", { method: "POST", body: JSON.stringify({memory_id: memoryId}) }),
    getObsidian: () => request<VaultConfiguration>(safeBase, "/settings/obsidian"),
    saveObsidian: (settings: VaultConfiguration) => request<VaultConfiguration>(safeBase, "/settings/obsidian", { method: "POST", body: JSON.stringify({enabled: settings.enabled, vault_path: settings.vault_path}) }),
    enableMcp: (id: string) => request<{ servers: ServerView[] }>(safeBase, "/mcp/enable", { method: "POST", body: JSON.stringify({ id, approved: true }) }),
    disableMcp: (id: string) => request<{ servers: ServerView[] }>(safeBase, "/mcp/disable", { method: "POST", body: JSON.stringify({ id }) }),
    health: () => request<{ status: string }>(safeBase, "/health"),
    getModelSettings: () => request<ModelSettingsStatus>(safeBase, "/settings/model"),
    saveModelSettings: (settings: ModelSettings, ifUnsaved = false) => request<ModelSettings>(safeBase, "/settings/model", {
      method: "POST", body: JSON.stringify(ifUnsaved ? {...settings, if_unsaved: true} : settings),
    }),
    discoverModels: (settings: ModelSettings) => request<OllamaModelList>(safeBase, "/settings/model/discover", { method: "POST", body: JSON.stringify(settings) }),
    checkModelAgent: (settings: ModelSettings) => request<AgentReadiness>(safeBase, "/settings/model/agent-check", { method: "POST", body: JSON.stringify(settings) }),
    checkpoints: (id: string) => request<{id: string; path: string; changed: boolean; can_restore: boolean; restored: boolean}[]>(safeBase, `/tasks/${id}/checkpoints`),
    restoreCheckpoint: (task: string, checkpoint: string) => request<{restored: boolean}>(safeBase, `/tasks/${task}/checkpoints/${checkpoint}/restore`, {method: "POST", body: "{}"}),
    draft: (id: string) => request<{ text: string; verified: false }>(safeBase, `/tasks/${id}/draft`),
    inference: (id: string) => request<{ attempts: Record<string, unknown>[] }>(safeBase, `/tasks/${id}/inference`),
    learningFeedback: () => request<{ mode: string; proposals: unknown[]; automatic_adoption: boolean }>(safeBase, "/learning/feedback"),
    ollamaModels: (endpoint: string) =>
      request<OllamaModelList>(safeBase, `/settings/ollama/models?endpoint=${encodeURIComponent(endpoint)}`),
    conversations: () => request<ConversationView[]>(safeBase, "/conversations"),
    conversationMessages: (id: string) => request<ConversationMessage[]>(safeBase, `/conversations/${encodeURIComponent(id)}/messages`),
    reconcileConversation: (id: string) => request<{ reconciled: boolean }>(safeBase, `/conversations/${encodeURIComponent(id)}/reconcile`, { method: "POST", body: JSON.stringify({ confirmed_stopped: true }) }),
    submitGoal: (goal: string, session_id?: string, success_criteria?: { kind: "artifact"; path: string; contains: string; min_bytes: number }[], checkpoint_paths?: string[]) => request<TaskView>(safeBase, "/tasks", {
      method: "POST", body: JSON.stringify({ goal, session_id, success_criteria, checkpoint_paths }),
    }),
    listTasks: () => request<TaskView[]>(safeBase, "/tasks"),
    getTask: (id: string) => request<TaskView>(safeBase, `/tasks/${id}`),
    getTaskStatus: (id: string) => request<TaskStatus>(safeBase, `/tasks/${id}/status`),
    taskResult: (id: string) => request<TaskResult>(safeBase, `/tasks/${id}/result`),
    cancelTask: (id: string) => request<TaskView>(safeBase, `/tasks/${id}/cancel`, { method: "POST" }),
    taskEvents: (id: string, since = 0) => request<TaskEvent[]>(safeBase, `/tasks/${id}/events?since=${since}`),
    agentStatus: () => request<{ tasks: Record<string, number>; subagents: { id: string; name: string; status: string }[]; subagent_count: number; active_subagents?: number }>(safeBase, "/agents/status"),
    awareness: () => request<Record<string, unknown>>(safeBase, "/awareness"),
    models: () => request<ModelInfo[]>(safeBase, "/models"),
    skills: () => request<SkillInfo[]>(safeBase, "/skills"),
    approvals: () => request<ApprovalView[]>(safeBase, "/approvals"),
    approveApproval: (id: string) =>
      request<ApprovalView>(safeBase, `/approvals/${id}/approve`, {
        method: "POST",
        body: JSON.stringify({}),
      }),
    denyApproval: (id: string) =>
      request<ApprovalView>(safeBase, `/approvals/${id}/deny`, {
        method: "POST",
        body: JSON.stringify({}),
      }),
  };
}

export type Api = ReturnType<typeof makeApi>;
