import { expect, test, type Page } from "@playwright/test";
import { login, overflowsHorizontally } from "./helpers";

/**
 * The issue flow. The e2e backend never calls ARCA, so /api/issuance is
 * answered here (page.route); the template is a real one.
 */
test.use({ viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });

// 12:00 in Argentina: the form's default date is that day
const NOW = "2026-12-18T15:00:00Z";
const RESOLVE_AFTER = "2026-12-18T15:02:00Z";
const ISSUANCE_ID = "11111111-1111-4111-8111-111111111111";
const INVOICE_ID = "22222222-2222-4222-8222-222222222222";
const CAE = "76123456789012";
const RATE = "1191.384000";

type Json = Record<string, unknown>;

let templateId = "";

// Annual limits A to K; F ends at 41.67 M and K at the K limit
const LIMITS = [
  "8992597.87", "13175201.52", "18473166.15", "22934610.05", "26977793.60", "33809379.57",
  "40431835.35", "61344853.64", "68664410.05", "78632948.76", "94805682.90",
];

const ladder = (before: string, after: string): Json => ({
  steps: LIMITS.map((limit, index) => ({ letter: "ABCDEFGHIJK"[index], limit })),
  total_before: before,
  total_after: after,
  annualized: false,
});

const check = (changes: Json = {}): Json => ({
  judged: true,
  limit_k: "94805682.90",
  total_before: "57800000.00",
  total_after: "63161228.00",
  percent_before: "61.0",
  percent_after: "66.6",
  level_after: "safe",
  exceeds_k: false,
  category_before: "F",
  category_after: "F",
  left_to_k: "31644454.90",
  category_left: "2310400.00",
  ladder: ladder("34000000.00", "39361228.00"),
  ...changes,
});

const preview = (changes: Json = {}): Json => ({
  template_id: templateId,
  invoice_type: "E",
  point_of_sale: 4,
  number: 1,
  number_text: "00004-00000001",
  issue_date: "2026-12-18",
  currency: "USD",
  total: "4500.00",
  rate: RATE,
  rate_date: "2026-12-17",
  total_ars: "5361228.00",
  service_from: "2026-11-01",
  service_to: "2026-11-30",
  payment_due: "2027-01-17",
  client_name: "Acme Inc.",
  client_id_label: "Tax ID",
  client_id: "12-3456789",
  client_iva_condition: null,
  client_country: "ESTADOS UNIDOS",
  payment_method: "Transferencia bancaria",
  description: "Software development services",
  issuer_name: "Ana Pérez",
  issuer_address: "Av. Siempreviva 742, CABA",
  is_test: true,
  check: check(),
  missing_issuer_fields: [],
  blocked_by: null,
  ...changes,
});

const issuance = (changes: Json = {}): Json => ({
  id: ISSUANCE_ID,
  environment: "homologacion",
  invoice_type: "E",
  point_of_sale: 4,
  number: 1,
  number_text: "00004-00000001",
  request_id: 1,
  template_id: templateId,
  document_kind: "invoice",
  cancels: null,
  credit_note: null,
  cancellable: true,
  state: "authorized",
  unresolved: false,
  pdf_missing: false,
  issue_date: "2026-12-18",
  client_name: "Acme Inc.",
  currency: "USD",
  total: "4500.00",
  rate: RATE,
  total_ars: "5361228.00",
  cae: CAE,
  cae_due_date: "2026-12-28",
  error_code: null,
  error_message: null,
  observations: [],
  resolution_note: null,
  invoice_id: INVOICE_ID,
  created_at: NOW,
  sent_at: NOW,
  resolved_at: "2026-12-18T15:00:03Z",
  resolve_after: null,
  conflict: null,
  // Read back from ARCA right after the CAE: the same invoice that was sent
  verification: {
    outcome: "verified",
    checked_at: "2026-12-18T15:00:04Z",
    found: true,
    differences: [],
    retry_failed_at: null,
  },
  ...changes,
});

const unanswered = (changes: Json = {}): Json =>
  issuance({
    state: "unknown",
    unresolved: true,
    cae: null,
    cae_due_date: null,
    invoice_id: null,
    resolved_at: null,
    resolve_after: RESOLVE_AFTER,
    error_code: "timeout",
    error_message: "ARCA no respondió a tiempo.",
    verification: null,
    ...changes,
  });

/** What the app asked the issuance API for, and what it answers next. */
interface FakeArca {
  preview: Json;
  /** The answer to issuing; afterwards, the issuance as GET shows it. */
  issued: Json;
  /** The answers of "Consultar a ARCA", in order. */
  resolutions: Json[];
  /** The answers of "Verificar en ARCA", in order. */
  verifications: Json[];
  calls: { preview: unknown[]; issue: unknown[]; resolve: number; verify: number; dismiss: unknown[] };
}

async function fakeIssuanceApi(
  page: Page,
  start: Partial<Pick<FakeArca, "preview" | "issued" | "resolutions" | "verifications">> = {},
) {
  const arca: FakeArca = {
    preview: start.preview ?? preview(),
    issued: start.issued ?? issuance(),
    resolutions: start.resolutions ?? [],
    verifications: start.verifications ?? [],
    calls: { preview: [], issue: [], resolve: 0, verify: 0, dismiss: [] },
  };
  await page.route(/\/api\/issuance(\/[^?]*)?$/, (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/issuance", "");
    const posted = request.method() === "POST";
    if (path === "/preview") {
      arca.calls.preview.push(request.postDataJSON());
      return route.fulfill({ json: arca.preview });
    }
    if (path === "" && posted) {
      arca.calls.issue.push(request.postDataJSON());
      return route.fulfill({ json: arca.issued });
    }
    if (path === "") return route.fulfill({ json: [arca.issued] });
    if (path.endsWith("/resolve")) {
      arca.calls.resolve += 1;
      arca.issued = arca.resolutions.shift() ?? arca.issued;
    } else if (path.endsWith("/verify")) {
      arca.calls.verify += 1;
      arca.issued = arca.verifications.shift() ?? arca.issued;
    } else if (path.endsWith("/dismiss")) {
      const body = request.postDataJSON() as { note: string };
      arca.calls.dismiss.push(body);
      arca.issued = issuance({
        state: "not_issued",
        cae: null,
        cae_due_date: null,
        invoice_id: null,
        resolution_note: body.note,
        verification: null,
        error_message: "Descartada: lo que ARCA tiene con ese número no es esta factura.",
      });
    }
    return route.fulfill({ json: arca.issued });
  });
  return arca;
}

test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: new Date(NOW) });
  await login(page, "/invoices");
  const created = await page.request.post("/api/templates", {
    data: {
      name: "Acme mensual",
      invoice_type: "E",
      point_of_sale: 4,
      client_name: "Acme Inc.",
      client_address: "1 Main St, Springfield",
      client_country: 212,
      client_tax_id: "12-3456789",
      language: 2,
      doc_type: null,
      doc_number: null,
      iva_condition: null,
      description: "Software development services",
      amount: "4500.00",
      payment_days: 30,
      service_period: "previous_month",
    },
  });
  expect(created.status()).toBe(201);
  templateId = (await created.json()).id;
});

// Other specs start without templates
test.afterEach(async ({ page }) => {
  await page.request.post(`/api/templates/${templateId}/archive`);
});

test("the form says whether ARCA answers before anything is filled in", async ({ page }) => {
  await fakeIssuanceApi(page);
  const asked: unknown[] = [];
  let answer: Json = { invoice_type: "E", number: null, problem: "ARCA no respondió a tiempo." };
  await page.route("**/api/arca/last-numbers", (route) => {
    asked.push(route.request().postDataJSON());
    return route.fulfill({ json: { point_of_sale: 4, results: [answer] } });
  });
  await page.goto("/invoices/issue");
  const status = page.getByTestId("arca-status");
  await expect(status).toContainText("ARCA no respondió a tiempo. Es probable que la vista previa también falle.");
  expect(asked[0]).toEqual({ point_of_sale: 4, invoice_type: "E" }); // the dev server runs effects twice
  expect(await overflowsHorizontally(page)).toBe(false);

  answer = { invoice_type: "E", number: 0, problem: null }; // none issued yet is an answer too
  await status.getByRole("button", { name: "Volver a probar" }).click();
  await expect(status).toHaveText("ARCA de prueba responde.");

  // It only informs: the preview takes its place
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(page.getByRole("region", { name: "Vista previa de la factura" })).toBeVisible();
  await expect(status).toHaveCount(0);
});

async function openPreview(page: Page) {
  await page.goto("/invoices/issue");
  await expect(page.getByRole("combobox", { name: "Plantilla" })).toContainText("Acme mensual");
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(page.getByRole("region", { name: "Vista previa de la factura" })).toBeVisible();
}

test("issue a Factura E from a template: preview, confirm, CAE", async ({ page }) => {
  const arca = await fakeIssuanceApi(page);
  await page.getByRole("link", { name: "Emitir factura" }).click();
  await expect(page).toHaveURL(/\/invoices\/issue$/);

  // The only template is already chosen, with its amount and today's date
  await expect(page.getByRole("combobox", { name: "Plantilla" })).toContainText("Acme mensual");
  await expect(page.getByText("Factura E, punto de venta 4, en dólares.")).toBeVisible();
  await expect(page.getByLabel("Fecha de la factura")).toHaveValue("2026-12-18");
  const amount = page.getByLabel("Monto en US$");
  await expect(amount).toHaveValue("4500,00");

  // A wrong amount is caught before asking ARCA anything
  await amount.fill("4.500,00");
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(page.getByText("Un monto mayor a 0, con hasta 2 decimales y sin puntos de miles.")).toBeVisible();
  expect(arca.calls.preview).toEqual([]);

  await amount.fill("4500");
  await page.getByRole("button", { name: "Vista previa" }).click();
  const sheet = page.getByRole("region", { name: "Vista previa de la factura" });
  await expect(sheet).toContainText("00004-00000001");
  await expect(sheet).toContainText("Ana Pérez");
  await expect(sheet).toContainText("ESTADOS UNIDOS");
  await expect(sheet).toContainText("01/11/2026 al 30/11/2026");
  await expect(sheet).toContainText("Cotización de ARCA del 17/12/2026");
  await expect(sheet).toContainText("$ 1.191,384");
  await expect(sheet).toContainText("$ 5.361.228,00");
  await expect(sheet).toContainText("Comprobante de prueba, sin validez fiscal");
  const monotributo = page.getByRole("region", { name: "Monotributo con esta factura" });
  await expect(monotributo).toContainText("Hasta el límite K (exclusión) te quedan");
  await expect(monotributo).toContainText("$ 31.644.454,90");
  await expect(monotributo).toContainText("Pasás de 61,0 % a 66,6 % del límite.");
  await expect(monotributo).toContainText("Antes de pasar de la categoría F a la G te quedan");
  await expect(monotributo).toContainText("$ 2.310.400,00");
  expect(arca.calls.preview).toEqual([{ template_id: templateId, issue_date: "2026-12-18", amount: "4500" }]);
  expect(await overflowsHorizontally(page)).toBe(false);

  // The preview answers for exact values: changing one drops it
  await amount.fill("4600");
  await expect(sheet).toHaveCount(0);
  await amount.fill("4500");
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(sheet).toBeVisible();

  // Nothing is sent until the confirmation, which says exactly what will be
  await page.getByRole("button", { name: "Emitir en ARCA de prueba" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText(
    "Vas a emitir la Factura E 00004-00000001 por US$ 4.500,00 en ARCA de prueba.",
  );
  await expect(dialog.getByTestId("issue-summary")).toContainText("$ 5.361.228,00");
  await expect(dialog.getByTestId("category-change")).toHaveCount(0); // the projection stays in F
  expect(arca.calls.issue).toEqual([]);
  await dialog.getByRole("button", { name: "Emitir factura" }).click();

  await expect(page).toHaveURL(new RegExp(`/invoices/issuances/${ISSUANCE_ID}$`));
  expect(arca.calls.issue).toEqual([
    {
      template_id: templateId,
      issue_date: "2026-12-18",
      amount: "4500",
      expected_number: 1,
      expected_rate: RATE,
      acknowledge_k: false,
    },
  ]);
  const outcome = page.getByRole("region", { name: "ARCA autorizó la factura" });
  await expect(outcome).toContainText(CAE);
  await expect(outcome).toContainText("28/12/2026");
  await expect(outcome.getByRole("link", { name: "Ver la factura" })).toHaveAttribute("href", `/invoices/${INVOICE_ID}`);
  await expect(outcome.getByRole("link", { name: "Abrir el PDF" })).toHaveAttribute(
    "href",
    `/api/invoices/${INVOICE_ID}/pdf`,
  );
  await expect(page.getByText("Prueba", { exact: true })).toBeVisible();
  // ARCA was asked to show the invoice back, and it is the one that was sent
  await expect(outcome.getByTestId("verification")).toContainText("Verificada en ARCA");
  await expect(outcome.getByTestId("verification")).toContainText("tiene la misma factura que enviaste");
  expect(await overflowsHorizontally(page)).toBe(false);

  // Emisiones lists it
  await page.getByRole("link", { name: "Emisiones" }).click();
  const row = page.getByRole("link", { name: /Factura E 00004-00000001/ });
  await expect(row).toContainText("Autorizada");
  await expect(row).toContainText("US$ 4.500,00");
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("an invoice that moves the projected category says so before confirming", async ({ page }) => {
  const arca = await fakeIssuanceApi(page, {
    preview: preview({
      check: check({
        category_before: "F",
        category_after: "G",
        category_left: "8400000.00",
        ladder: ladder("38000000.00", "43361228.00"),
      }),
    }),
  });
  await openPreview(page);
  const monotributo = page.getByRole("region", { name: "Monotributo con esta factura" });
  await expect(monotributo).toContainText("La proyección para la próxima recategorización pasa de F a G.");
  // The ladder draws it: the total on the category table, without and with the invoice
  await expect(
    monotributo.getByRole("img", {
      name: "Categoría: el total de la recategorización pasa de $ 38.000.000,00 a $ 43.361.228,00; la proyección pasa de F a G",
    }),
  ).toBeVisible();
  await expect(monotributo.getByTestId("category-ladder")).toContainText("ABCDEFGHIJK");

  await page.getByRole("button", { name: "Emitir en ARCA de prueba" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog.getByTestId("category-change")).toHaveText(
    "Con esta factura, tu categoría proyectada para la próxima recategorización pasa de F a G.",
  );
  // Information only: it doesn't ask for anything
  await expect(dialog.getByRole("checkbox")).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "Emitir factura" })).toBeEnabled();
  expect(await overflowsHorizontally(page)).toBe(false);
  await dialog.getByRole("button", { name: "Cancelar" }).click();
  expect(arca.calls.issue).toEqual([]);
});

test("fields stay light on a computer in dark mode", async ({ page }) => {
  // The app has one theme: the components' dark styles used to follow the system and grey the fields
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/invoices/issue");
  await expect(page.getByRole("combobox", { name: "Plantilla" })).toContainText("Acme mensual");
  const transparent = "rgba(0, 0, 0, 0)";
  await expect(page.getByLabel("Monto en US$")).toHaveCSS("background-color", transparent);
  await expect(page.getByRole("combobox", { name: "Plantilla" })).toHaveCSS("background-color", transparent);
});

test("passing K asks for an explicit acknowledgement; missing data and an open issuance block", async ({ page }) => {
  const arca = await fakeIssuanceApi(page, {
    preview: preview({
      check: check({ exceeds_k: true, level_after: "danger", percent_after: "101.2", left_to_k: "-1137668.19" }),
    }),
  });
  await openPreview(page);
  const monotributo = page.getByRole("region", { name: "Monotributo con esta factura" });
  await expect(monotributo).toContainText("Con esta factura superás el límite de la categoría K");
  await expect(monotributo).toContainText("Superás el límite K (exclusión) por");
  expect(await overflowsHorizontally(page)).toBe(false);

  await page.getByRole("button", { name: "Emitir en ARCA de prueba" }).click();
  const dialog = page.getByRole("alertdialog");
  const confirm = dialog.getByRole("button", { name: "Emitir factura" });
  await expect(confirm).toBeDisabled();
  await dialog.getByRole("checkbox", { name: /supero el límite de la categoría K/ }).click();
  await confirm.click();
  await expect(page).toHaveURL(new RegExp(`/invoices/issuances/${ISSUANCE_ID}$`));
  expect(arca.calls.issue).toMatchObject([{ acknowledge_k: true }]);

  // Issuer data missing in Ajustes, and an unresolved issuance on the sequence
  arca.preview = preview({
    issuer_name: null,
    issuer_address: null,
    missing_issuer_fields: ["razón social", "domicilio comercial"],
    blocked_by: ISSUANCE_ID,
  });
  await openPreview(page);
  await expect(page.getByText("Faltan datos tuyos que la factura tiene que mostrar: razón social, domicilio comercial.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Completalos en Ajustes" })).toHaveAttribute("href", "/settings");
  await expect(page.getByRole("link", { name: "Ver la emisión" })).toHaveAttribute(
    "href",
    `/invoices/issuances/${ISSUANCE_ID}`,
  );
  await expect(page.getByRole("button", { name: "Emitir en ARCA de prueba" })).toBeDisabled();
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("an issue without an answer waits two minutes, then asks ARCA", async ({ page }) => {
  const arca = await fakeIssuanceApi(page, { issued: unanswered(), resolutions: [issuance()] });
  await openPreview(page);
  await page.getByRole("button", { name: "Emitir en ARCA de prueba" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Emitir factura" }).click();

  const outcome = page.getByRole("region", { name: "No sabemos si ARCA la autorizó" });
  await expect(outcome).toContainText("ARCA no respondió a tiempo.");
  await expect(outcome).toContainText("no emitas esta factura desde la página de ARCA");
  const ask = outcome.getByRole("button", { name: "Consultar a ARCA" });
  await expect(ask).toBeDisabled();
  await expect(outcome.getByRole("timer")).toContainText(/Disponible en [01]:\d\d/);
  expect(await overflowsHorizontally(page)).toBe(false);

  // Facturas says an issuance is waiting, and leads back to it
  await page.goto("/invoices");
  await expect(page.getByRole("status").filter({ hasText: "sin resolver" })).toContainText(
    "La emisión de la Factura E 00004-00000001 quedó sin resolver.",
  );
  expect(await overflowsHorizontally(page)).toBe(false);
  await page.getByRole("link", { name: "Resolverla" }).click();
  await expect(ask).toBeDisabled();

  await page.clock.fastForward("02:05");
  await expect(ask).toBeEnabled();
  expect(arca.calls.resolve).toBe(0);
  await ask.click();
  await expect(page.getByRole("region", { name: "ARCA autorizó la factura" })).toContainText(CAE);
  expect(arca.calls.resolve).toBe(1);
});

test("a conflict shows both sides and is dismissed with a note", async ({ page }) => {
  const sent = { request_id: "1", issue_date: "2026-12-18", total: "4500", currency: "DOL", rate: "1191.384", result: "A" };
  const conflict = unanswered({
    state: "conflict",
    resolve_after: NOW,
    error_code: "conflict",
    error_message: "ARCA tiene una factura con ese número, pero no coincide con la que enviaste.",
    conflict: { asked_at: "2026-12-18T15:03:00Z", last_number: 1, sent, found: { ...sent, total: "4600" } },
  });
  const arca = await fakeIssuanceApi(page, { issued: conflict, resolutions: [conflict] });
  await page.goto(`/invoices/issuances/${ISSUANCE_ID}`);

  const outcome = page.getByRole("region", { name: "ARCA tiene otra cosa con este número" });
  await expect(outcome).toContainText("no coincide con la que enviaste");
  const total = outcome.getByRole("row", { name: /Total/ });
  await expect(total).toContainText("4500");
  await expect(total).toContainText("4600");
  await expect(outcome.getByRole("row", { name: /Fecha/ })).toContainText("18/12/2026");
  expect(await overflowsHorizontally(page)).toBe(false);

  await outcome.getByRole("button", { name: "Volver a consultar" }).click();
  await expect.poll(() => arca.calls.resolve).toBe(1);
  await expect(outcome).toBeVisible();

  // Dismissing asks first, and needs a real explanation
  await outcome.getByRole("button", { name: "Descartar" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("no es esta factura");
  await dialog.getByLabel("Por qué la descartás").fill("no");
  await dialog.getByRole("button", { name: "Descartar emisión" }).click();
  await expect(dialog).toContainText("Explicá por qué la descartás (al menos 10 caracteres).");
  expect(arca.calls.dismiss).toEqual([]);
  expect(await overflowsHorizontally(page)).toBe(false);

  await dialog.getByLabel("Por qué la descartás").fill("La emití yo desde la página de ARCA.");
  await dialog.getByRole("button", { name: "Descartar emisión" }).click();
  const ended = page.getByRole("region", { name: "La factura no se emitió" });
  await expect(ended).toContainText("Tu nota al descartarla: La emití yo desde la página de ARCA.");
  expect(arca.calls.dismiss).toEqual([{ note: "La emití yo desde la página de ARCA." }]);
  await expect(ended.getByRole("link", { name: "Emitir de nuevo" })).toHaveAttribute(
    "href",
    `/invoices/issue?template=${templateId}`,
  );
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("an invoice ARCA shows differently says so, and can be read again", async ({ page }) => {
  const checkedAt = "2026-12-18T15:00:04Z";
  const mismatch = {
    outcome: "mismatch",
    checked_at: checkedAt,
    found: true,
    differences: [{ field: "total", sent: "4500", found: "4600" }],
    retry_failed_at: null,
  };
  const different = issuance({ verification: mismatch });
  // ARCA not answering a later read says nothing: the difference it showed stays
  const unanswered = issuance({ verification: { ...mismatch, retry_failed_at: "2026-12-18T15:10:00Z" } });
  const arca = await fakeIssuanceApi(page, { issued: different, verifications: [unanswered, issuance()] });

  // Emisiones flags it: it is authorized, but a person has to look
  await page.goto("/invoices/issuances");
  await expect(page.getByRole("link", { name: /Factura E 00004-00000001/ })).toContainText("No coincide con ARCA");

  await page.goto(`/invoices/issuances/${ISSUANCE_ID}`);
  const outcome = page.getByRole("region", { name: "ARCA autorizó la factura" });
  const readBack = outcome.getByTestId("verification");
  await expect(readBack).toContainText("ARCA tiene datos distintos de los que enviaste");
  const total = readBack.getByRole("row", { name: /Total/ });
  await expect(total).toContainText("4500");
  await expect(total).toContainText("4600");
  // The invoice itself is untouched: its CAE and its links are still there
  await expect(outcome).toContainText(CAE);
  await expect(outcome.getByRole("link", { name: "Ver la factura" })).toBeVisible();
  expect(await overflowsHorizontally(page)).toBe(false);

  // Reading again is only a question to ARCA: first it doesn't answer, then it shows the same invoice
  await readBack.getByRole("button", { name: "Verificar de nuevo" }).click();
  await expect(readBack.getByTestId("unanswered-retry")).toContainText("no respondió");
  await expect(readBack).toContainText("ARCA tiene datos distintos de los que enviaste");
  await expect(readBack.getByRole("row", { name: /Total/ })).toContainText("4600");
  expect(await overflowsHorizontally(page)).toBe(false);
  await readBack.getByRole("button", { name: "Verificar de nuevo" }).click();
  await expect(readBack).toContainText("Verificada en ARCA");
  await expect(readBack.getByTestId("unanswered-retry")).toHaveCount(0);
  expect(arca.calls.verify).toBe(2);
  expect(arca.calls.issue).toEqual([]);
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("an invoice ARCA didn't show back is still valid, and says it wasn't verified", async ({ page }) => {
  const unreadable = issuance({
    verification: {
      outcome: "failed",
      checked_at: "2026-12-18T15:00:04Z",
      found: false,
      differences: [],
      retry_failed_at: null,
    },
  });
  await fakeIssuanceApi(page, { issued: unreadable });

  await page.goto("/invoices/issuances");
  await expect(page.getByRole("link", { name: /Factura E 00004-00000001/ })).toContainText("Autorizada");
  await page.goto(`/invoices/issuances/${ISSUANCE_ID}`);
  const readBack = page.getByRole("region", { name: "ARCA autorizó la factura" }).getByTestId("verification");
  await expect(readBack).toContainText("No se pudo verificar en ARCA");
  await expect(readBack).toContainText("La factura vale igual");
  await expect(readBack.getByRole("button", { name: "Verificar de nuevo" })).toBeVisible();
});

test("a rejected issue is marked as a test request, not as an issued invoice", async ({ page }) => {
  const rejected = issuance({
    state: "rejected",
    cae: null,
    cae_due_date: null,
    invoice_id: null,
    verification: null,
    error_code: "1500",
    error_message: "Fecha_cbte fuera de rango",
  });
  await fakeIssuanceApi(page, { issued: rejected });
  await page.goto(`/invoices/issuances/${ISSUANCE_ID}`);
  await expect(page.getByRole("region", { name: "ARCA rechazó la factura" })).toBeVisible();
  await expect(page.getByText("Prueba", { exact: true })).toHaveAttribute(
    "title",
    "Pedida al ARCA de prueba, sin validez fiscal",
  );
  await expect(page.getByTestId("verification")).toHaveCount(0);
});

test("an issued invoice shows as a test invoice, with its CAE", async ({ page }) => {
  const invoice = {
    id: INVOICE_ID,
    status: "ISSUED",
    uploaded_at: "2026-12-18T15:00:03",
    issue_date: "2026-12-18",
    invoice_type: "E",
    invoice_number: "00004-00000001",
    client_name: "Acme Inc.",
    client_tax_id: "12-3456789",
    currency: "USD",
    total_ars: 5361228,
    total_original: 4500,
    fx_rate: 1191.384,
    fx_date: "2026-12-17",
    fx_source: "ARCA",
    notes: null,
    locked_at: "2026-12-18T15:00:03",
    missing_lock_fields: [],
    point_of_sale: "00004",
    arca_environment: "homologacion",
    issuance: { id: ISSUANCE_ID, cae: CAE, cae_due_date: "2026-12-28" },
    document_kind: "invoice",
    cancels_invoice_id: null,
    cancels: null,
    cancelled_by: null,
  };
  await fakeIssuanceApi(page);
  await page.route(/\/api\/invoices(\?.*)?$/, (route) =>
    route.fulfill({ json: { invoices: [invoice], total: 1, skip: 0, limit: 100 } }),
  );
  await page.route(`**/api/invoices/${INVOICE_ID}`, (route) => route.fulfill({ json: invoice }));
  await page.route(`**/api/invoices/${INVOICE_ID}/parse-attempts`, (route) => route.fulfill({ json: [] }));

  await page.goto("/invoices");
  const row = page.getByRole("link", { name: /00004-00000001/ }).filter({ visible: true });
  await expect(row).toContainText("Emitida");
  await expect(row).toContainText("Prueba");
  expect(await overflowsHorizontally(page)).toBe(false);

  await row.click();
  const panel = page.getByRole("region", { name: "Autorizada por ARCA" });
  await expect(panel.getByTestId("arca-summary")).toContainText(CAE);
  await expect(panel.getByTestId("arca-summary")).toContainText("28/12/2026");
  await expect(panel.getByTestId("arca-summary")).toContainText("00004");
  await expect(panel).toContainText("no tiene validez fiscal");
  await expect(panel.getByRole("link", { name: "Ver emisión" })).toHaveAttribute(
    "href",
    `/invoices/issuances/${ISSUANCE_ID}`,
  );
  await expect(page.getByRole("button", { name: "Guardar" })).toHaveCount(0);
  // The rate is the one of the day before the invoice, and says so; the client abroad has no CUIT
  await expect(page.getByText("Cotización del 17/12/2026")).toBeVisible();
  await expect(page.getByLabel("ID impositivo del cliente")).toHaveValue("12-3456789");
  expect(await overflowsHorizontally(page)).toBe(false);
});
