import { test, expect } from "@playwright/test";

test("provider discovery and manual model IDs survive refresh and save", async ({ page }) => {
  let settings: Record<string, unknown> = { provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "fixture", subagent_model: "", review_model: "", tool_mode: "auto", temperature: 0.7, top_p: 0.9, top_k: 40, repeat_penalty: 1.1, num_ctx: 8192, num_predict: 1024, timeout_s: 180, think: false };
  const discoveries: Record<string, unknown>[] = [];
  const saves: Record<string, unknown>[] = [];
  const agentChecks: Record<string, unknown>[] = [];
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/mcp/servers") { await route.fulfill({json: {servers: []}}); return; }
    if (path === "/mcp/discover") { await route.fulfill({json: {discovered: [], community: [], warnings: []}}); return; }
    if (path === "/settings/model") {
      if (route.request().method() === "POST") {
        settings = route.request().postDataJSON(); saves.push(settings);
      }
      body = settings;
    } else if (path === "/settings/model/discover") {
      const config = route.request().postDataJSON(); discoveries.push(config);
      body = { provider: config.provider, endpoint: config.endpoint, connected: true, models: ["fixture", "review-fixture"] };
    } else if (path === "/settings/model/agent-check") {
      agentChecks.push(route.request().postDataJSON());
      body = {model: "manual-model-not-listed", passed: 2, total: 2, cases: [], scope: "Synthetic tool use only."};
    } else if (path === "/agents/status") {
      body = { tasks: {}, subagents: [], subagent_count: 0 };
    } else if (path === "/health") { body = {status: "ok"}; }
    await route.fulfill({json: body, headers: {"Access-Control-Allow-Origin": "*"}});
  });
  await page.goto("/");
  await page.getByRole("button", { name: /Settings/ }).click();
  await page.getByLabel("Provider", { exact: true }).selectOption("openai-compatible");
  await page.getByLabel("Model API endpoint").fill("http://127.0.0.1:8000/v1");
  await expect.poll(() => discoveries.some((d) => d.provider === "openai-compatible" && d.endpoint === "http://127.0.0.1:8000/v1")).toBe(true);
  await page.getByLabel("Model ID", {exact: true}).fill("manual-model-not-listed");
  await page.getByRole("button", {name: "Refresh", exact: true}).click();
  await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue("manual-model-not-listed");
  await page.getByLabel("API key environment variable").fill("FIXTURE_API_KEY");
  await page.getByRole("button", {name: "Test agent", exact: true}).click();
  await expect(page.getByText(/2 of 2 agent checks passed/)).toBeVisible();
  expect(agentChecks).toHaveLength(1);
  expect(agentChecks[0].model).toBe("manual-model-not-listed");
  await page.getByRole("button", {name: "Save model settings", exact: true}).click();
  await expect.poll(() => saves.some((s) => s.provider === "openai-compatible" && s.model === "manual-model-not-listed")).toBe(true);
  expect(JSON.stringify(saves)).not.toContain('"api_key":');
});

test("manual model entry remains usable when discovery is unsupported", async ({page}) => {
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/mcp/servers") { await route.fulfill({json: {servers: []}}); return; }
    if (path === "/mcp/discover") { await route.fulfill({json: {discovered: [], community: [], warnings: []}}); return; }
    if (path === "/settings/model/discover") {
      await route.fulfill({status: 503, json: {message: "Model listing unsupported; enter a model ID manually"}}); return;
    }
    const body = path === "/settings/model" ? {provider: "openai-compatible", endpoint: "http://127.0.0.1:8000/v1", model: "manual-fixture", auto_discover: true} : path === "/agents/status" ? {subagent_count: 0, subagents: [], tasks: {}} : [];
    await route.fulfill({json: body});
  });
  await page.goto("/");
  await page.getByRole("button", {name: /Settings/}).click();
  await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue("manual-fixture");
  await page.getByRole("button", {name: "Refresh", exact: true}).click();
  await expect(page.getByLabel("Model ID", {exact: true})).toBeEnabled();
  await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue("manual-fixture");
});

test("Groq discovers and saves models with its fixed endpoint and credential reference", async ({page}) => {
  test.setTimeout(90_000);
  const endpoint = "https://api.groq.com/openai/v1";
  const key = "gsk_syntheticFixtureValue1234";
  const storedKeys: string[] = [];
  const discoveries: Record<string, unknown>[] = [];
  const saves: Record<string, unknown>[] = [];
  let chatAttempts = 0;
  await page.route("https://unpkg.com/**", (route) => route.abort());
  await page.exposeFunction("recordGroqCredential", (value: string) => { storedKeys.push(value); });
  await page.addInitScript(() => {
    const desktop = window as typeof window & {recordGroqCredential(value: string): Promise<void>};
    window.__TAURI__ = {core: {invoke: async <T>(command: string, args?: Record<string, unknown>) => {
      if (command === "store_groq_credential") await desktop.recordGroqCredential(String(args?.value));
      if (command === "backend_api_credential") return "fixture-backend-auth" as T;
      return undefined as T;
    }}};
  });
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/tasks" && route.request().method() === "POST") chatAttempts++;
    let body: unknown = [];
    if (path === "/settings/model/discover") {
      discoveries.push(route.request().postDataJSON());
      if (storedKeys.length === 0) {
        await route.fulfill({status: 503, json: {message: "Enter your Groq API key in Model Settings."}});
        return;
      }
      body = {provider: "groq", endpoint, connected: true, models: ["fixture/chat", "fixture/other"]};
    } else if (path === "/settings/model") {
      if (route.request().method() === "POST") {
        saves.push(route.request().postDataJSON());
        body = saves.at(-1);
      } else {
        const saved = saves.at(-1);
        body = {
          ...(saved ?? {provider: "ollama", model: "fixture", auto_discover: false}),
          settings_persisted: saves.length > 0,
          groq_credential_configured: storedKeys.length > 0,
          startup_error: saved?.provider === "groq" && !saved.allow_personal
            ? "To chat, enable “Allow chat context to be sent to Groq” in Settings, then save."
            : "",
        };
      }
    } else if (path === "/mcp/servers") body = {servers: []};
    else if (path === "/mcp/discover") body = {discovered: [], community: [], warnings: []};
    else if (path === "/agents/status") body = {subagent_count: 0, subagents: [], tasks: {}};
    else if (path === "/health") body = {status: "ok"};
    await route.fulfill({json: body});
  });
  await page.goto("/");
  await page.getByRole("button", {name: /Settings/}).click();
  const provider = page.getByLabel("Provider", {exact: true});
  await provider.selectOption("groq");
  await expect(page.getByLabel("Model API endpoint")).toHaveValue(endpoint);
  const keyField = page.getByLabel("Groq API key", {exact: true});
  await expect(keyField).toHaveAttribute("type", "password");
  const background = page.frameLocator('iframe[title="Raphael visual background"]');
  const canReadSettings = await background.locator("body").evaluate(() => {
    try { return window.parent.document !== undefined; } catch { return false; }
  });
  expect(canReadSettings).toBe(false);
  const discovered = page.getByLabel("Discovered Groq models");
  const refresh = page.getByRole("button", {name: "Refresh", exact: true});
  await expect(discovered).toHaveAccessibleDescription("Turn on Allow connections to Groq to load models.");
  await expect(discovered).toBeDisabled();
  await expect(refresh).toBeDisabled();
  expect(discoveries).toHaveLength(0);
  await page.getByLabel("Allow connections to Groq").check();
  await expect(page.getByText("Enter your Groq API key in Model Settings.", {exact: true})).toBeVisible();
  const attemptsBeforeKey = discoveries.length;
  await keyField.fill(key);
  await page.getByRole("button", {name: "Save key", exact: true}).click();
  await expect.poll(() => storedKeys).toEqual([key]);
  await expect(keyField).toHaveValue("");
  await expect(page.getByText("Groq API key configured.", {exact: true})).toBeVisible();
  await expect(discovered).toBeEnabled();
  expect(discoveries.length).toBeGreaterThan(attemptsBeforeKey);
  expect(discoveries.at(-1)).toMatchObject({provider: "groq", allow_remote: true});
  await discovered.selectOption("fixture/chat");
  await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue("fixture/chat");
  await page.getByLabel("Model ID", {exact: true}).fill("manual/chat");
  const autoDiscover = page.getByLabel("Discover models automatically");
  await autoDiscover.uncheck();
  await expect(discovered).toBeDisabled();
  await refresh.click();
  await expect(discovered).toBeEnabled();
  await page.getByRole("button", {name: "Test connection", exact: true}).click();
  await expect(page.getByRole("status").filter({hasText: "Connected. Found 2 available models"})).toBeVisible({timeout: 15_000});
  await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue("manual/chat");
  await autoDiscover.check();
  const saveSettings = page.getByRole("button", {name: "Save model settings", exact: true});
  await saveSettings.click();
  const composer = page.getByPlaceholder(/Ask Raphael anything/);
  const send = page.getByRole("button", {name: "Send", exact: true});
  await expect(page.getByRole("alert").filter({hasText: "Allow chat context to be sent to Groq"})).toBeVisible();
  await composer.fill("Keep this message until I am ready to send");
  await composer.press("Enter");
  await expect(send).toBeDisabled();
  expect(chatAttempts).toBe(0);
  await page.getByRole("button", {name: "Open settings", exact: true}).click();
  const chatConsent = page.getByLabel("Allow chat context to be sent to Groq", {exact: true});
  await expect(chatConsent).not.toBeChecked();
  await chatConsent.check();
  await saveSettings.click();
  await expect(send).toBeEnabled();
  await expect.poll(() => saves.at(-1)).toMatchObject({
    provider: "groq", endpoint, model: "manual/chat", api_key_env: "GROQ_API_KEY", allow_personal: true,
  });
  expect(saves.at(-1)).not.toHaveProperty("api_key");
  expect(JSON.stringify({discoveries, saves})).not.toContain(key);
  expect(await page.evaluate(() => JSON.stringify({...localStorage}))).not.toContain(key);
  for (const stale of [false, true]) {
    await page.evaluate((stale) => {
      localStorage.clear();
      if (stale) localStorage.setItem("raphael-model-settings", JSON.stringify({provider: "ollama", model: "old"}));
    }, stale);
    await page.reload();
    await page.getByRole("button", {name: /Settings/}).click();
    await expect(provider).toHaveValue("groq");
    await expect(keyField).toHaveValue("");
    await expect(page.getByText("Groq API key configured.", {exact: true})).toBeVisible();
    await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue("manual/chat");
    await expect(discovered).toBeEnabled();
    await expect(discovered).toHaveValue("");
  }
  expect(saves).toHaveLength(2);
});

test("reopening Settings keeps the Groq draft and hides errors from the active Ollama provider", async ({page}) => {
  const ollamaError = "Ollama is unreachable. Start Ollama and check its endpoint.";
  const groqEndpoint = "https://api.groq.com/openai/v1";
  let saves = 0;
  await page.route("https://unpkg.com/**", (route) => route.abort());
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/settings/model/discover") {
      if (route.request().postDataJSON().provider === "ollama") {
        await route.fulfill({status: 503, json: {message: ollamaError}});
      } else {
        await route.fulfill({json: {provider: "groq", endpoint: groqEndpoint, connected: true, models: ["fixture/chat"]}});
      }
      return;
    }
    if (path === "/settings/model" && route.request().method() === "POST") saves++;
    const replies: Record<string, unknown> = {
      "/settings/model": {provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "local-chat", auto_discover: true},
      "/mcp/servers": {servers: []},
      "/mcp/discover": {discovered: [], community: [], warnings: []},
      "/agents/status": {subagents: [], tasks: {}},
    };
    await route.fulfill({json: replies[path] ?? []});
  });
  await page.goto("/");
  const settings = page.getByRole("button", {name: /Settings/});
  const provider = page.getByLabel("Provider", {exact: true});
  const model = page.getByLabel("Model ID", {exact: true});
  const offline = page.getByText(ollamaError, {exact: false});
  await expect(offline).toBeVisible();
  await settings.click();
  await provider.selectOption("groq");
  await page.getByLabel("Allow connections to Groq").check();
  await model.fill("draft-chat");
  await expect(page.getByLabel("Discovered Groq models")).toBeEnabled();
  await page.getByRole("button", {name: "Close settings"}).click();
  await expect(offline).toBeVisible();
  await settings.click();
  await expect(provider).toHaveValue("groq");
  await expect(model).toHaveValue("draft-chat");
  await expect(page.getByLabel("Allow connections to Groq")).toBeChecked();
  await expect(page.getByLabel("Discovered Groq models")).toBeEnabled();
  await expect(offline).toHaveCount(0);
  await page.getByRole("button", {name: "Discard changes"}).click();
  await settings.click();
  await expect(provider).toHaveValue("ollama");
  await expect(model).toHaveValue("local-chat");
  expect(saves).toBe(0);
});

test("an older desktop selection is imported once when the backend has no saved settings", async ({page}) => {
  const legacy = {provider: "openai-compatible", endpoint: "http://127.0.0.1:8000/v1", model: "legacy-chat", auto_discover: false};
  const saves: Record<string, unknown>[] = [];
  await page.route("https://unpkg.com/**", (route) => route.abort());
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/settings/model") {
      if (route.request().method() === "POST") {
        saves.push(route.request().postDataJSON());
        await route.fulfill({json: legacy});
      } else {
        await route.fulfill({json: saves.length
          ? {...legacy, settings_persisted: true}
          : {provider: "ollama", model: "", auto_discover: false, settings_persisted: false}});
      }
    } else {
      const replies: Record<string, unknown> = {
        "/mcp/servers": {servers: []},
        "/mcp/discover": {discovered: [], community: [], warnings: []},
        "/agents/status": {subagents: [], tasks: {}},
      };
      await route.fulfill({json: replies[path] ?? []});
    }
  });
  await page.addInitScript((settings) => {
    localStorage.setItem("raphael-model-settings", JSON.stringify(settings));
  }, legacy);
  for (let i = 0; i < 2; i++) {
    await page.goto("/");
    await page.getByRole("button", {name: /Settings/}).click();
    await expect(page.getByLabel("Provider", {exact: true})).toHaveValue(legacy.provider);
    await expect(page.getByLabel("Model ID", {exact: true})).toHaveValue(legacy.model);
    expect(await page.evaluate(() => localStorage.getItem("raphael-model-settings"))).toBeNull();
  }
  expect(saves).toHaveLength(1);
  expect(saves[0]).toMatchObject({...legacy, if_unsaved: true});
});

test("testing an offline Ollama endpoint shows an actionable error", async ({page}) => {
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/settings/model/discover") {
      await route.fulfill({status: 503, json: {code: "unavailable", message: "Ollama is unreachable. Start Ollama and check its endpoint."}});
      return;
    }
    const replies: Record<string, unknown> = {
      "/health": {status: "ok"},
      "/settings/model": {provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "fixture", auto_discover: false},
      "/mcp/servers": {servers: []},
      "/mcp/discover": {discovered: [], community: [], warnings: []},
      "/agents/status": {subagent_count: 0, subagents: [], tasks: {}},
    };
    await route.fulfill({json: replies[path] ?? []});
  });
  await page.goto("/");
  await page.getByRole("button", {name: /Settings/}).click();
  await page.getByRole("button", {name: "Test connection", exact: true}).click();
  await expect(page.getByRole("alert").filter({hasText: "Ollama is unreachable"})).toHaveText(
    "Ollama is unreachable. Start Ollama and check its endpoint.",
  );
});

test("chat displays both the sent message and the assistant response", async ({page}) => {
  let goal = "";
  const task = {task_id: "fixture-task", session_id: "fixture-session", title: "Chat fixture", state: "COMPLETED", completed: true, created_at: "2026-10-31T12:00:00Z"};
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/settings/model") body = {provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "fixture", auto_discover: false};
    else if (path === "/agents/status") body = {tasks: {}, subagents: [], subagent_count: 0};
    else if (path === "/tasks" && route.request().method() === "POST") { goal = route.request().postDataJSON().goal; body = task; }
    else if (path === "/tasks/fixture-task") body = task;
    else if (path === "/tasks/fixture-task/result") body = {...task, status: "COMPLETED", reply: "Observed fixture reply", sources: []};
    else if (path.endsWith("/messages")) body = goal ? [
      {seq: 1, task_id: task.task_id, message: {role: "user", content: goal}},
      {seq: 2, task_id: task.task_id, message: {role: "assistant", content: "Observed fixture reply"}},
    ] : [];
    else if (path === "/conversations") body = goal ? [{...task, active_task: null, session_id: task.session_id}] : [];
    else if (path.endsWith("/draft")) body = {text: "", verified: false};
    await route.fulfill({json: body});
  });
  await page.goto("/");
  await page.getByPlaceholder(/Ask Raphael anything/).fill("Please retain my sent message");
  await expect(page.getByRole("button", {name: "Send", exact: true})).toBeEnabled();
  await page.getByRole("button", {name: "Send", exact: true}).click();
  await expect(page.getByRole("article").filter({hasText: "Please retain my sent message"})).toBeVisible();
  await expect(page.getByRole("article").filter({hasText: "Observed fixture reply"})).toBeVisible();
});
