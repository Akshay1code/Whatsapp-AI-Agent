import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { createServer } from "vite";
let server, child;
const owner = randomUUID();
const device = randomUUID();
test.beforeAll(async () => {
  child = spawn(
    "../backend/venv/Scripts/python.exe",
    ["../backend/browser_fixture.py"],
    {
      env: {
        ...process.env,
        TEST_OWNER: owner,
        TEST_DEVICE: device,
        ENABLE_STAGE2_ATTENTION: "true",
        FRONTEND_ORIGIN: "http://127.0.0.1:5192",
      },
      stdio: ["pipe", "pipe", "inherit"],
    },
  );
  const port = await new Promise((resolve, reject) => {
    child.once("exit", () => reject(Error("Flask fixture failed")));
    child.stdout.on("data", (buf) => {
      const m = String(buf).match(/READY (\d+)/);
      if (m) resolve(m[1]);
    });
  });
  server = await createServer({
    server: { port: 5192, proxy: { "/api": "http://127.0.0.1:" + port } },
  });
  await server.listen();
});
test.afterAll(async () => {
  if (child?.exitCode === null) {
    const closed = once(child, "exit");
    child.stdin.end();
    await closed;
  }
  await server?.close();
});
import { test, expect } from "@playwright/test";
test("local owner journey", async ({ page }) => {
  const errors = [];
  page.on("console", (msg) => {
    if (/Expected moveto|createRoot\(|Could not Fast Refresh|React Router Future Flag|removeChild/.test(msg.text()))
      errors.push(msg.text());
  });
  page.setDefaultTimeout(8000);
  page.on("pageerror", (e) => {
    console.error(e.message);
    errors.push(e.message);
  });
  await page.goto("/");
  const button = (name) =>
    page.getByRole("button", { name, exact: true }).first();
  const go = async (name) =>
    page.getByRole("navigation").getByText(name, { exact: true }).click();
  page.on("dialog", (d) =>
    d.accept(d.type() === "prompt" ? "Corrected fact" : undefined),
  );
  await page.getByLabel("Owner token").fill(owner);
  await button("Sign in").click();
  await expect(page.getByText("Recent unanswered")).toBeVisible();
  for (const path of ["/src/shared.jsx", "/src/Root.jsx"]) {
    const refreshed = page.waitForEvent("console", {
      predicate: (msg) => msg.text().includes("hot updated: " + path),
    });
    await server.reloadModule(await server.moduleGraph.getModuleByUrl(path));
    await refreshed;
  }
  await expect(page.getByText("Attention to review")).toBeVisible();
  await page.getByRole("button", { name: "ACKNOWLEDGED" }).first().click();
  await expect(page.getByText("INCOMPLETE", { exact: false })).toBeVisible();
  await button("Pause replies today").click();
  await page.getByText(/PAUSE_TODAY/).click();
  await go("Import");
  await page
    .locator("input[type=file]")
    .setInputFiles({
      name: "Jo.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(
        "12/03/26, 12:34 - Jo: Hello\n12/03/26, 12:35 - Me: Hi",
      ),
    });
  await page.getByPlaceholder("Your exported sender name").fill("Me");
  await button("Preview").click();
  await button("Confirm import").click();
  await expect(page.getByText("Import complete")).toBeVisible();
  await go("Analytics");
  await page.locator("select").first().selectOption("All time");
  await expect(page.locator(".metrics div").first()).toContainText("4");
  await go("Conversations");
  await expect(page.getByRole("heading", { name: "AI Agent" })).toBeVisible();
  await expect(page.getByPlaceholder("Message your AI Agent...")).toBeVisible();
  async function receive(message) {
    const response = await page.request.post("/api/notification", {
      headers: { "X-Webhook-Token": device },
      data: { sender: "Live contact", message, recipient_reference: "livecontact", notification_id: randomUUID() },
    });
    expect(response.ok()).toBeTruthy();
    await expect(page.getByRole("heading", { name: "AI Agent" })).toBeVisible({ timeout: 12000 });
  }
  await receive("First incoming request");
  // WhatsApp message timelines are intentionally not rendered here.
  await receive("Second incoming request");
  await page.getByRole("button", { name: /Jo ·/ }).click();
  await expect(page.getByText("Hello", { exact: true })).toBeVisible();
  await go("Settings");
  await page.getByLabel("New owner preference").fill("Keep replies concise");
  await page.getByRole("button", { name: "Add preference" }).click();
  const preference = page.locator(".row").filter({ hasText: "Keep replies concise" }).last();
  await expect(preference).toContainText("CONFIRMED");
  await preference.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Edit preference").fill("Use short Hinglish replies");
  await page.getByLabel("Edit preference").locator("..").getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Use short Hinglish replies")).toBeVisible();
  const editedPreference = page.locator(".row").filter({ hasText: "Use short Hinglish replies" }).last();
  await editedPreference.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("Use short Hinglish replies")).toHaveCount(0);
  await page.getByLabel("Natural language instruction").fill("Haan bol dena");
  await page.getByRole("button", { name: "Add instruction" }).click();
  await expect(page.getByText(/Which activity or contact/)).toBeVisible();
  await page.getByLabel("Natural language instruction").fill("Iss hafte cricket ke liye mana kar dena");
  await page.getByRole("button", { name: "Add instruction" }).click();
  const instruction = page.locator(".inset").filter({ hasText: "Iss hafte cricket ke liye mana kar dena" }).last();
  await expect(instruction).toContainText("ACTIVE");
  await instruction.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Instruction action").selectOption("ACCEPT");
  await button("Save").click();
  await expect(instruction).toContainText("ACCEPT");
  await instruction.getByRole("button", { name: "Revoke" }).click();
  await expect(instruction).toContainText("REVOKED");
  await page.getByText("Choose conversation").click();
  await page.getByRole("button", { name: /Test contact ·/ }).click();
  await page.getByLabel("user verified").check();
  await page.getByLabel("reply allowed", { exact: true }).check();
  await button("Save permissions").click();
  await expect(page.getByText("Profile updated")).toBeVisible();
  await button("Correct and verify").click();
  await expect(
    page.getByText("Corrected fact", { exact: false }),
  ).toBeVisible();
  await page.locator("section.panel.card").filter({ hasText: "Contacts & memory" })
    .getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("Corrected fact", { exact: false })).toHaveCount(
    0,
  );
  await go("Approvals");
  await page.getByLabel("Draft", { exact: true }).fill("Monday");
  await button("Save revision").click();
  await expect(page.getByText(/v2/)).toBeVisible();
  await button("Approve & send to WhatsApp").click();
  await go("Dispatches");
  await expect(page.getByText(/QUEUED/)).toBeVisible();
  await button("Cancel").click();
  await expect(page.getByText(/CANCELLED/)).toBeVisible();
  await go("Alerts");
  await expect(page.getByText("EMERGENCY REVIEW", { exact: false })).toBeVisible();
  await page.getByRole("link", { name: /Source/ }).first().click();
  await expect(page.getByRole("heading", { name: "Original message" })).toBeVisible();
  await expect(page.getByText("Which day?", { exact: true })).toBeVisible();
  await expect(page.getByText(/Intent: QUESTION/)).toBeVisible();
  await expect(page.getByText(/Held for owner review/)).toBeVisible();
  await page.locator("summary", { hasText: "Retrieved conversation context" }).click();
  await expect(page.getByText(/Synthetic context: the group discussed Saturday/)).toBeVisible();
  await page.locator("summary", { hasText: "Processing latency" }).click();
  await expect(page.getByText(/Model inference: 0.80 s/)).toBeVisible();
  await page.locator("summary", { hasText: "Attention recommendation" }).click();
  await expect(page.getByText(/Policy validation: SOURCE_LINKED_REVIEW_ONLY/)).toBeVisible();
  await expect(page.getByText(/credible_emergency_language/)).toBeVisible();
  await go("Alerts");
  await page.getByRole("button", { name: "RESOLVED" }).first().click();
  await expect(page.getByText("Review this potentially urgent message now.")).toHaveCount(0);
  await button("REVIEWED").click();
  await expect(page.getByText(/· REVIEWED/)).toBeVisible();
  await go("Tasks");
  await page.getByPlaceholder("Task title").fill("Check cricket plan");
  await button("Confirm task").click();
  await expect(page.getByText("Check cricket plan")).toBeVisible();
  await expect(page.getByRole("link", { name: "Assistant" })).toHaveCount(0);
  await page.goto("/#/assistant");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.getByLabel("Instruction", { exact: true }).fill("What is pending?");
  await button("Send").click();
  await expect(
    page.getByText("Synthetic answer", { exact: false }),
  ).toBeVisible();
  await go("Overview");
  await page.route("**/api/dashboard", (route) => route.abort());
  await button("Emergency Pause").click();
  await expect(page.getByText("Offline", { exact: true })).toBeVisible();
  await page.unroute("**/api/dashboard");
  await button("Retry").click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  for (const name of [
    "Settings",
    "Approvals",
    "Alerts",
    "Dispatches",
    "Overview",
  ]) {
    await go(name);
    await expect(page.locator("main h2").first()).toBeVisible();
    expect(await page.evaluate(() => document.body.scrollWidth)).toBe(390);
  }
  await button("Sign out").click();
  await expect(page.getByLabel("Owner token")).toBeVisible();
  expect(errors).toEqual([]);
});
