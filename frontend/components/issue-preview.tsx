import Link from "next/link";
import { TriangleAlert } from "lucide-react";
import { Panel } from "@/components/page";
import { formatArs, formatDate, formatInCurrency, formatPercent, formatRate } from "@/lib/format";
import { type CreditNotePreview, type DocumentKind, type IssueCheck, type IssuePreview } from "@/lib/schemas/issuance";
import { cn } from "@/lib/utils";

/** ARCA's code of each voucher, printed under the letter. */
const TYPE_CODES: Record<IssuePreview["invoice_type"], Record<DocumentKind, number>> = {
  E: { invoice: 19, credit_note: 21 },
  C: { invoice: 11, credit_note: 13 },
};

const CATEGORIES = "ABCDEFGHIJK";
const FULL = 100;

function SheetRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-x-4 text-sm sm:flex-row">
      <dt className="shrink-0 text-muted-foreground sm:w-40">{label}</dt>
      <dd className="min-w-0 flex-1 break-words tabular-nums">{children}</dd>
    </div>
  );
}

/**
 * The invoice or the credit note as it will be issued, drawn like the
 * comprobante: letter box in the middle, issuer on the left, number and date
 * on the right. Nothing here is editable; it is what ARCA will be asked to
 * authorize. A credit note names the invoice it cancels and repeats its
 * client, item and amounts.
 */
export function InvoiceSheet({ preview }: { preview: IssuePreview | CreditNotePreview }) {
  const foreign = preview.currency !== "ARS";
  const total = formatInCurrency(preview.total, preview.currency);
  const cancels = "cancels" in preview ? preview.cancels : null;
  const paymentMethod = "payment_method" in preview ? preview.payment_method : null;
  const kind: DocumentKind = cancels ? "credit_note" : "invoice";
  return (
    <section
      aria-label={cancels ? "Vista previa de la nota de crédito" : "Vista previa de la factura"}
      className="rounded-[3px] border border-[#b9c0b8] bg-surface"
    >
      <div className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] gap-x-3 px-4 pt-5 sm:gap-x-5 sm:px-7 sm:pt-7">
        <div className="min-w-0 pb-5">
          <p className={cn("text-[15px] font-semibold break-words sm:text-base", !preview.issuer_name && "text-muted-foreground")}>
            {preview.issuer_name ?? "Falta tu razón social"}
          </p>
          <p className="mt-1 text-[13px] break-words text-muted-foreground">
            {preview.issuer_address ?? "Falta el domicilio comercial"}
          </p>
          <p className="mt-0.5 text-[13px] text-muted-foreground">Responsable Monotributo</p>
        </div>
        <div className="flex flex-col items-center">
          <div className="w-12 border-[1.5px] border-ink pt-1 pb-1.5 text-center sm:w-[58px]">
            <p className="text-[26px] leading-none font-semibold sm:text-[32px]">{preview.invoice_type}</p>
            <p className="mt-0.5 text-[11px] text-muted-foreground">Cód. {TYPE_CODES[preview.invoice_type][kind]}</p>
          </div>
          <div aria-hidden="true" className="w-[1.5px] flex-1 bg-ink" />
        </div>
        <div className="min-w-0 pb-5 text-right">
          <p className="text-lg leading-tight font-semibold sm:text-xl">{cancels ? "Nota de crédito" : "Factura"}</p>
          <p className="mt-1 text-[13px] font-medium tabular-nums sm:text-[15px]">{preview.number_text}</p>
          <p className="mt-0.5 text-[13px] text-muted-foreground tabular-nums">Fecha {formatDate(preview.issue_date)}</p>
        </div>
      </div>

      <dl className="flex flex-col gap-1.5 border-t-[1.5px] border-ink px-4 py-5 sm:px-7">
        {cancels && (
          <SheetRow label="Comprobante que anula">
            <span className="font-medium">
              Factura {preview.invoice_type} {cancels.number_text}
            </span>{" "}
            del {formatDate(cancels.issue_date)}
          </SheetRow>
        )}
        <SheetRow label="Cliente">{preview.client_name}</SheetRow>
        {preview.client_country && <SheetRow label="País">{preview.client_country}</SheetRow>}
        {preview.client_id && (
          <SheetRow label={preview.invoice_type === "E" ? "ID impositivo" : preview.client_id_label}>
            {preview.client_id}
          </SheetRow>
        )}
        {preview.client_iva_condition && (
          <SheetRow label="Condición frente al IVA">{preview.client_iva_condition}</SheetRow>
        )}
        <SheetRow label="Período facturado">
          {formatDate(preview.service_from)} al {formatDate(preview.service_to)}
        </SheetRow>
        {preview.payment_due && <SheetRow label="Vencimiento del pago">{formatDate(preview.payment_due)}</SheetRow>}
        {paymentMethod && <SheetRow label="Forma de pago">{paymentMethod}</SheetRow>}
      </dl>

      <div className="flex justify-between gap-4 border-t px-4 py-5 text-sm sm:px-7">
        <p className="min-w-0 break-words">{preview.description}</p>
        <p className="whitespace-nowrap tabular-nums">{total}</p>
      </div>

      <div className="flex flex-col gap-1.5 border-t px-4 pt-5 pb-6 tabular-nums sm:px-7">
        <div className="flex items-baseline justify-between gap-4">
          <p className="text-sm font-medium">Total</p>
          <p className="text-2xl font-semibold whitespace-nowrap">{total}</p>
        </div>
        {foreign && (
          <>
            <div className="flex justify-between gap-4 text-sm text-muted-foreground">
              <p>
                {cancels ? "Cotización de la factura" : "Cotización de ARCA"}
                {preview.rate_date && ` del ${formatDate(preview.rate_date)}`}
              </p>
              <p className="whitespace-nowrap">{formatRate(preview.rate)}</p>
            </div>
            <div className="flex justify-between gap-4 text-sm">
              <p>Total en pesos</p>
              <p className="font-medium whitespace-nowrap">{formatArs(preview.total_ars)}</p>
            </div>
          </>
        )}
      </div>

      <div className="flex flex-wrap justify-between gap-x-4 gap-y-1 border-t border-dashed border-[#b9c0b8] bg-paper px-4 py-2.5 text-[13px] text-muted-foreground sm:px-7">
        {preview.is_test && <p>Comprobante de prueba, sin validez fiscal</p>}
        <p>El CAE lo asigna ARCA al emitir</p>
      </div>
    </section>
  );
}

const LEVEL_FILL: Record<NonNullable<IssueCheck["level_after"]>, string> = {
  safe: "bg-status-ok",
  warning: "bg-status-warning",
  danger: "bg-status-danger",
};

function Figure({ label, amount, tone, children }: { label: string; amount: string; tone?: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <p className="text-[13px] text-muted-foreground">{label}</p>
      <p className={cn("mt-0.5 text-xl font-semibold tabular-nums", tone)}>{amount}</p>
      {children && <p className="mt-0.5 text-sm">{children}</p>}
    </div>
  );
}

function ExclusionFigure({ check }: { check: IssueCheck }) {
  const left = Number(check.left_to_k);
  const moves =
    check.percent_before !== null && check.percent_after !== null
      ? `Pasás de ${formatPercent(Number(check.percent_before))} a ${formatPercent(Number(check.percent_after))} del límite.`
      : "";
  if (left < 0) {
    return (
      <Figure label="Superás el límite K (exclusión) por" amount={formatArs(-left)} tone="text-status-danger">
        {moves}
      </Figure>
    );
  }
  return (
    <Figure label="Hasta el límite K (exclusión) te quedan" amount={formatArs(left)}>
      {moves}
    </Figure>
  );
}

/** The projected category before and after the invoice or the credit note, when it moves. */
export function categoryChange(check: IssueCheck): { before: string; after: string } | null {
  const { category_before: before, category_after: after } = check;
  return before !== null && after !== null && before !== after ? { before, after } : null;
}

type Ladder = NonNullable<IssueCheck["ladder"]>;

/**
 * A bar that goes from `before` to `after` (both in percent): the part that
 * is there either way, and the part that is added or taken away.
 */
function barParts(before: number, after: number): [kept: number, moved: number] {
  return [Math.min(before, after), Math.abs(after - before)];
}

/** The sentences that name what is being issued: an invoice adds to the totals, a credit note takes away. */
const CHECK_WORDS: Record<DocumentKind, { title: string; passesK: string; passedK?: string; legend: string }> = {
  invoice: {
    title: "Monotributo con esta factura",
    passesK: "Con esta factura superás el límite de la categoría K: quedás excluido del Monotributo desde ese día.",
    legend: "La parte rayada es esta factura. Las facturas que todavía no bloqueaste también están contadas.",
  },
  credit_note: {
    title: "Monotributo sin la factura anulada",
    passesK: "Aun sin esta factura seguís por encima del límite de la categoría K.",
    // Under the limit today, but passed on an earlier day of the window
    passedK:
      "Hoy el total queda por debajo del límite de la categoría K, pero ya lo superaste en una fecha anterior: anular esta factura no lo borra.",
    legend:
      "La parte rayada es lo que deja de sumar la factura anulada. Las facturas que todavía no bloqueaste también están contadas.",
  },
};

/**
 * Where the recategorization total sits on the category table, without and
 * with the invoice: one bar from zero to K cut at every category limit, what
 * stays billed solid and what the invoice adds (or the credit note takes
 * away) hatched, so crossing a limit shows.
 */
function CategoryLadder({ ladder, check }: { ladder: Ladder; check: IssueCheck }) {
  const top = Number(ladder.steps.at(-1)?.limit ?? 0);
  if (top <= 0) return null;
  const share = (amount: string) => Math.min((Number(amount) / top) * FULL, FULL);
  const [kept, moved] = barParts(share(ladder.total_before), share(ladder.total_after));
  const change = categoryChange(check);
  const total = ladder.annualized ? "el total anualizado" : "el total";
  const summary =
    `Categoría: ${total} de la recategorización pasa de ${formatArs(ladder.total_before)} a ${formatArs(ladder.total_after)}; ` +
    (change
      ? `la proyección pasa de ${change.before} a ${change.after}`
      : `la proyección sigue en ${check.category_after ?? "la misma categoría"}`);

  return (
    <div data-testid="category-ladder">
      <div role="img" aria-label={summary} className="relative h-3 overflow-hidden rounded-full bg-wash">
        <div className="absolute inset-y-0 left-0 bg-celeste" style={{ width: `${kept}%` }} />
        <div className="hatched absolute inset-y-0 text-ink" style={{ left: `${kept}%`, width: `${moved}%` }} />
        {ladder.steps.slice(0, -1).map((step) => (
          <div
            key={step.letter}
            className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-card"
            style={{ left: `${share(step.limit)}%` }}
          />
        ))}
      </div>
      {/* Each letter under its own stretch of the bar */}
      <div aria-hidden="true" className="relative mt-1.5 h-4 text-xs">
        {ladder.steps.map((step, index) => {
          const start = index === 0 ? 0 : share(ladder.steps[index - 1].limit);
          const reached = step.letter === check.category_before || step.letter === check.category_after;
          return (
            <span
              key={step.letter}
              className={cn(
                "absolute -translate-x-1/2",
                reached ? "font-semibold text-foreground" : "text-muted-foreground",
              )}
              style={{ left: `${(start + share(step.limit)) / 2}%` }}
            >
              {step.letter}
            </span>
          );
        })}
      </div>
    </div>
  );
}

function CategoryFigure({ check }: { check: IssueCheck }) {
  const { category_after: after, category_left: left } = check;
  const change = categoryChange(check);
  if (after === null) {
    return (
      <div className="min-w-0">
        <p className="text-[13px] text-muted-foreground">Categoría</p>
        <p className="mt-0.5 text-sm">Todavía no hay una proyección para la próxima recategorización.</p>
      </div>
    );
  }
  const projection = change
    ? `La proyección para la próxima recategorización pasa de ${change.before} a ${change.after}.`
    : `Seguís proyectando ${after} para la próxima recategorización.`;
  if (left === null) {
    return (
      <div className="min-w-0">
        <p className="text-[13px] text-muted-foreground">Categoría</p>
        <p className="mt-0.5 text-sm">{projection}</p>
      </div>
    );
  }
  const next = CATEGORIES[CATEGORIES.indexOf(after) + 1];
  const label = next
    ? `Antes de pasar de la categoría ${after} a la ${next} te quedan`
    : `Antes de superar la categoría ${after} te quedan`;
  return (
    <Figure label={label} amount={formatArs(left)}>
      {projection}
    </Figure>
  );
}

/**
 * What the invoice (or the credit note that cancels one) does to the
 * Monotributo figures, each on its own scale: how far the rolling total gets
 * from the K limit (the only alarm) and where the recategorization total
 * lands on the category table (information).
 */
export function MonotributoCheck({ check, kind = "invoice" }: { check: IssueCheck; kind?: DocumentKind }) {
  const words = CHECK_WORDS[kind];
  if (!check.judged || check.limit_k === null) {
    return (
      <Panel aria-labelledby="check-title" className="px-5 py-5 sm:px-6">
        <h2 id="check-title" className="text-base font-semibold">
          {words.title}
        </h2>
        <p className="mt-2 text-sm text-muted-foreground">
          No hay una tabla de categorías cargada, así que no se puede comparar con el límite K.{" "}
          <Link href="/monotributo" className="font-medium text-celeste underline underline-offset-4 hover:text-foreground">
            Cargala en Categorías
          </Link>
          .
        </p>
      </Panel>
    );
  }

  const [kept, moved] = barParts(
    Math.min(Number(check.percent_before ?? 0), FULL),
    Math.min(Number(check.percent_after ?? 0), FULL),
  );
  const summary =
    check.percent_before !== null && check.percent_after !== null
      ? `Exclusión: de ${formatPercent(Number(check.percent_before))} a ${formatPercent(Number(check.percent_after))} del límite de la categoría K`
      : "Exclusión: sin datos";

  return (
    <Panel aria-labelledby="check-title" className="px-5 py-5 sm:px-6">
      <h2 id="check-title" className="text-base font-semibold">
        {words.title}
      </h2>
      {check.exceeds_k && (
        <p className="mt-3.5 flex items-start gap-2 rounded-md bg-status-danger-tint px-3 py-2 text-sm font-medium text-status-danger">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {Number(check.left_to_k) >= 0 && words.passedK ? words.passedK : words.passesK}
        </p>
      )}

      <div className="mt-3.5 grid gap-x-8 gap-y-6 sm:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-3">
          <div>
            <div role="img" aria-label={summary} className="flex h-3 overflow-hidden rounded-full bg-wash">
              <div className={LEVEL_FILL[check.level_after ?? "safe"]} style={{ width: `${kept}%` }} />
              <div className="hatched text-ink" style={{ width: `${moved}%` }} />
            </div>
            <div className="mt-1.5 flex justify-between gap-3 text-xs text-muted-foreground tabular-nums">
              <p>0</p>
              <p>Límite K: {formatArs(check.limit_k)}</p>
            </div>
          </div>
          <ExclusionFigure check={check} />
        </div>
        <div className="flex min-w-0 flex-col gap-3">
          {check.ladder && <CategoryLadder ladder={check.ladder} check={check} />}
          <CategoryFigure check={check} />
        </div>
      </div>
      <p className="mt-4 text-xs text-muted-foreground">{words.legend}</p>
    </Panel>
  );
}

/** A field's help text, or its error in the same place. */
export function FieldHint({ id, error, children }: { id: string; error?: string; children?: React.ReactNode }) {
  if (error) {
    return (
      <p id={id} className="text-[13px] text-destructive">
        {error}
      </p>
    );
  }
  return children ? (
    <p id={id} className="text-[13px] text-muted-foreground">
      {children}
    </p>
  ) : null;
}

/** What stops this invoice or credit note from being issued, with where to fix it. */
export function Blockers({ preview }: { preview: IssuePreview | CreditNotePreview }) {
  if (preview.missing_issuer_fields.length === 0 && !preview.blocked_by) return null;
  const noun = "cancels" in preview ? "nota de crédito" : "factura";
  return (
    <div
      role="status"
      className="flex items-start gap-3 rounded-md border border-status-warning/30 bg-status-warning-tint px-4 py-3 text-sm text-status-warning"
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="space-y-2">
        {preview.missing_issuer_fields.length > 0 && (
          <p>
            Faltan datos tuyos que la {noun} tiene que mostrar: {preview.missing_issuer_fields.join(", ")}.{" "}
            <Link href="/settings" className="font-medium underline underline-offset-4">
              Completalos en Ajustes
            </Link>
            .
          </p>
        )}
        {preview.blocked_by && (
          <p>
            Hay una emisión sin resolver en este punto de venta. Hasta resolverla no se puede emitir otra {noun}{" "}
            {preview.invoice_type} ahí.{" "}
            <Link href={`/invoices/issuances/${preview.blocked_by}`} className="font-medium underline underline-offset-4">
              Ver la emisión
            </Link>
          </p>
        )}
      </div>
    </div>
  );
}
