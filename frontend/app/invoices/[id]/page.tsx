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
  LOCK_FIELD_LABELS,
  formFromInvoice,
  hasUnsavedChanges,
  invoiceFormSchema,
  type InvoiceFormData,
  type Invoice,
  type ParsedDataAttempt,
} from "@/lib/schemas/invoice";
import { NETWORK_ERROR, apiErrorMessage, apiFetch } from "@/lib/api";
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
};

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

function DeleteInvoiceButton({ invoiceId }: { invoiceId: string }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  const handleDelete = async () => {
    setError(null);
    try {
      const response = await apiFetch(`/api/invoices/${invoiceId}`, { method: "DELETE" });
      if (!response.ok) {
        setError(await apiErrorMessage(response, "No se pudo eliminar la factura"));
        return;
      }
      toast.success("Factura eliminada");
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
            <AlertDialogTitle>¿Eliminar esta factura?</AlertDialogTitle>
            <AlertDialogDescription>
              Se borran la factura y su PDF. No se puede deshacer.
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
  const lockedValues: [string, string][] = [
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
          Bloquear factura
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>¿Bloquear esta factura para siempre?</AlertDialogTitle>
          <AlertDialogDescription>
            Se bloquean estos valores guardados. Es definitivo: después no se puede editar ni eliminar, y pasa a sumar
            en tus totales del Monotributo.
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

  const onSubmit = async (data: InvoiceFormData) => {
    try {
      setSaving(true);
      setError(null);

      // Only non-empty fields are sent
      const updatePayload: Record<string, string | number> = {};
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
      toast.success("Factura guardada");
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
      toast.success("Factura bloqueada", { description: "Ya suma en tus totales del Monotributo." });
    } catch (err) {
      setError(failureMessage(err, "No se pudo bloquear la factura"));
    } finally {
      setSaving(false);
    }
  };

  const handleCopyParsedData = () => {
    if (!parsedData?.extracted_data) return;
    const data = parsedData.extracted_data;

    form.reset({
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
      : null;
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
            {invoice.invoice_number ? `Factura ${invoice.invoice_number}` : "Factura sin número"}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
            <InvoiceStatus
              status={invoice.status}
              locked={isLocked}
              test={invoice.arca_environment === TEST_ENVIRONMENT}
            />
            <span>
              {invoice.issuance ? "Emitida" : "Subida"} el {formatDateTime(invoice.uploaded_at)}
            </span>
          </div>
        </div>
        {!isLocked && (
          <div className="flex flex-wrap items-center gap-2">
            <DeleteInvoiceButton invoiceId={invoiceId} />
          </div>
        )}
      </div>

      {error && (
        <div className="mb-4">
          <ErrorAlert message={error} />
        </div>
      )}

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
              Datos de la factura
            </h2>
            <p className="mb-5 text-sm text-muted-foreground">
              {isLocked
                ? `Bloqueada el ${formatDateTime(invoice.locked_at as string)}: ya no se puede editar.`
                : "Completalos a mano o copiá los leídos del PDF."}
            </p>

            <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-4">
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
                  <Label htmlFor="client_tax_id">CUIT del cliente</Label>
                  <Input id="client_tax_id" placeholder="20-12345678-9" className="mt-1.5" {...form.register("client_tax_id")} disabled={isLocked} />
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
                        Del {formatDate(invoice.fx_date)} (la fecha de emisión)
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
