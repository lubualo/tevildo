import { expect, type Page } from "@playwright/test";

export const E2E_USERNAME = process.env.E2E_USERNAME ?? "e2e";
export const E2E_PASSWORD = process.env.E2E_PASSWORD ?? "";

/** The MEP quote scripts/e2e_prepare.py seeds (ARS per USD). */
export const E2E_MEP_RATE = 1500;

/** Log in through the real login page and wait until we leave it. */
export async function login(page: Page, nextPath = "/") {
  await page.goto(nextPath === "/" ? "/login" : `/login?next=${encodeURIComponent(nextPath)}`);
  await page.getByLabel("Usuario").fill(E2E_USERNAME);
  await page.getByLabel("Contraseña").fill(E2E_PASSWORD);
  await page.getByRole("button", { name: "Ingresar" }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

/** A tiny valid single-page PDF (no real invoice data), like the backend tests use. */
export function minimalPdf(text = "Tevildo e2e invoice"): Buffer {
  const stream = `BT /F1 12 Tf 72 720 Td (${text}) Tj ET`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((obj, i) => {
    offsets.push(out.length);
    out += `${i + 1} 0 obj\n${obj}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const off of offsets) out += `${String(off).padStart(10, "0")} 00000 n \n`;
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}

/** Open "Subir factura" on the invoices page (a dialog on desktop, a drawer on phones). */
export async function openUpload(page: Page) {
  await page.goto("/invoices");
  await page.getByRole("button", { name: "Subir factura" }).first().click();
  const panel = page.getByRole("dialog");
  await expect(panel).toBeVisible();
  return panel;
}

/** Upload a PDF through the UI and return the new invoice's id (the app opens it). */
export async function uploadInvoice(page: Page, file: { name: string; buffer: Buffer }): Promise<string> {
  const panel = await openUpload(page);
  await panel.locator('input[type="file"]').setInputFiles({ ...file, mimeType: "application/pdf" });
  await expect(page).toHaveURL(/\/invoices\/[0-9a-f-]{36}$/);
  return page.url().split("/").at(-1) as string;
}

/**
 * The app's error message. Next.js also renders an empty role="alert" route
 * announcer on every page, so a bare getByRole("alert") is ambiguous.
 */
export function appAlert(page: Page) {
  return page.locator('[role="alert"]:not(#__next-route-announcer__)');
}

/** True when the page scrolls sideways (something is wider than the screen). */
export async function overflowsHorizontally(page: Page): Promise<boolean> {
  return page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
}
