import { expect, test } from "@playwright/test";
import { E2E_PASSWORD, E2E_USERNAME, appAlert, login } from "./helpers";

test.describe("authentication", () => {
  test("pages redirect to login and return to the requested page", async ({ page }) => {
    await page.goto("/invoices");
    await expect(page).toHaveURL(/\/login\?next=%2Finvoices$/);
    await expect(page.getByRole("button", { name: "Salir" })).toHaveCount(0);

    await page.getByLabel("Usuario").fill(E2E_USERNAME);
    await page.getByLabel("Contraseña").fill(E2E_PASSWORD);
    await page.getByRole("button", { name: "Ingresar" }).click();

    await expect(page).toHaveURL(/\/invoices$/);
    await expect(page.getByRole("heading", { name: "Facturas" })).toBeVisible();
  });

  test("wrong password shows an error and sets no session", async ({ page, context }) => {
    await page.goto("/login");
    await page.getByLabel("Usuario").fill(E2E_USERNAME);
    await page.getByLabel("Contraseña").fill("definitely-not-the-password");
    await page.getByRole("button", { name: "Ingresar" }).click();

    await expect(appAlert(page)).toHaveText("Usuario o contraseña incorrectos.");
    await expect(page).toHaveURL(/\/login/);
    expect((await context.cookies()).map((c) => c.name)).not.toContain("tevildo_session");
  });

  test("session cookie is httpOnly and SameSite=Lax", async ({ page, context }) => {
    await login(page);
    const session = (await context.cookies()).find((c) => c.name === "tevildo_session");
    expect(session).toBeDefined();
    expect(session?.httpOnly).toBe(true);
    expect(session?.sameSite).toBe("Lax");
  });

  test("sign out ends the session", async ({ page }) => {
    await login(page);
    await page.getByRole("button", { name: "Salir" }).click();
    await expect(page).toHaveURL(/\/login$/);

    await page.goto("/settings");
    await expect(page).toHaveURL(/\/login\?next=%2Fsettings$/);
    const api = await page.request.get("/api/invoices");
    expect(api.status()).toBe(401);
  });
});
