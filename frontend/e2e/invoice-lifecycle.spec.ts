import { expect, test } from "@playwright/test";
import { appAlert, login, minimalPdf } from "./helpers";

test.describe("invoice lifecycle", () => {
  test.beforeEach(async ({ page }) => {
    // Save still confirms with a native alert(): accept it.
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
    await page.getByRole("combobox").filter({ hasText: /select type/i }).click();
    await page.getByRole("option", { name: "C", exact: true }).click();
    await page.locator("#invoice_number").fill(invoiceNumber);
    await page.locator("#client_name").fill("E2E Client SA");
    await page.getByRole("combobox").filter({ hasText: /currency/i }).click();
    await page.getByRole("option", { name: "ARS (Pesos)" }).click();
    await page.locator("#total_ars").fill("123456.78");
    await page.getByRole("button", { name: "Save" }).click();

    await expect
      .poll(async () => (await (await page.request.get(`/api/invoices/${invoiceId}`)).json()).invoice_number)
      .toBe(invoiceNumber);

    // Lock (irreversible): the dialog shows exactly the saved values being locked
    await page.getByRole("button", { name: "Lock Invoice" }).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText("Lock this invoice permanently?");
    const summary = dialog.getByTestId("lock-summary");
    await expect(summary).toContainText(issueDate.split("-").reverse().join("/"));
    await expect(summary).toContainText(invoiceNumber);
    await expect(summary).toContainText("E2E Client SA");
    await expect(summary).toContainText("123.456,78 ARS");
    await dialog.getByRole("button", { name: "Lock permanently" }).click();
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

    // Locked invoices are permanent: no Delete in the list, and the API refuses
    await page.goto("/invoices");
    const row = page.getByRole("row").filter({ hasText: invoiceNumber });
    await expect(row).toContainText("Locked");
    await expect(row.getByRole("button", { name: "Delete" })).toHaveCount(0);
    expect((await page.request.delete(`/api/invoices/${invoiceId}`)).status()).toBe(400);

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
  });

  test("lock is blocked while fields are missing or changes are unsaved", async ({ page }) => {
    await page.goto("/upload");
    await page.locator('input[type="file"]').setInputFiles({
      name: "e2e-incomplete.pdf",
      mimeType: "application/pdf",
      buffer: minimalPdf("incomplete"),
    });
    await expect(page.getByText("Upload Successful")).toBeVisible();
    const invoiceId = (await page.locator("text=Invoice ID:").locator("xpath=following-sibling::div[1]").innerText()).trim();

    await page.goto(`/invoices/${invoiceId}`);
    const lockButton = page.getByRole("button", { name: "Lock Invoice" });
    const reason = page.locator("#lock-blocked-reason");

    // Fresh upload: nothing saved yet
    await expect(lockButton).toBeDisabled();
    await expect(reason).toHaveText(
      "To lock, fill in and save: Issue date, Invoice type, Invoice number, Currency, Total (ARS).",
    );

    // Typing without saving: lock would use the saved (empty) values
    await page.locator("#invoice_number").fill("00009-00000001");
    await expect(lockButton).toBeDisabled();
    await expect(reason).toHaveText("Save your changes first: locking uses the saved values.");

    // Saving a partial invoice: the remaining fields are listed
    await page.getByRole("button", { name: "Save" }).click();
    await expect(reason).toHaveText("To lock, fill in and save: Issue date, Invoice type, Currency, Total (ARS).");
    await expect(lockButton).toBeDisabled();

    // The API enforces the same rule
    const lock = await page.request.post(`/api/invoices/${invoiceId}/lock`);
    expect(lock.status()).toBe(422);
    expect((await lock.json()).detail).toContain("missing issue date");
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
