import { expect, test } from "@playwright/test";
import { appAlert, login, minimalPdf, openUpload, uploadInvoice } from "./helpers";

test.describe("invoice lifecycle", () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test("upload, fill in, save and lock an invoice", async ({ page }) => {
    const invoiceNumber = `00009-${String(Date.now()).slice(-8)}`;
    const issueDate = new Date(Date.now() - 5 * 24 * 3600 * 1000).toISOString().slice(0, 10);

    // Upload from the invoices page; the new invoice opens
    const invoiceId = await uploadInvoice(page, { name: "e2e-invoice.pdf", buffer: minimalPdf() });
    await expect(page.getByText("Factura subida")).toBeVisible();

    // The PDF is served back through the API
    const pdf = await page.request.get(`/api/invoices/${invoiceId}/pdf`);
    expect(pdf.status()).toBe(200);
    expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");

    // Fill in and save
    await page.locator("#issue_date").fill(issueDate);
    await page.locator("#invoice_type").click();
    await page.getByRole("option", { name: "C", exact: true }).click();
    await page.locator("#invoice_number").fill(invoiceNumber);
    await page.locator("#client_name").fill("E2E Client SA");
    await page.locator("#currency").click();
    await page.getByRole("option", { name: "ARS (pesos)" }).click();
    await page.locator("#total_ars").fill("123456.78");
    await page.getByRole("button", { name: "Guardar" }).click();
    await expect(page.getByText("Factura guardada")).toBeVisible();

    await expect
      .poll(async () => (await (await page.request.get(`/api/invoices/${invoiceId}`)).json()).invoice_number)
      .toBe(invoiceNumber);

    // Lock (irreversible): the dialog shows exactly the saved values being locked
    await page.getByRole("button", { name: "Bloquear factura" }).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText("¿Bloquear esta factura para siempre?");
    const summary = dialog.getByTestId("lock-summary");
    await expect(summary).toContainText(issueDate.split("-").reverse().join("/"));
    await expect(summary).toContainText(invoiceNumber);
    await expect(summary).toContainText("E2E Client SA");
    await expect(summary).toContainText("123.456,78 ARS");
    await dialog.getByRole("button", { name: "Bloquear definitivamente" }).click();
    await expect(page.getByText("Bloqueada", { exact: true })).toBeVisible();
    await expect(page.locator("#client_name")).toBeDisabled();
    await expect(page.getByRole("button", { name: "Guardar" })).toHaveCount(0);
    // Locked invoices are permanent: no delete
    await expect(page.getByRole("button", { name: "Eliminar" })).toHaveCount(0);

    const locked = await (await page.request.get(`/api/invoices/${invoiceId}`)).json();
    expect(locked.locked_at).not.toBeNull();
    expect(locked.total_ars).toBeCloseTo(123456.78);
    expect(locked.issue_date).toBe(issueDate);

    // Locked data is immutable through the API too
    const update = await page.request.put(`/api/invoices/${invoiceId}`, { data: { notes: "tamper" } });
    expect(update.status()).toBe(400);
    expect((await page.request.delete(`/api/invoices/${invoiceId}`)).status()).toBe(400);

    // The list shows it as locked
    await page.goto("/invoices");
    const row = page.getByRole("row").filter({ hasText: invoiceNumber });
    await expect(row).toContainText("Bloqueada");

    // The locked invoice counts in the exclusion window (money arrives as exact strings)
    const usage = await (await page.request.get("/api/monotributo/usage")).json();
    expect(Number(usage.windows.exclusion.locked_total_ars)).toBeGreaterThanOrEqual(123456.78);
    expect(usage.windows.exclusion.locked_total_ars).toMatch(/^\d+\.\d{2}$/);
    await page.goto("/");
    const exclusion = page.getByTestId("exclusion-card");
    await expect(exclusion).toContainText("Exclusión: últimos 12 meses");
    await expect(exclusion).toContainText("del límite de la categoría K");
    await expect(page.getByTestId("current-recategorization-card")).toContainText("Recategorización en curso");
    await expect(page.getByTestId("last-recategorization-card")).toContainText("Última recategorización");
    await expect(page.getByTestId("category-ladder")).toContainText("Escalera de categorías");
  });

  test("lock is blocked while fields are missing or changes are unsaved", async ({ page }) => {
    const invoiceId = await uploadInvoice(page, { name: "e2e-incomplete.pdf", buffer: minimalPdf("incomplete") });
    const lockButton = page.getByRole("button", { name: "Bloquear factura" });
    const reason = page.locator("#lock-blocked-reason");

    // Fresh upload: nothing saved yet
    await expect(lockButton).toBeDisabled();
    await expect(reason).toHaveText(
      "Para bloquear, completá y guardá: fecha de emisión, tipo, número, moneda, total en pesos.",
    );

    // Typing without saving: lock would use the saved (empty) values
    await page.locator("#invoice_number").fill("00009-00000001");
    await expect(lockButton).toBeDisabled();
    await expect(reason).toHaveText("Guardá los cambios primero: el bloqueo usa los valores guardados.");

    // Saving a partial invoice: the remaining fields are listed
    await page.getByRole("button", { name: "Guardar" }).click();
    await expect(reason).toHaveText("Para bloquear, completá y guardá: fecha de emisión, tipo, moneda, total en pesos.");
    await expect(lockButton).toBeDisabled();

    // The API enforces the same rule
    const lock = await page.request.post(`/api/invoices/${invoiceId}/lock`);
    expect(lock.status()).toBe(422);
    expect((await lock.json()).detail).toContain("fecha de emisión");
  });

  test("validation errors from the API are shown readably", async ({ page }) => {
    await uploadInvoice(page, { name: "e2e-invalid.pdf", buffer: minimalPdf("validation") });
    await page.locator("#total_ars").fill("99999999999"); // beyond Numeric(12,2)
    await page.getByRole("button", { name: "Guardar" }).click();

    const alert = appAlert(page);
    await expect(alert).toContainText("total_ars");
    await expect(alert).not.toContainText("[object Object]");
  });

  test("non-PDF uploads are rejected with a clear message", async ({ page }) => {
    const panel = await openUpload(page);
    await panel.locator('input[type="file"]').setInputFiles({
      name: "fake.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("this is not a pdf"),
    });
    await expect(appAlert(page)).toHaveText("Solo se aceptan archivos PDF.");
    await expect(page).toHaveURL(/\/invoices$/);
  });

  test("the old upload page redirects to the invoices page", async ({ page }) => {
    await page.goto("/upload");
    await expect(page).toHaveURL(/\/invoices$/);
  });
});
