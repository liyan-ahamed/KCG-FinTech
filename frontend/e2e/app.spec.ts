import { expect, test } from "@playwright/test";

test.use({ viewport: { width: 1440, height: 900 } });

test("demo mode: sign in, see the dashboard and open an invoice", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByRole("button", { name: /Explore with demo data/ }).click();

  await expect(page.getByText("Days of cash left")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Razorpay Test Mode — no real money moves", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Needs your attention" })).toBeVisible();

  await page.getByRole("link", { name: "Invoices", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "Invoices", level: 1 })).toBeVisible();
  await page.locator('table a[href^="/invoices/"]').first().click();
  await expect(page.getByRole("heading", { name: "Timeline" })).toBeVisible();
});
