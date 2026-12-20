import { expect, test, type Page } from "@playwright/test";
import { appAlert, login, overflowsHorizontally } from "./helpers";

test.use({ viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });

async function choose(page: Page, label: string, option: string) {
  await page.getByRole("combobox", { name: label }).click();
  await page.getByRole("option", { name: option, exact: true }).click();
}

test("create a Factura E template, edit it into a C, duplicate it, archive it", async ({ page }) => {
  await login(page, "/invoices");
  await page.getByRole("link", { name: "Plantillas" }).click();
  await expect(page).toHaveURL(/\/invoices\/templates$/);
  await expect(page.getByText("Todavía no hay plantillas")).toBeVisible();
  await page.getByRole("link", { name: "Nueva plantilla" }).click();

  // Saving empty shows what is missing, inline
  await page.getByRole("button", { name: "Crear plantilla" }).click();
  await expect(page.getByText("Poné un nombre.")).toBeVisible();
  await expect(page.getByText("Elegí el país del cliente.")).toBeVisible();
  expect(await overflowsHorizontally(page)).toBe(false);

  await page.getByLabel("Nombre", { exact: true }).fill("Acme mensual");
  await page.getByLabel("Punto de venta").fill("4");
  await page.getByLabel("Nombre o razón social").fill("Acme Inc.");
  await page.getByLabel("Domicilio").fill("1 Main St, Springfield");
  await choose(page, "País", "ESTADOS UNIDOS");
  await page.getByLabel("Identificación fiscal").fill("12-3456789");
  await choose(page, "Idioma de la factura", "Inglés");
  await page.getByLabel("Descripción").fill("Software development services");
  await page.getByLabel("Monto (US$)").fill("4500");
  await page.getByLabel("Días para el pago").fill("10");
  await page.getByRole("button", { name: "Crear plantilla" }).click();

  await expect(page).toHaveURL(/\/invoices\/templates$/);
  const row = page.getByRole("link", { name: /^Acme mensual/ });
  await expect(row).toContainText("US$ 4.500,00");
  await expect(row).toContainText("Factura E, punto de venta 4");
  expect(await overflowsHorizontally(page)).toBe(false);

  // Edit into a Factura C: the client fields change with the type
  await row.click();
  await expect(page.getByRole("link", { name: "Duplicar" })).toHaveAttribute("href", /\/invoices\/templates\/new\?from=/);
  await expect(page.getByRole("button", { name: "Archivar" })).toBeVisible();
  expect(await overflowsHorizontally(page)).toBe(false);
  await page.getByRole("radio", { name: "Factura C" }).click();
  await expect(page.getByRole("combobox", { name: "País" })).toHaveCount(0);
  await page.getByLabel("Punto de venta").fill("3");
  await choose(page, "Documento", "CUIT");
  await page.getByLabel("Número de documento").fill("20-12345678-7"); // wrong check digit
  await choose(page, "Condición frente al IVA", "IVA Responsable Inscripto");
  await page.getByLabel("Monto ($)").fill("");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  // The backend checks the CUIT's last digit
  await expect(appAlert(page)).toContainText("El CUIT/CUIL no es válido");
  await page.getByLabel("Número de documento").fill("20-12345678-6");
  await page.getByRole("button", { name: "Guardar cambios" }).click();
  await expect(page).toHaveURL(/\/invoices\/templates$/);
  await expect(row).toContainText("Monto a definir");
  await expect(row).toContainText("Factura C, punto de venta 3");

  // Duplicate for another client: the invoice is kept, who the client is starts empty
  // From the list: each row has its own Duplicar
  await page.getByRole("link", { name: "Duplicar Acme mensual" }).click();
  await expect(page).toHaveURL(/\/invoices\/templates\/new\?from=/);
  await expect(page.getByLabel("Nombre", { exact: true })).toHaveValue("Acme mensual (copia)");
  await expect(page.getByRole("radio", { name: "Factura C" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByLabel("Punto de venta")).toHaveValue("3");
  await expect(page.getByLabel("Descripción")).toHaveValue("Software development services");
  await expect(page.getByLabel("Nombre o razón social")).toHaveValue("");
  await expect(page.getByLabel("Número de documento")).toHaveValue("");
  expect(await overflowsHorizontally(page)).toBe(false);
  await page.getByLabel("Nombre", { exact: true }).fill("Estudio Pérez");
  await page.getByLabel("Nombre o razón social").fill("Estudio Pérez SRL");
  await page.getByLabel("Número de documento").fill("20-12345678-6");
  await page.getByRole("button", { name: "Crear plantilla" }).click();
  await expect(page).toHaveURL(/\/invoices\/templates$/);
  const copy = page.getByRole("link", { name: /^Estudio Pérez/ });
  await expect(copy).toContainText("Factura C, punto de venta 3");

  // Archive: it asks first, then the template leaves the list (the copy stays)
  await row.click();
  await page.getByRole("button", { name: "Archivar" }).click();
  await expect(page.getByRole("alertdialog")).toContainText("Deja de aparecer al emitir");
  await page.getByRole("alertdialog").getByRole("button", { name: "Archivar" }).click();
  await expect(page).toHaveURL(/\/invoices\/templates$/);
  await expect(row).toHaveCount(0);
  await expect(copy).toBeVisible();
});

test("Ajustes keeps the issuer data printed on invoices", async ({ page }) => {
  await login(page, "/settings");
  await page.getByLabel("Domicilio comercial").fill("Calle 123, CABA");
  await page.getByLabel("Ingresos brutos").fill("Exento");
  await page.getByRole("button", { name: "Guardar ajustes" }).click();
  await expect(page.getByText("Ajustes guardados")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Domicilio comercial")).toHaveValue("Calle 123, CABA");
  await expect(page.getByLabel("Ingresos brutos")).toHaveValue("Exento");
});
