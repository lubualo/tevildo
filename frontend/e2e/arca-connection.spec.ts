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
