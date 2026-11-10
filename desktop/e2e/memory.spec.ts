import { test, expect } from "@playwright/test";

test("memory preferences, forgetting and read-only Obsidian connection", async ({ page }) => {
  let settings = { short_term_enabled: true, short_term_hours: 24, long_term_enabled: true, auto_save_personal_preferences: false, auto_save_long_term_facts: false };
  let saved = [{ id: "memory-fixture", content: "I use Windows 11.", source: "conversation:fixture", verified: false, automatic_fact: true, created_at: "2026-11-06T10:00:00Z" }];
  let vault = { enabled: false, vault_path: "", vault_id: "" };
  const connections: unknown[] = [];
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/settings/model") body = { provider: "ollama", endpoint: "http://127.0.0.1:11434", model: "fixture", auto_discover: false };
    else if (path === "/agents/status") body = { tasks: {}, subagents: [], subagent_count: 0 };
    else if (path === "/mcp/servers") body = { servers: [] };
    else if (path === "/mcp/discover") body = { discovered: [], community: [], warnings: [] };
    else if (path === "/memory") body = { settings, short_term: [], long_term: saved };
    else if (path === "/settings/memory") { settings = route.request().postDataJSON(); body = settings; }
    else if (path === "/memory/forget") { expect(route.request().postDataJSON()).toEqual({ memory_id: "memory-fixture" }); saved = []; body = { forgotten: true }; }
    else if (path === "/settings/obsidian") {
      if (route.request().method() === "POST") { const config = route.request().postDataJSON(); connections.push(config); vault = { ...config, vault_id: "fixture-vault" }; }
      body = vault;
    }
    await route.fulfill({ json: body });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /Settings/ }).click();
  await page.getByLabel("Working memory retention (hours)").fill("72");
  await page.getByLabel("Automatically save personal preferences").check();
  await page.getByLabel("Automatically save long-term facts").check();
  await page.getByRole("button", { name: "Save memory preferences", exact: true }).click();
  await expect.poll(() => settings.short_term_hours).toBe(72);
  expect(settings.auto_save_personal_preferences).toBe(true);
  expect(settings.auto_save_long_term_facts).toBe(true);
  await page.getByText("Long-term memories (1)", { exact: true }).click();
  await expect(page.getByText("I use Windows 11.", { exact: true })).toBeVisible();
  await expect(page.getByText(/User-stated fact · saved automatically/)).toBeVisible();
  await page.getByRole("button", { name: "Forget", exact: true }).click();
  await expect(page.getByText("Long-term memories (0)", { exact: true })).toBeVisible();
  await page.getByLabel("Obsidian vault folder").fill("C:\\Notes\\PersonalVault");
  expect(connections).toHaveLength(0);
  await page.getByRole("button", { name: "Connect read-only vault", exact: true }).click();
  await expect(page.getByText(/Vault connected · read-only/)).toBeVisible();
  expect(connections).toEqual([{ enabled: true, vault_path: "C:\\Notes\\PersonalVault" }]);
  await page.getByRole("button", { name: "Disconnect vault", exact: true }).click();
  await expect(page.getByText(/No vault connected/)).toBeVisible();
});
