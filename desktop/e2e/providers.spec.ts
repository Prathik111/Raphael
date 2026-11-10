import { test, expect } from "@playwright/test";

test("provider discovery and manual model IDs survive refresh and save", async ({ page }) => {
  let settings: Record<string, unknown> = { provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "fixture", subagent_model: "", review_model: "", tool_mode: "auto", temperature: 0.7, top_p: 0.9, top_k: 40, repeat_penalty: 1.1, num_ctx: 8192, num_predict: 1024, timeout_s: 180, think: false };
  const discoveries: Record<string, unknown>[] = [];
  const saves: Record<string, unknown>[] = [];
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
  await page.getByRole("button", {name: "Save settings", exact: true}).click();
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
