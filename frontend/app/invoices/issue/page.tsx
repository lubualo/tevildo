"use client";

import { use, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronLeft, FileStack, Loader2, Plus, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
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
import { InvoiceSheet, MonotributoCheck, categoryChange } from "@/components/issue-preview";
import { Page, PageHeader, Panel } from "@/components/page";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { argentinaToday, formatArs, formatDate, formatInCurrency, formatRate } from "@/lib/format";
import { issuanceSchema, issuePreviewSchema, parseAmount, type IssuePreview } from "@/lib/schemas/issuance";
import { templateListSchema, type InvoiceTemplate } from "@/lib/schemas/templates";

const LOAD_FAILED = "No se pudieron cargar las plantillas";
const PREVIEW_FAILED = "No se pudo armar la vista previa";
const ISSUE_FAILED = "No se pudo emitir la factura";
const HTTP_CONFLICT = 409;

const CURRENCY_NAMES: Record<InvoiceTemplate["currency"], string> = { USD: "en dólares", ARS: "en pesos" };
const CURRENCY_SYMBOLS: Record<InvoiceTemplate["currency"], string> = { USD: "US$", ARS: "$" };

/** What the preview was asked for; issuing sends exactly the same values. */
type IssueRequest = { template_id: string; issue_date: string; amount: string };

type Result =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; request: IssueRequest; preview: IssuePreview }
  // `unanswered`: the issue request got no answer, so ARCA may have the invoice
  | { kind: "error"; message: string; unanswered?: boolean };

type FieldErrors = { template?: string; date?: string; amount?: string };

async function requestTemplates(): Promise<{ templates: InvoiceTemplate[]; error: string | null }> {
  const result = await loadJson<unknown>("/api/templates", LOAD_FAILED);
  if (result.error) return { templates: [], error: result.error };
  const parsed = templateListSchema.safeParse(result.data);
  return parsed.success ? { templates: parsed.data, error: null } : { templates: [], error: LOAD_FAILED };
}

async function requestPreview(request: IssueRequest): Promise<Result> {
  try {
    const response = await apiFetch("/api/issuance/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
    if (!response.ok) return { kind: "error", message: await apiErrorMessage(response, PREVIEW_FAILED) };
    const parsed = issuePreviewSchema.safeParse(await response.json());
    return parsed.success ? { kind: "ready", request, preview: parsed.data } : { kind: "error", message: PREVIEW_FAILED };
  } catch {
    return { kind: "error", message: NETWORK_ERROR };
  }
}

/** The template's amount as the input shows it: "4500.00" → "4500,00". */
function amountText(template: InvoiceTemplate | undefined): string {
  return template?.amount ? template.amount.replace(".", ",") : "";
}

function NoTemplates() {
  return (
    <div className="flex flex-col items-start gap-4 rounded-panel border border-dashed bg-surface p-8 sm:items-center sm:text-center">
      <FileStack className="size-6 text-muted-foreground" aria-hidden="true" />
      <div>
        <p className="font-medium">Primero necesitás una plantilla</p>
        <p className="text-sm text-muted-foreground">
          Guarda el cliente, lo que facturás y el monto habitual. Después emitís con dos toques.
        </p>
      </div>
      <Button asChild>
        <Link href="/invoices/templates/new">
          <Plus aria-hidden="true" />
          Nueva plantilla
        </Link>
      </Button>
    </div>
  );
}

function FieldHint({ id, error, children }: { id: string; error?: string; children?: React.ReactNode }) {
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

/** What stops this invoice from being issued, with where to fix it. */
function Blockers({ preview }: { preview: IssuePreview }) {
  if (preview.missing_issuer_fields.length === 0 && !preview.blocked_by) return null;
  return (
    <div
      role="status"
      className="flex items-start gap-3 rounded-md border border-status-warning/30 bg-status-warning-tint px-4 py-3 text-sm text-status-warning"
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="space-y-2">
        {preview.missing_issuer_fields.length > 0 && (
          <p>
            Faltan datos tuyos que la factura tiene que mostrar: {preview.missing_issuer_fields.join(", ")}.{" "}
            <Link href="/settings" className="font-medium underline underline-offset-4">
              Completalos en Ajustes
            </Link>
            .
          </p>
        )}
        {preview.blocked_by && (
          <p>
            Hay una emisión sin resolver en este punto de venta. Hasta resolverla no se puede emitir otra factura{" "}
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

function ConfirmDialog({
  preview,
  open,
  sending,
  onOpenChange,
  onConfirm,
}: {
  preview: IssuePreview;
  open: boolean;
  sending: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: (acknowledgeK: boolean) => void;
}) {
  const [acknowledged, setAcknowledged] = useState(false);
  const total = formatInCurrency(preview.total, preview.currency);
  const where = preview.is_test ? "ARCA de prueba" : "ARCA";
  // Past K the acknowledgement below says it all: the category line would repeat it
  const category = preview.check.exceeds_k ? null : categoryChange(preview.check);
  const rows: [string, string][] = [
    ["Cliente", preview.client_name],
    ["Fecha", formatDate(preview.issue_date)],
    ["Total", total],
    ...(preview.currency !== "ARS"
      ? ([
          ["Cotización de ARCA", formatRate(preview.rate)],
          ["Total en pesos", formatArs(preview.total_ars)],
        ] as [string, string][])
      : []),
  ];
  return (
    // While it is being sent the dialog stays: there is nothing to cancel any more
    <AlertDialog open={open} onOpenChange={(next) => !sending && onOpenChange(next)}>
      <AlertDialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>¿Emitir esta factura?</AlertDialogTitle>
          <AlertDialogDescription>
            Vas a emitir la Factura {preview.invoice_type} {preview.number_text} por {total} en {where}.{" "}
            {preview.is_test
              ? "Es una factura de prueba, sin validez fiscal."
              : "Una vez autorizada no se puede editar ni eliminar."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1 text-sm" data-testid="issue-summary">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="font-medium break-words tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        {category && (
          <p className="rounded-md bg-wash px-3 py-2.5 text-sm leading-snug" data-testid="category-change">
            Con esta factura, tu categoría proyectada para la próxima recategorización pasa de{" "}
            <strong className="font-semibold">{category.before}</strong> a{" "}
            <strong className="font-semibold">{category.after}</strong>.
          </p>
        )}
        {preview.check.exceeds_k && (
          <div className="flex items-start gap-3 rounded-md bg-status-danger-tint px-3 py-3">
            <Checkbox
              id="acknowledge-k"
              checked={acknowledged}
              onCheckedChange={(checked) => setAcknowledged(checked === true)}
              disabled={sending}
              className="mt-0.5"
            />
            <Label htmlFor="acknowledge-k" className="block text-sm leading-snug font-normal text-status-danger">
              Entiendo que con esta factura supero el límite de la categoría K y quedo excluido del Monotributo.
            </Label>
          </div>
        )}
        {sending && (
          <p role="status" className="text-sm text-muted-foreground">
            Enviando a ARCA. Puede tardar hasta un minuto: no cierres esta página.
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={sending}>Cancelar</AlertDialogCancel>
          <Button
            type="button"
            disabled={sending || (preview.check.exceeds_k && !acknowledged)}
            onClick={() => onConfirm(acknowledged)}
          >
            {sending && <Loader2 className="animate-spin" aria-hidden="true" />}
            {sending ? "Enviando a ARCA…" : "Emitir factura"}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function ResultColumn({
  result,
  onIssue,
}: {
  result: Result;
  onIssue: () => void;
}) {
  if (result.kind === "idle") {
    return (
      <div className="rounded-panel border border-dashed bg-surface p-6 text-sm text-muted-foreground sm:p-8">
        <p className="font-medium text-foreground">Todavía no hay vista previa</p>
        <p className="mt-1 max-w-[52ch]">
          Vas a ver la factura tal como se emitiría, con el número y la cotización que da ARCA, y cuánto te queda en
          el Monotributo.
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
      <MonotributoCheck check={preview.check} />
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

export default function IssueInvoicePage({ searchParams }: { searchParams: Promise<{ template?: string | string[] }> }) {
  const templateParam = use(searchParams).template;
  const wanted = typeof templateParam === "string" ? templateParam : undefined;
  const router = useRouter();

  const [templates, setTemplates] = useState<InvoiceTemplate[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [templateId, setTemplateId] = useState("");
  const [issueDate, setIssueDate] = useState(argentinaToday);
  const [amount, setAmount] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [result, setResult] = useState<Result>({ kind: "idle" });
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  const resultRef = useRef<HTMLDivElement>(null);

  const applyTemplates = (loaded: { templates: InvoiceTemplate[]; error: string | null }) => {
    setTemplates(loaded.templates);
    setLoadError(loaded.error);
    // Start from the template the link asked for, or the only one there is
    const first = loaded.templates.find((template) => template.id === wanted) ??
      (loaded.templates.length === 1 ? loaded.templates[0] : undefined);
    if (first) {
      setTemplateId(first.id);
      setAmount(amountText(first));
    }
  };

  useEffect(() => {
    requestTemplates().then(applyTemplates);
    // `wanted` only picks the first selection
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const retryTemplates = async () => {
    setTemplates(null);
    applyTemplates(await requestTemplates());
  };

  const template = templates?.find((candidate) => candidate.id === templateId);
  const today = argentinaToday();

  // The preview answers for exact values: any change makes it stale
  const dropPreview = () => {
    setResult({ kind: "idle" });
    setFieldErrors({});
  };

  const chooseTemplate = (id: string) => {
    setTemplateId(id);
    setAmount(amountText(templates?.find((candidate) => candidate.id === id)));
    dropPreview();
  };

  const showResult = (next: Result) => {
    setResult(next);
    // Phones stack the result under the form: bring it into view
    requestAnimationFrame(() => resultRef.current?.scrollIntoView({ block: "nearest" }));
  };

  const handlePreview = async (event: React.FormEvent) => {
    event.preventDefault();
    const parsedAmount = parseAmount(amount);
    const errors: FieldErrors = {
      template: template ? undefined : "Elegí una plantilla.",
      date: issueDate ? undefined : "Poné la fecha de la factura.",
      amount: parsedAmount ? undefined : "Un monto mayor a 0, con hasta 2 decimales y sin puntos de miles.",
    };
    setFieldErrors(errors);
    if (!template || !issueDate || !parsedAmount) return;
    showResult({ kind: "loading" });
    showResult(await requestPreview({ template_id: template.id, issue_date: issueDate, amount: parsedAmount }));
  };

  const handleIssue = async (acknowledgeK: boolean) => {
    if (result.kind !== "ready") return;
    const { request, preview } = result;
    setSending(true);
    let response: Response;
    try {
      response = await apiFetch("/api/issuance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...request,
          expected_number: preview.number,
          expected_rate: preview.invoice_type === "E" ? preview.rate : null,
          acknowledge_k: acknowledgeK,
        }),
      });
    } catch {
      // No answer reached the browser: the request may still have been sent
      // to ARCA. Never retried from here; Emisiones shows what happened.
      setSending(false);
      setConfirming(false);
      showResult({
        kind: "error",
        unanswered: true,
        message:
          "No llegó la respuesta del servidor, y puede que la factura se haya enviado igual. Antes de volver a intentar, fijate en Emisiones qué pasó con ella.",
      });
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
    if (response.ok) {
      showResult({ kind: "error", unanswered: true, message: `${ISSUE_FAILED}. Fijate en Emisiones qué pasó con ella.` });
      return;
    }
    const message = await apiErrorMessage(response, ISSUE_FAILED);
    showResult({
      kind: "error",
      message: response.status === HTTP_CONFLICT ? `${message} No se envió nada a ARCA.` : message,
    });
  };

  return (
    <Page>
      <Link
        href="/invoices"
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Facturas
      </Link>
      <PageHeader
        title="Emitir factura"
        description="Elegí una plantilla, revisá la vista previa y confirmá. Se emite en ARCA de prueba, sin validez fiscal."
      />
      {templates === null ? (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]" aria-busy="true" aria-label="Cargando plantillas">
          <Skeleton className="h-80" />
          <Skeleton className="hidden h-80 lg:block" />
        </div>
      ) : loadError ? (
        <ErrorAlert message={loadError} onRetry={retryTemplates} />
      ) : templates.length === 0 ? (
        <NoTemplates />
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
          <Panel aria-label="Datos de la factura">
            <form onSubmit={handlePreview} noValidate>
              <fieldset disabled={result.kind === "loading" || sending} className="flex min-w-0 flex-col gap-5">
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="template">Plantilla</Label>
                  <Select value={templateId} onValueChange={chooseTemplate}>
                    <SelectTrigger
                      id="template"
                      className="h-11 w-full"
                      aria-invalid={Boolean(fieldErrors.template)}
                      aria-describedby="template-hint"
                    >
                      <SelectValue placeholder="Elegí una plantilla" />
                    </SelectTrigger>
                    <SelectContent>
                      {templates.map((option) => (
                        <SelectItem key={option.id} value={option.id}>
                          {option.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FieldHint id="template-hint" error={fieldErrors.template}>
                    {template &&
                      `Factura ${template.invoice_type}, punto de venta ${template.point_of_sale}, ${CURRENCY_NAMES[template.currency]}.`}
                  </FieldHint>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="issue_date">Fecha de la factura</Label>
                  <Input
                    id="issue_date"
                    type="date"
                    max={today}
                    value={issueDate}
                    onChange={(event) => {
                      setIssueDate(event.target.value);
                      dropPreview();
                    }}
                    className="h-11 tabular-nums"
                    aria-invalid={Boolean(fieldErrors.date)}
                    aria-describedby="date-hint"
                  />
                  <FieldHint id="date-hint" error={fieldErrors.date}>
                    {issueDate === today ? "Hoy en Argentina." : "ARCA solo acepta unos días para atrás."}
                  </FieldHint>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="amount">Monto en {CURRENCY_SYMBOLS[template?.currency ?? "ARS"]}</Label>
                  <Input
                    id="amount"
                    inputMode="decimal"
                    autoComplete="off"
                    value={amount}
                    onChange={(event) => {
                      setAmount(event.target.value);
                      dropPreview();
                    }}
                    placeholder="0,00"
                    className="h-11 tabular-nums"
                    aria-invalid={Boolean(fieldErrors.amount)}
                    aria-describedby="amount-hint"
                  />
                  <FieldHint id="amount-hint" error={fieldErrors.amount}>
                    {template &&
                      (template.amount
                        ? "El de la plantilla. Podés cambiarlo para esta factura."
                        : "Esta plantilla no tiene un monto fijo.")}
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
            <ResultColumn result={result} onIssue={() => setConfirming(true)} />
          </div>
        </div>
      )}

      {result.kind === "ready" && (
        <ConfirmDialog
          // A new preview starts with the K acknowledgement unchecked
          key={`${result.preview.number_text}-${result.preview.total_ars}`}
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
