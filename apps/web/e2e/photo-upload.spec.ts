import { test, expect, request as playwrightRequest } from "@playwright/test";
import path from "node:path";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const email = "e2e-photos@example.com";
const password = "Password1!";
const diaryName = "E2E Photos Diary";

const FIXTURE = path.join(__dirname, "fixtures/sample.jpg");

/** The fixture as a file nobody uploaded before: bytes after a JPEG's end marker are ignored.
 * The same file picked twice is one photo (skip-photos.spec.ts). */
const freshPhoto = (name = "fresh.jpg") => ({
  name,
  mimeType: "image/jpeg",
  buffer: Buffer.concat([fs.readFileSync(FIXTURE), randomBytes(16)]),
});

const REPO_ROOT = path.resolve(__dirname, "../../..");

function sql(statement: string) {
  execFileSync(
    "docker",
    ["compose", "-f", "docker-compose.yml", "-f", "docker-compose.test.yml", "exec", "-T",
      "postgres", "psql", "-U", "perfectday", "-d", "perfectday_test", "-v", "ON_ERROR_STOP=1",
      "-c", statement],
    { cwd: REPO_ROOT, stdio: "pipe" },
  );
}

const sharedState = {
  diaryId: "",
  token: "",
};

test.beforeAll(async () => {
  const ctx = await playwrightRequest.newContext();

  // Register — 201 first run, 409 on re-runs, both fine
  await ctx.post(`${API}/v1/auth/register`, {
    data: { ai_agreement: true, email, password },
  });

  // Login to get token
  const loginRes = await ctx.post(`${API}/v1/auth/login`, {
    data: { email, password },
  });
  const { access_token } = await loginRes.json();
  sharedState.token = access_token;
  // An account left from a run before row 112 has no agreement yet: agree (kept if already).
  await ctx.post(`${API}/v1/auth/ai-agreement`, {
    headers: { Authorization: `Bearer ${access_token}` },
  });

  // Plus lifts the free plan's one-photo-per-entry cap; these tests attach several.
  sql(`UPDATE users SET subscription_tier = 'plus' WHERE email = '${email}'`);

  // List diaries — reuse existing one if present
  const listRes = await ctx.get(`${API}/v1/diaries`, {
    headers: { Authorization: `Bearer ${access_token}` },
  });
  const diaries: Array<{ id: string; name: string }> = await listRes.json();
  const existing = diaries.find((d) => d.name === diaryName);

  if (existing) {
    sharedState.diaryId = existing.id;
  } else {
    const createRes = await ctx.post(`${API}/v1/diaries`, {
      headers: { Authorization: `Bearer ${access_token}` },
      data: { name: diaryName, timezone: "UTC" },
    });
    const created = await createRes.json();
    sharedState.diaryId = created.id;
  }

  // Clean up existing entries so we don't hit the free-tier manual entry
  // limit (5 entries) on repeated test runs.
  const entriesRes = await ctx.get(`${API}/v1/diaries/${sharedState.diaryId}/entries`, {
    headers: { Authorization: `Bearer ${access_token}` },
  });
  if (entriesRes.ok()) {
    const entries: Array<{ id: string }> = await entriesRes.json();
    for (const entry of entries) {
      await ctx.delete(`${API}/v1/entries/${entry.id}`, {
        headers: { Authorization: `Bearer ${access_token}` },
      });
    }
  }

  // Clean up existing photos so the grid starts empty on each run.
  const photosRes = await ctx.get(`${API}/v1/photos`, {
    headers: { Authorization: `Bearer ${access_token}` },
  });
  if (photosRes.ok()) {
    const photos: Array<{ id: string }> = await photosRes.json();
    for (const photo of photos) {
      await ctx.delete(`${API}/v1/photos/${photo.id}`, {
        headers: { Authorization: `Bearer ${access_token}` },
      });
    }
  }

  await ctx.dispose();
});

/** Log in via the real login page and wait for redirect to /diaries. */
async function loginViaUI(page: import("@playwright/test").Page) {
  await page.goto("/login");
  await page.fill("#email", email);
  await page.fill("#password", password);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/diaries/, { timeout: 10_000 });
}

test.describe("Photo library (/photos)", () => {
  test("signed out → sign-in → back to /photos (row 108)", async ({ page }) => {
    await page.goto("/photos");
    await page.waitForURL(/\/login\?next=%2Fphotos$/, { timeout: 10_000 });
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click("button[type=submit]");
    await page.waitForURL(/\/photos$/, { timeout: 10_000 });
    await expect(page.getByRole("heading", { name: /photo library/i })).toBeVisible();
    await expect(page.getByRole("button", { name: "Upload photos" })).toBeVisible();
    // The page's own error line, inside main. Next.js's route announcer is also an alert
    // (it reads out "Photo library" after the navigation), so the whole page cannot be asked.
    await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
  });

  test("upload → thumbnail appears → lightbox → escape", async ({ page }) => {
    await loginViaUI(page);

    // Navigate to the global photo library (not the old per-diary URL).
    await page.goto("/photos");
    await expect(page.getByRole("heading", { name: /photo library/i })).toBeVisible();

    // The upload button is now a real <button> that triggers a hidden file input.
    const [fileChooser] = await Promise.all([
      page.waitForEvent("filechooser"),
      page.getByRole("button", { name: /upload photo/i }).click(),
    ]);
    await fileChooser.setFiles(freshPhoto());

    // Wait for thumbnail — upload + decrypt + render.
    const thumb = page.locator('img[class*="thumbnail"]').first();
    await expect(thumb).toBeVisible({ timeout: 20_000 });

    // Open lightbox.
    await thumb.click();
    await expect(page.getByRole("dialog")).toBeVisible();

    // Escape closes it.
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).not.toBeVisible();
  });

  test("several photos from one pick → a row each, all added to the library (row 104)", async ({ page }) => {
    test.setTimeout(60_000);
    await loginViaUI(page);
    const initialLoad = page.waitForResponse(
      (r) => r.url().includes("/v1/photos") && r.request().method() === "GET" && r.ok(),
    );
    await page.goto("/photos");
    await initialLoad;
    const grid = page.locator("ul.photo-grid > li");
    const before = await grid.count();

    const names = ["one.jpg", "two.jpg", "three.jpg", "four.jpg"];
    const [fileChooser] = await Promise.all([
      page.waitForEvent("filechooser"),
      page.getByRole("button", { name: "Upload photos" }).click(),
    ]);
    expect(fileChooser.isMultiple()).toBe(true);
    await fileChooser.setFiles(names.map((name) => freshPhoto(name)));

    for (const name of names) {
      await expect(page.getByRole("listitem").filter({ hasText: name }).getByText("Added")).toBeVisible({
        timeout: 30_000,
      });
    }
    await expect(grid).toHaveCount(before + names.length, { timeout: 10_000 });
  });

  test("the network drops mid-upload → photos wait, go again by themselves, and none is there twice", async ({
    page,
    context,
  }) => {
    test.setTimeout(90_000);
    const stored = async () => {
      const ctx = await playwrightRequest.newContext();
      const login = await ctx.post(`${API}/v1/auth/login`, { data: { email, password } });
      const { access_token } = await login.json();
      const res = await ctx.get(`${API}/v1/photos`, { headers: { Authorization: `Bearer ${access_token}` } });
      const photos: Array<{ id: string }> = await res.json();
      await ctx.dispose();
      return photos.map((p) => p.id);
    };

    await loginViaUI(page);
    const initialLoad = page.waitForResponse(
      (r) => r.url().includes("/v1/photos") && r.request().method() === "GET" && r.ok(),
    );
    await page.goto("/photos");
    await initialLoad;
    const before = await stored();

    // The first photo reaches the server and is stored, but the network goes before the
    // answer arrives: the worst case, because sending it again could store it twice. The
    // rest never leave the phone.
    let cut = true;
    let answersLost = 0;
    let firstId = "";
    await page.route("**/v1/photos", async (route) => {
      if (route.request().method() !== "POST" || !cut) return route.fallback();
      if (answersLost === 0) {
        answersLost++;
        const answer = await route.fetch({ postData: freshPhoto().buffer });
        expect(answer.status()).toBe(201);
        firstId = (await answer.json()).id;
        await context.setOffline(true);
      }
      await route.abort("internetdisconnected");
    });

    const names = ["lost-answer.jpg", "cut-two.jpg", "cut-three.jpg", "cut-four.jpg"];
    const [fileChooser] = await Promise.all([
      page.waitForEvent("filechooser"),
      page.getByRole("button", { name: "Upload photos" }).click(),
    ]);
    await fileChooser.setFiles(names.map((name) => freshPhoto(name)));

    const row = (name: string) => page.getByRole("listitem").filter({ hasText: name });
    for (const name of names) await expect(row(name).getByText(/^No connection\./)).toBeVisible({ timeout: 20_000 });
    expect(answersLost).toBe(1);
    // Closing the tab now would lose them, so the browser is told to ask first.
    const asksFirst = () =>
      page.evaluate(() => !window.dispatchEvent(new Event("beforeunload", { cancelable: true })));
    expect(await asksFirst()).toBe(true);

    // Nobody touches anything: the network is back, and they finish.
    cut = false;
    await context.setOffline(false);
    for (const name of names) await expect(row(name).getByText("Added")).toBeVisible({ timeout: 30_000 });
    expect(await asksFirst()).toBe(false);

    const added = (await stored()).filter((id) => !before.includes(id));
    expect(added).toHaveLength(names.length);
    expect(added).toContain(firstId);
    await expect(page.locator("ul.photo-grid > li")).toHaveCount(before.length + names.length, { timeout: 10_000 });
  });

  test("delete photo from library → thumbnail disappears", async ({ page }) => {
    // Upload + delete in Docker can take ~40s; give this test extra budget.
    test.setTimeout(60_000);

    await loginViaUI(page);

    // Register the response waiter BEFORE navigating so we never miss the
    // initial GET /v1/photos that fires from the page's useEffect on mount.
    const initialLoad = page.waitForResponse(
      (r) => r.url().includes("/v1/photos") && r.request().method() === "GET" && r.ok(),
    );
    await page.goto("/photos");
    await expect(page.getByRole("heading", { name: /photo library/i })).toBeVisible();
    await initialLoad;

    // Upload one photo unconditionally so this test owns a known item regardless
    // of state left by sibling tests. Register the post-upload refetch waiter
    // BEFORE triggering the upload so we never miss handleUploaded's listForUser() call.
    const grid = page.locator("ul.photo-grid");
    const afterUpload = page.waitForResponse(
      (r) => r.url().includes("/v1/photos") && r.request().method() === "GET" && r.ok(),
    );
    const [fileChooser] = await Promise.all([
      page.waitForEvent("filechooser"),
      page.getByRole("button", { name: /upload photo/i }).click(),
    ]);
    await fileChooser.setFiles(freshPhoto());
    // Wait for the handleUploaded GET to settle the grid before reading any IDs.
    await afterUpload;
    await expect(grid.locator("li").first()).toBeVisible({ timeout: 5_000 });

    // Capture the identity of the first item now that the list is stable.
    const targetId = await grid.locator("li").first().getAttribute("data-photo-id");
    expect(targetId).toBeTruthy();

    // Pin the locator to the specific photo by ID — immune to any subsequent
    // re-renders that might reorder the grid between getAttribute and click.
    const targetItem = page.locator(`li[data-photo-id="${targetId}"]`);

    // Stub window.confirm to always return true — avoids any race between
    // registering a dialog event handler and the synchronous confirm() call
    // in the delete onClick handler.
    await page.evaluate(() => {
      window.confirm = () => true;
    });

    // Hover to reveal the action button, wait for it to be visible, then delete.
    await targetItem.hover();
    const deleteBtn = targetItem.getByRole("button", { name: "Delete photo" });
    await expect(deleteBtn).toBeVisible();
    await deleteBtn.click();

    // Assert that *this specific photo* is gone, not just that the count changed.
    await expect(targetItem).toHaveCount(0, { timeout: 15_000 });
  });
});

test.describe("Inline upload from entry", () => {
  test("Add photos with two files at once → both attached to entry", async ({ page }) => {
    const { diaryId, token } = sharedState;

    // Create a fresh entry via the API so we have a clean starting state.
    const ctx = await playwrightRequest.newContext();
    const entryRes = await ctx.post(`${API}/v1/diaries/${diaryId}/entries`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        entry_date: new Date().toISOString().slice(0, 10),
        title: `E2E Inline Upload ${Date.now()}`,
        body_markdown: "Test entry for inline photo upload.",
      },
    });
    const entry = await entryRes.json();
    await ctx.dispose();

    await loginViaUI(page);

    // Navigate directly to the entry detail page.
    await page.goto(`/entries/${entry.id}`);
    await page.waitForURL(`**/entries/${entry.id}`, { timeout: 10_000 });

    // Open the Add photos panel and pick two files at once from "this phone".
    await page.getByRole("button", { name: /add photos/i }).click();
    await page.locator('input[type="file"][multiple]').setInputFiles([freshPhoto("one.jpg"), freshPhoto("two.jpg")]);

    // After upload + attach, both thumbnails appear in the entry's photos strip.
    const strip = page.locator("section").filter({ hasText: /^photos/i }).locator("ul.photo-grid");
    await expect(strip.locator("li")).toHaveCount(2, { timeout: 30_000 });
  });

  test("tick several library photos → added in one go, and the entry's card counts them (row 146)", async ({ page }) => {
    test.setTimeout(60_000);
    const { diaryId, token } = sharedState;
    const headers = { Authorization: `Bearer ${token}` };
    const ctx = await playwrightRequest.newContext();
    const title = `E2E Library Pick ${Date.now()}`;
    const entryRes = await ctx.post(`${API}/v1/diaries/${diaryId}/entries`, {
      headers,
      data: { entry_date: new Date().toISOString().slice(0, 10), title, body_markdown: "Two from the library." },
    });
    const entry = await entryRes.json();
    // The fixture has no date of its own, so give two photos today's.
    for (const name of ["pick-one.jpg", "pick-two.jpg"]) {
      const up = await ctx.post(`${API}/v1/photos`, {
        headers: { ...headers, "Content-Type": "image/jpeg" },
        data: freshPhoto(name).buffer,
      });
      expect(up.status()).toBe(201);
      sql(`UPDATE photos SET taken_at = now() WHERE id = '${(await up.json()).id}'`);
    }

    await loginViaUI(page);
    await page.goto(`/entries/${entry.id}`);
    await page.getByRole("button", { name: /add photos/i }).click();
    const library = page.getByRole("group", { name: "From your library" });
    const ticks = library.getByRole("button", { name: /^Photo \d+ of \d+/ });
    await ticks.nth(0).click({ timeout: 10_000 });
    await ticks.nth(1).click();
    await expect(library.getByRole("button", { pressed: true })).toHaveCount(2);
    await library.getByRole("button", { name: "Add 2 photos" }).click();

    const strip = page.locator("section").filter({ hasText: /^photos/i }).locator("ul.photo-grid");
    await expect(strip.locator("li")).toHaveCount(2, { timeout: 15_000 });
    await expect(library.getByRole("button", { name: /^Add \d/ })).toHaveCount(0);

    const published = await ctx.post(`${API}/v1/entries/${entry.id}/publish`, { headers });
    expect(published.ok()).toBe(true);
    await ctx.dispose();
    await page.goto(`/diaries/${diaryId}`);
    await expect(page.getByRole("link", { name: new RegExp(title) })).toContainText("2 photos", { timeout: 10_000 });
  });

  test("remove photo from entry → photo disappears from strip", async ({ page }) => {
    const { diaryId, token } = sharedState;

    // Create a fresh entry via the API.
    const ctx = await playwrightRequest.newContext();
    const entryRes = await ctx.post(`${API}/v1/diaries/${diaryId}/entries`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        entry_date: new Date().toISOString().slice(0, 10),
        title: `E2E Remove Photo ${Date.now()}`,
        body_markdown: "Test entry for photo remove.",
      },
    });
    const entry = await entryRes.json();
    await ctx.dispose();

    await loginViaUI(page);

    // Navigate to the entry.
    await page.goto(`/entries/${entry.id}`);
    await page.waitForURL(`**/entries/${entry.id}`, { timeout: 10_000 });

    await page.getByRole("button", { name: /add photos/i }).click();

    // Upload a photo from "this phone" so it gets attached to this entry.
    await page.locator('input[type="file"][multiple]').setInputFiles(freshPhoto());

    // Wait for the photo strip to appear with the attached thumbnail.
    const photosSection = page.locator("section").filter({ hasText: /photos/i });
    const strip = photosSection.locator("ul.photo-grid");
    await expect(strip.locator("li").first()).toBeVisible({ timeout: 20_000 });

    // Click the remove button on the attached photo (no confirm needed).
    const firstItem = strip.locator("li").first();
    await firstItem.hover();
    await firstItem.getByRole("button", { name: "Remove photo from entry" }).click();

    // The photos section should disappear once all photos are removed.
    await expect(photosSection).not.toBeVisible({ timeout: 10_000 });
  });
});
