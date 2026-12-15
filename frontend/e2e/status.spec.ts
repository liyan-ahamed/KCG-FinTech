import { expect, test } from "@playwright/test";

test("status page displays health responses", async ({ page }) => {
  await page.route("**/health", route => route.fulfill({ json: { status: "ok" }, headers: { "access-control-allow-origin": "*" } }));
  await page.route("**/health/db", route => route.fulfill({ status: 503, json: { status: "unavailable" }, headers: { "access-control-allow-origin": "*" } }));
  await page.goto("/");
  await expect(page.getByText("Development status")).toBeVisible();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.getByText("Unavailable", { exact: true })).toBeVisible();
});
