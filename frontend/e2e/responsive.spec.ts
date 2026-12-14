import { expect, test, type Page } from "@playwright/test";
import { E2E_MEP_RATE, login, minimalPdf, overflowsHorizontally, uploadInvoice } from "./helpers";

const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true };
const TABLET = { viewport: { width: 820, height: 1180 }, hasTouch: true };

async function expectNoSidewaysScroll(page: Page, path: string) {
  await page.goto(path);
  await expect(page.locator("main h1")).toBeVisible();
  expect(await overflowsHorizontally(page), `${path} scrolls sideways`).toBe(false);
}

test.describe("phone", () => {
  test.use(PHONE);

  test("bottom tabs navigate and no page scrolls sideways", async ({ page }) => {
    await login(page);
    const tabs = page.getByRole("navigation", { name: "Principal" }).filter({ visible: true });
    await expect(tabs).toHaveCount(1);

    await tabs.getByRole("link", { name: "Facturas" }).click();
    await expect(page).toHaveURL(/\/invoices$/);
    await expect(tabs.getByRole("link", { name: "Facturas" })).toHaveAttribute("aria-current", "page");

    for (const path of ["/", "/invoices", "/monotributo", "/settings"]) {
      await expectNoSidewaysScroll(page, path);
    }
  });

  test("upload opens as a bottom drawer and the invoice fits the screen", async ({ page }) => {
    await login(page);
    await uploadInvoice(page, { name: "e2e-phone.pdf", buffer: minimalPdf("phone") });
    expect(await overflowsHorizontally(page)).toBe(false);
    // The PDF opens in a new tab instead of an inline viewer
    await expect(page.getByRole("link", { name: "Ver PDF" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Guardar" })).toBeInViewport();

    await page.goto("/invoices");
    await page.getByRole("button", { name: "Subir factura" }).first().click();
    await expect(page.locator('[data-slot="drawer-content"]')).toBeVisible();
  });

  test("amounts switch to US$ at the stored MEP rate, and stay that way", async ({ page }) => {
    await login(page);
    const usage = await (await page.request.get("/api/monotributo/usage")).json();
    const limitK = Number(usage.exclusion.limit_k_ars);
    const usd = (value: number) =>
      new Intl.NumberFormat("es-AR", { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(value);

    const note = page.getByTestId("usd-rate-note");
    await expect(note).toContainText("Dólar MEP $ 1.500,00");
    const exclusion = page.getByTestId("exclusion-card");
    await expect(exclusion).toContainText("$");
    await expect(exclusion).not.toContainText("US$");

    await page.getByRole("radio", { name: "Dólares (referencia MEP)" }).click();
    await expect(exclusion).toContainText(usd(limitK / E2E_MEP_RATE));

    // The ladder shows the monthly equivalent of each annual limit, in US$ too
    await expect(page.getByTestId("category-ladder").getByTestId("per-month").first()).toContainText("US$");
    await expect(page.getByTestId("category-ladder").getByTestId("per-month").first()).toContainText("por mes");

    await page.reload();
    await expect(page.getByTestId("exclusion-card")).toContainText(usd(limitK / E2E_MEP_RATE));
    await page.getByRole("radio", { name: "Pesos" }).click();
    await expect(page.getByTestId("exclusion-card")).not.toContainText("US$");
  });
});

test.describe("tablet", () => {
  test.use(TABLET);

  test("upload opens as a dialog and pages fit", async ({ page }) => {
    await login(page);
    for (const path of ["/", "/invoices", "/monotributo", "/settings"]) {
      await expectNoSidewaysScroll(page, path);
    }
    await page.goto("/invoices");
    await page.getByRole("button", { name: "Subir factura" }).first().click();
    await expect(page.locator('[data-slot="dialog-content"]')).toBeVisible();
  });

  test("categories table switches views and shows the monthly equivalent", async ({ page }) => {
    await login(page);
    await page.goto("/monotributo");
    await expect(page.getByRole("cell", { name: /por mes/ }).first()).toBeVisible();
    await page.getByRole("radio", { name: "Cuota mensual" }).click();
    await expect(page.getByRole("columnheader", { name: "Impuesto integrado" })).toBeVisible();
    await page.getByRole("radio", { name: "Límites físicos" }).click();
    await expect(page.getByRole("columnheader", { name: "Superficie" })).toBeVisible();
  });
});
