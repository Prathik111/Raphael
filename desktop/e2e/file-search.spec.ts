import { expect, test } from "@playwright/test";

test("built-in file search folders persist and can be cleared without MCP", async ({ page }) => {
  const path = "C:\\Users\\Example\\Downloads";
  let folders: string[] = [];
  const mcpChanges: string[] = [];
  await page.route("http://127.0.0.1:8765/**", async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    const method = route.request().method();
    let body: unknown = [];
    if (pathname === "/settings/model") body = { provider: "ollama", model: "fixture", auto_discover: false };
    if (pathname === "/agents/status") body = { tasks: {}, subagents: [] };
    if (pathname === "/mcp/discover") body = { discovered: [], warnings: [], community: [] };
    if (pathname === "/mcp/servers") body = { servers: [] };
    if (pathname.startsWith("/mcp/") && method === "POST") mcpChanges.push(pathname);
    if (pathname === "/settings/file-search") {
      if (method === "POST") folders = route.request().postDataJSON().folders;
      body = { folders };
    }
    await route.fulfill({ json: body });
  });
  await page.goto("/");
  const settings = page.getByRole("button", { name: /Settings/ });
  await settings.click();
  const fileSearch = page.getByRole("region", { name: "File search", exact: true });
  const input = fileSearch.getByLabel("Allowed folders");
  const save = fileSearch.getByRole("button", { name: "Save file search folders" });
  await input.fill(path);
  await save.click();
  await expect(fileSearch.getByRole("status")).toHaveText("Allowed folders saved.");
  await page.getByRole("button", { name: "Close settings" }).click();
  await settings.click();
  await expect(input).toHaveValue(path);
  await input.fill("");
  await save.click();
  await expect(fileSearch.getByRole("status")).toHaveText("File search access cleared.");
  expect(folders).toEqual([]);
  expect(mcpChanges).toEqual([]);
});
