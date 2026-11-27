import { McpSettings } from "./McpSettings";
import { FileSearchSettings } from "./FileSearchSettings";
import { MemorySettings } from "./MemorySettings";
import type { ApprovalView, ConversationMessage, ConversationView } from "./api";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { makeApi, TaskView, loadBase, DEFAULT_MODEL_SETTINGS, readStoredModelSettings, clearStoredModelSettings, ModelSettings, saveBase, fetchBackendCredential, backendStatus, GROQ_ENDPOINT, canStoreGroqCredential, storeGroqCredential } from "./api";

type Chat = TaskView & { reply?: string };

const conversationChat = (item: ConversationView): Chat => ({ task_id: item.active_task ?? item.session_id, session_id: item.session_id, title: item.title, created_at: item.created_at, completed: !item.active_task, state: item.active_task ? "EXECUTING" : "COMPLETED" });

function ToolObservation({ row }: { row: ConversationMessage }) {
  let summary = "Observed tool result";
  try { summary = (JSON.parse(row.message.content) as { summary?: string }).summary ?? summary; } catch { /* text-only result */ }
  return <details className="tool-observation"><summary>{row.message.name}: {summary}</summary><pre>{row.message.content}</pre></details>;
}

function titleFor(goal: string) {
  const clean = goal.trim().replace(/\s+/g, " ");
  return clean.length > 56 ? `${clean.slice(0, 56)}…` : clean || "New conversation";
}

function verificationLabel(status: string): string {
  switch (status) {
    case "ARTIFACT_CHECKED": return "Artifact check passed";
    case "EVIDENCE_REVIEWED": return "Source excerpts checked by model";
    case "EXECUTION_ONLY": return "Tool ran; goal not independently checked";
    case "NOT_APPLICABLE": return "Answer only; no independent check";
    default: return "";
  }
}

export function App() {
  const stageRef = useRef<HTMLIFrameElement>(null);
  const [api, setApi] = useState(() => makeApi(loadBase()));
  const [chats, setChats] = useState<Chat[]>([]);
  const [active, setActive] = useState<Chat | null>(null);
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [needsReconciliation, setNeedsReconciliation] = useState(false);
  const runGeneration = useRef(0);
  const submitting = useRef(false);
  const threadEnd = useRef<HTMLDivElement>(null);
  const [retrievedSites, setRetrievedSites] = useState<string[]>([]);
  const [approvals, setApprovals] = useState<ApprovalView[]>([]);
  const [decidingApproval, setDecidingApproval] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [backendUrl, setBackendUrl] = useState(api.base);
  const [modelSettings, setModelSettings] = useState<ModelSettings>(DEFAULT_MODEL_SETTINGS);
  const appliedSettings = useRef<ModelSettings>(DEFAULT_MODEL_SETTINGS);
  const [appliedModel, setAppliedModel] = useState("");
  const [ollamaModels, setOllamaModels] = useState<string[]>([]);
  const [checkpointPaths, setCheckpointPaths] = useState("");
  const [savedCheckpoints, setSavedCheckpoints] = useState<{id: string; path: string; changed: boolean; can_restore: boolean; restored: boolean}[]>([]);
  const [completionPath, setCompletionPath] = useState("");
  const [completionText, setCompletionText] = useState("");
  const [liveDraft, setLiveDraft] = useState("");
  const [diagnostics, setDiagnostics] = useState("");
  const [connectionError, setConnectionError] = useState("");
  const [activeConnectionError, setActiveConnectionError] = useState("");
  const [providerStartupError, setProviderStartupError] = useState("");
  const groqKeyField = useRef<HTMLInputElement>(null);
  const [groqKeyConfigured, setGroqKeyConfigured] = useState(false);
  const [savingGroqKey, setSavingGroqKey] = useState(false);
  const [groqKeyRevision, setGroqKeyRevision] = useState(0);
  const canEnterGroqKey = canStoreGroqCredential(backendUrl);
  const connectionAttempt = useRef(0);
  const probeSettings = settingsOpen ? modelSettings : appliedSettings.current;
  const {endpoint: probeEndpoint, provider: probeProvider, api_key_env: probeCredentialReference} = probeSettings;
  const probeAuto = probeSettings.auto_discover !== false;
  const probeRemote = probeSettings.allow_remote === true;
  const probeBackend = settingsOpen ? backendUrl : api.base;
  const settingsStartupError = backendUrl === api.base
    && modelSettings.provider === appliedSettings.current.provider
    && modelSettings.endpoint === appliedSettings.current.endpoint ? providerStartupError : "";
  const isGroq = modelSettings.provider === "groq";
  const groqDiscoveryBlocked = isGroq && !modelSettings.allow_remote;
  const [ollamaStatus, setOllamaStatus] = useState("");
  const [settingsError, setSettingsError] = useState("");
  const [checkingOllama, setCheckingOllama] = useState(false);
  const [checkingAgent, setCheckingAgent] = useState(false);
  const [agentCheckStatus, setAgentCheckStatus] = useState("");
  const [savingSettings, setSavingSettings] = useState(false);
  const [providerReady, setProviderReady] = useState(false);
  const [authReady, setAuthReady] = useState(false);
  const [authError, setAuthError] = useState("");
  const [runtimeOverview, setRuntimeOverview] = useState<{ subagent_count: number; active: number }>({ subagent_count: 0, active: 0 });

  // The Tauri shell exposes the backend credential over local IPC. Load it before
  // issuing any HTTP request; otherwise the authenticated API correctly returns 401.
  useEffect(() => {
    let mounted = true;
    void (async () => {
      const status = await backendStatus();
      if (!mounted) return;
      if (status?.state === "failed") {
        setAuthError(status.detail);
        setError(status.detail);
        setAuthReady(true);
        return;
      }
      try {
        const credential = await fetchBackendCredential();
        if (!mounted) return;
        if (credential || !window.__TAURI__?.core) {
          setAuthError("");
        } else {
          const message = "Raphael could not load its backend credential. Restart the desktop app and make sure its managed backend is running.";
          setAuthError(message);
          setError(message);
        }
      } catch (err) {
        if (!mounted) return;
        const message = err instanceof Error ? err.message : "Could not load the backend credential.";
        setAuthError(message);
        setError(message);
      } finally {
        if (mounted) setAuthReady(true);
      }
    })();
    return () => { mounted = false; };
  }, []);

  useEffect(() => {
    if (!authReady || authError) return;
    let mounted = true;
    api.conversations().then((items) => mounted && setChats(items.slice(0, 24).map(conversationChat))).catch(() => void 0);
    return () => { mounted = false; };
  }, [api, authReady, authError]);

  useEffect(() => {
    if (!sessionId || !authReady || authError) return;
    let cancelled = false;
    const poll = async () => {
      const generation = runGeneration.current;
      if (submitting.current) return;
      try {
        const rows = await api.conversationMessages(sessionId);
        if (cancelled || generation !== runGeneration.current || submitting.current) return;
        setMessages(rows);
        const last = rows[rows.length - 1];
        if (last) {
          const task = await api.getTask(last.task_id);
          if (cancelled || generation !== runGeneration.current || submitting.current) return;
          setBusy(!task.completed);
          if (task.completed) {
            const result = await api.taskResult(task.task_id);
            if (cancelled || generation !== runGeneration.current) return;
            setNeedsReconciliation(!!result.termination_unknown);
            setVerificationStatus(result.status === "COMPLETED" ? result.verification_status : "");
          }
        }
        const domains = new Set<string>();
        for (const row of rows) {
          if (row.message.role !== "tool") continue;
          try {
            const data = JSON.parse(row.message.content) as { data?: { sources?: { origin?: string }[] } };
            for (const source of data.data?.sources ?? []) if (source.origin) domains.add(source.origin);
          } catch { /* not a source-bearing result */ }
        }
        setRetrievedSites([...domains]);
      } catch (err) { if (!cancelled) setError(err instanceof Error ? err.message : "Could not load messages"); }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), busy ? 750 : 4000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [api, sessionId, authReady, authError, busy]);

  useEffect(() => {
    if (!busy || !active) { setLiveDraft(""); return; }
    let ended = false;
    const poll = () => void api.draft(active.task_id).then((value) => { if (!ended) setLiveDraft(value.text); }).catch(() => void 0);
    poll(); const timer = window.setInterval(poll, 500);
    return () => { ended = true; window.clearInterval(timer); };
  }, [api, active?.task_id, busy]);

  useEffect(() => { threadEnd.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages.length, busy]);

  useEffect(() => {
    if (!authReady) return;
    if (authError) {
      setSettingsError(authError);
      setProviderReady(true);
      return;
    }
    let mounted = true;
    setProviderReady(false);
    setProviderStartupError("");
    void (async () => {
      try {
        let remote = await api.getModelSettings();
        if (!mounted) return;
        const legacy = remote.settings_persisted === false ? readStoredModelSettings() : null;
        if (legacy?.model) {
          appliedSettings.current = legacy;
          setModelSettings(legacy);
          setAppliedModel("");
          await api.saveModelSettings(legacy, true);
          remote = await api.getModelSettings();
          if (!mounted) return;
        }
        const {settings_persisted, groq_credential_configured, startup_error, ...saved} = remote;
        if (settings_persisted) clearStoredModelSettings();
        setGroqKeyConfigured(groq_credential_configured === true);
        setProviderStartupError(startup_error ?? "");
        setModelSettings(saved);
        setAppliedModel(startup_error ? "" : saved.model);
        appliedSettings.current = saved;
      } catch (err) {
        if (!mounted) return;
        setAppliedModel("");
        setProviderStartupError(err instanceof Error ? err.message : "Could not load saved model settings.");
      } finally {
        if (mounted) setProviderReady(true);
      }
    })();
    return () => { mounted = false; };
  }, [api, authReady, authError]);

  useEffect(() => {
    if (!authReady || authError) return;
    let mounted = true;
    const refreshOverview = async () => {
      try {
        const agents = await api.agentStatus();
        if (!mounted) return;
        setRuntimeOverview({ subagent_count: agents.subagent_count ?? 0, active: agents.active_subagents ?? 0 });
      } catch { /* status widgets are best effort */ }
    };
    void refreshOverview();
    const timer = window.setInterval(() => void refreshOverview(), 5000);
    return () => { mounted = false; window.clearInterval(timer); };
  }, [api, authReady, authError]);

  // Discover available models automatically for the selected provider.
  useEffect(() => {
    if (!providerReady || !authReady || authError) return;
    const reportError = settingsOpen ? setConnectionError : setActiveConnectionError;
    const attempt = ++connectionAttempt.current;
    reportError("");
    if (settingsOpen) {
      setOllamaModels([]);
      setOllamaStatus("");
      setCheckingOllama(false);
    }
    if (!probeAuto || (probeProvider === "groq" && !probeRemote)) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      if (cancelled || attempt !== connectionAttempt.current) return;
      if (settingsOpen) {
        setCheckingOllama(true);
        setOllamaStatus("Discovering available models…");
      }
      void Promise.resolve().then(() => makeApi(probeBackend).discoverModels(probeSettings))
        .then((result) => {
          if (!settingsOpen || cancelled || attempt !== connectionAttempt.current) return;
          setConnectionError("");
          setOllamaModels(result.models);
          if (result.models.length > 0) {
            setOllamaStatus(`Connected. Found ${result.models.length} available model${result.models.length === 1 ? "" : "s"}.`);
          } else {
            setOllamaStatus(probeProvider === "ollama" ? "Connected, but no models are installed. Pull a model with Ollama first." : "Connected. The provider returned no model IDs.");
            // Manual model IDs remain available when discovery returns no models.
          }
        })
        .catch((err: unknown) => {
          if (cancelled || attempt !== connectionAttempt.current) return;
          if (settingsOpen) setOllamaStatus("");
          reportError(err instanceof Error ? err.message : "Could not discover models from this provider.");
        })
        .finally(() => {
          if (settingsOpen && !cancelled && attempt === connectionAttempt.current) setCheckingOllama(false);
        });
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [settingsOpen, probeBackend, probeEndpoint, probeProvider, probeAuto, probeRemote, probeCredentialReference, groqKeyRevision, providerReady, authReady, authError]);

  useEffect(() => {
    if (!authReady || authError) { setApprovals([]); return; }
    let cancelled = false;
    const poll = async () => {
      try {
        const pending = await api.approvals();
        if (!cancelled) setApprovals(pending);
      } catch { /* backend errors are handled by task polling */ }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [api, authReady, authError, busy, active?.task_id]);

  const decideApproval = async (id: string, allow: boolean) => {
    setDecidingApproval(id);
    try {
      await (allow ? api.approveApproval(id) : api.denyApproval(id));
      setApprovals((items) => items.filter((item) => item.id !== id));
    } catch (err) { setError(err instanceof Error ? err.message : "Could not record your decision."); }
    finally { setDecidingApproval(""); }
  };

  const refreshChats = useCallback(async () => {
    try { setChats((await api.conversations()).slice(0, 24).map(conversationChat)); } catch { /* keep the shell usable */ }
  }, [api]);

  const openChat = useCallback(async (chat: Chat) => {
    const generation = ++runGeneration.current;
    setActive(chat); setSessionId(chat.session_id ?? null); setMessages([]); setBusy(!chat.completed); setNeedsReconciliation(false); setError(""); setReply(""); setVerificationStatus(""); setRetrievedSites([]);
    if (chat.session_id) {
      try {
        const rows = await api.conversationMessages(chat.session_id);
        if (generation === runGeneration.current) setMessages(rows);
        const latest = [...rows].reverse().find((row) => row.message.role === "assistant" && row.message.content);
        if (latest && chat.completed) {
          try {
            const result = await api.taskResult(latest.task_id);
            if (generation === runGeneration.current && result.status === "COMPLETED") setVerificationStatus(result.verification_status);
          } catch { /* older conversations may have no task result */ }
        }
      } catch (err) { if (generation === runGeneration.current) setError(err instanceof Error ? err.message : "Could not load conversation"); }
      return;
    }
    try {
      const result = await api.taskResult(chat.task_id);
      if (generation !== runGeneration.current) return;
      setRetrievedSites([...new Set((result.sources ?? []).map((source) => source.origin).filter(Boolean))]);
      if (result.status === "FAILED") {
        setError(result.error || result.summary || "Raphael failed to complete this task.");
        setReply("");
      } else {
        setReply(result.reply || result.summary || "");
        setVerificationStatus(result.verification_status);
      }
    } catch (err) {
      setReply("");
      setError(err instanceof Error ? err.message : "Could not load this conversation.");
    }
  }, [api]);

  const waitForResult = useCallback(async (task: TaskView, generation: number) => {
    let lastError = "";
    for (let i = 0; i < 1800; i += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 500));
      if (generation !== runGeneration.current) return;
      try {
        const current = await api.getTask(task.task_id);
        if (!current.completed && current.state !== "FAILED" && current.state !== "CANCELLED") continue;
        const result = await api.taskResult(task.task_id);
        if (generation !== runGeneration.current) return;
        setNeedsReconciliation(!!result.termination_unknown);
        if (task.session_id) setMessages(await api.conversationMessages(task.session_id));
        setRetrievedSites([...new Set((result.sources ?? []).map((source) => source.origin).filter(Boolean))]);
        if (result.status === "FAILED" || current.state === "FAILED") {
          const message = result.error || result.summary || "Raphael failed to complete the task.";
          setReply(""); setVerificationStatus(""); setError(message); setActive((prev) => ({ ...(prev ?? task), ...current }));
        } else if (result.status === "CANCELLED" || current.state === "CANCELLED") {
          setReply(""); setError("Task cancelled."); setActive((prev) => ({ ...(prev ?? task), ...current }));
        } else {
          const text = result.reply || result.summary || "Task completed without a response.";
          setReply(text); setVerificationStatus(result.verification_status); setError(""); setActive((prev) => ({ ...(prev ?? task), ...current, reply: text }));
        }
        setBusy(false); await refreshChats(); return;
      } catch (err) { lastError = err instanceof Error ? err.message : "Could not read the task result."; }
    }
    setBusy(false); setError(lastError || "Raphael is still running after 15 minutes. Check this conversation again for its result; this does not cancel the task.");
  }, [api, refreshChats]);

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const goal = prompt.trim();
    if (!goal || busy || !authReady || authError || !providerReady || !appliedModel.trim()) return;
    const generation = ++runGeneration.current;
    submitting.current = true;
    setError(""); setReply(""); setVerificationStatus(""); setBusy(true);
    try {
      const task = await api.submitGoal(goal, sessionId ?? undefined, completionPath.trim() ? [{ kind: "artifact", path: completionPath.trim(), contains: completionText, min_bytes: 1 }] : undefined, checkpointPaths.split(",").map((p) => p.trim()).filter(Boolean));
      if (generation !== runGeneration.current) return;
      setSessionId(task.session_id ?? null);
      if (task.session_id) setMessages(await api.conversationMessages(task.session_id));
      setActive({ ...task, title: titleFor(goal) }); setPrompt(""); void refreshChats(); void waitForResult(task, generation);
    } catch (err) { setBusy(false); setError(err instanceof Error ? err.message : "Could not send the prompt."); }
    finally { submitting.current = false; }
  };

  const newChat = () => {
    ++runGeneration.current;
    setSessionId(null); setMessages([]);
    setNeedsReconciliation(false);
    setActive(null); setReply(""); setVerificationStatus(""); setRetrievedSites([]); setPrompt(""); setError(""); setBusy(false);
  };

  const checkOllama = async (testConnection = false) => {
    const attempt = ++connectionAttempt.current;
    if (!authReady || authError) {
      setSettingsError(authError || "Backend authentication is not ready. Restart Raphael and try again.");
      return;
    }
    setCheckingOllama(true);
    setOllamaStatus(testConnection ? "Testing model discovery..." : "Refreshing available models...");
    setSettingsError("");
    try {
      const result = await makeApi(backendUrl).discoverModels(modelSettings);
      if (attempt !== connectionAttempt.current) return;
      setConnectionError("");
      setOllamaModels(result.models);
      if (result.models.length > 0) {
        setOllamaStatus(`Connected. Found ${result.models.length} available model${result.models.length === 1 ? "" : "s"}.`);
      } else {
        setOllamaStatus(modelSettings.provider === "ollama" ? "Connected, but no models are installed. Pull a model with Ollama first." : "Connected. The provider returned no model IDs.");
        // Manual model IDs remain available when discovery returns no models.
      }
    } catch (err) {
      if (attempt !== connectionAttempt.current) return;
      setOllamaModels([]);
      setOllamaStatus("");
      setConnectionError(err instanceof Error ? err.message : "Could not connect to the model provider.");
    } finally {
      if (attempt === connectionAttempt.current) setCheckingOllama(false);
    }
  };

  const checkAgent = async () => {
    if (!modelSettings.model.trim()) {
      setAgentCheckStatus("Choose a model ID first.");
      return;
    }
    setCheckingAgent(true);
    setAgentCheckStatus("Testing whether this model can choose and use tools…");
    try {
      const result = await makeApi(backendUrl).checkModelAgent(modelSettings);
      setAgentCheckStatus(`${result.passed} of ${result.total} agent checks passed. ${result.scope}`);
    } catch (err) {
      setAgentCheckStatus(err instanceof Error ? err.message : "Agent check could not finish.");
    } finally {
      setCheckingAgent(false);
    }
  };

  const saveEnteredGroqKey = async () => {
    const field = groqKeyField.current;
    const value = field?.value.trim();
    if (!field || !value) return;
    if (!canEnterGroqKey) throw new Error("Groq key entry requires the local Windows desktop backend.");
    await storeGroqCredential(value);
    field.value = "";
    ++connectionAttempt.current;
    setGroqKeyConfigured(true);
    setConnectionError("");
    setCheckingOllama(false);
    setOllamaModels([]);
    setOllamaStatus("");
    setGroqKeyRevision((revision) => revision + 1);
  };

  const saveGroqKey = async () => {
    if (!groqKeyField.current?.value.trim()) {
      setSettingsError("Enter your Groq API key.");
      return;
    }
    setSavingGroqKey(true);
    setSettingsError("");
    try {
      await saveEnteredGroqKey();
    } catch (err) {
      setSettingsError(err instanceof Error ? err.message : "Could not save the Groq key.");
    } finally {
      setSavingGroqKey(false);
    }
  };

  const dismissSettings = (discard = false) => {
    if (savingGroqKey || savingSettings) return;
    ++connectionAttempt.current;
    setOllamaModels([]);
    setOllamaStatus("");
    setConnectionError("");
    setCheckingOllama(false);
    if (discard) {
      setBackendUrl(api.base);
      setModelSettings(appliedSettings.current);
      setSettingsError("");
    }
    setSettingsOpen(false);
  };

  const saveSettings = async (event: FormEvent) => {
    event.preventDefault();
    if (savingGroqKey || savingSettings) return;
    if (!authReady || authError) {
      setSettingsError(authError || "Backend authentication is not ready. Restart Raphael and try again.");
      return;
    }
    setSavingSettings(true);
    setSettingsError("");
    try {
      const nextApi = makeApi(backendUrl);
      const requested: ModelSettings = { ...modelSettings };
      if (requested.provider === "groq") await saveEnteredGroqKey();
      // Validate connectivity before applying or persisting a selected provider.
      try {
        if (requested.provider === "ollama") await nextApi.ollamaModels(requested.endpoint);
        setConnectionError("");
      } catch (err) {
        setConnectionError(err instanceof Error ? err.message : "Ollama is unreachable. Start Ollama and check its endpoint.");
        return;
      }
      const saved = await nextApi.saveModelSettings(requested);
      saveBase(nextApi.base);
      setApi(nextApi);
      setBackendUrl(nextApi.base);
      setModelSettings(saved);
      setAppliedModel("");
      appliedSettings.current = saved;
      setActiveConnectionError("");
      setProviderStartupError("");
      setSettingsOpen(false);
      setProviderReady(false);
    } catch (err) {
      setSettingsError(err instanceof Error ? err.message : "Could not save provider settings.");
    } finally {
      setSavingSettings(false);
    }
  };


  return (
    <div className="raphael-app">
      <iframe
        ref={stageRef}
        className="raphael-stage"
        title="Raphael visual background"
        src="/raphael-stage.html"
        sandbox="allow-scripts"
        aria-hidden="true"
      />
      <aside className="raphael-sidebar">
        <div className="brand-lockup"><div className="brand-mark">R</div><div><strong>Raphael</strong><span>AI operating layer</span></div></div>
        <button className="new-chat" onClick={newChat}>＋&nbsp; New chat</button><div className="sidebar-label">Recent</div>
        <div className="recent-list">{chats.length === 0 && <div className="recent-empty">No recent conversations</div>}{chats.map((chat) => <button key={chat.task_id} className={`recent-item ${active?.task_id === chat.task_id ? "active" : ""}`} onClick={() => void openChat(chat)}><span className="recent-title">{chat.title || "Untitled conversation"}</span><span className="recent-date">{new Date(chat.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</span></button>)}</div>
        <div className="runtime-overview" aria-label="Agent capabilities"><div className="runtime-overview-head"><span>Subagents</span><span className="runtime-count">{runtimeOverview.active} running · {runtimeOverview.subagent_count} available</span></div><div className="runtime-overview-row"><span className="runtime-dot" /> Sources in this chat</div><div className="runtime-websites">{retrievedSites.length > 0 ? retrievedSites.map((site) => <span key={site} title={site}>{site}</span>) : <span>No sites retrieved in this chat</span>}</div></div>
        <div className="sidebar-bottom"><button className="side-action" disabled={!providerReady} onClick={() => setSettingsOpen(true)}>⚙&nbsp; Settings</button></div>
      </aside>
        <main className="raphael-main"><div className="top-fade" /><section className={`conversation-thread ${sessionId || active || busy || reply || error ? "visible" : ""}`} aria-label="Conversation" aria-live="polite">
          {messages.filter((row) => !row.message.internal).map((row) => row.message.role === "tool" ? <ToolObservation key={row.seq} row={row} /> : row.message.role === "user" || row.message.role === "assistant" ? <article key={row.seq} className={`message ${row.message.role === "user" ? "user-message" : "assistant-message"}`}>
            {row.message.role === "assistant" && <div className="message-avatar">R</div>}
            <div className="message-body"><div className="message-label">{row.message.role === "user" ? "You" : "Raphael"}</div>{row.message.content}{row.message.tool_calls?.map((call) => <details className="tool-observation" key={call.id}><summary>Using {call.name}</summary><pre>{JSON.stringify(call.arguments, null, 2)}</pre></details>)}</div>
          </article> : null)}
          {!messages.length && !busy && reply && <article className="message assistant-message"><div className="message-body">{reply}</div></article>}
          {!busy && !error && verificationLabel(verificationStatus) && <small className="result-assurance" role="status">{verificationLabel(verificationStatus)}</small>}
          {busy && liveDraft && <article className="message assistant-message"><div className="message-body"><small>Live draft · awaiting completion and review</small><p>{liveDraft}</p></div></article>}
          {busy && <div className="message-label" role="status">Raphael is working… <button type="button" className="ghost" onClick={() => { if (active) void api.conversations().then((items) => api.cancelTask(items.find((item) => item.session_id === sessionId)?.active_task || active.task_id)).catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not cancel")); }}>Stop</button></div>}
          {error && <div className="response-error" role="alert">{error}</div>}<div ref={threadEnd} />
          {needsReconciliation && sessionId && <button type="button" className="ghost" onClick={() => { if (window.confirm("Check the tool transcript and any external work first. Have you confirmed it has stopped or accounted for its outcome?")) void api.reconcileConversation(sessionId).then(() => { setNeedsReconciliation(false); setError(""); }).catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not continue")); }}>Continue after checking unresolved work</button>}
        </section>
        {!settingsOpen && (providerStartupError || activeConnectionError) && (
          <div className="provider-connection-error" role="alert">
            {providerStartupError || activeConnectionError} <button type="button" className="check-button" disabled={!providerReady} onClick={() => setSettingsOpen(true)}>Open settings</button>
          </div>
        )}
        {approvals.length > 0 && <section className="approval-panel" aria-label="Tool approvals">{approvals.map((item) => <article key={item.id}><strong>Allow this tool call?</strong><p>{item.tool}</p><pre>{JSON.stringify(item.arguments, null, 2)}</pre><small>{item.reason}</small><div className="mcp-actions"><button type="button" className="ghost" disabled={!!decidingApproval} onClick={() => void decideApproval(item.id, false)}>Deny</button><button type="button" className="save" disabled={!!decidingApproval} onClick={() => void decideApproval(item.id, true)}>Approve once</button></div></article>)}</section>}
        <form className="floating-composer" onSubmit={submit}><textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Ask Raphael anything…" rows={1} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void submit(); } }} /><button className="send-button" type="submit" disabled={!prompt.trim() || busy || !authReady || !!authError || !providerReady || !appliedModel.trim()} aria-label="Send"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12 20 4l-4.8 16-3.3-6.7L4 12Zm7.9 1.3 3.2 6.5L20 4l-8.1 9.3Z" /></svg></button></form>
      </main>
      {settingsOpen && (
        <div className="settings-backdrop" onMouseDown={(e) => e.currentTarget === e.target && dismissSettings()}>
          <form className="settings-panel" onSubmit={saveSettings}>
            <div className="settings-head">
              <div><span>Settings</span><small>Provider, model and generation</small></div>
              <button type="button" aria-label="Close settings" disabled={savingGroqKey || savingSettings} onClick={() => dismissSettings()}>×</button>
            </div>

            <section className="settings-section">
              <div className="settings-section-heading">
                <div><strong>Runtime</strong><p>Connection to the Raphael agent runtime.</p></div>
              </div>
              <div className="setting-field">
                <label htmlFor="backend-url">Backend endpoint</label>
                <input id="backend-url" value={backendUrl} onChange={(e) => setBackendUrl(e.target.value)} spellCheck={false} autoComplete="url" />
                <small>Default: http://127.0.0.1:8765</small>
              </div>
            </section>

            <section className="settings-section">
              <div className="settings-section-heading">
                <div><strong>Model provider</strong><p>Use local Ollama or an OpenAI-compatible model API.</p></div>
                <span className="settings-chip">{modelSettings.provider === "ollama" ? "Local" : "Compatible API"}</span>
              </div>
              <div className="setting-field">
                <label htmlFor="model-provider">Provider</label>
                <select id="model-provider" value={modelSettings.provider} disabled={savingGroqKey || savingSettings} onChange={(e) => {
                  const provider = e.target.value as ModelSettings["provider"];
                  ++connectionAttempt.current;
                  setOllamaModels([]);
                  setOllamaStatus("");
                  setAgentCheckStatus("");
                  setConnectionError("");
                  setCheckingOllama(false);
                  setModelSettings((current) => ({ ...current, provider,
                    endpoint: provider === "groq" ? GROQ_ENDPOINT : provider === "ollama" ? "http://127.0.0.1:11434" : "https://api.openai.com/v1",
                    model: "", subagent_model: "", review_model: "", fallback_model: "",
                    api_key_env: provider === "groq" ? "GROQ_API_KEY" : "OPENAI_API_KEY",
                    allow_remote: false, allow_personal: false, auto_discover: true,
                    ...(provider === "groq" ? {schema_mode: "json_object" as const, tool_mode: "auto" as const} : {}),
                  }));
                }}>
                  <option value="ollama">Ollama</option><option value="groq">Groq</option><option value="openai-compatible">OpenAI-compatible API</option>
                </select>
                <small>Automatic discovery lists model IDs. Manual entry also works with servers that do not support listing.</small>
                {modelSettings.provider !== appliedSettings.current.provider && <small>Save settings to use this provider for chat.</small>}
              </div>
              <div className="setting-field">
                <label htmlFor="ollama-endpoint">Model API endpoint</label>
                <div className="settings-inline">
                  <input id="ollama-endpoint" value={modelSettings.endpoint} readOnly={modelSettings.provider === "groq"} onChange={(e) => setModelSettings((current) => ({ ...current, endpoint: e.target.value, allow_remote: false, allow_personal: false }))} spellCheck={false} autoComplete="url" />
                  <button type="button" className="check-button" onClick={() => void checkOllama(true)} disabled={groqDiscoveryBlocked || checkingOllama || savingSettings || savingGroqKey}>{checkingOllama ? "Checking..." : "Test connection"}</button>
                  {!isGroq && <button type="button" className="check-button" onClick={() => void checkOllama()} disabled={checkingOllama || savingSettings || savingGroqKey}>{checkingOllama ? "Refreshing…" : "Refresh"}</button>}
                </div>
                <small>Test or refresh the model list at this endpoint. A successful listing does not prove inference quality.</small>
              </div>
              {modelSettings.provider !== "ollama" && <>
                {modelSettings.provider === "groq" ? (
                  <div className="setting-field">
                    <label htmlFor="groq-key">Groq API key</label>
                    <div className="settings-inline">
                      <input id="groq-key" ref={groqKeyField} type="password" autoComplete="off" spellCheck={false}
                        disabled={!canEnterGroqKey || savingGroqKey || savingSettings} maxLength={512}
                        placeholder={groqKeyConfigured && backendUrl === api.base ? "Enter a replacement key" : "Enter your Groq API key"} />
                      <button type="button" className="check-button" onClick={() => void saveGroqKey()}
                        disabled={!canEnterGroqKey || savingGroqKey || savingSettings}>Save key</button>
                    </div>
                    <small>{canEnterGroqKey ? "Save key stores it in Windows Credential Manager. Save settings to apply it to chat." : "Use GROQ_API_KEY in the backend environment when running outside the local Windows desktop app."}</small>
                    {groqKeyConfigured && backendUrl === api.base && <span role="status">Groq API key configured.</span>}
                  </div>
                ) : (
                  <div className="setting-field"><label htmlFor="model-key-env">API key environment variable</label><input id="model-key-env" value={modelSettings.api_key_env ?? "OPENAI_API_KEY"} onChange={(e) => setModelSettings((c) => ({ ...c, api_key_env: e.target.value }))} autoComplete="off" /><small>Enter the variable name here. Set its value in the backend environment, then restart Raphael.</small></div>
                )}
                {!isGroq && <label className="settings-toggle"><input type="checkbox" checked={modelSettings.allow_remote ?? false} onChange={(e) => setModelSettings((c) => ({ ...c, allow_remote: e.target.checked }))} /> Allow connections to this remote provider</label>}
                <div className="setting-field"><label htmlFor="schema-mode">Structured output compatibility</label><select id="schema-mode" value={modelSettings.schema_mode ?? "json_object"} onChange={(e) => setModelSettings((c) => ({ ...c, schema_mode: e.target.value as ModelSettings["schema_mode"] }))}><option value="json_object">JSON object</option><option value="json_schema">JSON schema (server support required)</option><option value="none">Prompt only</option></select></div>
              </>}
              <label className="settings-toggle"><input type="checkbox" checked={modelSettings.auto_discover !== false} onChange={(e) => setModelSettings((c) => ({ ...c, auto_discover: e.target.checked }))} /> Discover models automatically</label>
              {isGroq && <>
                <label className="settings-toggle"><input type="checkbox" checked={!groqDiscoveryBlocked} onChange={(e) => setModelSettings((c) => ({ ...c, allow_remote: e.target.checked }))} /> Allow connections to Groq</label>
                <div className="setting-field">
                  <label htmlFor="groq-discovered-model">Discovered Groq models</label>
                  <div className="settings-inline">
                    <select id="groq-discovered-model" aria-describedby="groq-discovery-help"
                      disabled={groqDiscoveryBlocked || ollamaModels.length === 0}
                      value={ollamaModels.includes(modelSettings.model) ? modelSettings.model : ""}
                      onChange={(event) => {
                        const model = event.target.value;
                        if (model) setModelSettings((current) => ({ ...current, model }));
                      }}>
                      <option value="" disabled>{groqDiscoveryBlocked ? "Connections to Groq are off" : ollamaModels.length ? "Choose a Groq model" : checkingOllama ? "Loading Groq models…" : "No Groq models loaded"}</option>
                      {ollamaModels.map((model) => <option key={model} value={model}>{model}</option>)}
                    </select>
                    <button type="button" className="check-button" onClick={() => void checkOllama()} disabled={groqDiscoveryBlocked || checkingOllama || savingSettings || savingGroqKey}>Refresh</button>
                  </div>
                  <small id="groq-discovery-help">{groqDiscoveryBlocked ? "Turn on Allow connections to Groq to load models." : "Use Refresh to load the list, or enter a model ID below."}</small>
                </div>
              </>}
              <div className="setting-field">
                <label htmlFor="ollama-model">Model ID</label>
                <input id="ollama-model" list="discovered-models" value={modelSettings.model} onChange={(e) => { setAgentCheckStatus(""); setModelSettings((c) => ({ ...c, model: e.target.value })); }} placeholder="Select a discovered model or enter its ID" autoComplete="off" />
                <datalist id="discovered-models">{ollamaModels.map((m) => <option key={m} value={m} />)}</datalist>
                <small>{ollamaModels.length} model IDs discovered. Manual IDs are preserved if listing is unavailable.</small>
                <button type="button" className="check-button" onClick={() => void checkAgent()} disabled={!modelSettings.model.trim() || checkingAgent || savingSettings || savingGroqKey || groqDiscoveryBlocked}>{checkingAgent ? "Testing agent…" : "Test agent"}</button>
                {agentCheckStatus && <small role="status">{agentCheckStatus}</small>}
                <small>This runs two harmless tool-use tasks against the selected model. Hosted providers may charge for the requests.</small>
              </div>
              {modelSettings.provider !== "ollama" && (
                <div className="settings-chat-consent">
                  <label className="settings-toggle">
                    <input type="checkbox" checked={modelSettings.allow_personal ?? false} aria-describedby="chat-consent-help"
                      onChange={(e) => setModelSettings((c) => ({ ...c, allow_personal: e.target.checked }))} />
                    {isGroq ? "Allow chat context to be sent to Groq" : "Allow chat context to be sent to this provider"}
                  </label>
                  <small id="chat-consent-help">Required for hosted chat. Context can include your messages, relevant memory, and tool results.</small>
                </div>
              )}
              {ollamaStatus && <div className="settings-status" role="status">{ollamaStatus}</div>}
              <div className="setting-field"><label htmlFor="subagent-model">Subagent model</label><input id="subagent-model" list="discovered-models" value={modelSettings.subagent_model ?? ""} onChange={(e) => setModelSettings((c) => ({ ...c, subagent_model: e.target.value }))} placeholder="Use primary model" /></div>
              <div className="setting-field"><label htmlFor="review-model">Evidence review model</label><input id="review-model" list="discovered-models" value={modelSettings.review_model ?? ""} onChange={(e) => setModelSettings((c) => ({ ...c, review_model: e.target.value }))} placeholder="Use primary model" /></div>
              <div className="setting-field"><label htmlFor="tool-mode">Tool calling</label><select id="tool-mode" value={modelSettings.tool_mode ?? "auto"} onChange={(e) => { setAgentCheckStatus(""); setModelSettings((current) => ({ ...current, tool_mode: e.target.value as ModelSettings["tool_mode"] })); }}><option value="auto">Automatic</option><option value="native">Native tool calls</option><option value="json">Structured action fallback</option></select><small>Use the fallback if your local model does not support native tool calling.</small></div>
              <label><input type="checkbox" checked={modelSettings.stream_output !== false} onChange={(e) => setModelSettings((c) => ({ ...c, stream_output: e.target.checked }))} /> Show live draft text when supported by the model server</label>
              <div className="setting-field"><label htmlFor="fallback-model">Fallback model</label><input id="fallback-model" list="discovered-models" value={modelSettings.fallback_model ?? ""} onChange={(e) => setModelSettings((c) => ({ ...c, fallback_model: e.target.value }))} placeholder="Optional model for failed inference" /></div>
              {connectionError && <div className="settings-error" role="alert">{connectionError}</div>}
            </section>

            <section className="settings-section">
              <div className="settings-section-heading">
                <div><strong>Generation settings</strong><p>Compatible APIs use temperature, Top P, context/output limits and timeout. Thinking, Top K and repeat penalty apply to Ollama.</p></div>
              </div>
              <div className="settings-grid">
                <div className="setting-field">
                  <label htmlFor="request-timeout">Request timeout (seconds)</label>
                  <input id="request-timeout" type="number" min="1" max="600" step="1" value={modelSettings.timeout_s} onChange={(e) => setModelSettings((current) => ({ ...current, timeout_s: Number(e.target.value) }))} />
                  <small>Allow time for model loading and generation (default 180).</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="model-thinking">Thinking</label>
                  <select id="model-thinking" value={String(modelSettings.think)} onChange={(e) => setModelSettings((current) => ({ ...current, think: e.target.value === "true" }))}>
                    <option value="false">Off (faster responses)</option>
                    <option value="true">On</option>
                  </select>
                  <small>Models supporting thinking can spend longer reasoning before answering.</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="temperature">Temperature</label>
                  <input id="temperature" type="number" min="0" max="2" step="any" value={modelSettings.temperature} onChange={(e) => setModelSettings((current) => ({ ...current, temperature: Number(e.target.value) }))} />
                  <small>Randomness (0–2).</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="top-p">Top P</label>
                  <input id="top-p" type="number" min="0.01" max="1" step="any" value={modelSettings.top_p} onChange={(e) => setModelSettings((current) => ({ ...current, top_p: Number(e.target.value) }))} />
                  <small>Nucleus sampling (0–1).</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="top-k">Top K</label>
                  <input id="top-k" type="number" min="0" max="1000" step="1" value={modelSettings.top_k} onChange={(e) => setModelSettings((current) => ({ ...current, top_k: Number(e.target.value) }))} />
                  <small>Candidate items (0 disables).</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="repeat-penalty">Repeat penalty</label>
                  <input id="repeat-penalty" type="number" min="0.1" max="3" step="any" value={modelSettings.repeat_penalty} onChange={(e) => setModelSettings((current) => ({ ...current, repeat_penalty: Number(e.target.value) }))} />
                  <small>Discourage repeated text.</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="context-length">Context length</label>
                  <input id="context-length" type="number" min="256" max="262144" step="1" value={modelSettings.num_ctx} onChange={(e) => setModelSettings((current) => ({ ...current, num_ctx: Number(e.target.value) }))} />
                  <small>Context window size.</small>
                </div>
                <div className="setting-field">
                  <label htmlFor="max-output">Max output length</label>
                  <input id="max-output" type="number" min="1" max="32768" step="1" value={modelSettings.num_predict} onChange={(e) => setModelSettings((current) => ({ ...current, num_predict: Number(e.target.value) }))} />
                  <small>Maximum generated text length.</small>
                </div>
              </div>
            </section>

            <section className="settings-section"><strong>Task completion check</strong><p>Optionally require a workspace file and expected text for each submitted task.</p><input aria-label="Expected artifact path" value={completionPath} onChange={(e) => setCompletionPath(e.target.value)} placeholder="Relative file path" /><input aria-label="Expected artifact text" value={completionText} onChange={(e) => setCompletionText(e.target.value)} placeholder="Expected text (optional)" /></section>
            <section className="settings-section"><strong>File checkpoints</strong><p>Before submitting a task, select up to 16 small text files to preserve. Restore requires the configured Docker image and normal tool approval. Newer edits are checked before restoration.</p><input aria-label="Checkpoint file paths" value={checkpointPaths} onChange={(e) => setCheckpointPaths(e.target.value)} placeholder="report.txt, config.json" /><button type="button" disabled={!active} onClick={() => { if (active) void api.checkpoints(active.task_id).then(setSavedCheckpoints).catch((e: unknown) => setSettingsError(String(e))); }}>Refresh selected task checkpoints</button>{savedCheckpoints.map((row) => <div key={row.id}><span>{row.path} · {row.restored ? "restored" : row.changed ? "changed" : "unchanged"}</span><button type="button" disabled={!row.can_restore || busy} onClick={() => { if (active && window.confirm(`Restore ${row.path}? Stop other work editing this file first. You will also be asked to approve the tool action.`)) { setSettingsOpen(false); setBusy(true); void api.restoreCheckpoint(active.task_id, row.id).then(() => api.checkpoints(active.task_id)).then(setSavedCheckpoints).catch((e: unknown) => setError(String(e))).finally(() => setBusy(false)); } }}>Restore</button></div>)}</section>
            <section className="settings-section"><strong>Runtime details</strong><button type="button" onClick={() => { void Promise.all([active ? api.inference(active.task_id) : Promise.resolve(null), api.learningFeedback()]).then((values) => setDiagnostics(JSON.stringify(values, null, 2))).catch((e: unknown) => setDiagnostics(String(e))); }}>Refresh usage and learning feedback</button>{diagnostics && <details><summary>View details</summary><pre>{diagnostics}</pre></details>}</section>
            {authReady && !authError && <MemorySettings api={api} sessionId={sessionId} />}
            {authReady && !authError && <FileSearchSettings api={api} />}
            {authReady && !authError && <McpSettings api={api} />}
            {(settingsError || settingsStartupError) && <div className="settings-error" role="alert">{settingsError || settingsStartupError}</div>}
            <div className="settings-foot">
              <button type="button" className="ghost" disabled={savingGroqKey || savingSettings} onClick={() => dismissSettings(true)}>Discard changes</button>
              <button className="save" disabled={savingGroqKey || savingSettings || checkingOllama}>{savingSettings ? "Saving…" : "Save model settings"}</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
