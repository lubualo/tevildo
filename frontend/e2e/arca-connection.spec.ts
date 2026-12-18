import { expect, test } from "@playwright/test";
import { appAlert, login, overflowsHorizontally } from "./helpers";

test.use({ viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });

const check = (environment: string, service: string, problem: string | null = null) => ({
  environment,
  service,
  health: problem ? "unreachable" : "ok",
  problem,
  duration_ms: 120,
});

test("Ajustes reports the connection with ARCA, service by service", async ({ page }) => {
  await login(page, "/settings");
  const panel = page.getByRole("region", { name: "Conexión con ARCA" });
  const button = panel.getByRole("button", { name: "Probar conexión" });

  // The e2e backend never calls ARCA: it says so instead
  await button.click();
  await expect(appAlert(page)).toContainText("La conexión con ARCA está desactivada en este servidor.");

  await page.route("**/api/arca/check", (route) =>
    route.fulfill({
      json: {
        checked_at: "2026-12-18T22:00:00Z",
        checks: [
          check("homologacion", "wsaa"),
          check("homologacion", "wsfe"),
          check("homologacion", "wsfex"),
          check("produccion", "wsaa"),
          check("produccion", "wsfe"),
          check("produccion", "wsfex", "No se pudo establecer una conexión segura con ARCA."),
        ],
      },
    }),
  );
  await button.click();
  await expect(panel).toContainText("1 de 6 servicios de ARCA no funciona desde este servidor.");
  await expect(panel.getByRole("listitem")).toHaveCount(6);
  await expect(panel).toContainText("No se pudo establecer una conexión segura con ARCA.");
  await expect(appAlert(page)).toHaveCount(0);
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("Ajustes shows the last numbers ARCA authorized", async ({ page }) => {
  const panel = page.getByRole("region", { name: "Conexión con ARCA" });

  // The e2e backend has no certificate: the app works, and the panel says so
  await login(page, "/settings");
  await expect(panel).toContainText("Sin configurar.");
  await expect(panel.getByLabel("Punto de venta")).toHaveCount(0);

  await page.route("**/api/arca/credentials", (route) =>
    route.fulfill({ json: { state: "ready", expires_at: "2028-12-18T15:00:00Z" } }),
  );
  const asked: unknown[] = [];
  await page.route("**/api/arca/last-numbers", (route) => {
    asked.push(route.request().postDataJSON());
    return route.fulfill({
      json: {
        point_of_sale: 2,
        results: [
          { invoice_type: "E", number: 12, problem: null },
          { invoice_type: "C", number: null, problem: "ARCA no respondió a tiempo." },
        ],
      },
    });
  });
  await page.reload();
  await expect(panel).toContainText("Certificado válido hasta el 18/12/2028.");

  const query = panel.getByRole("button", { name: "Consultar" });
  await panel.getByLabel("Punto de venta").fill("0");
  await query.click();
  await expect(panel).toContainText("Ingresá un número entre 1 y 99998.");
  expect(asked).toEqual([]);

  await panel.getByLabel("Punto de venta").fill("00002");
  await query.click();
  await expect(panel.getByRole("listitem").filter({ hasText: "Factura E" })).toContainText("00002-00000012");
  await expect(panel.getByRole("listitem").filter({ hasText: "Factura C" })).toContainText("ARCA no respondió a tiempo.");
  expect(asked).toEqual([{ point_of_sale: 2 }]);
  expect(await overflowsHorizontally(page)).toBe(false);
});
