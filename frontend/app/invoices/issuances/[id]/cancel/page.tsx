"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ChevronLeft, Loader2, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { Blockers, FieldHint, InvoiceSheet, MonotributoCheck, categoryChange } from "@/components/issue-preview";
import { Page, PageHeader, Panel } from "@/components/page";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson, outcomeUnknown } from "@/lib/api";
import { argentinaToday, formatArs, formatDate, formatInCurrency, formatRate } from "@/lib/format";
import {
  creditNotePreviewSchema,
  documentTitle,
  isTest,
  issuanceSchema,
  type CreditNotePreview,
  type Issuance,
} from "@/lib/schemas/issuance";

const LOAD_FAILED = "No se pudo cargar la factura";
const PREVIEW_FAILED = "No se pudo armar la vista previa";
const ISSUE_FAILED = "No se pudo emitir la nota de crédito";
const UNANSWERED =
  "No llegó la respuesta del servidor, y puede que la nota de crédito se haya enviado igual. Antes de volver a intentar, fijate en Emisiones qué pasó con ella.";
const HTTP_CONFLICT = 409;

/** What the preview was asked for; issuing sends exactly the same values. */
type CreditNoteRequest = { issuance_id: string; issue_date: string };

type Result =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; request: CreditNoteRequest; preview: CreditNotePreview }
  // `unanswered`: the issue request got no answer, so ARCA may have the credit note
  | { kind: "error"; message: string; unanswered?: boolean };

type Loaded = { issuance: Issuance | null; error: string | null };

async function requestIssuance(id: string): Promise<Loaded> {
  const result = await loadJson<unknown>(`/api/issuance/${encodeURIComponent(id)}`, LOAD_FAILED);
  if (result.error) return { issuance: null, error: result.error };
  const parsed = issuanceSchema.safeParse(result.data);
  return parsed.success ? { issuance: parsed.data, error: null } : { issuance: null, error: LOAD_FAILED };
}

async function requestPreview(request: CreditNoteRequest): Promise<Result> {
  try {
    const response = await apiFetch("/api/issuance/credit-note/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
    if (!response.ok) return { kind: "error", message: await apiErrorMessage(response, PREVIEW_FAILED) };
    const parsed = creditNotePreviewSchema.safeParse(await response.json());
    return parsed.success ? { kind: "ready", request, preview: parsed.data } : { kind: "error", message: PREVIEW_FAILED };
  } catch {
    return { kind: "error", message: NETWORK_ERROR };
  }
}

/** Why "Anular con nota de crédito" doesn't apply to this issuance, and where to look instead. */
function notCancellable(issuance: Issuance): { reason: string; link?: { href: string; label: string } } {
  if (issuance.document_kind === "credit_note") {
    return { reason: "Una nota de crédito no se anula con otra nota de crédito." };
  }
  if (issuance.credit_note) {
    const link = { href: `/invoices/issuances/${issuance.credit_note.issuance_id}`, label: "Ver la nota de crédito" };
    return issuance.credit_note.state === "authorized"
      ? { reason: `ARCA ya autorizó la nota de crédito ${issuance.credit_note.number_text} para esta factura.`, link }
      : {
          reason: `Esta factura ya tiene la nota de crédito ${issuance.credit_note.number_text} sin resolver. Hasta saber qué pasó con ella no se emite otra.`,
          link,
        };
  }
  if (issuance.state !== "authorized") {
    return { reason: "Solo se anula una factura que ARCA autorizó. Esta no llegó a emitirse." };
  }
  if (issuance.pdf_missing || !issuance.invoice_id) {
    return {
      reason: "A esta factura le falta guardar su PDF. Completala primero.",
      link: { href: `/invoices/issuances/${issuance.id}`, label: "Ver la emisión" },
    };
  }
  return {
    reason: "Esta factura ya tiene una nota de crédito cargada.",
    link: { href: `/invoices/${issuance.invoice_id}`, label: "Ver la factura" },
  };
}

function NotCancellable({ issuance }: { issuance: Issuance }) {
  const { reason, link } = notCancellable(issuance);
  return (
    <div className="rounded-panel border border-dashed bg-surface p-6 sm:p-8">
      <p className="font-medium">No hay nada para anular acá</p>
      <p className="mt-1 max-w-[62ch] text-sm text-muted-foreground">{reason}</p>
      <div className="mt-4 flex flex-wrap gap-2">
        {link && (
          <Button asChild>
            <Link href={link.href}>{link.label}</Link>
          </Button>
        )}
        <Button asChild variant="outline">
          <Link href="/invoices/issuances">Volver a Emisiones</Link>
        </Button>
      </div>
    </div>
  );
}

/** ARCA showed the invoice differently from what was sent: the credit note still repeats what was sent. */
function MismatchWarning({ issuance }: { issuance: Issuance }) {
  return (
    <div
      role="status"
      data-testid="invoice-mismatch"
      className="flex items-start gap-3 rounded-md border border-status-warning/30 bg-status-warning-tint px-4 py-3 text-sm text-status-warning"
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p>
        ARCA mostró esta factura con datos distintos de los que enviaste. Podés anularla igual: la nota de crédito
        repite lo que Tevildo envió, no lo que ARCA mostró.{" "}
        <Link href={`/invoices/issuances/${issuance.id}`} className="font-medium underline underline-offset-4">
          Ver la diferencia
        </Link>
      </p>
    </div>
  );
}

function ConfirmDialog({
  preview,
  open,
  sending,
  onOpenChange,
  onConfirm,
}: {
  preview: CreditNotePreview;
  open: boolean;
  sending: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
}) {
  const total = formatInCurrency(preview.total, preview.currency);
  const where = preview.is_test ? "ARCA de prueba" : "ARCA";
  const invoice = `Factura ${preview.invoice_type} ${preview.cancels.number_text}`;
  const category = categoryChange(preview.check);
  const rows: [string, string][] = [
    ["Cliente", preview.client_name],
    ["Fecha", formatDate(preview.issue_date)],
    ["Total", total],
    ...(preview.currency !== "ARS"
      ? ([
          ["Cotización de la factura", formatRate(preview.rate)],
          ["Total en pesos", formatArs(preview.total_ars)],
        ] as [string, string][])
      : []),
  ];
  return (
    // While it is being sent the dialog stays: there is nothing to cancel any more
    <AlertDialog open={open} onOpenChange={(next) => !sending && onOpenChange(next)}>
      <AlertDialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>¿Emitir esta nota de crédito?</AlertDialogTitle>
          <AlertDialogDescription>
            Vas a emitir la Nota de crédito {preview.invoice_type} {preview.number_text} por {total} en {where}. Anula
            por completo la {invoice} del {formatDate(preview.cancels.issue_date)}, y no se puede deshacer.{" "}
            {preview.is_test
              ? "Es un comprobante de prueba, sin validez fiscal."
              : "Una vez autorizada no se puede editar ni eliminar."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1 text-sm" data-testid="credit-note-summary">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="font-medium break-words tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        {category && (
          <p className="rounded-md bg-wash px-3 py-2.5 text-sm leading-snug" data-testid="category-change">
            Sin esta factura, tu categoría proyectada para la próxima recategorización pasa de{" "}
            <strong className="font-semibold">{category.before}</strong> a{" "}
            <strong className="font-semibold">{category.after}</strong>.
          </p>
        )}
        {sending && (
          <p role="status" className="text-sm text-muted-foreground">
            Enviando a ARCA. Puede tardar hasta un minuto: no cierres esta página.
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={sending}>Cancelar</AlertDialogCancel>
          <Button type="button" disabled={sending} onClick={onConfirm}>
            {sending && <Loader2 className="animate-spin" aria-hidden="true" />}
            {sending ? "Enviando a ARCA…" : "Emitir nota de crédito"}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function ResultColumn({ issuance, result, onIssue }: { issuance: Issuance; result: Result; onIssue: () => void }) {
  if (result.kind === "idle") {
    return (
      <div className="rounded-panel border border-dashed bg-surface p-6 text-sm text-muted-foreground sm:p-8">
        <p className="font-medium text-foreground">Cambiaste la fecha</p>
        <p className="mt-1 max-w-[52ch]">
          Pedí la vista previa de nuevo para ver la nota de crédito con esa fecha y el número que da ARCA.
        </p>
      </div>
    );
  }
  if (result.kind === "loading") {
    return (
      <div className="space-y-4" aria-busy="true" aria-label="Consultando a ARCA">
        <Skeleton className="h-80" />
        <Skeleton className="h-40" />
      </div>
    );
  }
  if (result.kind === "error") {
    return (
      <div className="space-y-3">
        <ErrorAlert message={result.message} />
        {result.unanswered && (
          <Button asChild variant="outline">
            <Link href="/invoices/issuances">Ver Emisiones</Link>
          </Button>
        )}
      </div>
    );
  }
  const { preview } = result;
  const blocked = preview.missing_issuer_fields.length > 0 || preview.blocked_by !== null;
  return (
    <div className="space-y-4">
      <InvoiceSheet preview={preview} />
      <MonotributoCheck check={preview.check} kind="credit_note" />
      {preview.invoice_mismatch && <MismatchWarning issuance={issuance} />}
      <Blockers preview={preview} />
      <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-3">
        <p className="text-[13px] text-muted-foreground">Nada se envía hasta que confirmes.</p>
        <Button type="button" size="lg" onClick={onIssue} disabled={blocked} className="w-full sm:w-auto">
          {preview.is_test ? "Emitir en ARCA de prueba" : "Emitir en ARCA"}
        </Button>
      </div>
    </div>
  );
}

/** The invoice being cancelled, as a reminder next to the only thing there is to choose: the date. */
function CancelledInvoice({ issuance }: { issuance: Issuance }) {
  const rows: [string, string][] = [
    ["Cliente", issuance.client_name],
    ["Fecha", formatDate(issuance.issue_date)],
    ["Total", formatInCurrency(issuance.total, issuance.currency)],
    ...(issuance.currency !== "ARS" ? ([["Total en pesos", formatArs(issuance.total_ars)]] as [string, string][]) : []),
  ];
  return (
    <div>
      <p className="text-sm font-medium tabular-nums">{documentTitle(issuance)}</p>
      <dl className="mt-2 flex flex-col gap-1 text-sm" data-testid="cancelled-invoice">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="shrink-0 text-muted-foreground">{label}</dt>
            <dd className="min-w-0 text-right break-words tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export default function CancelWithCreditNotePage() {
  const id = useParams().id as string;
  const router = useRouter();

  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [issueDate, setIssueDate] = useState(argentinaToday);
  const [dateError, setDateError] = useState<string | undefined>();
  const [result, setResult] = useState<Result>({ kind: "idle" });
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  const resultRef = useRef<HTMLDivElement>(null);

  const issuance = loaded?.issuance ?? null;
  const today = argentinaToday();

  useEffect(() => {
    // Arriving here already asks for the preview with today's date: the date is the only choice
    let ignore = false;
    (async () => {
      const next = await requestIssuance(id);
      if (ignore) return;
      setLoaded(next);
      if (!next.issuance?.cancellable) return;
      setResult({ kind: "loading" });
      const preview = await requestPreview({ issuance_id: id, issue_date: argentinaToday() });
      if (!ignore) setResult(preview);
    })();
    return () => {
      ignore = true;
    };
  }, [id]);

  const retry = async () => {
    setLoaded(null);
    setLoaded(await requestIssuance(id));
  };

  const showResult = (next: Result) => {
    setResult(next);
    // Phones stack the result under the form: bring it into view
    requestAnimationFrame(() => resultRef.current?.scrollIntoView({ block: "nearest" }));
  };

  const validateDate = (invoiceDate: string): string | undefined => {
    if (!issueDate) return "Poné la fecha de la nota de crédito.";
    if (issueDate > today) return "No puede ser posterior a hoy.";
    if (issueDate < invoiceDate) return `No puede ser anterior a la factura (${formatDate(invoiceDate)}).`;
    return undefined;
  };

  const handlePreview = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!issuance) return;
    const error = validateDate(issuance.issue_date);
    setDateError(error);
    if (error) return;
    showResult({ kind: "loading" });
    showResult(await requestPreview({ issuance_id: issuance.id, issue_date: issueDate }));
  };

  const handleIssue = async () => {
    if (result.kind !== "ready") return;
    const { request, preview } = result;
    setSending(true);
    let response: Response;
    try {
      response = await apiFetch("/api/issuance/credit-note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...request, expected_number: preview.number }),
      });
    } catch {
      // No answer reached the browser: the request may still have been sent
      // to ARCA. Never retried from here; Emisiones shows what happened.
      setSending(false);
      setConfirming(false);
      showResult({ kind: "error", unanswered: true, message: UNANSWERED });
      return;
    }
    const parsed = response.ok ? issuanceSchema.safeParse(await response.json().catch(() => null)) : null;
    if (parsed?.success) {
      // Authorized, rejected or without an answer: its own page says which
      router.push(`/invoices/issuances/${parsed.data.id}`);
      return;
    }
    setSending(false);
    setConfirming(false);
    // An answer that can't be read, or a server that broke on the way: ARCA may have it
    if (response.ok || (await outcomeUnknown(response))) {
      showResult({ kind: "error", unanswered: true, message: UNANSWERED });
      return;
    }
    const message = await apiErrorMessage(response, ISSUE_FAILED);
    showResult({
      kind: "error",
      message: response.status === HTTP_CONFLICT ? `${message} No se envió nada a ARCA.` : message,
    });
  };

  if (loaded === null) {
    return (
      <Page>
        <Skeleton className="mb-6 h-10 w-80 max-w-full" />
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]" aria-busy="true" aria-label="Cargando la factura">
          <Skeleton className="h-64" />
          <Skeleton className="hidden h-80 lg:block" />
        </div>
      </Page>
    );
  }

  if (!issuance) {
    return (
      <Page>
        <ErrorAlert message={loaded.error ?? "No existe esa emisión."} onRetry={retry} />
        <Button asChild variant="outline" className="mt-4">
          <Link href="/invoices/issuances">Volver a Emisiones</Link>
        </Button>
      </Page>
    );
  }

  const test = isTest(issuance.environment);
  return (
    <Page>
      <Link
        href={`/invoices/issuances/${issuance.id}`}
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground tabular-nums hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        {documentTitle(issuance)}
      </Link>
      <PageHeader
        title="Anular con nota de crédito"
        description={
          test
            ? "Una nota de crédito por el total de la factura, con su mismo cliente y cotización. Se emite en ARCA de prueba, sin validez fiscal."
            : "Una nota de crédito por el total de la factura, con su mismo cliente y cotización."
        }
      />
      {!issuance.cancellable ? (
        <NotCancellable issuance={issuance} />
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <Panel aria-label="Factura que se anula">
            <form onSubmit={handlePreview} noValidate>
              <fieldset disabled={result.kind === "loading" || sending} className="flex min-w-0 flex-col gap-5">
                <CancelledInvoice issuance={issuance} />
                <div className="flex flex-col gap-1.5 border-t pt-5">
                  <Label htmlFor="issue_date">Fecha de la nota de crédito</Label>
                  <Input
                    id="issue_date"
                    type="date"
                    min={issuance.issue_date}
                    max={today}
                    value={issueDate}
                    onChange={(event) => {
                      setIssueDate(event.target.value);
                      // The preview answers for an exact date: a change makes it stale
                      setResult({ kind: "idle" });
                      setDateError(undefined);
                    }}
                    className="h-11 tabular-nums"
                    aria-invalid={Boolean(dateError)}
                    aria-describedby="date-hint"
                  />
                  <FieldHint id="date-hint" error={dateError}>
                    {issueDate === today
                      ? "Hoy en Argentina."
                      : "ARCA solo acepta unos días para atrás, y nunca antes de la factura."}
                  </FieldHint>
                </div>
                <Button type="submit" variant="outline" size="lg" className="self-start">
                  {result.kind === "loading" && <Loader2 className="animate-spin" aria-hidden="true" />}
                  {result.kind === "loading" ? "Consultando a ARCA…" : "Vista previa"}
                </Button>
              </fieldset>
            </form>
          </Panel>

          <div ref={resultRef} className="min-w-0 scroll-mt-20" aria-live="polite">
            <ResultColumn issuance={issuance} result={result} onIssue={() => setConfirming(true)} />
          </div>
        </div>
      )}

      {result.kind === "ready" && (
        <ConfirmDialog
          preview={result.preview}
          open={confirming}
          sending={sending}
          onOpenChange={setConfirming}
          onConfirm={handleIssue}
        />
      )}
    </Page>
  );
}
