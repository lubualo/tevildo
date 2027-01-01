import { expect, test, type Page } from "@playwright/test";
import { login, overflowsHorizontally } from "./helpers";

/**
 * "Anular con nota de crédito": an invoice Tevildo issued is cancelled by a
 * credit note issued through ARCA. The e2e backend never calls ARCA, so the
 * issuance API and the two invoices are answered here (page.route).
 */
test.use({ viewport: { width: 360, height: 780 }, isMobile: true, hasTouch: true });

// 12:00 in Argentina: the form's default date is that day
const NOW = "2026-12-18T15:00:00Z";
const SALE_ISSUANCE = "11111111-1111-4111-8111-111111111111";
const SALE_INVOICE = "22222222-2222-4222-8222-222222222222";
const NOTE_ISSUANCE = "33333333-3333-4333-8333-333333333333";
const NOTE_INVOICE = "44444444-4444-4444-8444-444444444444";
const OTHER_ISSUANCE = "55555555-5555-4555-8555-555555555555";
const CAE = "76123456789012";
const NOTE_CAE = "76987654321098";
const RATE = "1191.384000";
const HTTP_UNPROCESSABLE = 422;

type Json = Record<string, unknown>;

const LIMITS = [
  "8992597.87", "13175201.52", "18473166.15", "22934610.05", "26977793.60", "33809379.57",
  "40431835.35", "61344853.64", "68664410.05", "78632948.76", "94805682.90",
];

/** Without the invoice the rolling total goes back down, and the projection from G to F. */
const check = (changes: Json = {}): Json => ({
  judged: true,
  limit_k: "94805682.90",
  total_before: "63161228.00",
  total_after: "57800000.00",
  percent_before: "66.6",
  percent_after: "61.0",
  level_after: "safe",
  exceeds_k: false,
  category_before: "G",
  category_after: "F",
  left_to_k: "37005682.90",
  category_left: "4809379.57",
  ladder: {
    steps: LIMITS.map((limit, index) => ({ letter: "ABCDEFGHIJK"[index], limit })),
    total_before: "34361228.00",
    total_after: "29000000.00",
    annualized: false,
  },
  ...changes,
});

const cancels = { issuance_id: SALE_ISSUANCE, invoice_id: SALE_INVOICE, number_text: "00004-00000001", issue_date: "2026-12-18" };

const preview = (changes: Json = {}): Json => ({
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
  payment_due: null,
  client_name: "Acme Inc.",
  client_id_label: "Tax ID",
  client_id: "12-3456789",
  client_iva_condition: null,
  client_country: "ESTADOS UNIDOS",
  description: "Software development services",
  issuer_name: "Ana Pérez",
  issuer_address: "Av. Siempreviva 742, CABA",
  is_test: true,
  cancels,
  check: check(),
  missing_issuer_fields: [],
  blocked_by: null,
  invoice_mismatch: false,
  ...changes,
});

const verified = {
  outcome: "verified",
  checked_at: "2026-12-18T15:00:04Z",
  found: true,
  differences: [],
  retry_failed_at: null,
};

/** The issuance of the invoice that gets cancelled. */
const sale = (changes: Json = {}): Json => ({
  id: SALE_ISSUANCE,
  environment: "homologacion",
  invoice_type: "E",
  point_of_sale: 4,
  number: 1,
  number_text: "00004-00000001",
  request_id: 1,
  template_id: null,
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
  invoice_id: SALE_INVOICE,
  created_at: NOW,
  sent_at: NOW,
  resolved_at: "2026-12-18T15:00:03Z",
  resolve_after: null,
  conflict: null,
  verification: verified,
  ...changes,
});

/** The issuance of its credit note: its own number sequence, the same request Id sequence. */
const note = (changes: Json = {}): Json =>
  sale({
    id: NOTE_ISSUANCE,
    request_id: 2,
    document_kind: "credit_note",
    cancels,
    cancellable: false,
    cae: NOTE_CAE,
    invoice_id: NOTE_INVOICE,
    ...changes,
  });

const linked = (id: string): Json => ({
  id,
  invoice_type: "E",
  invoice_number: "00004-00000001",
  issue_date: "2026-12-18",
  locked_at: "2026-12-18T15:00:03",
});

const invoice = (changes: Json = {}): Json => ({
  id: SALE_INVOICE,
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
  issuance: { id: SALE_ISSUANCE, cae: CAE, cae_due_date: "2026-12-28" },
  document_kind: "invoice",
  cancels_invoice_id: null,
  cancels: null,
  cancelled_by: null,
  ...changes,
});

interface FakeArca {
  preview: Json | { refusal: string };
  /** The answer to issuing the credit note. */
  issued: Json;
  /** True once the credit note was issued and ARCA authorized it. */
  cancelled: boolean;
  sale: Json;
  calls: { preview: unknown[]; issue: unknown[] };
}

async function fakeArca(page: Page, start: Partial<Pick<FakeArca, "preview" | "issued" | "sale">> = {}) {
  const arca: FakeArca = {
    preview: start.preview ?? preview(),
    issued: start.issued ?? note(),
    cancelled: false,
    sale: start.sale ?? sale(),
    calls: { preview: [], issue: [] },
  };
  const saleNow = (): Json =>
    arca.cancelled
      ? {
          ...arca.sale,
          cancellable: false,
          credit_note: { issuance_id: NOTE_ISSUANCE, number_text: "00004-00000001", state: "authorized", invoice_id: NOTE_INVOICE },
        }
      : arca.sale;

  await page.route(/\/api\/issuance(\/[^?]*)?$/, (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/issuance", "");
    if (path === "/credit-note/preview") {
      arca.calls.preview.push(request.postDataJSON());
      return "refusal" in arca.preview
        ? route.fulfill({ status: HTTP_UNPROCESSABLE, json: { detail: arca.preview.refusal } })
        : route.fulfill({ json: arca.preview });
    }
    if (path === "/credit-note") {
      arca.calls.issue.push(request.postDataJSON());
      arca.cancelled = arca.issued.state === "authorized";
      return route.fulfill({ json: arca.issued });
    }
    if (path === "") return route.fulfill({ json: arca.calls.issue.length ? [arca.issued, saleNow()] : [saleNow()] });
    if (path === `/${NOTE_ISSUANCE}`) return route.fulfill({ json: arca.issued });
    return route.fulfill({ json: saleNow() });
  });

  // The invoice and, once issued, its credit note: two rows of the same list
  const saleInvoice = (): Json => invoice({ cancelled_by: arca.cancelled ? linked(NOTE_INVOICE) : null });
  const noteInvoice = (): Json =>
    invoice({
      id: NOTE_INVOICE,
      issuance: { id: NOTE_ISSUANCE, cae: NOTE_CAE, cae_due_date: "2026-12-28" },
      document_kind: "credit_note",
      cancels_invoice_id: SALE_INVOICE,
      cancels: linked(SALE_INVOICE),
    });
  await page.route(`**/api/invoices/${SALE_INVOICE}`, (route) => route.fulfill({ json: saleInvoice() }));
  await page.route(`**/api/invoices/${NOTE_INVOICE}`, (route) => route.fulfill({ json: noteInvoice() }));
  await page.route(/\/api\/invoices\/[0-9a-f-]+\/parse-attempts$/, (route) => route.fulfill({ json: [] }));
  return arca;
}

test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: new Date(NOW) });
  await login(page, "/invoices");
});

test("cancel an issued Factura E with a credit note: preview, confirm, CAE, Anulada", async ({ page }) => {
  const arca = await fakeArca(page);
  await page.goto(`/invoices/${SALE_INVOICE}`);
  await page
    .getByRole("region", { name: "Autorizada por ARCA" })
    .getByRole("link", { name: "Anular con nota de crédito" })
    .click();
  await expect(page).toHaveURL(new RegExp(`/invoices/issuances/${SALE_ISSUANCE}/cancel$`));

  // Arriving asks for the preview with today's date: the date is the only choice
  await expect(page.getByRole("heading", { name: "Anular con nota de crédito" })).toBeVisible();
  await expect(page.getByTestId("cancelled-invoice")).toContainText("US$ 4.500,00");
  const date = page.getByLabel("Fecha de la nota de crédito");
  await expect(date).toHaveValue("2026-12-18");
  const sheet = page.getByRole("region", { name: "Vista previa de la nota de crédito" });
  await expect(sheet).toContainText("Nota de crédito");
  await expect(sheet).toContainText("Cód. 21");
  await expect(sheet).toContainText("Comprobante que anula");
  await expect(sheet).toContainText("Factura E 00004-00000001 del 18/12/2026");
  await expect(sheet).toContainText("Acme Inc.");
  // The invoice's own rate, and nothing about payments: ARCA isn't told any
  await expect(sheet).toContainText("Cotización de la factura del 17/12/2026");
  await expect(sheet).toContainText("$ 5.361.228,00");
  await expect(sheet).not.toContainText("Vencimiento del pago");
  await expect(sheet).not.toContainText("Forma de pago");
  await expect(sheet).toContainText("Comprobante de prueba, sin validez fiscal");
  const monotributo = page.getByRole("region", { name: "Monotributo sin la factura anulada" });
  await expect(monotributo).toContainText("Pasás de 66,6 % a 61,0 % del límite.");
  await expect(monotributo).toContainText("$ 37.005.682,90");
  await expect(monotributo).toContainText("pasa de G a F");
  await expect(monotributo).toContainText("La parte rayada es lo que deja de sumar la factura anulada.");
  expect(arca.calls.preview).toEqual([{ issuance_id: SALE_ISSUANCE, issue_date: "2026-12-18" }]);
  expect(await overflowsHorizontally(page)).toBe(false);

  // A date before the invoice is caught before asking ARCA anything; changing it drops the preview
  await date.fill("2026-12-17");
  await expect(sheet).toHaveCount(0);
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(page.getByText("No puede ser anterior a la factura (18/12/2026).")).toBeVisible();
  expect(arca.calls.preview).toHaveLength(1);
  await date.fill("2026-12-18");
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(sheet).toBeVisible();

  // Nothing is sent until the confirmation, which says exactly what will be
  await page.getByRole("button", { name: "Emitir en ARCA de prueba" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText(
    "Vas a emitir la Nota de crédito E 00004-00000001 por US$ 4.500,00 en ARCA de prueba. Anula por completo la Factura E 00004-00000001 del 18/12/2026, y no se puede deshacer.",
  );
  await expect(dialog).toContainText("Es un comprobante de prueba, sin validez fiscal.");
  await expect(dialog.getByTestId("credit-note-summary")).toContainText("Acme Inc.");
  await expect(dialog.getByTestId("credit-note-summary")).toContainText("$ 5.361.228,00");
  await expect(dialog.getByTestId("category-change")).toContainText("pasa de G a F");
  expect(arca.calls.issue).toEqual([]);
  expect(await overflowsHorizontally(page)).toBe(false);
  await dialog.getByRole("button", { name: "Emitir nota de crédito" }).click();

  await expect(page).toHaveURL(new RegExp(`/invoices/issuances/${NOTE_ISSUANCE}$`));
  expect(arca.calls.issue).toEqual([{ issuance_id: SALE_ISSUANCE, issue_date: "2026-12-18", expected_number: 1 }]);
  await expect(page.getByRole("heading", { name: "Nota de crédito E 00004-00000001" })).toBeVisible();
  const outcome = page.getByRole("region", { name: "ARCA autorizó la nota de crédito" });
  await expect(outcome).toContainText(NOTE_CAE);
  await expect(outcome.getByTestId("cancellation")).toContainText("Anula la Factura E 00004-00000001 del 18/12/2026");
  await expect(outcome.getByTestId("cancellation").getByRole("link")).toHaveAttribute(
    "href",
    `/invoices/issuances/${SALE_ISSUANCE}`,
  );
  await expect(outcome.getByRole("link", { name: "Ver la nota de crédito" })).toHaveAttribute(
    "href",
    `/invoices/${NOTE_INVOICE}`,
  );
  await expect(outcome.getByTestId("verification")).toContainText("tiene la misma nota de crédito que enviaste");
  await expect(page.getByRole("region", { name: "Lo que se envió" })).toContainText("Cotización de la factura");
  expect(await overflowsHorizontally(page)).toBe(false);

  // The invoice's own issuance says so too, and offers nothing more to cancel
  await outcome.getByTestId("cancellation").getByRole("link").click();
  const cancelled = page.getByRole("region", { name: "ARCA autorizó la factura" }).getByTestId("cancellation");
  await expect(cancelled).toContainText("Anulada por la nota de crédito 00004-00000001");
  await expect(page.getByRole("link", { name: "Anular con nota de crédito" })).toHaveCount(0);

  // The invoice shows as cancelled, with nothing left to cancel
  await page.goto(`/invoices/${SALE_INVOICE}`);
  await expect(page.getByTestId("cancellation-note")).toContainText("Anulada por la nota de crédito");
  await expect(page.getByRole("link", { name: "Anular con nota de crédito" })).toHaveCount(0);
  expect(await overflowsHorizontally(page)).toBe(false);

  // Emisiones lists both, each naming the other
  await page.goto("/invoices/issuances");
  const noteRow = page.getByRole("link", { name: /^Nota de crédito E 00004-00000001/ });
  await expect(noteRow).toContainText("Anula la factura 00004-00000001");
  await expect(noteRow).toContainText("Autorizada");
  await expect(page.getByRole("link", { name: /^Factura E 00004-00000001/ })).toContainText(
    "Anulada por la nota de crédito 00004-00000001",
  );
  expect(await overflowsHorizontally(page)).toBe(false);
});

test("what stops a credit note is said before anything is sent", async ({ page }) => {
  // ARCA showed the invoice differently, and another credit note holds the sequence
  const arca = await fakeArca(page, { preview: preview({ blocked_by: OTHER_ISSUANCE, invoice_mismatch: true }) });
  await page.goto(`/invoices/issuances/${SALE_ISSUANCE}/cancel`);
  await expect(page.getByTestId("invoice-mismatch")).toContainText("Podés anularla igual");
  await expect(page.getByText("no se puede emitir otra nota de crédito E ahí")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ver la emisión" })).toHaveAttribute(
    "href",
    `/invoices/issuances/${OTHER_ISSUANCE}`,
  );
  await expect(page.getByRole("button", { name: "Emitir en ARCA de prueba" })).toBeDisabled();
  expect(await overflowsHorizontally(page)).toBe(false);

  // A refusal of the backend is shown as it comes
  arca.preview = { refusal: "ARCA acepta notas de crédito E de hasta 5 días para atrás." };
  await page.getByLabel("Fecha de la nota de crédito").fill("2026-12-18");
  await page.getByRole("button", { name: "Vista previa" }).click();
  await expect(page.getByText("ARCA acepta notas de crédito E de hasta 5 días para atrás.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Emitir en ARCA de prueba" })).toHaveCount(0);
  expect(arca.calls.issue).toEqual([]);
});

test("a credit note without an answer keeps the invoice in force and blocks a second one", async ({ page }) => {
  const unknown = note({
    state: "unknown",
    unresolved: true,
    cae: null,
    cae_due_date: null,
    invoice_id: null,
    resolved_at: null,
    resolve_after: "2026-12-18T15:02:00Z",
    error_code: "timeout",
    error_message: "ARCA no respondió a tiempo.",
    verification: null,
  });
  const arca = await fakeArca(page, {
    issued: unknown,
    sale: sale({
      cancellable: false,
      credit_note: { issuance_id: NOTE_ISSUANCE, number_text: "00004-00000001", state: "unknown", invoice_id: null },
    }),
  });

  await page.goto(`/invoices/issuances/${NOTE_ISSUANCE}`);
  const outcome = page.getByRole("region", { name: "No sabemos si ARCA la autorizó" });
  await expect(outcome).toContainText("no emitas esta nota de crédito desde la página de ARCA");
  await expect(outcome.getByTestId("cancellation")).toContainText(
    "Esa factura sigue vigente hasta saber qué pasó con esta nota de crédito.",
  );
  await expect(outcome.getByRole("button", { name: "Consultar a ARCA" })).toBeDisabled();
  expect(await overflowsHorizontally(page)).toBe(false);

  // Facturas names the document that waits: the credit note, not the invoice with the same number
  arca.calls.issue.push("sent before");
  await page.goto("/invoices");
  await expect(page.getByRole("status").filter({ hasText: "sin resolver" })).toContainText(
    "La emisión de la Nota de crédito E 00004-00000001 quedó sin resolver. Hasta resolverla no se puede emitir otra nota de crédito E en ese punto de venta.",
  );
  arca.calls.issue.length = 0;

  // Its invoice can't get a second credit note meanwhile: nothing is asked or sent
  await page.goto(`/invoices/issuances/${SALE_ISSUANCE}/cancel`);
  await expect(page.getByText("No hay nada para anular acá")).toBeVisible();
  await expect(page.getByText("ya tiene la nota de crédito 00004-00000001 sin resolver")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ver la nota de crédito" })).toHaveAttribute(
    "href",
    `/invoices/issuances/${NOTE_ISSUANCE}`,
  );
  expect(arca.calls.preview).toEqual([]);
  expect(arca.calls.issue).toEqual([]);
});

test("a server that breaks while issuing doesn't pass for a refusal", async ({ page }) => {
  await fakeArca(page);
  let answer = { status: 500, json: { detail: "Internal server error" } as Json };
  await page.route("**/api/issuance/credit-note", (route) => route.fulfill(answer));
  const send = async () => {
    await page.goto(`/invoices/issuances/${SALE_ISSUANCE}/cancel`);
    await page.getByRole("button", { name: "Emitir en ARCA de prueba" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Emitir nota de crédito" }).click();
  };

  await send();
  await expect(page.getByText("puede que la nota de crédito se haya enviado igual")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ver Emisiones" })).toBeVisible();

  // The API's own 502 comes before anything is sent: it is shown as it is
  answer = { status: 502, json: { detail: "ARCA no respondió a tiempo." } };
  await send();
  await expect(page.getByText("ARCA no respondió a tiempo.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ver Emisiones" })).toHaveCount(0);
});

test("cancelling says when K was already passed on an earlier day", async ({ page }) => {
  await fakeArca(page, { preview: preview({ check: check({ exceeds_k: true, level_after: "danger" }) }) });
  await page.goto(`/invoices/issuances/${SALE_ISSUANCE}/cancel`);
  await expect(page.getByRole("region", { name: "Monotributo sin la factura anulada" })).toContainText(
    "ya lo superaste en una fecha anterior: anular esta factura no lo borra",
  );
  // Information only: a credit note never needs an acknowledgement
  await expect(page.getByRole("button", { name: "Emitir en ARCA de prueba" })).toBeEnabled();
});
