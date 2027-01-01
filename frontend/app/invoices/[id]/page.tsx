"use client";

import { useEffect, useState, useRef } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { useForm, type UseFormReturn } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { ChevronLeft, ExternalLink, Lock, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  CREDIT_NOTE,
  INVOICE,
  LOCK_FIELD_LABELS,
  documentName,
  formFromInvoice,
  hasUnsavedChanges,
  invoiceFormSchema,
  isCancelled,
  isCreditNote,
  type InvoiceFormData,
  type Invoice,
  type LinkedDocument,
  type ParsedDataAttempt,
} from "@/lib/schemas/invoice";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/format";
import { ErrorAlert } from "@/components/error-alert";
import { InvoiceStatus, TestBadge } from "@/components/invoice-status";
import { Page, Panel } from "@/components/page";
import { cn } from "@/lib/utils";

// Below this the backend flags the parse as NEEDS_REVIEW
const REVIEW_CONFIDENCE = 0.7;
const PERCENT = 100;

const EMPTY_FORM: InvoiceFormData = {
  issue_date: "",
  invoice_type: "",
  invoice_number: "",
  client_name: "",
  client_tax_id: "",
  currency: "",
  total_ars: "",
  total_original: "",
  fx_rate: "",
  fx_source: "",
  notes: "",
  document_kind: INVOICE,
  cancels_invoice_id: "",
};

// The select's value for "no invoice linked" (an item can't have an empty value)
const UNLINKED = "none";
const TEXT_LINK = "font-medium text-celeste underline-offset-4 hover:text-foreground hover:underline";

function documentLabel(document: LinkedDocument): string {
  return `${document.invoice_type ?? ""} ${document.invoice_number ?? "sin número"}`.trim();
}

/** The invoices a credit note may cancel: every invoice no other credit note cancels. */
async function requestCancellable(creditNoteId: string): Promise<{ invoices: Invoice[]; error: string | null }> {
  const result = await loadJson<{ invoices: Invoice[] }>(
    "/api/invoices?limit=500",
    "No se pudieron cargar tus facturas",
  );
  const invoices = (result.data?.invoices ?? []).filter(
    (candidate) =>
      !isCreditNote(candidate) &&
      candidate.id !== creditNoteId &&
      (candidate.cancelled_by === null || candidate.cancelled_by.id === creditNoteId),
  );
  return { invoices, error: result.error };
}

/** Request failure → message (thrown errors from fetch mean no answer at all). */
function failureMessage(err: unknown, fallback: string): string {
  if (err instanceof TypeError) return NETWORK_ERROR;
  return err instanceof Error ? err.message : fallback;
}

function amount(value: number | null, currency?: string): string {
  return value === null
    ? "—"
    : value.toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 4 }) + (currency ? ` ${currency}` : "");
}

function FieldError({ form, name }: { form: UseFormReturn<InvoiceFormData>; name: keyof InvoiceFormData }) {
  const message = form.formState.errors[name]?.message;
  return message ? <p className="mt-1 text-sm text-destructive">{message}</p> : null;
}

/** Data the parser read from the PDF, offered to copy into the form. */
function ParsedDataNotice({
  parsed,
  onCopy,
  onDismiss,
}: {
  parsed: ParsedDataAttempt;
  onCopy: () => void;
  onDismiss: () => void;
}) {
  const data = parsed.extracted_data;
  const rows: [string, string | number | null | undefined][] = [
    ["Documento", data.document_kind === CREDIT_NOTE ? "Nota de crédito" : undefined],
    ["Anula la factura", data.cancels_number],
    ["Número", data.invoice_number],
    ["Emisión", data.issue_date && formatDate(data.issue_date)],
    ["Cliente", data.client_name],
    ["Moneda", data.currency],
    ["Total en pesos", data.total_ars?.toLocaleString("es-AR")],
    ["Total original", data.total_original?.toLocaleString("es-AR")],
    ["Tipo de cambio", data.fx_rate?.toLocaleString("es-AR")],
    ["CAE", data.cae],
  ];
  const found = rows.filter(([, value]) => value !== undefined && value !== null && value !== "");
  const needsReview = parsed.confidence < REVIEW_CONFIDENCE;
  return (
    <section className="mb-6 rounded-panel border border-celeste/30 bg-celeste-tint p-5" aria-labelledby="parsed-title">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 id="parsed-title" className="font-semibold">
          Datos leídos del PDF
        </h2>
        <span className="text-sm text-muted-foreground">
          Confianza {Math.round(parsed.confidence * PERCENT)} %{needsReview && ", revisalos con cuidado"}
        </span>
      </div>
      {found.length === 0 ? (
        <p className="mt-2 text-sm">No se pudo leer ningún dato del PDF: completalos a mano.</p>
      ) : (
        <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
          {found.map(([label, value]) => (
            <div key={label} className="flex gap-2">
              <dt className="text-muted-foreground">{label}:</dt>
              <dd className="min-w-0 font-medium break-words">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className="mt-4 flex flex-wrap gap-2">
        {found.length > 0 && (
          <Button type="button" size="sm" onClick={onCopy}>
            Copiar al formulario
          </Button>
        )}
        <Button type="button" size="sm" variant="outline" onClick={onDismiss}>
          Descartar
        </Button>
      </div>
    </section>
  );
}

function DeleteInvoiceButton({ invoice }: { invoice: Invoice }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const creditNote = isCreditNote(invoice);

  const handleDelete = async () => {
    setError(null);
    try {
      const response = await apiFetch(`/api/invoices/${invoice.id}`, { method: "DELETE" });
      if (!response.ok) {
        setError(
          await apiErrorMessage(response, `No se pudo eliminar la ${creditNote ? "nota de crédito" : "factura"}`),
        );
        return;
      }
      toast.success(`${documentName(invoice)} eliminada`);
      router.push("/invoices");
    } catch {
      setError(NETWORK_ERROR);
    }
  };

  return (
    <>
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button variant="outline" size="sm" className="text-destructive hover:text-destructive">
            <Trash2 aria-hidden="true" />
            Eliminar
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Eliminar esta {creditNote ? "nota de crédito" : "factura"}?</AlertDialogTitle>
            <AlertDialogDescription>
              Se borran la {creditNote ? "nota de crédito" : "factura"} y su PDF. No se puede deshacer.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction onClick={handleDelete} className="bg-destructive text-white hover:bg-destructive/90">
              Eliminar
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {error && (
        <div className="basis-full">
          <ErrorAlert message={error} />
        </div>
      )}
    </>
  );
}

function LockDialog({
  invoice,
  disabled,
  describedBy,
  onLock,
}: {
  invoice: Invoice;
  disabled: boolean;
  describedBy?: string;
  onLock: () => void;
}) {
  const creditNote = isCreditNote(invoice);
  const lockedValues: [string, string][] = [
    ...(creditNote && invoice.cancels
      ? ([["Anula", `Factura ${documentLabel(invoice.cancels)}`]] as [string, string][])
      : []),
    ["Fecha de emisión", invoice.issue_date ? formatDate(invoice.issue_date) : "—"],
    ["Tipo y número", `${invoice.invoice_type ?? "—"} ${invoice.invoice_number ?? "—"}`],
    ["Cliente", invoice.client_name ?? "—"],
    ["Moneda", invoice.currency ?? "—"],
    ...(invoice.currency && invoice.currency !== "ARS"
      ? ([
          ["Total original", amount(invoice.total_original, invoice.currency)],
          ["Tipo de cambio", `${amount(invoice.fx_rate)} (${invoice.fx_date ? formatDate(invoice.fx_date) : "—"})`],
        ] as [string, string][])
      : []),
    ["Total en pesos", amount(invoice.total_ars, "ARS")],
  ];

  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button type="button" variant="outline" disabled={disabled} aria-describedby={describedBy}>
          <Lock aria-hidden="true" />
          {creditNote ? "Bloquear nota de crédito" : "Bloquear factura"}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            ¿Bloquear esta {creditNote ? "nota de crédito" : "factura"} para siempre?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Se bloquean estos valores guardados. Es definitivo: después no se puede editar ni eliminar,{" "}
            {creditNote
              ? `y la factura ${invoice.cancels?.invoice_number ?? ""} queda anulada: deja de sumar en tus totales del Monotributo.`
              : "y pasa a sumar en tus totales del Monotributo."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1 text-sm" data-testid="lock-summary">
          {lockedValues.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="font-medium tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancelar</AlertDialogCancel>
          <AlertDialogAction onClick={onLock}>Bloquear definitivamente</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** The other half of a cancellation: the invoice a credit note cancels, or the credit note of an invoice. */
function CancellationNote({ invoice }: { invoice: Invoice }) {
  const { cancels, cancelled_by: creditNote } = invoice;
  const other = isCreditNote(invoice) ? cancels : creditNote;
  if (!other) return null;
  const link = (
    <Link href={`/invoices/${other.id}`} className={TEXT_LINK}>
      {isCreditNote(invoice) ? "factura" : "nota de crédito"} {documentLabel(other)}
    </Link>
  );
  const date = other.issue_date ? ` del ${formatDate(other.issue_date)}` : "";
  return (
    <p className="mb-6 max-w-[70ch] rounded-md border bg-surface px-4 py-3 text-sm" data-testid="cancellation-note">
      {isCreditNote(invoice) ? (
        <>
          Anula la {link}
          {date}.{" "}
          {invoice.locked_at
            ? "Esa factura no suma en ningún período que incluya también esta nota de crédito."
            : "La anula recién cuando bloquees esta nota de crédito."}
        </>
      ) : isCancelled(invoice) ? (
        <>
          Anulada por la {link}
          {date}: no suma en ningún período que incluya también la nota de crédito.
        </>
      ) : (
        <>
          Tiene la {link}
          {date} sin bloquear: sigue sumando hasta que la bloquees.
        </>
      )}
    </p>
  );
}

const TEST_ENVIRONMENT = "homologacion";

/** What ARCA answered for an invoice the app issued: the CAE that makes it valid. */
function ArcaPanel({ invoice }: { invoice: Invoice }) {
  const { issuance } = invoice;
  if (!issuance) return null;
  const test = invoice.arca_environment === TEST_ENVIRONMENT;
  const rows: [string, string][] = [
    ["CAE", issuance.cae ?? "—"],
    ["Vencimiento del CAE", issuance.cae_due_date ? formatDate(issuance.cae_due_date) : "—"],
    ["Punto de venta", invoice.point_of_sale ?? "—"],
  ];
  return (
    <Panel aria-labelledby="arca-title" className="mb-6">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <h2 id="arca-title" className="flex flex-wrap items-center gap-2 text-base font-semibold">
          Autorizada por ARCA
          {test && <TestBadge />}
        </h2>
        <Link
          href={`/invoices/issuances/${issuance.id}`}
          className="text-sm font-medium text-celeste underline-offset-4 hover:text-foreground hover:underline"
        >
          Ver emisión
        </Link>
      </div>
      {test && <p className="mt-1 text-sm text-muted-foreground">Emitida en ARCA de prueba: no tiene validez fiscal.</p>}
      <dl className="mt-4 grid gap-x-8 gap-y-3 sm:grid-cols-3" data-testid="arca-summary">
        {rows.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-[13px] text-muted-foreground">{label}</dt>
            <dd className="font-medium break-all tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {!isCreditNote(invoice) && invoice.cancelled_by === null && (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-t pt-4">
          <p className="max-w-[46ch] text-sm text-muted-foreground">
            Una factura emitida no se edita ni se borra: se anula con una nota de crédito por el total.
          </p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/invoices/issuances/${issuance.id}/cancel`}>Anular con nota de crédito</Link>
          </Button>
        </div>
      )}
    </Panel>
  );
}

function PdfPanel({ pdfUrl }: { pdfUrl: string }) {
  return (
    <>
      {/* Phones and tablets: inline PDFs are unusable there, open it instead */}
      <Button asChild variant="outline" className="w-full lg:hidden">
        <a href={pdfUrl} target="_blank" rel="noopener noreferrer">
          <ExternalLink aria-hidden="true" />
          Ver PDF
        </a>
      </Button>
      <Panel className="hidden p-0 sm:p-0 lg:sticky lg:top-20 lg:block">
        <div className="flex items-center justify-between border-b px-4 py-2.5">
          <h2 className="text-sm font-medium">PDF</h2>
          <a
            href={pdfUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-sm text-celeste underline-offset-4 hover:underline"
          >
            Abrir en otra pestaña
            <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
        </div>
        <iframe src={pdfUrl} className="h-[calc(100dvh-12rem)] min-h-[32rem] w-full rounded-b-panel" title="PDF de la factura" />
      </Panel>
    </>
  );
}

export default function InvoiceDetailPage() {
  const params = useParams();
  const invoiceId = params.id as string;

  const [invoice, setInvoice] = useState<Invoice | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [parsedData, setParsedData] = useState<ParsedDataAttempt | null>(null);
  const [showParsedData, setShowParsedData] = useState(true);
  // Invoices a credit note may cancel; null until a credit note needs them
  const [cancellable, setCancellable] = useState<Invoice[] | null>(null);
  const [cancellableError, setCancellableError] = useState<string | null>(null);

  const form = useForm<InvoiceFormData>({
    resolver: zodResolver(invoiceFormSchema),
    defaultValues: EMPTY_FORM,
  });

  // Guards the watch callback against reacting to its own setValue calls
  const isCalculating = useRef(false);

  // Auto-calculation between original total, exchange rate and ARS total
  useEffect(() => {
    const subscription = form.watch((value, { name }) => {
      if (isCalculating.current) return;
      if (invoice?.locked_at !== null) return;

      const fxRate = value.fx_rate ? parseFloat(value.fx_rate) : null;
      if (!fxRate || fxRate <= 0) return;

      if (name === "total_original") {
        const totalOriginal = value.total_original ? parseFloat(value.total_original) : null;
        if (totalOriginal) {
          isCalculating.current = true;
          form.setValue("total_ars", (totalOriginal * fxRate).toFixed(2), { shouldValidate: false });
          setTimeout(() => { isCalculating.current = false; }, 50);
        }
      }

      if (name === "total_ars") {
        const totalArs = value.total_ars ? parseFloat(value.total_ars) : null;
        if (totalArs) {
          isCalculating.current = true;
          form.setValue("total_original", (totalArs / fxRate).toFixed(2), { shouldValidate: false });
          setTimeout(() => { isCalculating.current = false; }, 50);
        }
      }

      if (name === "fx_rate") {
        const totalOriginal = value.total_original ? parseFloat(value.total_original) : null;
        const totalArs = value.total_ars ? parseFloat(value.total_ars) : null;
        isCalculating.current = true;
        if (totalOriginal) {
          form.setValue("total_ars", (totalOriginal * fxRate).toFixed(2), { shouldValidate: false });
        } else if (totalArs) {
          form.setValue("total_original", (totalArs / fxRate).toFixed(2), { shouldValidate: false });
        }
        setTimeout(() => { isCalculating.current = false; }, 50);
      }
    });

    return () => subscription.unsubscribe();
  }, [form, invoice]);

  useEffect(() => {
    const fetchInvoice = async () => {
      try {
        setLoading(true);
        const response = await apiFetch(`/api/invoices/${invoiceId}`);
        if (!response.ok) {
          throw new Error(
            response.status === 404
              ? "No existe esa factura."
              : await apiErrorMessage(response, "No se pudo cargar la factura"),
          );
        }
        const data: Invoice = await response.json();
        setInvoice(data);
        form.reset(formFromInvoice(data));
        if (isCreditNote(data) && data.locked_at === null) {
          const loaded = await requestCancellable(data.id);
          setCancellable(loaded.invoices);
          setCancellableError(loaded.error);
        }
      } catch (err) {
        setError(failureMessage(err, "No se pudo cargar la factura"));
      } finally {
        setLoading(false);
      }
    };
    fetchInvoice();
  }, [invoiceId, form]);

  useEffect(() => {
    const fetchParseAttempts = async () => {
      if (!invoiceId) return;
      try {
        const response = await apiFetch(`/api/invoices/${invoiceId}/parse-attempts`);
        if (response.ok) {
          const attempts = await response.json();
          if (attempts.length > 0) {
            setParsedData(attempts[0]); // most recent
          }
        }
      } catch {
        // Optional helper: the form works without it
      }
    };
    fetchParseAttempts();
  }, [invoiceId]);

  const loadCancellable = async (): Promise<Invoice[]> => {
    const loaded = await requestCancellable(invoiceId);
    setCancellable(loaded.invoices);
    setCancellableError(loaded.error);
    return loaded.invoices;
  };

  const handleKindChange = (kind: string) => {
    form.setValue("document_kind", kind);
    if (kind === CREDIT_NOTE && cancellable === null) loadCancellable();
  };

  const onSubmit = async (data: InvoiceFormData) => {
    try {
      setSaving(true);
      setError(null);

      // Only non-empty fields are sent (the link of a credit note also when empty: null unlinks it)
      const updatePayload: Record<string, string | number | null> = {};
      updatePayload.document_kind = data.document_kind || INVOICE;
      if (data.document_kind === CREDIT_NOTE) updatePayload.cancels_invoice_id = data.cancels_invoice_id || null;
      if (data.issue_date) updatePayload.issue_date = data.issue_date;
      if (data.invoice_type) updatePayload.invoice_type = data.invoice_type;
      if (data.invoice_number) updatePayload.invoice_number = data.invoice_number;
      if (data.client_name) updatePayload.client_name = data.client_name;
      if (data.client_tax_id) updatePayload.client_tax_id = data.client_tax_id;
      if (data.currency) updatePayload.currency = data.currency;
      if (data.total_ars) updatePayload.total_ars = Number(data.total_ars);
      if (data.total_original) updatePayload.total_original = Number(data.total_original);
      if (data.fx_rate) updatePayload.fx_rate = Number(data.fx_rate);
      // fx_date follows issue_date in the backend, never sent
      if (data.fx_source) updatePayload.fx_source = data.fx_source;
      if (data.notes) updatePayload.notes = data.notes;

      const response = await apiFetch(`/api/invoices/${invoiceId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(updatePayload),
      });
      if (!response.ok) {
        throw new Error(await apiErrorMessage(response, "No se pudo guardar la factura"));
      }

      const updatedInvoice: Invoice = await response.json();
      setInvoice(updatedInvoice);
      form.reset(formFromInvoice(updatedInvoice)); // the form now mirrors what is saved
      toast.success(`${documentName(updatedInvoice)} guardada`);
    } catch (err) {
      setError(failureMessage(err, "No se pudo guardar la factura"));
    } finally {
      setSaving(false);
    }
  };

  // Confirmed in the lock dialog, which shows exactly the saved values being locked
  const handleLock = async () => {
    try {
      setSaving(true);
      setError(null);
      const response = await apiFetch(`/api/invoices/${invoiceId}/lock`, { method: "POST" });
      if (!response.ok) {
        throw new Error(await apiErrorMessage(response, "No se pudo bloquear la factura"));
      }
      const lockedInvoice: Invoice = await response.json();
      setInvoice(lockedInvoice);
      if (isCreditNote(lockedInvoice)) {
        toast.success("Nota de crédito bloqueada", {
          description: `La factura ${lockedInvoice.cancels?.invoice_number ?? ""} quedó anulada.`,
        });
      } else {
        toast.success("Factura bloqueada", { description: "Ya suma en tus totales del Monotributo." });
      }
    } catch (err) {
      setError(failureMessage(err, "No se pudo bloquear la factura"));
    } finally {
      setSaving(false);
    }
  };

  const handleCopyParsedData = async () => {
    if (!parsedData?.extracted_data) return;
    const data = parsedData.extracted_data;

    // A credit note names the invoice it cancels: link it when that invoice is here
    const kind = data.document_kind === CREDIT_NOTE ? CREDIT_NOTE : INVOICE;
    let cancelsId = form.getValues("cancels_invoice_id") || "";
    if (kind === CREDIT_NOTE && data.cancels_number) {
      const matches = (cancellable ?? (await loadCancellable())).filter(
        (candidate) =>
          candidate.invoice_number === data.cancels_number &&
          (!data.invoice_type || candidate.invoice_type === data.invoice_type),
      );
      if (matches.length === 1) cancelsId = matches[0].id;
    } else if (kind === CREDIT_NOTE && cancellable === null) {
      loadCancellable();
    }

    form.reset({
      document_kind: kind,
      cancels_invoice_id: kind === CREDIT_NOTE ? cancelsId : "",
      issue_date: data.issue_date || "",
      invoice_type: data.invoice_type || "",
      invoice_number: data.invoice_number || "",
      client_name: data.client_name || "",
      client_tax_id: data.client_tax_id || "",
      currency: data.currency || "",
      total_ars: data.total_ars?.toString() || "",
      total_original: data.total_original?.toString() || "",
      fx_rate: data.fx_rate?.toString() || "",
      fx_source: data.fx_source || "",
      notes: data.notes || "",
    });

    // Fill in the missing side of a foreign-currency invoice
    const fxRate = data.fx_rate ? parseFloat(data.fx_rate.toString()) : null;
    const totalOriginal = data.total_original ? parseFloat(data.total_original.toString()) : null;
    const totalArs = data.total_ars ? parseFloat(data.total_ars.toString()) : null;
    if (fxRate && fxRate > 0) {
      if (totalOriginal && !totalArs) {
        form.setValue("total_ars", (totalOriginal * fxRate).toFixed(2), { shouldValidate: false });
      } else if (totalArs && !totalOriginal) {
        form.setValue("total_original", (totalArs / fxRate).toFixed(2), { shouldValidate: false });
      }
    }

    setShowParsedData(false);
    toast("Datos copiados al formulario", { description: "Revisalos y guardá." });
  };

  if (loading) {
    return (
      <Page>
        <Skeleton className="mb-6 h-10 w-64" />
        <div className="grid gap-6 lg:grid-cols-2">
          <Skeleton className="h-[28rem]" />
          <Skeleton className="h-[28rem]" />
        </div>
      </Page>
    );
  }

  if (!invoice) {
    return (
      <Page>
        <ErrorAlert message={error || "No existe esa factura."} />
        <Button asChild variant="outline" className="mt-4">
          <Link href="/invoices">Volver a Facturas</Link>
        </Button>
      </Page>
    );
  }

  const isLocked = invoice.locked_at !== null;
  const values = form.watch();
  // Lock acts on the saved invoice, so it is blocked while the form differs from it
  const unsaved = !isLocked && hasUnsavedChanges(values, invoice);
  const missingForLock = invoice.missing_lock_fields.map((field) => LOCK_FIELD_LABELS[field] ?? field);
  const lockBlockedReason = unsaved
    ? "Guardá los cambios primero: el bloqueo usa los valores guardados."
    : missingForLock.length > 0
      ? `Para bloquear, completá y guardá: ${missingForLock.join(", ")}.`
      : isCreditNote(invoice) && invoice.cancels && invoice.cancels.locked_at === null
        ? `Bloqueá primero la factura ${invoice.cancels.invoice_number ?? ""}: una nota de crédito solo anula una factura bloqueada.`
        : null;
  const name = documentName(invoice);
  const editingCreditNote = values.document_kind === CREDIT_NOTE;
  // What the select offers: the loaded invoices, or just the linked one (locked, or still loading)
  const cancelOptions: LinkedDocument[] = cancellable ?? (invoice.cancels ? [invoice.cancels] : []);
  const pdfCancelsNumber = parsedData?.extracted_data?.cancels_number;
  const foreignTaxId = values.invoice_type === "E";
  const foreignCurrency = Boolean(
    (values.currency && values.currency !== "ARS") || values.total_original || values.fx_rate,
  );
  const pdfUrl = `/api/invoices/${invoiceId}/pdf`;

  return (
    <Page>
      <Link
        href="/invoices"
        className="mb-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Facturas
      </Link>
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-[1.75rem] leading-tight font-semibold tracking-tight tabular-nums">
            {invoice.invoice_number ? `${name} ${invoice.invoice_number}` : `${name} sin número`}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
            <InvoiceStatus
              status={invoice.status}
              locked={isLocked}
              test={invoice.arca_environment === TEST_ENVIRONMENT}
              cancelled={isCancelled(invoice)}
            />
            <span>
              {invoice.issuance ? "Emitida" : "Subida"} el {formatDateTime(invoice.uploaded_at)}
            </span>
          </div>
        </div>
        {!isLocked && (
          <div className="flex flex-wrap items-center gap-2">
            <DeleteInvoiceButton invoice={invoice} />
          </div>
        )}
      </div>

      {error && (
        <div className="mb-4">
          <ErrorAlert message={error} />
        </div>
      )}

      <CancellationNote invoice={invoice} />

      {parsedData?.extracted_data && showParsedData && !isLocked && (
        <ParsedDataNotice
          parsed={parsedData}
          onCopy={handleCopyParsedData}
          onDismiss={() => setShowParsedData(false)}
        />
      )}

      <div className="grid items-start gap-6 lg:grid-cols-2">
        <PdfPanel pdfUrl={pdfUrl} />
        <div>
          <ArcaPanel invoice={invoice} />
          <Panel aria-labelledby="form-title">
            <h2 id="form-title" className="text-base font-semibold">
              Datos de la {name.toLowerCase()}
            </h2>
            <p className="mb-5 text-sm text-muted-foreground">
              {isLocked
                ? `Bloqueada el ${formatDateTime(invoice.locked_at as string)}: ya no se puede editar.`
                : "Completalos a mano o copiá los leídos del PDF."}
            </p>

            <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <Label htmlFor="document_kind">Documento</Label>
                  <Select value={values.document_kind} onValueChange={handleKindChange} disabled={isLocked}>
                    <SelectTrigger id="document_kind" className="mt-1.5 w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={INVOICE}>Factura</SelectItem>
                      <SelectItem value={CREDIT_NOTE}>Nota de crédito</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                {editingCreditNote && (
                  <div>
                    <Label htmlFor="cancels_invoice_id">Factura que anula</Label>
                    <Select
                      value={values.cancels_invoice_id || UNLINKED}
                      onValueChange={(value) => form.setValue("cancels_invoice_id", value === UNLINKED ? "" : value)}
                      disabled={isLocked}
                    >
                      <SelectTrigger id="cancels_invoice_id" className="mt-1.5 w-full" aria-describedby="cancels-help">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={UNLINKED}>Sin elegir</SelectItem>
                        {cancelOptions.map((option) => (
                          <SelectItem key={option.id} value={option.id}>
                            {documentLabel(option)}
                            {option.issue_date ? `, del ${formatDate(option.issue_date)}` : ""}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    {!isLocked && (
                      <p id="cancels-help" className="mt-1 text-xs text-muted-foreground">
                        {cancellableError
                          ? cancellableError
                          : cancellable === null
                            ? "Cargando tus facturas…"
                            : values.cancels_invoice_id
                              ? "Tiene que anularla entera: mismo tipo, moneda e importe."
                              : pdfCancelsNumber
                                ? `El PDF dice que anula la ${pdfCancelsNumber}. Si no está en la lista, subí primero esa factura.`
                                : cancellable.length === 0
                                  ? "No hay facturas para anular: subí primero la factura original."
                                  : "Sin la factura que anula no se puede bloquear."}
                      </p>
                    )}
                  </div>
                )}
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <Label htmlFor="issue_date">Fecha de emisión</Label>
                  <Input id="issue_date" type="date" className="mt-1.5" {...form.register("issue_date")} disabled={isLocked} />
                  <FieldError form={form} name="issue_date" />
                </div>
                <div>
                  <Label htmlFor="invoice_type">Tipo</Label>
                  <Select
                    value={values.invoice_type}
                    onValueChange={(value) => form.setValue("invoice_type", value)}
                    disabled={isLocked}
                  >
                    <SelectTrigger id="invoice_type" className="mt-1.5 w-full">
                      <SelectValue placeholder="Elegí el tipo" />
                    </SelectTrigger>
                    <SelectContent>
                      {["A", "B", "C", "E", "M"].map((type) => (
                        <SelectItem key={type} value={type}>
                          {type}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FieldError form={form} name="invoice_type" />
                </div>
              </div>

              <div>
                <Label htmlFor="invoice_number">Número</Label>
                <Input id="invoice_number" placeholder="00001-00000123" inputMode="numeric" className="mt-1.5" {...form.register("invoice_number")} disabled={isLocked} />
                <FieldError form={form} name="invoice_number" />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <Label htmlFor="client_name">Cliente</Label>
                  <Input id="client_name" className="mt-1.5" {...form.register("client_name")} disabled={isLocked} />
                  <FieldError form={form} name="client_name" />
                </div>
                <div>
                  <Label htmlFor="client_tax_id">{foreignTaxId ? "ID impositivo del cliente" : "CUIT del cliente"}</Label>
                  <Input id="client_tax_id" placeholder={foreignTaxId ? "12-3456789" : "20-12345678-9"} className="mt-1.5" {...form.register("client_tax_id")} disabled={isLocked} />
                  <FieldError form={form} name="client_tax_id" />
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <Label htmlFor="currency">Moneda</Label>
                  <Select
                    value={values.currency}
                    onValueChange={(value) => form.setValue("currency", value)}
                    disabled={isLocked}
                  >
                    <SelectTrigger id="currency" className="mt-1.5 w-full">
                      <SelectValue placeholder="Elegí la moneda" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="ARS">ARS (pesos)</SelectItem>
                      <SelectItem value="USD">USD (dólares)</SelectItem>
                      <SelectItem value="EUR">EUR (euros)</SelectItem>
                    </SelectContent>
                  </Select>
                  <FieldError form={form} name="currency" />
                </div>
                <div>
                  <Label htmlFor="total_ars">Total en pesos</Label>
                  <Input id="total_ars" type="number" step="0.01" inputMode="decimal" placeholder="50000.00" className="mt-1.5 tabular-nums" {...form.register("total_ars")} disabled={isLocked} />
                  <FieldError form={form} name="total_ars" />
                </div>
              </div>

              {foreignCurrency && (
                <fieldset className="grid gap-4 rounded-md border border-dashed p-4 sm:grid-cols-2">
                  <legend className="px-1 text-sm text-muted-foreground">Moneda extranjera</legend>
                  <div>
                    <Label htmlFor="total_original">Total en {values.currency && values.currency !== "ARS" ? values.currency : "moneda original"}</Label>
                    <Input id="total_original" type="number" step="0.01" inputMode="decimal" placeholder="500.00" className="mt-1.5 tabular-nums" {...form.register("total_original")} disabled={isLocked} />
                    <FieldError form={form} name="total_original" />
                  </div>
                  <div>
                    <Label htmlFor="fx_rate">Tipo de cambio</Label>
                    <Input id="fx_rate" type="number" step="0.01" inputMode="decimal" placeholder="1000.00" className="mt-1.5 tabular-nums" {...form.register("fx_rate")} disabled={isLocked} />
                    <FieldError form={form} name="fx_rate" />
                    {invoice.fx_date && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        Cotización del {formatDate(invoice.fx_date)}
                        {invoice.fx_date === invoice.issue_date && " (la fecha de emisión)"}
                      </p>
                    )}
                  </div>
                  <div className="sm:col-span-2">
                    <Label htmlFor="fx_source">Fuente del tipo de cambio</Label>
                    <Input id="fx_source" placeholder="Banco Nación" className="mt-1.5" {...form.register("fx_source")} disabled={isLocked} />
                    <FieldError form={form} name="fx_source" />
                  </div>
                </fieldset>
              )}

              <div>
                <Label htmlFor="notes">Notas</Label>
                <Textarea id="notes" rows={3} className="mt-1.5" {...form.register("notes")} disabled={isLocked} />
                <FieldError form={form} name="notes" />
              </div>

              {!isLocked && (
                <div
                  className={cn(
                    // Phones: actions stay in reach above the tab bar
                    "sticky bottom-[calc(4rem+env(safe-area-inset-bottom))] -mx-5 border-t bg-surface px-5 py-3 sm:-mx-6 sm:px-6",
                    "md:static md:mx-0 md:border-0 md:px-0 md:pt-2 md:pb-0",
                  )}
                >
                  <div className="flex gap-2">
                    <Button type="submit" disabled={saving} className="flex-1 sm:flex-none">
                      {saving ? "Guardando…" : "Guardar"}
                    </Button>
                    <LockDialog
                      invoice={invoice}
                      disabled={saving || lockBlockedReason !== null}
                      describedBy={lockBlockedReason ? "lock-blocked-reason" : undefined}
                      onLock={handleLock}
                    />
                  </div>
                  {lockBlockedReason && (
                    <p id="lock-blocked-reason" className="mt-2 text-sm text-muted-foreground">
                      {lockBlockedReason}
                    </p>
                  )}
                </div>
              )}
            </form>
          </Panel>
        </div>
      </div>
    </Page>
  );
}
