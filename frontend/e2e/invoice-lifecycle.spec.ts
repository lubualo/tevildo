import { expect, test } from "@playwright/test";
import { appAlert, login, minimalPdf } from "./helpers";

test.describe("invoice lifecycle", () => {
  test.beforeEach(async ({ page }) => {
    // Save uses alert() and Lock uses confirm(): accept both.
    page.on("dialog", (dialog) => dialog.accept());
    await login(page);
  });

  test("upload, fill in, save and lock an invoice", async ({ page }) => {
    const invoiceNumber = `00009-${String(Date.now()).slice(-8)}`;
    const issueDate = new Date(Date.now() - 5 * 24 * 3600 * 1000).toISOString().slice(0, 10);

    // Upload
    await page.goto("/upload");
    await page.locator('input[type="file"]').setInputFiles({
      name: "e2e-invoice.pdf",
      mimeType: "application/pdf",
      buffer: minimalPdf(),
    });
    await expect(page.getByText("Upload Successful")).toBeVisible();
    const invoiceId = (await page.locator("text=Invoice ID:").locator("xpath=following-sibling::div[1]").innerText()).trim();
    expect(invoiceId).toMatch(/^[0-9a-f-]{36}$/);

    // The PDF is served back through the API
    const pdf = await page.request.get(`/api/invoices/${invoiceId}/pdf`);
    expect(pdf.status()).toBe(200);
    expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");

    // Fill in and save
    await page.goto(`/invoices/${invoiceId}`);
    await page.locator("#issue_date").fill(issueDate);
    await page.locator("#invoice_number").fill(invoiceNumber);
    await page.locator("#client_name").fill("E2E Client SA");
    await page.getByRole("combobox").filter({ hasText: /currency/i }).click();
    await page.getByRole("option", { name: "ARS (Pesos)" }).click();
    await page.locator("#total_ars").fill("123456.78");
    await page.getByRole("button", { name: "Save" }).click();

    await expect
      .poll(async () => (await (await page.request.get(`/api/invoices/${invoiceId}`)).json()).invoice_number)
      .toBe(invoiceNumber);

    // Lock (irreversible, confirmed via dialog)
    await page.getByRole("button", { name: "Lock Invoice" }).click();
    await expect(page.getByText("🔒 Locked")).toBeVisible();
    await expect(page.locator("#client_name")).toBeDisabled();
    await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);

    const locked = await (await page.request.get(`/api/invoices/${invoiceId}`)).json();
    expect(locked.locked_at).not.toBeNull();
    expect(locked.total_ars).toBeCloseTo(123456.78);
    expect(locked.issue_date).toBe(issueDate);

    // Locked data is immutable through the API too
    const update = await page.request.put(`/api/invoices/${invoiceId}`, { data: { notes: "tamper" } });
    expect(update.status()).toBe(400);

    // The locked invoice counts toward the rolling 12-month total
    const usage = await (await page.request.get("/api/monotributo/usage")).json();
    expect(usage.rolling_12mo_total_ars).toBeGreaterThanOrEqual(123456.78);
    await page.goto("/");
    await expect(page.getByText(/Rolling 12/i).first()).toBeVisible();
  });

  test("validation errors from the API are shown readably", async ({ page }) => {
    await page.goto("/upload");
    await page.locator('input[type="file"]').setInputFiles({
      name: "e2e-invalid.pdf",
      mimeType: "application/pdf",
      buffer: minimalPdf("validation"),
    });
    await expect(page.getByText("Upload Successful")).toBeVisible();
    const invoiceId = (await page.locator("text=Invoice ID:").locator("xpath=following-sibling::div[1]").innerText()).trim();

    await page.goto(`/invoices/${invoiceId}`);
    await page.locator("#total_ars").fill("99999999999"); // beyond Numeric(12,2)
    await page.getByRole("button", { name: "Save" }).click();

    const alert = appAlert(page);
    await expect(alert).toContainText("total_ars");
    await expect(alert).not.toContainText("[object Object]");
  });

  test("non-PDF uploads are rejected with a clear message", async ({ page }) => {
    await page.goto("/upload");
    await page.locator('input[type="file"]').setInputFiles({
      name: "fake.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("this is not a pdf"),
    });
    await expect(appAlert(page)).toHaveText("Only PDF files are accepted");
  });
});
