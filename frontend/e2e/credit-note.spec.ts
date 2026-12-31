import { expect, test, type Page } from "@playwright/test";
import { login, minimalPdf, overflowsHorizontally, uploadInvoice } from "./helpers";

/**
 * A credit note (nota de crédito) uploaded for an invoice: the PDF names the
 * invoice, the review page links the two, and once both are locked the invoice
 * shows as cancelled and leaves the Monotributo totals. On a phone.
 */
test.use({ viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });

const TOTAL = "1000.00";

const daysAgo = (days: number) => new Date(Date.now() - days * 24 * 3600 * 1000).toISOString().slice(0, 10);
const shown = (isoDate: string) => isoDate.split("-").reverse().join("/");

async function exclusion(page: Page): Promise<{ locked_total_ars: string; cancelled_count: number }> {
  return (await (await page.request.get("/api/monotributo/usage")).json()).windows.exclusion;
}

async function choose(page: Page, field: string, option: string | RegExp) {
  await page.locator(field).click();
  await page.getByRole("option", { name: option }).click();
}

async function fillDocument(page: Page, issueDate: string, number: string) {
  await page.locator("#issue_date").fill(issueDate);
  await choose(page, "#invoice_type", /^C$/);
  await page.locator("#invoice_number").fill(number);
  await page.locator("#client_name").fill("E2E Client SA");
  await choose(page, "#currency", "ARS (pesos)");
  await page.locator("#total_ars").fill(TOTAL);
}

test("a credit note cancels its invoice and takes it out of the totals", async ({ page }) => {
  const suffix = String(Date.now()).slice(-8);
  const invoiceNumber = `00007-${suffix}`;
  const creditNoteNumber = `00008-${suffix}`;
  await login(page);

  // The invoice, locked: it counts
  const invoiceId = await uploadInvoice(page, { name: "e2e-sale.pdf", buffer: minimalPdf(`sale ${suffix}`) });
  await fillDocument(page, daysAgo(5), invoiceNumber);
  await page.getByRole("button", { name: "Guardar" }).click();
  await expect(page.getByText("Factura guardada")).toBeVisible();
  await page.getByRole("button", { name: "Bloquear factura" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Bloquear definitivamente" }).click();
  await expect(page.getByText("Factura bloqueada")).toBeVisible();
  const before = await exclusion(page);

  // Its credit note: the PDF says what it is and which invoice it cancels
  const creditNoteId = await uploadInvoice(page, {
    name: "e2e-credit-note.pdf",
    buffer: minimalPdf(`NOTA DE CREDITO COD. 13 Fac C: ${invoiceNumber}`),
  });
  // It is a credit note from the upload on, before anything is copied: it can't be locked as a sale by mistake
  await expect(page.locator("#document_kind")).toContainText("Nota de crédito");
  await expect(page.locator("#cancels_invoice_id")).toContainText("Sin elegir");
  const read = page.getByRole("region", { name: "Datos leídos del PDF" });
  await expect(read).toContainText("Nota de crédito");
  await expect(read).toContainText(invoiceNumber);
  await read.getByRole("button", { name: "Copiar al formulario" }).click();
  await expect(page.locator("#document_kind")).toContainText("Nota de crédito");
  await expect(page.locator("#cancels_invoice_id")).toContainText(`C ${invoiceNumber}`);
  expect(await overflowsHorizontally(page)).toBe(false);

  await fillDocument(page, daysAgo(3), creditNoteNumber);
  await page.getByRole("button", { name: "Guardar" }).click();
  await expect(page.getByText("Nota de crédito guardada")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Nota de crédito ${creditNoteNumber}`);
  const note = page.getByTestId("cancellation-note");
  await expect(note).toContainText(`Anula la factura C ${invoiceNumber} del ${shown(daysAgo(5))}`);
  await expect(note).toContainText("recién cuando bloquees esta nota de crédito");
  // Saved but not locked: the invoice still counts
  expect((await exclusion(page)).locked_total_ars).toBe(before.locked_total_ars);

  // Locking says exactly what it does to the invoice
  await page.getByRole("button", { name: "Bloquear nota de crédito" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("¿Bloquear esta nota de crédito para siempre?");
  await expect(dialog).toContainText(`la factura ${invoiceNumber} queda anulada`);
  await expect(dialog.getByTestId("lock-summary")).toContainText(`Factura C ${invoiceNumber}`);
  expect(await overflowsHorizontally(page)).toBe(false);
  await dialog.getByRole("button", { name: "Bloquear definitivamente" }).click();
  await expect(page.getByText("Nota de crédito bloqueada")).toBeVisible();
  await expect(page.locator("#cancels_invoice_id")).toBeDisabled();

  // The invoice left the totals, by exactly its amount
  const after = await exclusion(page);
  expect(Number(before.locked_total_ars) - Number(after.locked_total_ars)).toBeCloseTo(Number(TOTAL));
  expect(after.cancelled_count).toBe(before.cancelled_count + 1);

  // Each one leads to the other
  await note.getByRole("link", { name: `factura C ${invoiceNumber}` }).click();
  await expect(page).toHaveURL(new RegExp(`/invoices/${invoiceId}$`));
  await expect(page.getByText("Anulada", { exact: true })).toBeVisible();
  const cancelled = page.getByTestId("cancellation-note");
  await expect(cancelled).toContainText(`Anulada por la nota de crédito C ${creditNoteNumber}`);
  await expect(cancelled.getByRole("link")).toHaveAttribute("href", `/invoices/${creditNoteId}`);
  expect(await overflowsHorizontally(page)).toBe(false);

  // The list tells them apart, and Resumen explains the total
  await page.goto("/invoices");
  // By address: the credit note's row names the invoice too
  const row = (id: string) => page.locator(`a[href="/invoices/${id}"]`).filter({ visible: true });
  await expect(row(invoiceId)).toContainText("Anulada");
  await expect(row(creditNoteId)).toContainText(`Nota de crédito, anula ${invoiceNumber}`);
  await expect(row(creditNoteId)).not.toContainText("Anulada");
  expect(await overflowsHorizontally(page)).toBe(false);
  await page.goto("/");
  await expect(page.getByTestId("cancelled-exclusion")).toContainText("Anuladas por nota de crédito (no suman)");
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("a credit note without its invoice can't be locked", async ({ page }) => {
  await login(page);
  await uploadInvoice(page, {
    name: "e2e-orphan-credit-note.pdf",
    buffer: minimalPdf("NOTA DE CREDITO COD. 13 Fac C: 00099-00000001"),
  });
  await page.getByRole("region", { name: "Datos leídos del PDF" }).getByRole("button", { name: "Copiar al formulario" }).click();
  await expect(page.locator("#document_kind")).toContainText("Nota de crédito");
  await expect(page.locator("#cancels_invoice_id")).toContainText("Sin elegir");
  await expect(page.locator("#cancels-help")).toContainText("El PDF dice que anula la 00099-00000001");

  await fillDocument(page, daysAgo(2), `00008-${String(Date.now()).slice(-8)}`);
  await page.getByRole("button", { name: "Guardar" }).click();
  await expect(page.getByText("Nota de crédito guardada")).toBeVisible();
  await expect(page.getByRole("button", { name: "Bloquear nota de crédito" })).toBeDisabled();
  await expect(page.locator("#lock-blocked-reason")).toHaveText("Para bloquear, completá y guardá: factura que anula.");
  expect(await overflowsHorizontally(page)).toBe(false);
});
