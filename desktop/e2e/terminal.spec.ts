import { test, expect } from "@playwright/test";

test("terminal permissions are saved disabled and need explicit enablement", async ({ page }) => {
  let servers: Record<string, unknown>[] = [];
  const saves: Record<string, unknown>[] = [];
  const enables: Record<string, unknown>[] = [];
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/settings/model") body = { provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "fixture", auto_discover: false };
    else if (path === "/agents/status") body = { tasks: {}, subagents: [], subagent_count: 0 };
    else if (path === "/mcp/discover") body = { discovered: [], warnings: [], community: [{
      name: "Terminal (built in)", description: "Approved Docker commands", url: "https://example.com/docs",
      config: { id: "terminal", transport: "terminal", terminal_access: "read-only", timeout_s: 120 },
    }] };
    else if (path === "/mcp/servers") {
      if (route.request().method() === "POST") {
        const config = route.request().postDataJSON(); saves.push(config);
        servers = [{ config, status: "disabled", error: "", tools: [] }];
      }
      body = { servers };
    } else if (path === "/mcp/enable") {
      enables.push(route.request().postDataJSON());
      servers = servers.map((server) => ({ ...server, config: { ...(server.config as object), enabled: true }, status: "connected", tools: ["mcp.terminal.fixture.0_execute"] }));
      body = { servers };
    }
    await route.fulfill({ json: body });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /Settings/ }).click();
  await page.getByRole("button", { name: "Configure", exact: true }).click();
  await expect(page.getByLabel("Connection", { exact: true })).toHaveValue("terminal");
  await expect(page.getByLabel("Terminal permissions")).toHaveValue("read-only");
  await page.getByLabel("Terminal permissions").selectOption("workspace-write");
  await page.getByRole("button", { name: "Save server (disabled)", exact: true }).click();
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0]).toMatchObject({ transport: "terminal", terminal_access: "workspace-write", enabled: false, command: "", args: [], env_names: [] });
  expect(enables).toHaveLength(0);
  await page.getByRole("button", { name: "Enable", exact: true }).click();
  await expect(page.getByRole("button", { name: "Enable and discover tools", exact: true })).toBeDisabled();
  await page.getByRole("checkbox", { name: /I reviewed this command or address/ }).check();
  await page.getByRole("button", { name: "Enable and discover tools", exact: true }).click();
  await expect.poll(() => enables.length).toBe(1);
  expect(enables[0]).toMatchObject({ id: "terminal", approved: true });
  await expect(page.getByText("Docker terminal · workspace-write · network blocked", { exact: true })).toBeVisible();
});

test("the filesystem preset saves multiple allowed folders before enablement", async ({ page }) => {
  const folders = ["C:\\Users\\Example\\Downloads", "D:\\Project files"];
  const saves: Record<string, unknown>[] = [];
  const enables: Record<string, unknown>[] = [];
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/settings/model") body = {provider: "ollama", model: "fixture", auto_discover: false};
    else if (path === "/agents/status") body = {tasks: {}, subagents: []};
    else if (path === "/mcp/discover") body = {discovered: [], warnings: [], community: [{
      name: "Filesystem", description: "Search files", url: "https://example.com/docs",
      config: {id: "filesystem", transport: "stdio", command: "npx", args: ["-y", "@modelcontextprotocol/server-filesystem"]},
    }]};
    else if (path === "/mcp/servers" || path === "/mcp/enable") {
      if (path === "/mcp/enable") enables.push(route.request().postDataJSON());
      else if (route.request().method() === "POST") saves.push(route.request().postDataJSON());
      const saved = saves.at(-1);
      const enabled = enables.length > 0;
      body = {servers: saved ? [{config: {...saved, enabled}, status: enabled ? "connected" : "disabled",
        error: "", tools: enabled ? ["mcp.filesystem.fixture.0_search_files"] : []}] : []};
    }
    await route.fulfill({json: body});
  });
  await page.goto("/");
  await page.getByRole("button", {name: /Settings/}).click();
  await page.getByRole("button", {name: "Configure", exact: true}).click();
  const save = page.getByRole("button", {name: "Save Filesystem folders"});
  await expect(save).toBeDisabled();
  await page.getByLabel("Allowed folders (one absolute path per line)").fill(folders.join("\n"));
  await save.click();
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0]).toMatchObject({
    enabled: false, args: ["-y", "@modelcontextprotocol/server-filesystem", ...folders],
  });
  expect(enables).toHaveLength(0);
  await expect(page.getByText("Folders saved. Review Filesystem connection")).toBeFocused();
  await expect(page.getByRole("button", {name: "Enable and discover tools"})).toBeDisabled();
  await page.getByRole("button", {name: "Close settings"}).click();
  await page.getByRole("button", {name: /Settings/}).click();
  await page.getByRole("button", {name: "Edit", exact: true}).click();
  await expect(page.getByLabel("Allowed folders (one absolute path per line)")).toHaveValue(folders.join("\n"));
  await page.getByRole("button", {name: "Enable", exact: true}).click();
  await page.getByRole("checkbox", {name: /I reviewed this command or address/}).check();
  await page.getByRole("button", {name: "Enable and discover tools"}).click();
  await expect.poll(() => enables).toEqual([{id: "filesystem", approved: true}]);
  await expect(page.getByText("1 tools available")).toBeVisible();
});
